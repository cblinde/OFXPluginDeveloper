// SPDX-License-Identifier: BSD-3-Clause
//
// One frame-timing run of any bundle, through the same fake host the contract
// suite uses.
//
// Why it exists: this repository measures its GPU paths in their own suites
// (gpu-kernel-test's throughput block, opencl_suite, vulkan_suite), each with its
// own sizes and its own idea of a sample, so no two of them can be compared and
// none of them answers "what does a frame cost at 8K". This binary drives a real
// .ofx through describe, describeInContext, createInstance, render and
// destroyInstance and times exactly the render, which is the unit a host pays for
// and the only unit the CPU, CUDA, OpenCL and Vulkan templates share.
//
//   bench_main <bundle.ofx> --width 3840 --height 2160 --frames 30 --warmup 5
//              [--profile nuke|resolve|natron] [--param gain=1.5]
//              [--cuda [--cuda-stream]] [--opencl] [--json] [--digest]
//
// --digest prints an FNV-1a hash of the last rendered destination frame, for the
// question two runs of the same bundle in two execution modes ask: did the second
// mode produce the same pixels as the first? The contract suite compares one
// render against the values it expects; this compares two runs against each other.
//
// What it reports: the setup cost (load, describe and create, which a host pays
// once), the first frame separately (a CUDA context, cuDNN and kernel loading
// belong to setup, not to a frame), and min/median/p90/p99/max over the measured
// frames with frames per second and the bytes read and written per second. The
// plug-in's own path label is printed when it declares one (`device`), so a run
// that silently fell back to the CPU cannot pass for a device measurement.
//
// With --cuda --cuda-stream it also measures two frame stages separately, after
// the steady loop so the event records do not change the timed leaves: the host
// wall time blocked in cudaEventSynchronize waiting for the plug-in kernel (the
// synchronisation wait), then the destination D2H copy's GPU duration (CUDA
// timing events). Both are printed as `transfer` and `sync` lines and emitted as
// transfer_ms/sync_ms; without a host stream they are null and named not
// measured rather than estimated.
//
// --cuda makes the fake host hand the plug-in device pointers, and --cuda-stream
// adds kOfxImageEffectPropCudaStream; without them every row measures the CPU path
// of whatever bundle it is given, which is what the tables in
// references/runtime-comparison.md §3 still describe. Between them they let one
// protocol time all three execution modes of the CUDA template on the same frame:
// CPU_ONLY, CUDA_ONLY, and (with --param analyse=1) CPU_CUDA_HYBRID.
//
// What it reports about memory, and how: with --cuda the CUDA driver's own
// cuMemGetInfo is asked before the plug-in creates anything and again after the
// last frame, and the drop in free device memory is the footprint the CUDA path
// holds. That number is a real query against the process's primary context, not
// a sum of allocation sizes, and it is what references/performance-model.md §7 asks for. On
// a CPU-only run nothing is allocated on a device, and the run says so instead of
// printing a zero that would read like a measurement.
//
// Exit status: 0 measured, 1 the bundle failed to load or render, 2 bad usage.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "fake_host.h"
#include "ofxCore.h"
#include "ofxImageEffect.h"

#ifdef _WIN32
// windows.h defines min/max as macros; the percentile below is std::min.
#define NOMINMAX
#include <windows.h>
// PROCESS_MEMORY_COUNTERS only: the entry point is resolved from kernel32 at
// run time (K32GetProcessMemoryInfo), so the harness links no psapi.lib that
// build-contract-test.bat does not pass.
#include <psapi.h>
#else
#include <dlfcn.h>
#endif

namespace {

// A Windows path in a JSON string needs its backslashes escaped; without this the
// runner's json.loads() refused every row ("\m" is not a valid escape) and the
// whole table read as FAILED.
std::string jsonEscape(const std::string& text) {
  std::string out;
  out.reserve(text.size() + 8);
  for (char c : text) {
    if (c == '\\' || c == '"') {
      out.push_back('\\');
      out.push_back(c);
    } else {
      out.push_back(c);
    }
  }
  return out;
}

std::string trimNumber(double value, int decimals) {
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "%.*f", decimals, value);
  return buffer;
}

