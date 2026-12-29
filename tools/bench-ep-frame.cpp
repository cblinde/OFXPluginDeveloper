// SPDX-License-Identifier: BSD-3-Clause
//
// Wall-clock frame time per execution provider, outside any plug-in.
//
// Why it exists: references/runtime-comparison.md names the missing number - a
// CUDA-EP-against-CPU-EP frame time for the inference template on this machine -
// and the wheel in .venv has no CUDA provider, so the number has to come from
// the bundled package's own DLLs. This program links the same onnxruntime.lib
// and loads the same onnxruntime.dll / onnxruntime_providers_cuda.dll the
// template's bundle ships, and times one Run() per frame on both providers.
//
// It was a scratch file in .validation when those numbers were first taken, which
// made the table in runtime-comparison.md section 5 reproducible only by someone
// with that file. It lives here so the table can be re-derived from the tree:
// tools/bench-ep-frame.bat (Windows) and tools/bench-ep-frame.sh build it into
// the package's own bin directory - beside the DLLs it has to load - and run it.
// The committed model models/test_conv.onnx is what the table's rows were
// measured with, at the frame sizes the rows name.
//
// The per-frame path is ModelRunner::Run()'s: wrap the caller's host buffer as
// an OrtValue (no copy, no allocation), Run() with default RunOptions, memcpy the
// output back into a host buffer. With do_copy_in_default_stream=1 and host
// bindings, Run() synchronises, so the number a host waits for is the whole
// round trip and not a launch.
//
//   bench-ep-frame <model.onnx> <W> <H> [--iterations N] [--warmup N] [--threads N]
//                  [--json-out FILE]
//
// Prints, per round: session creation, the CUDA provider options string the
// provider itself serialises, the first frame separately from the warm ones
// (context creation, cuDNN init and kernel loading belong to setup), every
// measured sample, and min/median/p90/max. The CUDA output is compared with the
// CPU one, so a silent fallback shows up as 0 difference rather than as a fast
// row.
//
// After the rounds a CUDA frame-copy probe separates transfers from
// synchronisation for the same frame size: pageable H2D and D2H copies through
// the CUDA runtime loaded at run time (no CUDA header or link dependency), the
// D2H copy timed with CUDA events, and the host wall time blocked in
// cudaEventSynchronize. The copy is a standalone ONNX-sized frame probe, not a
// split of the ORT Run() internals, and is labelled that way. Without a CUDA
// runtime the lines say not measured and the CPU/CUDA frame timings still run.

#include <onnxruntime_cxx_api.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>
#include <string>
#include <vector>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace {

const OrtApi& api = Ort::GetApi();

struct CudaOptions {
    OrtCUDAProviderOptionsV2* handle = nullptr;
    ~CudaOptions()
    {
        if (handle != nullptr) {
            api.ReleaseCUDAProviderOptions(handle);
        }
    }
};

/// Template's six keys, in the template's order (ModelRunner.cpp, "Requests the
/// CUDA execution provider with every option that decides what the device
/// computes"). Value order has to stay in step with key order.
Ort::SessionOptions CudaSessionOptions(CudaOptions& cuda, int threads)
{
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(threads);
    options.SetInterOpNumThreads(1);
    options.SetExecutionMode(ORT_SEQUENTIAL);
    options.SetGraphOptimizationLevel(ORT_ENABLE_ALL);

    Ort::ThrowOnError(api.CreateCUDAProviderOptions(&cuda.handle));
    const char* keys[] = { "device_id", "use_tf32", "cudnn_conv_algo_search",
                           "cudnn_conv_use_max_workspace", "do_copy_in_default_stream",
                           "arena_extend_strategy" };
    const char* values[] = { "0", "0", "HEURISTIC", "0", "1", "kSameAsRequested" };
    Ort::ThrowOnError(api.UpdateCUDAProviderOptions(cuda.handle, keys, values, 6));
    Ort::ThrowOnError(api.SessionOptionsAppendExecutionProvider_CUDA_V2(options, cuda.handle));
    return options;
}

Ort::SessionOptions CpuSessionOptions(int threads)
{
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(threads);
    options.SetInterOpNumThreads(1);
    options.SetExecutionMode(ORT_SEQUENTIAL);
    options.SetGraphOptimizationLevel(ORT_ENABLE_ALL);
    return options;
}