struct Module {
  void* handle = nullptr;
  int (*numberOfPlugins)() = nullptr;
  OfxPlugin* (*plugin)(int) = nullptr;

  static std::string lastLoaderError() {
#ifdef _WIN32
    const DWORD code = ::GetLastError();
    char* text = nullptr;
    const DWORD n = ::FormatMessageA(
        FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM |
            FORMAT_MESSAGE_IGNORE_INSERTS,
        nullptr, code, 0, reinterpret_cast<char*>(&text), 0, nullptr);
    std::string message = (n != 0 && text != nullptr) ? std::string(text, n)
                                                      : std::string("LoadLibraryEx failed");
    if (text != nullptr) ::LocalFree(text);
    while (!message.empty() && (message.back() == '\n' || message.back() == '\r' ||
                                message.back() == ' ' || message.back() == '.')) {
      message.pop_back();
    }
    return message + " (Win32 error " + std::to_string(code) + ")";
#else
    const char* e = ::dlerror();
    return e ? std::string(e) : std::string("dlopen failed");
#endif
  }

  bool open(const std::string& path, std::string* error) {
#ifdef _WIN32
    const int wide = ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
    std::wstring wpath(static_cast<size_t>(wide > 0 ? wide - 1 : 0), L'\0');
    if (wide > 1) ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, &wpath[0], wide);
    HMODULE h = ::LoadLibraryExW(wpath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    handle = h;
    if (!h) {
      *error = lastLoaderError();
      return false;
    }
    numberOfPlugins = reinterpret_cast<int (*)()>(::GetProcAddress(h, "OfxGetNumberOfPlugins"));
    plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::GetProcAddress(h, "OfxGetPlugin"));
#else
    handle = ::dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!handle) {
      *error = lastLoaderError();
      return false;
    }
    numberOfPlugins = reinterpret_cast<int (*)()>(::dlsym(handle, "OfxGetNumberOfPlugins"));
    plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::dlsym(handle, "OfxGetPlugin"));
#endif
    return numberOfPlugins != nullptr && plugin != nullptr;
  }

  void close() {
#ifdef _WIN32
    if (handle) ::FreeLibrary(static_cast<HMODULE>(handle));
#else
    if (handle) ::dlclose(handle);
#endif
    handle = nullptr;
  }
  ~Module() { close(); }
};

double percentile(const std::vector<double>& sorted, double fraction) {
  if (sorted.empty()) return 0.0;
  const size_t index = static_cast<size_t>(std::ceil(fraction * sorted.size())) - 1;
  return sorted[std::min(index, sorted.size() - 1)];
}

// The CUDA driver's own answer to "how much is left on the device", resolved at
// run time so this binary links no CUDA and still measures a machine that has it.
// cuMemGetInfo is asked against the process's primary context - the one a CUDA
// plug-in creates and allocates from - so the free-before/free-after delta of a
// run is the footprint that path holds: the context, the frame buffers and
// whatever the kernel keeps between frames.
struct CudaMemory {
  bool ok = false;
  std::string why = "not asked";
  unsigned long long freeBytes = 0;
  unsigned long long totalBytes = 0;
};

CudaMemory cudaMemory() {
  CudaMemory result;
  using GetInfo = int (*)(std::size_t*, std::size_t*); // CUresult, 0 is CUDA_SUCCESS
  using Init = int (*)(unsigned int);
  using GetDevice = int (*)(int*, int);
  using PrimaryRetain = int (*)(void**, int);
  using SetCurrent = int (*)(void*);
  static GetInfo getInfo = nullptr;
  static Init init = nullptr;
  static GetDevice getDevice = nullptr;
  static PrimaryRetain retainPrimary = nullptr;
  static SetCurrent setCurrent = nullptr;
  static bool tried = false;
  if (!tried) {
    tried = true;
    void* library = nullptr;
    void* entry = nullptr;
    void* initEntry = nullptr;
    void* deviceEntry = nullptr;
    void* retainEntry = nullptr;
    void* currentEntry = nullptr;
#if defined(_WIN32)
    library = static_cast<void*>(::LoadLibraryA("nvcuda.dll"));
    if (library != nullptr) {
      entry = reinterpret_cast<void*>(
          ::GetProcAddress(static_cast<HMODULE>(library), "cuMemGetInfo_v2"));
      if (entry == nullptr) {
        entry = reinterpret_cast<void*>(
            ::GetProcAddress(static_cast<HMODULE>(library), "cuMemGetInfo"));
      }
      initEntry = reinterpret_cast<void*>(
          ::GetProcAddress(static_cast<HMODULE>(library), "cuInit"));
      deviceEntry = reinterpret_cast<void*>(
          ::GetProcAddress(static_cast<HMODULE>(library), "cuDeviceGet"));
      retainEntry = reinterpret_cast<void*>(
          ::GetProcAddress(static_cast<HMODULE>(library), "cuDevicePrimaryCtxRetain"));
      currentEntry = reinterpret_cast<void*>(
          ::GetProcAddress(static_cast<HMODULE>(library), "cuCtxSetCurrent"));
    }
#else
    library = ::dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
    if (library != nullptr) {
      entry = ::dlsym(library, "cuMemGetInfo_v2");
      if (entry == nullptr) entry = ::dlsym(library, "cuMemGetInfo");
      initEntry = ::dlsym(library, "cuInit");
      deviceEntry = ::dlsym(library, "cuDeviceGet");
      retainEntry = ::dlsym(library, "cuDevicePrimaryCtxRetain");
      currentEntry = ::dlsym(library, "cuCtxSetCurrent");
    }
#endif
    if (entry != nullptr) std::memcpy(&getInfo, &entry, sizeof(getInfo));
    if (initEntry != nullptr) std::memcpy(&init, &initEntry, sizeof(init));
    if (deviceEntry != nullptr) std::memcpy(&getDevice, &deviceEntry, sizeof(getDevice));
    if (retainEntry != nullptr) {
      std::memcpy(&retainPrimary, &retainEntry, sizeof(retainPrimary));
    }
    if (currentEntry != nullptr) std::memcpy(&setCurrent, &currentEntry, sizeof(setCurrent));
  }
  if (getInfo == nullptr) {
    result.why = "no CUDA driver library with cuMemGetInfo";
    return result;
  }
  // cuMemGetInfo needs an initialized driver and a current context: without one
  // it answers 3 (CUDA_ERROR_NOT_INITIALIZED) or 201 (CUDA_ERROR_INVALID_CONTEXT),
  // which the first two runs printed instead of a number. The primary context is
  // retained once, before the baseline, and made current; a CUDA plug-in's runtime
  // API calls run in that same primary context. So the baseline is "device free,
  // context up" and the figure below is what the path allocates in it - the frame
  // buffers and what the kernel keeps between frames - not the driver's own
  // bookkeeping, which the context already carried at the baseline.
  static bool initialized = false;
  if (!initialized) {
    initialized = true;
    if (init == nullptr || getDevice == nullptr || retainPrimary == nullptr ||
        setCurrent == nullptr) {
      result.why = "the CUDA driver library lacks cuInit/cuDeviceGet/cuDevicePrimaryCtxRetain";
      return result;
    }
    int device = 0;
    void* context = nullptr;
    int status = init(0);
    if (status == 0) status = getDevice(&device, 0);
    if (status == 0) status = retainPrimary(&context, device);
    if (status == 0) status = setCurrent(context);
    if (status != 0) {
      result.why = "initializing the CUDA primary context answered " + std::to_string(status);
      return result;
    }
  }
  std::size_t freeBytes = 0;
  std::size_t totalBytes = 0;
  const int status = getInfo(&freeBytes, &totalBytes);
  if (status != 0) {
    result.why = "cuMemGetInfo answered " + std::to_string(status);
    return result;
  }
  result.ok = true;
  result.why.clear();
  result.freeBytes = freeBytes;
  result.totalBytes = totalBytes;
  return result;
}

struct Options {
  std::string bundle;
  int width = 1920;
  int height = 1080;
  int frames = 30;
  int warmup = 5;
  testkit::HostProfile profile = testkit::HostProfile::Nuke;
    bool opencl = false;
  bool cuda = false;
  bool cudaStream = false;
  bool digest = false;
  bool json = false;
  std::vector<std::pair<std::string, std::string>> params;
};