std::vector<float> Input(size_t elements)
{
    std::vector<float> data(elements);
    for (size_t i = 0; i < data.size(); ++i) {
        data[i] = static_cast<float>(std::sin(static_cast<double>(i) * 0.017) * 0.5 + 0.25);
    }
    return data;
}

double Milliseconds(std::chrono::steady_clock::time_point from,
                    std::chrono::steady_clock::time_point to)
{
    return std::chrono::duration<double, std::milli>(to - from).count();
}

/// One frame, exactly what ModelRunner::Run does per render.
void Frame(Ort::Session& session, const char* inputName, const char* outputName,
           const Ort::MemoryInfo& memory, std::vector<float>& input,
           std::vector<float>& output, const std::vector<int64_t>& shape)
{
    Ort::Value tensor = Ort::Value::CreateTensor<float>(memory, input.data(), input.size(),
                                                        shape.data(), shape.size());
    auto outputs =
        session.Run(Ort::RunOptions{ nullptr }, &inputName, &tensor, 1, &outputName, 1);
    std::memcpy(output.data(), outputs[0].GetTensorData<float>(),
                input.size() * sizeof(float));
}

struct Stats {
    std::vector<double> samples;
};

Stats Measure(Ort::Session& session, const char* inputName, const char* outputName,
              const Ort::MemoryInfo& memory, std::vector<float>& input,
              std::vector<float>& output, const std::vector<int64_t>& shape, int warmup,
              int iterations)
{
    for (int i = 0; i < warmup; ++i) {
        Frame(session, inputName, outputName, memory, input, output, shape);
    }
    Stats stats;
    stats.samples.reserve(static_cast<size_t>(iterations));
    for (int i = 0; i < iterations; ++i) {
        const auto started = std::chrono::steady_clock::now();
        Frame(session, inputName, outputName, memory, input, output, shape);
        const auto finished = std::chrono::steady_clock::now();
        stats.samples.push_back(Milliseconds(started, finished));
    }
    return stats;
}

struct CudaProbe {
    using CopyFn = int (*)(void*, const void*, std::size_t, int);
    using CopyAsyncFn = int (*)(void*, const void*, std::size_t, int, void*);
    using MallocFn = int (*)(void**, std::size_t);
    using FreeFn = int (*)(void*);
    using HostMallocFn = int (*)(void**, std::size_t);
    using HostFreeFn = int (*)(void*);
    using StreamFn = int (*)(void**);
    using DestroyFn = int (*)(void*);
    using EventCreateFn = int (*)(void**);
    using EventRecordFn = int (*)(void*, void*);
    using EventSyncFn = int (*)(void*);
    using EventElapsedFn = int (*)(float*, void*, void*);
    using ErrorStringFn = const char* (*)(int);

    void* library = nullptr;
    MallocFn mallocFn = nullptr;
    FreeFn freeFn = nullptr;
    HostMallocFn mallocHostFn = nullptr;
    HostFreeFn freeHostFn = nullptr;
    CopyFn copyFn = nullptr;
    CopyAsyncFn copyAsyncFn = nullptr;
    StreamFn streamCreateFn = nullptr;
    DestroyFn streamDestroyFn = nullptr;
    EventCreateFn eventCreateFn = nullptr;
    EventRecordFn eventRecordFn = nullptr;
    EventSyncFn eventSyncFn = nullptr;
    DestroyFn eventDestroyFn = nullptr;
    EventElapsedFn eventElapsedFn = nullptr;
    ErrorStringFn errorStringFn = nullptr;

    template <typename T>
    bool loadSymbol(const char* name, T* target)
    {
#ifdef _WIN32
        FARPROC symbol = ::GetProcAddress(static_cast<HMODULE>(library), name);
        if (symbol == nullptr) return false;
        std::memcpy(target, &symbol, sizeof(symbol));
#else
        void* symbol = ::dlsym(library, name);
        if (symbol == nullptr) return false;
        std::memcpy(target, &symbol, sizeof(symbol));
#endif
        return true;
    }

    ~CudaProbe()
    {
#ifdef _WIN32
        if (library != nullptr) ::FreeLibrary(static_cast<HMODULE>(library));
#else
        if (library != nullptr) ::dlclose(library);
#endif
    }
};

CudaProbe* OpenCudaProbe(std::string* why)
{
    auto probe = new CudaProbe();
#ifdef _WIN32
    const char* names[] = { "cudart64_13.dll", "cudart64_12.dll", "cudart64_11.dll" };
    for (const char* name : names) {
        probe->library = static_cast<void*>(::LoadLibraryA(name));
        if (probe->library != nullptr) break;
    }
#else
    const char* names[] = { "libcudart.so.13", "libcudart.so.12", "libcudart.so.11",
                            "libcudart.so" };
    for (const char* name : names) {
        probe->library = ::dlopen(name, RTLD_NOW | RTLD_LOCAL);
        if (probe->library != nullptr) break;
    }
#endif
    if (probe->library == nullptr) {
        *why = "no CUDA runtime library on this machine";
        delete probe;
        return nullptr;
    }
    const bool ok =
        probe->loadSymbol("cudaMalloc", &probe->mallocFn) &&
        probe->loadSymbol("cudaFree", &probe->freeFn) &&
        probe->loadSymbol("cudaMallocHost", &probe->mallocHostFn) &&
        probe->loadSymbol("cudaFreeHost", &probe->freeHostFn) &&
        probe->loadSymbol("cudaMemcpy", &probe->copyFn) &&
        probe->loadSymbol("cudaMemcpyAsync", &probe->copyAsyncFn) &&
        probe->loadSymbol("cudaStreamCreate", &probe->streamCreateFn) &&
        probe->loadSymbol("cudaStreamDestroy", &probe->streamDestroyFn) &&
        probe->loadSymbol("cudaEventCreate", &probe->eventCreateFn) &&
        probe->loadSymbol("cudaEventRecord", &probe->eventRecordFn) &&
        probe->loadSymbol("cudaEventSynchronize", &probe->eventSyncFn) &&
        probe->loadSymbol("cudaEventDestroy", &probe->eventDestroyFn) &&
        probe->loadSymbol("cudaEventElapsedTime", &probe->eventElapsedFn) &&
        probe->loadSymbol("cudaGetErrorString", &probe->errorStringFn);
    if (!ok) {
        *why = "the CUDA runtime lacks a copy/event entry point";
        delete probe;
        return nullptr;
    }
    return probe;
}