void usage() {
  std::fprintf(stderr,
               "usage: bench_main <bundle.ofx> [--width N] [--height N] [--frames N]\n"
               "                  [--warmup N] [--profile nuke|resolve|natron]\n"
               "                  [--param name=value]... [--cuda [--cuda-stream]] [--opencl]\n"
               "                  [--json] [--digest]\n");
}

bool parseOptions(int argc, char** argv, Options* options) {
  for (int i = 1; i < argc; ++i) {
    const std::string argument = argv[i];
    auto needValue = [&](const char* name) -> const char* {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "bench_main: %s needs a value\n", name);
        return nullptr;
      }
      return argv[++i];
    };
    if (argument == "--width") {
      const char* value = needValue("--width");
      if (!value) return false;
      options->width = std::atoi(value);
    } else if (argument == "--height") {
      const char* value = needValue("--height");
      if (!value) return false;
      options->height = std::atoi(value);
    } else if (argument == "--frames") {
      const char* value = needValue("--frames");
      if (!value) return false;
      options->frames = std::atoi(value);
    } else if (argument == "--warmup") {
      const char* value = needValue("--warmup");
      if (!value) return false;
      options->warmup = std::atoi(value);
    } else if (argument == "--profile") {
      const char* value = needValue("--profile");
      if (!value) return false;
      if (std::strcmp(value, "nuke") == 0) {
        options->profile = testkit::HostProfile::Nuke;
      } else if (std::strcmp(value, "resolve") == 0) {
        options->profile = testkit::HostProfile::Resolve;
      } else if (std::strcmp(value, "natron") == 0) {
        options->profile = testkit::HostProfile::Natron;
      } else {
        std::fprintf(stderr, "bench_main: unknown --profile '%s'\n", value);
        return false;
      }
    } else if (argument == "--param") {
      const char* value = needValue("--param");
      if (!value) return false;
      const std::string pair = value;
      const size_t equals = pair.find('=');
      if (equals == std::string::npos) {
        std::fprintf(stderr, "bench_main: --param needs name=value\n");
        return false;
      }
      options->params.emplace_back(pair.substr(0, equals), pair.substr(equals + 1));
    } else if (argument == "--cuda") {
      options->cuda = true;
    } else if (argument == "--cuda-stream") {
      // Only meaningful together with --cuda: a stream without device pointers is
      // a flag a host would never set, and pretending otherwise hides the pairing.
      options->cudaStream = true;
    } else if (argument == "--digest") {
      options->digest = true;
    } else if (argument == "--opencl") {
      options->opencl = true;
    } else if (argument == "--json") {
      options->json = true;
    } else if (argument == "--help" || argument == "-h") {
      usage();
      return false;
    } else if (!argument.empty() && argument[0] == '-') {
      std::fprintf(stderr, "bench_main: unknown option '%s'\n", argument.c_str());
      usage();
      return false;
    } else if (options->bundle.empty()) {
      options->bundle = argument;
    } else {
      std::fprintf(stderr, "bench_main: unexpected argument '%s'\n", argument.c_str());
      return false;
    }
  }
  if (options->bundle.empty()) {
    usage();
    return false;
  }
  if (options->width < 1 || options->height < 1 || options->frames < 1 || options->warmup < 0) {
    std::fprintf(stderr, "bench_main: width, height and frames must be positive\n");
    return false;
  }
  return true;
}

double nowMs() {
  using clock = std::chrono::steady_clock;
  return std::chrono::duration<double, std::milli>(clock::now().time_since_epoch()).count();
}

} // namespace