double MedianOf(std::vector<double> values)
{
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

struct StageStats {
    bool measured = false;
    double transferMs = 0.0;
    double h2dMs = 0.0;
    double d2hMs = 0.0;
    double syncMs = 0.0;
    std::string note;
};

StageStats ProbeCudaFrameCopy(int width, int height, int iterations)
{
    StageStats stage;
    std::string why;
    std::unique_ptr<CudaProbe> probe(OpenCudaProbe(&why));
    if (!probe) {
        stage.note = why;
        return stage;
    }
    const std::size_t count = static_cast<std::size_t>(3) * height * width;
    const std::size_t bytes = count * sizeof(float);
    float* host = nullptr;
    if (probe->mallocHostFn(reinterpret_cast<void**>(&host), bytes) != 0) {
        stage.note = "cudaMallocHost failed";
        return stage;
    }
    std::fill(host, host + count, 0.25f);
    void* device = nullptr;
    if (probe->mallocFn(&device, bytes) != 0) {
        probe->freeHostFn(host);
        stage.note = "cudaMalloc failed";
        return stage;
    }
    void* stream = nullptr;
    void* start = nullptr;
    void* end = nullptr;
    bool ok = probe->streamCreateFn(&stream) == 0 &&
              probe->eventCreateFn(&start) == 0 && probe->eventCreateFn(&end) == 0;
    if (!ok) {
        if (start != nullptr) probe->eventDestroyFn(start);
        if (end != nullptr) probe->eventDestroyFn(end);
        if (stream != nullptr) probe->streamDestroyFn(stream);
        probe->freeFn(device);
        probe->freeHostFn(host);
        stage.note = "CUDA stream/event creation failed";
        return stage;
    }
    const int warmups = 2;
    for (int i = 0; i < warmups; ++i) {
        probe->copyFn(device, host, bytes, 1);
        probe->copyAsyncFn(host, device, bytes, 2, stream);
        probe->eventSyncFn(stream);
    }
    std::vector<double> h2d, d2h, wait;
    for (int i = 0; i < iterations; ++i) {
        const auto h2dStart = std::chrono::steady_clock::now();
        probe->copyFn(device, host, bytes, 1);
        h2d.push_back(Milliseconds(h2dStart, std::chrono::steady_clock::now()));
        probe->eventRecordFn(start, stream);
        probe->copyAsyncFn(host, device, bytes, 2, stream);
        probe->eventRecordFn(end, stream);
        const auto waitStart = std::chrono::steady_clock::now();
        probe->eventSyncFn(end);
        wait.push_back(Milliseconds(waitStart, std::chrono::steady_clock::now()));
        float copyMs = 0.0f;
        if (probe->eventElapsedFn(&copyMs, start, end) == 0) {
            d2h.push_back(copyMs);
        }
    }
    stage.h2dMs = MedianOf(h2d);
    stage.d2hMs = MedianOf(d2h);
    stage.transferMs = stage.h2dMs + stage.d2hMs;
    stage.syncMs = MedianOf(wait);
    stage.measured = !d2h.empty();
    stage.note = "standalone CUDA frame-copy probe at this size (pinned host): "
                 "pageable H2D wall + D2H GPU event; sync is host wait in "
                 "cudaEventSynchronize for the D2H copy (overlaps transfer); "
                 "not a split of ORT Run() internals";
    probe->eventDestroyFn(start);
    probe->eventDestroyFn(end);
    probe->streamDestroyFn(stream);
    probe->freeFn(device);
    probe->freeHostFn(host);
    return stage;
}

void PrintStages(const StageStats& stage, int width, int height, int iterations)
{
    if (!stage.measured) {
        std::printf("CUDA transfer not measured: %s\n", stage.note.c_str());
        std::printf("CUDA sync not measured: %s\n", stage.note.c_str());
        return;
    }
    std::printf("CUDA transfer %.3f ms (pageable H2D %.3f + D2H %.3f; standalone frame-copy "
                "probe at %dx%d, median of %d, not a split of ORT Run)\n",
                stage.transferMs, stage.h2dMs, stage.d2hMs, width, height, iterations);
    std::printf("CUDA sync %.3f ms (host wall wait in cudaEventSynchronize for the probe D2H "
                "copy, median of %d; overlaps transfer)\n",
                stage.syncMs, iterations);
}

Stats Combine(const Stats& first, const Stats& second)
{
    Stats out = first;
    out.samples.insert(out.samples.end(), second.samples.begin(), second.samples.end());
    return out;
}

double PercentileOf(const Stats& stats, double fraction)
{
    if (stats.samples.empty()) return 0.0;
    std::vector<double> sorted = stats.samples;
    std::sort(sorted.begin(), sorted.end());
    const size_t index = std::min(
        sorted.size() - 1,
        static_cast<size_t>(std::lround(fraction * static_cast<double>(sorted.size() - 1))));
    return sorted[index];
}

std::string JsonEscape(const std::string& text)
{
    std::string out;
    for (char c : text) {
        if (c == '\\' || c == '"') out.push_back('\\');
        if (c == '\n' || c == '\r' || c == '\t') continue;
        out.push_back(c);
    }
    return out;
}

void PrintStats(const char* label, const Stats& stats)
{
    std::vector<double> sorted = stats.samples;
    std::sort(sorted.begin(), sorted.end());
    const size_t count = sorted.size();
    const double median = sorted[count / 2];
    const double p90 = sorted[std::min(count - 1, static_cast<size_t>(std::lround(0.9 * (count - 1))))];
    double sum = 0.0;
    for (double value : sorted) {
        sum += value;
    }
    std::printf("%s %zu frame(s), ms/frame:\n  ", label, count);
    for (size_t i = 0; i < stats.samples.size(); ++i) {
        std::printf("%.2f%s", stats.samples[i], i + 1 == stats.samples.size() ? "\n" : " ");
    }
    std::printf("  min %.2f  median %.2f  p90 %.2f  max %.2f  mean %.2f  (%.2f fps at the median)\n",
                sorted.front(), median, p90, sorted.back(), sum / static_cast<double>(count),
                1000.0 / median);
}

} // namespace

int main(int argc, char** argv)
{
    if (argc < 4) {
        std::printf("usage: bench-ep-frame <model.onnx> <W> <H> [--iterations N] [--warmup N] "
                    "[--threads N] [--json-out FILE]\n");
        return 2;
    }
    const std::string model = argv[1];
    const int width = std::atoi(argv[2]);
    const int height = std::atoi(argv[3]);
    int iterations = 10;
    int warmup = 3;
    int threads = 1;
    std::string jsonOut;
    for (int index = 4; index < argc; ++index) {
        if (std::strcmp(argv[index], "--iterations") == 0 && index + 1 < argc) {
            iterations = std::atoi(argv[++index]);
        } else if (std::strcmp(argv[index], "--warmup") == 0 && index + 1 < argc) {
            warmup = std::atoi(argv[++index]);
        } else if (std::strcmp(argv[index], "--threads") == 0 && index + 1 < argc) {
            threads = std::atoi(argv[++index]);
        } else if (std::strcmp(argv[index], "--json-out") == 0 && index + 1 < argc) {
            jsonOut = argv[++index];
        }
    }

    std::setvbuf(stdout, nullptr, _IONBF, 0);
    Ort::Env env(ORT_LOGGING_LEVEL_WARNING, "bench-ep-frame");
    const std::vector<int64_t> shape{ 1, 3, height, width };
    std::vector<float> input = Input(static_cast<size_t>(3) * height * width);
    std::vector<float> outputCpu(input.size(), 0.0f);
    std::vector<float> outputCuda(input.size(), 0.0f);
    const Ort::MemoryInfo memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);

    std::printf("model: %s  %dx%d, 3 channel(s), %zu values per frame\n", model.c_str(), width,
                height, input.size());
    std::printf("runtime: ONNX Runtime %s, API %d, linking the onnxruntime.dll beside this exe\n",
                Ort::GetVersionString().c_str(), ORT_API_VERSION);
    std::printf("intra-op threads %d, ORT_ENABLE_ALL, per-frame OrtValue over the host buffer\n\n",
                threads);

    const std::wstring wide(model.begin(), model.end());
    Ort::AllocatorWithDefaultOptions allocator;

    // CPU session, created first: its numbers must not carry the CUDA context.
    const auto cpuStarted = std::chrono::steady_clock::now();
    Ort::Session cpuSession(env, wide.c_str(), CpuSessionOptions(threads));
    const auto cpuCreated = std::chrono::steady_clock::now();
    const auto cpuInput = cpuSession.GetInputNameAllocated(0, allocator);
    const auto cpuOutput = cpuSession.GetOutputNameAllocated(0, allocator);
    const double cpuCreatedMs = Milliseconds(cpuStarted, cpuCreated);
    std::printf("CPU session created in %.1f ms, input '%s' output '%s'\n",
                cpuCreatedMs, cpuInput.get(), cpuOutput.get());

    const auto cpuFirstStarted = std::chrono::steady_clock::now();
    Frame(cpuSession, cpuInput.get(), cpuOutput.get(), memory, input, outputCpu, shape);
    const double cpuFirstMs = Milliseconds(cpuFirstStarted, std::chrono::steady_clock::now());
    std::printf("CPU first frame (untimed run): %.2f ms\n", cpuFirstMs);

    // CUDA session, then the provider's own serialisation of its options.
    CudaOptions cudaOptions;
    const auto cudaStarted = std::chrono::steady_clock::now();
    Ort::Session cudaSession(env, wide.c_str(), CudaSessionOptions(cudaOptions, threads));
    const auto cudaCreated = std::chrono::steady_clock::now();
    const auto cudaInput = cudaSession.GetInputNameAllocated(0, allocator);
    const auto cudaOutput = cudaSession.GetOutputNameAllocated(0, allocator);
    const double cudaCreatedMs = Milliseconds(cudaStarted, cudaCreated);
    std::printf("CUDA session created in %.1f ms, input '%s' output '%s'\n",
                cudaCreatedMs, cudaInput.get(), cudaOutput.get());
    char* optionString = nullptr;
    if (api.GetCUDAProviderOptionsAsString(cudaOptions.handle, allocator, &optionString) == nullptr) {
        std::printf("CUDA provider options: %s\n", optionString);
        api.AllocatorFree(allocator, optionString);
    } else {
        std::printf("CUDA provider options: not readable on this runtime\n");
    }

    const auto cudaFirstStarted = std::chrono::steady_clock::now();
    Frame(cudaSession, cudaInput.get(), cudaOutput.get(), memory, input, outputCuda, shape);
    const double cudaFirstMs = Milliseconds(cudaFirstStarted, std::chrono::steady_clock::now());
    std::printf("CUDA first frame (untimed run): %.2f ms\n\n", cudaFirstMs);

    // Did the CUDA row compute anything different from the CPU row? TF32 off
    // puts the difference at the rounding floor; a fallback would put it at zero.
    float worst = 0.0f;
    for (size_t i = 0; i < input.size(); ++i) {
        worst = std::max(worst, std::fabs(outputCuda[i] - outputCpu[i]));
    }
    std::printf("CUDA against CPU on the same frame: max |d| = %.3e\n\n", worst);

    // Two rounds, opposite order: a thermal or clock ramp that favours whichever
    // ran second would show as a difference between the rounds.
    std::printf("== round 1: CPU then CUDA ==\n");
    const Stats cpuRound1 = Measure(cpuSession, cpuInput.get(), cpuOutput.get(), memory, input,
                                    outputCpu, shape, warmup, iterations);
    PrintStats("CPU ", cpuRound1);
    const Stats cudaRound1 = Measure(cudaSession, cudaInput.get(), cudaOutput.get(), memory,
                                     input, outputCuda, shape, warmup, iterations);
    PrintStats("CUDA", cudaRound1);

    std::printf("\n== round 2: CUDA then CPU ==\n");
    const Stats cudaRound2 = Measure(cudaSession, cudaInput.get(), cudaOutput.get(), memory,
                                     input, outputCuda, shape, warmup, iterations);
    PrintStats("CUDA", cudaRound2);
    const Stats cpuRound2 = Measure(cpuSession, cpuInput.get(), cpuOutput.get(), memory, input,
                                    outputCpu, shape, warmup, iterations);
    PrintStats("CPU ", cpuRound2);

    std::printf("\n== CUDA frame-copy probe ==\n");
    const StageStats stages = ProbeCudaFrameCopy(width, height, iterations);
    PrintStages(stages, width, height, iterations);

    if (!jsonOut.empty()) {
        const Stats cpuAll = Combine(cpuRound1, cpuRound2);
        const Stats cudaAll = Combine(cudaRound1, cudaRound2);
        const double cpuMedian = PercentileOf(cpuAll, 0.5);
        const double cudaMedian = PercentileOf(cudaAll, 0.5);
        const int total = iterations * 2;
        std::ofstream out(jsonOut, std::ios::binary | std::ios::trunc);
        if (!out) {
            std::fprintf(stderr, "error: cannot write --json-out %s\n", jsonOut.c_str());
            return 1;
        }
        out << "{\n"
            << "  \"model\": \"" << JsonEscape(model) << "\",\n"
            << "  \"size\": {\"width\": " << width << ", \"height\": " << height << "},\n"
            << "  \"channels\": 3,\n"
            << "  \"iterations\": " << total << ",\n"
            << "  \"warmup\": " << warmup << ",\n"
            << "  \"available_providers\": [\"CPUExecutionProvider\", \"CUDAExecutionProvider\"],\n"
            << "  \"results\": [\n"
            << "    {\"provider\": \"CPUExecutionProvider\", \"error\": null, "
            << "\"model_load_ms\": " << cpuCreatedMs << ", "
            << "\"first_frame_ms\": " << cpuFirstMs << ", "
            << "\"session_providers\": [\"CPUExecutionProvider\"], "
            << "\"iterations\": " << total << ", "
            << "\"median_ms\": " << cpuMedian << ", "
            << "\"p90_ms\": " << PercentileOf(cpuAll, 0.9) << ", "
            << "\"fps\": " << (cpuMedian > 0 ? 1000.0 / cpuMedian : 0.0) << "},\n"
            << "    {\"provider\": \"CUDAExecutionProvider\", \"error\": null, "
            << "\"model_load_ms\": " << cudaCreatedMs << ", "
            << "\"first_frame_ms\": " << cudaFirstMs << ", "
            << "\"session_providers\": [\"CUDAExecutionProvider\", \"CPUExecutionProvider\"], "
            << "\"iterations\": " << total << ", "
            << "\"median_ms\": " << cudaMedian << ", "
            << "\"p90_ms\": " << PercentileOf(cudaAll, 0.9) << ", "
            << "\"fps\": " << (cudaMedian > 0 ? 1000.0 / cudaMedian : 0.0);
        if (stages.measured) {
            out << ", \"transfer_ms\": " << stages.transferMs
                << ", \"sync_ms\": " << stages.syncMs
                << ", \"transfer_h2d_ms\": " << stages.h2dMs
                << ", \"transfer_d2h_ms\": " << stages.d2hMs
                << ", \"stage_method\": \"" << JsonEscape(stages.note) << "\"";
        } else {
            out << ", \"transfer_ms\": null, \"sync_ms\": null, "
                << "\"stage_method\": \"not measured: " << JsonEscape(stages.note) << "\"";
        }
        out << "}\n  ]\n}\n";
    }
    return 0;
}