int main(int argc, char** argv) {
  Options options;
  if (!parseOptions(argc, argv, &options)) return 2;

  Module module;
  std::string error;
  if (!module.open(options.bundle, &error)) {
    std::fprintf(stderr, "bench_main: %s: %s\n", options.bundle.c_str(), error.c_str());
    return 1;
  }

  const double setupStart = nowMs();
  testkit::FakeHost host;
  host.setHostProfile(options.profile);
  // Asked before the plug-in creates anything, so the delta covers the context
  // and the buffers - what the path costs a host that uses it.
  const CudaMemory cudaBefore = options.cuda ? cudaMemory() : CudaMemory{};
  if (options.cuda) {
    if (!host.setCuda(true)) {
      std::fprintf(stderr, "bench_main: --cuda asked for a device this machine does not have\n");
      return 1;
    }
    if (options.cudaStream && !host.setCudaStream(true)) {
      std::fprintf(stderr, "bench_main: --cuda-stream could not be supplied to the host\n");
      return 1;
    }
  } else if (options.cudaStream) {
    std::fprintf(stderr, "bench_main: --cuda-stream needs --cuda\n");
    return 1;
  }
  if (options.opencl) {
    if (!host.setOpenCL(true)) {
      std::fprintf(stderr, "bench_main: --opencl asked for a device this machine does not have\n");
      return 1;
    }
  }
  host.setImageSize(options.width, options.height);
  host.setSourceConstant(0.25f, 0.50f, 0.75f, 1.00f);

  OfxPlugin* plugin = module.plugin(0);
  if (plugin == nullptr) {
    std::fprintf(stderr, "bench_main: OfxGetPlugin(0) returned NULL\n");
    return 1;
  }
  host.attach(plugin);
  const char* context = kOfxImageEffectContextFilter;
  OfxStatus status = host.load();
  if (status == kOfxStatOK) status = host.describe();
  if (status == kOfxStatOK) status = host.describeInContext(context);
  if (status == kOfxStatOK) status = host.createInstance(context);
  if (status != kOfxStatOK) {
    std::fprintf(stderr, "bench_main: the bundle refused load/describe/createInstance (status %d)\n",
                 static_cast<int>(status));
    return 1;
  }

  for (const auto& entry : options.params) {
    if (!host.setParam(entry.first, entry.second)) {
      std::fprintf(stderr, "bench_main: the bundle has no parameter '%s'\n", entry.first.c_str());
      return 1;
    }
  }

  const OfxRectI window = {0, 0, options.width, options.height};
  const double setupMs = nowMs() - setupStart;

  double firstFrameMs = 0.0;
  std::vector<double> samples;
  for (int i = 0; i < options.warmup + options.frames; ++i) {
    const double start = nowMs();
    const OfxStatus rendered = host.render(static_cast<double>(i), window);
    const double elapsed = nowMs() - start;
    if (rendered != kOfxStatOK) {
      std::fprintf(stderr, "bench_main: render %d failed (status %d)\n", i,
                   static_cast<int>(rendered));
      return 1;
    }
    if (i == 0) {
      firstFrameMs = elapsed;
    } else if (i >= options.warmup) {
      samples.push_back(elapsed);
    }
  }

  // Frame stages after the timed loop: the extra timing events would be part of
  // the steady number otherwise. Same instance, already warm; at most ten frames.
  bool stageTransferMeasured = false;
  bool stageSyncMeasured = false;
  int stageFrames = 0;
  double stageTransferMs = 0.0;
  double stageSyncMs = 0.0;
  std::string stageMethod = "not measured (no device path)";
  if (options.cuda && options.cudaStream) {
    if (host.setStageTiming(true)) {
      const int count = std::max(1, std::min(options.frames, 10));
      for (int i = 0; i < count; ++i) {
        const OfxStatus rendered = host.render(
            static_cast<double>(options.warmup + options.frames + i + 1), window);
        if (rendered != kOfxStatOK) {
          std::fprintf(stderr, "bench_main: staged render %d failed (status %d)\n", i,
                       static_cast<int>(rendered));
          return 1;
        }
      }
      host.setStageTiming(false);
      std::vector<double> transfer = host.stageTransferSamples();
      std::vector<double> sync = host.stageSynchronisationSamples();
      stageFrames = count;
      stageMethod = host.stageMethod();
      if (!transfer.empty()) {
        std::sort(transfer.begin(), transfer.end());
        stageTransferMs = percentile(transfer, 0.50);
        stageTransferMeasured = true;
      }
      if (!sync.empty()) {
        std::sort(sync.begin(), sync.end());
        stageSyncMs = percentile(sync, 0.50);
        stageSyncMeasured = true;
      }
    } else {
      stageMethod = "not measured (stage timing events could not be created)";
    }
  } else if (options.cuda) {
    stageMethod = "not measured (--cuda-stream is needed for stage timing)";
  }

  // Read before destroyInstance, while the buffers are still allocated: a
  // footprint taken after teardown would only say that the run cleaned up.
  const CudaMemory cudaAfter = options.cuda ? cudaMemory() : CudaMemory{};

  // The label is read while the instance still exists: destroyInstance clears
  // the parameter values a host reads back, and the module must stay loaded until
  // the host itself is destroyed - unloading it first left the images' destructors
  // calling into an unmapped DLL (measured: exit -1073741819 after the JSON line).
  // Read while the instance still exists, like the label below: the destination
  // belongs to the render, not to the destroyed instance.
  unsigned long long digestValue = 0;
  size_t digestComponents = 0;
  if (options.digest) {
    const std::vector<float> pixels = host.destination();
    digestComponents = pixels.size();
    for (float value : pixels) {
      unsigned int bits = 0;
      std::memcpy(&bits, &value, sizeof(bits));
      digestValue ^= bits;
      digestValue *= 1099511628211ULL;
    }
  }

  std::string path = "unlabelled";
  for (const char* name : {"device", "Device"}) {
    const std::string value = host.paramValue(name);
    if (!value.empty()) {
      path = value;
      break;
    }
  }

  host.destroyInstance();
  host.unload();

  std::sort(samples.begin(), samples.end());
  const double minMs = samples.front();
  const double maxMs = samples.back();
  const double medianMs = percentile(samples, 0.50);
  const double p90Ms = percentile(samples, 0.90);
  const double p99Ms = percentile(samples, 0.99);
  const double frameBytes = static_cast<double>(options.width) * options.height * 16.0;
  const double gigabytesPerSecond = frameBytes * 2.0 / 1e9 / (medianMs / 1000.0);
  const double framesPerSecond = medianMs > 0.0 ? 1000.0 / medianMs : 0.0;

  std::printf("bench: %dx%d, %d frames after %d warm-up\n", options.width, options.height,
              options.frames, options.warmup);
  std::printf("  path      %s\n", path.c_str());
  std::printf("  setup     %s ms (load + describe + createInstance)\n",
              trimNumber(setupMs, 2).c_str());
  std::printf("  first     %s ms\n", trimNumber(firstFrameMs, 2).c_str());
  std::printf("  frame     min %s, median %s, p90 %s, p99 %s, max %s ms\n",
              trimNumber(minMs, 3).c_str(), trimNumber(medianMs, 3).c_str(),
              trimNumber(p90Ms, 3).c_str(), trimNumber(p99Ms, 3).c_str(),
              trimNumber(maxMs, 3).c_str());
  std::printf("  rate      %s fps, %s GB/s read+written at %s MB per image\n",
              trimNumber(framesPerSecond, 2).c_str(),
              trimNumber(gigabytesPerSecond, 2).c_str(),
              trimNumber(frameBytes / 1e6, 1).c_str());
  if (stageTransferMeasured) {
    std::printf("  transfer  %s ms D2H destination readback (GPU event, median of %d frame(s))\n",
                trimNumber(stageTransferMs, 3).c_str(), stageFrames);
  } else {
    std::printf("  transfer  not measured: %s\n", stageMethod.c_str());
  }
  if (stageSyncMeasured) {
    std::printf("  sync      %s ms host wait in cudaEventSynchronize for the kernel "
                "(median of %d frame(s))\n",
                trimNumber(stageSyncMs, 3).c_str(), stageFrames);
  } else {
    std::printf("  sync      not measured: %s\n", stageMethod.c_str());
  }
  std::string vramJson = "\"vram_mib\":null,\"vram_basis\":\"not applicable (no device path)\" ";
  if (options.cuda) {
    const CudaMemory& failed = cudaBefore.ok ? cudaAfter : cudaBefore;
    if (cudaBefore.ok && cudaAfter.ok) {
      const double held = (static_cast<double>(cudaBefore.freeBytes) -
                           static_cast<double>(cudaAfter.freeBytes)) /
                          (1024.0 * 1024.0);
      std::printf("  vram      %.1f MiB held (cuMemGetInfo: %.1f free before, %.1f after, "
                  "of %.1f MiB)\n",
                  held, cudaBefore.freeBytes / 1048576.0, cudaAfter.freeBytes / 1048576.0,
                  cudaAfter.totalBytes / 1048576.0);
      char buffer[128];
      std::snprintf(buffer, sizeof(buffer),
                    "\"vram_mib\":%.1f,\"vram_basis\":\"cuMemGetInfo delta\" ", held);
      vramJson = buffer;
    } else {
      std::printf("  vram      unavailable: %s\n", failed.why.c_str());
      vramJson = "\"vram_mib\":null,\"vram_basis\":\"unavailable\" ";
    }
  } else {
    std::printf("  vram      not applicable (no device path: --cuda not given)\n");
  }
  if (options.digest) {
    std::printf("  digest    0x%016llx over %zu component(s)\n", digestValue, digestComponents);
  }
#ifdef _WIN32
  // Peak working set of this process (references/cuda-streams-and-memory.md §4): the two-frame case is
  // what a host pays at startup, and the pinned analysis buffer, the CUDA context
  // and the driver's own allocations are not visible to cuMemGetInfo above.
  {
    using GetProcessMemoryInfoFn = BOOL(WINAPI*)(HANDLE, PPROCESS_MEMORY_COUNTERS, DWORD);
    const HMODULE kernel = ::GetModuleHandleW(L"kernel32.dll");
    const auto info = kernel == nullptr
                          ? nullptr
                          : reinterpret_cast<GetProcessMemoryInfoFn>(
                                ::GetProcAddress(kernel, "K32GetProcessMemoryInfo"));
    PROCESS_MEMORY_COUNTERS memory{};
    memory.cb = sizeof(memory);
    if (info != nullptr && info(::GetCurrentProcess(), &memory, sizeof(memory))) {
      std::printf("  rss       %.1f MiB peak working set (this process)\n",
                  static_cast<double>(memory.PeakWorkingSetSize) / 1048576.0);
    }
  }
#endif

  if (options.json) {
    std::string stageJson = "\"transfer_ms\":null,\"sync_ms\":null,\"stage_frames\":" +
                            std::to_string(stageFrames) + ",\"stage_method\":\"" +
                            jsonEscape(stageMethod) + "\" ";
    if (stageTransferMeasured) {
      const std::string value = trimNumber(stageTransferMs, 3);
      stageJson = "\"transfer_ms\":" + value + ",\"sync_ms\":null,\"stage_frames\":" +
                  std::to_string(stageFrames) + ",\"stage_method\":\"" +
                  jsonEscape(stageMethod) + "\" ";
    }
    if (stageTransferMeasured && stageSyncMeasured) {
      stageJson = "\"transfer_ms\":" + trimNumber(stageTransferMs, 3) +
                  ",\"sync_ms\":" + trimNumber(stageSyncMs, 3) +
                  ",\"stage_frames\":" + std::to_string(stageFrames) +
                  ",\"stage_method\":\"" + jsonEscape(stageMethod) + "\" ";
    }
    std::printf(
        "bench-json: {\"bundle\":\"%s\",\"width\":%d,\"height\":%d,\"frames\":%d,"
        "\"warmup\":%d,\"path\":\"%s\",\"setup_ms\":%.3f,\"first_ms\":%.3f,"
        "\"min_ms\":%.3f,\"median_ms\":%.3f,\"p90_ms\":%.3f,\"p99_ms\":%.3f,"
        "\"max_ms\":%.3f,\"fps\":%.2f,\"gbps\":%.3f,%s,%s}\n",
        jsonEscape(options.bundle).c_str(), options.width, options.height, options.frames,
        options.warmup, jsonEscape(path).c_str(), setupMs, firstFrameMs, minMs, medianMs, p90Ms,
        p99Ms, maxMs,
        framesPerSecond, gigabytesPerSecond, vramJson.c_str(), stageJson.c_str());
  }
  return 0;
}
