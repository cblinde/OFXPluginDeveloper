// SPDX-License-Identifier: BSD-3-Clause
//
// Host test for the inference pipeline. No GPU, no OFX host, no Python:
//
//   1. PackRGB / UnpackRGB round-trip on tight rows, on padded rows with a
//      non-zero window origin, and on a negative row stride - the three OFX
//      cases that shear a naive packer.
//   2. One whole-frame model evaluation against models/test_golden.bin, which
//      tools/make-test-model.py produced with the Python ONNX Runtime.
//   3. Tiled evaluation against whole-frame evaluation over several tile sizes.
//      With a correct halo the two agree to within float rounding.
//   4. Negative controls: the same comparison with halo = 0 MUST disagree (so
//      test 3 is not passing for the wrong reason), a negative halo MUST come
//      out bit-identical to halo = 0 instead of shrinking the data rect below
//      the core rect, and Add() MUST refuse a core rect outside its data rect
//      rather than read or write past the buffers.
//
// Exit status 0 only if every case behaves as expected.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "AiCore.h"
#include "ModelRunner.h"

#ifdef _WIN32
// windows.h defines min/max as macros; this file uses std::min and std::max.
#define NOMINMAX
#include <windows.h>
#include <psapi.h>
#else
#include <unistd.h>
#endif

namespace {

int g_failures = 0;

/// This process's id, so two runs of the test at once do not share one cache
/// file in the temp folder.
unsigned long ProcessId()
{
#ifdef _WIN32
    return static_cast<unsigned long>(GetCurrentProcessId());
#else
    return static_cast<unsigned long>(getpid());
#endif
}

/// Resident bytes of this process, for the one number the sharing policy owes a
/// reader: what a second session costs. Working set, not device memory - on the
/// CPU package there is no arena to ask, and the CUDA figure in section 5 of
/// onnx-and-tensorrt.md is a different measurement of a different session.
size_t ResidentBytes()
{
#ifdef _WIN32
    PROCESS_MEMORY_COUNTERS counters = {};
    if (::GetProcessMemoryInfo(::GetCurrentProcess(), &counters, sizeof(counters))) {
        return static_cast<size_t>(counters.WorkingSetSize);
    }
    return 0;
#else
    FILE* file = std::fopen("/proc/self/statm", "r");
    if (file == nullptr) {
        return 0;
    }
    long pages = 0;
    long resident = 0;
    const int read = std::fscanf(file, "%ld %ld", &pages, &resident);
    std::fclose(file);
    return read == 2 ? static_cast<size_t>(resident) * static_cast<size_t>(::sysconf(_SC_PAGESIZE))
                     : 0;
#endif
}

void Check(bool ok, const char* what, double detail = -1.0)
{
    std::printf("  %-56s %s", what, ok ? "ok" : "FAIL");
    if (detail >= 0.0) {
        std::printf("  (%.6g)", detail);
    }
    std::printf("\n");
    if (!ok) {
        ++g_failures;
    }
}

bool ReadFile(const std::string& path, void* dst, size_t bytes)
{
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return false;
    }
    in.read(static_cast<char*>(dst), static_cast<std::streamsize>(bytes));
    return static_cast<size_t>(in.gcount()) == bytes;
}

/// One row of an interleaved image, reached through a signed byte stride.
const float* RowPtr(const float* base, long long rowBytes, int y)
{
    // cppcheck-suppress invalidPointerCast
    return reinterpret_cast<const float*>(reinterpret_cast<const char*>(base) + rowBytes * y);
}

double MaxAbsDiff(const float* a, const float* b, size_t n)
{
    double worst = 0.0;
    for (size_t i = 0; i < n; ++i) {
        worst = std::max(worst, std::fabs(static_cast<double>(a[i]) - static_cast<double>(b[i])));
    }
    return worst;
}

/// An interleaved RGBA image laid out the way an OFX host may hand one over:
/// a base pointer, a signed byte stride, and an origin that need not be (0,0).
struct TestImage {
    std::vector<float> storage;
    const float* base = nullptr; // pixel (0,0) of the image
    long long rowBytes = 0;
    int width = 0;
    int height = 0;
};

TestImage MakeImage(const std::vector<float>& planar, int channels, int width, int height,
                    int paddedPixels, bool negativePitch)
{
    TestImage img;
    img.width = width;
    img.height = height;

    const int stridePixels = (width + paddedPixels) * 4;
    const int rows = height + 2;
    img.storage.assign(static_cast<size_t>(stridePixels) * static_cast<size_t>(rows) + 8, -7.0f);

    float* origin = img.storage.data();
    img.rowBytes = static_cast<long long>(stridePixels) * static_cast<long long>(sizeof(float));
    if (negativePitch) {
        // Bottom-up: the first image row lives at the highest address and the
        // stride is negative, which is what a top-down host produces.
        origin = img.storage.data() + static_cast<long long>(stridePixels) * (rows - 2);
        img.rowBytes = -img.rowBytes;
    }

    for (int y = 0; y < height; ++y) {
        // cppcheck-suppress invalidPointerCast
        float* row = reinterpret_cast<float*>(reinterpret_cast<char*>(origin) + img.rowBytes * y);
        for (int x = 0; x < width; ++x) {
            const size_t i = static_cast<size_t>(y) * static_cast<size_t>(width) +
                             static_cast<size_t>(x);
            float* p = row + static_cast<long long>(x) * 4;
            for (int c = 0; c < 3 && c < channels; ++c) {
                p[c] = planar[static_cast<size_t>(c) * static_cast<size_t>(width) *
                                  static_cast<size_t>(height) + i];
            }
            p[3] = 0.25f + 0.5f * static_cast<float>((x + y) % 3);
        }
    }
    img.base = origin;
    return img;
}

/// Premultiplied input: RGB*A in, straight colour out to the model, RGB*A out.
/// A model trained on photographs is the reason this exists; the halo it
/// otherwise produces looks like a model bug.
void TestPremultiplication()
{
    std::printf("[1b/4] premultiplied frame: divided on the way in, restored on the way out\n");

    const float straight[3] = { 0.2f, 0.4f, 0.8f };
    const float alpha[2] = { 0.5f, 0.0f };
    std::vector<float> rgba(8, 0.0f);
    for (int i = 0; i < 2; ++i) {
        for (int c = 0; c < 3; ++c) {
            rgba[static_cast<size_t>(i) * 4 + static_cast<size_t>(c)] = straight[c] * alpha[i];
        }
        rgba[static_cast<size_t>(i) * 4 + 3] = alpha[i];
    }

    std::vector<float> packed(6, -1.0f);
    aiofx::PackRGB(rgba.data(), 2 * 4 * static_cast<long long>(sizeof(float)), 0, 0, 2, 1,
                   packed.data(), true);

    double worst = 0.0;
    for (int c = 0; c < 3; ++c) {
        worst = std::max(worst, std::fabs(static_cast<double>(packed[static_cast<size_t>(c) * 2]) -
                                          straight[c]));
        // A == 0 has no colour to recover; it must stay 0 rather than divide.
        worst = std::max(worst,
                         std::fabs(static_cast<double>(packed[static_cast<size_t>(c) * 2 + 1])));
    }
    Check(worst < 1e-7, "pack(unpremultiply): RGB/A, and A==0 stays 0", worst);

    // The model output is the straight colour; premultiply back.
    std::vector<float> dst = rgba;
    aiofx::UnpackRGB(packed.data(), 2, 1, dst.data(), 2 * 4 * static_cast<long long>(sizeof(float)),
                     0, 0, true);
    double back = 0.0;
    for (int c = 0; c < 3; ++c) {
        back = std::max(back, std::fabs(static_cast<double>(dst[static_cast<size_t>(c)]) -
                                        straight[c] * alpha[0]));
    }
    Check(back < 1e-7, "unpack(premultiply): RGB*A again", back);
    Check(dst[3] == 0.5f, "unpack: alpha untouched", dst[3]);
}

void TestPacking(const std::vector<float>& planar, int channels, int width, int height)
{
    std::printf("[1/4] PackRGB / UnpackRGB round-trip\n");

    struct Case {
        const char* label;
        int paddedPixels;
        int ox;
        int oy;
        bool negative;
    };
    const Case cases[] = {
        { "tight rows, origin (0,0)", 0, 0, 0, false },
        { "padded rows (+3 px), origin (2,1)", 3, 2, 1, false },
        { "negative row stride", 0, 0, 0, true },
    };

    for (const Case& c : cases) {
        TestImage img = MakeImage(planar, channels, width, height, c.paddedPixels, c.negative);

        // A few sub-windows, including 1x1, so the origin arithmetic is covered.
        const int sizes[][2] = { { width, height }, { 1, 1 }, { width / 2, height / 3 },
                                 { 3, 5 } };
        for (size_t si = 0; si < sizeof(sizes) / sizeof(sizes[0]); ++si) {
            const int w = std::max(1, sizes[si][0]);
            const int h = std::max(1, sizes[si][1]);
            if (c.ox + w > width || c.oy + h > height) {
                continue;
            }
            std::vector<float> packed(static_cast<size_t>(channels) * static_cast<size_t>(w) *
                                      static_cast<size_t>(h));
            aiofx::PackRGB(img.base, img.rowBytes, c.ox, c.oy, w, h, packed.data());

            double worst = 0.0;
            for (int y = 0; y < h; ++y) {
                for (int x = 0; x < w; ++x) {
                    const size_t i = static_cast<size_t>(c.oy + y) * static_cast<size_t>(width) +
                                     static_cast<size_t>(c.ox + x);
                    for (int ch = 0; ch < channels; ++ch) {
                        const double want = planar[static_cast<size_t>(ch) *
                                                   static_cast<size_t>(width) *
                                                   static_cast<size_t>(height) + i];
                        worst = std::max(worst, std::fabs(want - packed[
                            static_cast<size_t>(ch) * static_cast<size_t>(w) * static_cast<size_t>(h) +
                            static_cast<size_t>(y) * static_cast<size_t>(w) + static_cast<size_t>(x)]));
                    }
                }
            }
            Check(worst == 0.0, (std::string(c.label) + " : pack " + std::to_string(w) + "x" +
                                 std::to_string(h)).c_str(), worst);
        }

        // Unpack back over the same window and confirm RGB and alpha.
        std::vector<float> packed(static_cast<size_t>(channels) * static_cast<size_t>(width) *
                                  static_cast<size_t>(height));
        std::vector<float> flipped(packed.size());
        aiofx::PackRGB(img.base, img.rowBytes, 0, 0, width, height, packed.data());
        std::fill(flipped.begin(), flipped.end(), 1.0f); // stand-in model output
        aiofx::UnpackRGB(flipped.data(), width, height, const_cast<float*>(img.base), img.rowBytes,
                         0, 0);

        bool written = true;
        bool alphaKept = true;
        for (int y = 0; y < height && written && alphaKept; ++y) {
            const float* row = RowPtr(img.base, img.rowBytes, y);
            for (int x = 0; x < width; ++x) {
                const float* p = row + static_cast<long long>(x) * 4;
                if (p[0] != 1.0f || p[1] != 1.0f || p[2] != 1.0f) {
                    written = false;
                    break;
                }
                if (p[3] != 0.25f + 0.5f * static_cast<float>((x + y) % 3)) {
                    alphaKept = false;
                    break;
                }
            }
        }
        Check(written, (std::string(c.label) + " : RGB written").c_str());
        Check(alphaKept, (std::string(c.label) + " : alpha untouched").c_str());
    }
}

void TestWhole(aiofx::ModelRunner& runner, const std::vector<float>& planar,
               const std::vector<float>& golden, int channels, int width, int height)
{
    std::printf("[2/4] whole-frame inference vs Python golden\n");
    TestImage img = MakeImage(planar, channels, width, height, 2, false);
    std::vector<float> out(golden.size(), 0.0f);
    aiofx::RunWhole(runner, img.base, channels, width, height, img.rowBytes, out.data());
    const double worst = MaxAbsDiff(out.data(), golden.data(), out.size());
    Check(worst < 1e-5, "max |c++ - python| over the frame", worst);
}

void TestTiling(aiofx::ModelRunner& runner, const std::vector<float>& planar,
                const std::vector<float>& whole, int channels, int width, int height)
{
    std::printf("[3/4] tiled inference vs whole-frame inference\n");
    TestImage img = MakeImage(planar, channels, width, height, 0, false);
    std::vector<float> out(whole.size(), 0.0f);

    const int tileSizes[] = { 5, 13, 17, 256 };
    for (int tile : tileSizes) {
        aiofx::TiledOptions opts;
        opts.tileSize = tile;
        opts.halo = 1; // one 3x3 convolution: radius 1 is exact
        aiofx::RunTiled(runner, img.base, channels, width, height, img.rowBytes, opts, out.data());
        const double worst = MaxAbsDiff(out.data(), whole.data(), out.size());
        Check(worst < 1e-5, ("tile=" + std::to_string(tile) + " halo=1 matches whole").c_str(),
              worst);
    }

    // Odd sizes and 1-pixel-tall images: the tile planner's clamping paths.
    const int odd[][2] = { { 1, 1 }, { 7, 5 }, { 64, 3 }, { 3, 48 } };
    for (size_t oi = 0; oi < sizeof(odd) / sizeof(odd[0]); ++oi) {
        const int w = odd[oi][0];
        const int h = odd[oi][1];
        if (w > width || h > height) {
            continue;
        }
        std::vector<float> sub(static_cast<size_t>(channels) * static_cast<size_t>(w) *
                               static_cast<size_t>(h));
        std::vector<float> subWhole(sub.size());
        std::vector<float> subTiled(sub.size());
        // Crop the fixture's top-left corner into a standalone image.
        for (int c = 0; c < channels; ++c) {
            for (int y = 0; y < h; ++y) {
                for (int x = 0; x < w; ++x) {
                    const size_t src = static_cast<size_t>(c) * static_cast<size_t>(width) *
                                           static_cast<size_t>(height) +
                                       static_cast<size_t>(y) * static_cast<size_t>(width) +
                                       static_cast<size_t>(x);
                    sub[static_cast<size_t>(c) * static_cast<size_t>(w) * static_cast<size_t>(h) +
                        static_cast<size_t>(y) * static_cast<size_t>(w) +
                        static_cast<size_t>(x)] = planar[src];
                }
            }
        }
        TestImage crop = MakeImage(sub, channels, w, h, 1, false);
        aiofx::RunWhole(runner, crop.base, channels, w, h, crop.rowBytes, subWhole.data());
        aiofx::TiledOptions opts;
        opts.tileSize = 4;
        opts.halo = 1;
        aiofx::RunTiled(runner, crop.base, channels, w, h, crop.rowBytes, opts, subTiled.data());
        const double worst = MaxAbsDiff(subWhole.data(), subTiled.data(), subTiled.size());
        Check(worst < 1e-5, ("odd " + std::to_string(w) + "x" + std::to_string(h) +
                             " tiled matches whole").c_str(), worst);
    }

    // A negative halo is a caller error, not "no context": with -1 the data
    // rect ends up inside the core rect and Add() indexes past the tile buffer
    // (ASan: SEGV in TileAccumulator::Add). RunTiled() clamps, so the result
    // must equal halo = 0 exactly - same arithmetic on the same rects.
    std::vector<float> zeroHalo(out.size(), 0.0f);
    aiofx::TiledOptions clampOpts;
    clampOpts.tileSize = 13;
    clampOpts.halo = 0;
    aiofx::RunTiled(runner, img.base, channels, width, height, img.rowBytes, clampOpts,
                    zeroHalo.data());
    // -1 shrinks the data rect and reads past a tile row; -7 inverts it (negative
    // width/height). Both must take the halo = 0 path.
    const int badHalos[] = { -1, -7 };
    for (int badHalo : badHalos) {
        clampOpts.halo = badHalo;
        aiofx::RunTiled(runner, img.base, channels, width, height, img.rowBytes, clampOpts,
                        out.data());
        const double clampDiff = MaxAbsDiff(out.data(), zeroHalo.data(), out.size());
        Check(clampDiff == 0.0,
              ("tile=13 halo=" + std::to_string(badHalo) + " is clamped to halo=0").c_str(),
              clampDiff);
    }

    std::printf("[4/4] negative controls: wrong blending, negative halo, bad rect\n");
    aiofx::TiledOptions opts;
    opts.tileSize = 13;
    opts.halo = 0;
    aiofx::RunTiled(runner, img.base, channels, width, height, img.rowBytes, opts, out.data());
    const double worst = MaxAbsDiff(out.data(), whole.data(), out.size());
    Check(worst > 1e-3, "tile=13 halo=0 disagrees with whole (expected)", worst);

    // The accumulator is public API: a core rect that does not lie inside its
    // data rect must be refused, not written through.
    aiofx::TileAccumulator acc(8, 8, 3);
    std::vector<float> tile(static_cast<size_t>(3) * 4 * 4, 0.0f);
    bool refused = false;
    try {
        acc.Add(aiofx::TileRect{ 0, 0, 4, 4 }, aiofx::TileRect{ 0, 0, 6, 6 }, tile.data(), 3, 1);
    } catch (const std::invalid_argument&) {
        refused = true;
    }
    Check(refused, "Add rejects a core rect outside its data rect");
}

} // namespace

int main(int argc, char** argv)
{
    const std::string dir = argc > 1 ? argv[1] : "models";
    // A model of its own for the graph-cache measurement. The fixture is 611
    // bytes, where the optimiser has nothing to cut; a bigger graph is where the
    // cache is worth a line in the documentation, and the same binary measures
    // it, so the number is the plug-in's code path and not a stand-in.
    const std::string extraModel = argc > 2 ? argv[2] : std::string();

    int channels = 0;
    int height = 0;
    int width = 0;
    {
        std::ifstream shape(dir + "/test_shape.txt");
        if (!(shape >> channels >> height >> width) || channels <= 0 || height <= 0 || width <= 0) {
            std::printf("FAIL: cannot read %s/test_shape.txt\n", dir.c_str());
            return 2;
        }
    }

    const size_t elements = static_cast<size_t>(channels) * static_cast<size_t>(width) *
                            static_cast<size_t>(height);
    std::vector<float> planar(elements);
    std::vector<float> golden(elements);
    if (!ReadFile(dir + "/test_input.bin", planar.data(), elements * sizeof(float)) ||
        !ReadFile(dir + "/test_golden.bin", golden.data(), elements * sizeof(float))) {
        std::printf("FAIL: cannot read the .bin fixtures in %s\n", dir.c_str());
        return 2;
    }

    std::printf("model : %s/test_conv.onnx  (c=%d h=%d w=%d)\n", dir.c_str(), channels, height,
                width);

    aiofx::SessionRequest sessionRequest;
    sessionRequest.intraThreads = 1;

    std::unique_ptr<aiofx::ModelRunner> runner;
    try {
        runner.reset(new aiofx::ModelRunner(dir + "/test_conv.onnx", sessionRequest));
    } catch (const std::exception& e) {
        std::printf("FAIL: could not create the session: %s\n", e.what());
        return 2;
    }
    Check(runner->InputChannels() == channels, "model channel count matches the fixture");

    // The provider label is where a run says which arithmetic it used and how much
    // of the device it asked for, so print it - and hold it to its own words. On
    // CUDA the arena strategy has to be the one this template requests, because
    // that is what makes a second instance cost 327 MB instead of 881 MB at
    // 640x480 (references/onnx-and-tensorrt.md section 5); "NOT applied" is the
    // label's own way of saying the runtime dropped the key.
    std::printf("provider: %s\n", runner->Provider().c_str());
    const std::string provider = runner->Provider();
    if (provider.compare(0, 4, "CUDA") == 0) {
        Check(provider.find("kSameAsRequested") != std::string::npos,
              "the CUDA label names the arena strategy");
        Check(provider.find("arena NOT applied") == std::string::npos,
              "the CUDA label does not report the arena strategy as dropped");
    } else {
        std::printf("          (CPU path: arena_extend_strategy is a CUDA option and was not requested)\n");
    }

    // Backlog row 98: a second instance shares the first one's session, and the
    // session is freed when the last holder lets go - the other end of the same
    // policy, and the reason a host's memory is not released at the end of a
    // render while one instance of the node is alive.
    {
        const std::string modelPath = dir + "/test_conv.onnx";
        aiofx::SessionRequest request;
        request.intraThreads = 1;
        bool createdFirst = false;
        bool createdSecond = false;
        std::shared_ptr<aiofx::ModelRunner> first =
            aiofx::AcquireSharedRunner(modelPath, request, &createdFirst);
        std::shared_ptr<aiofx::ModelRunner> second =
            aiofx::AcquireSharedRunner(modelPath, request, &createdSecond);
        Check(first.get() == second.get(), "two instances share one session");
        Check(createdFirst && !createdSecond,
              "the second instance does not load the model again");

        // The key is (model, provider, precision, threads): each axis on its own
        // has to produce a different session, or a CPU session could be handed to
        // a caller that asked for the device and a tf32 one to a caller that
        // needs fp32 rounding.
        aiofx::SessionRequest otherThreads = request;
        otherThreads.intraThreads = 2;
        Check(aiofx::AcquireSharedRunner(modelPath, otherThreads).get() != first.get(),
              "a different thread count gets a session of its own");
        aiofx::SessionRequest cpuOnly = request;
        cpuOnly.provider = "cpu";
        Check(aiofx::AcquireSharedRunner(modelPath, cpuOnly).get() != first.get(),
              "a different provider gets a session of its own");
        aiofx::SessionRequest tf32 = request;
        tf32.precision = "tf32";
        Check(aiofx::AcquireSharedRunner(modelPath, tf32).get() != first.get(),
              "a different precision gets a session of its own");

        std::weak_ptr<aiofx::ModelRunner> witness = first;
        first.reset();
        second.reset();
        Check(witness.expired(), "the session is freed with the last instance");
        bool createdThird = false;
        std::shared_ptr<aiofx::ModelRunner> third =
            aiofx::AcquireSharedRunner(modelPath, request, &createdThird);
        Check(createdThird, "the next instance loads it again");

        // The other side of the policy, measured: a second session that does not
        // share is what a per-instance session costs, and a second holder of the
        // shared one is what sharing costs. `third` above still holds the shared
        // session, so the last line measures the holder, not the session.
        try {
            const size_t before = ResidentBytes();
            aiofx::ModelRunner separateOne(modelPath, request);
            const size_t afterOne = ResidentBytes();
            aiofx::ModelRunner separateTwo(modelPath, request);
            const size_t afterTwo = ResidentBytes();
            const size_t beforeHolder = ResidentBytes();
            {
                std::shared_ptr<aiofx::ModelRunner> holder =
                    aiofx::AcquireSharedRunner(modelPath, request);
                const size_t afterHolder = ResidentBytes();
                // KiB, because the shipped model is 611 bytes: a session for it
                // is below the working set's granularity, and "0.0 MiB" would
                // read like a measurement that failed rather than like the honest
                // answer. What a session really costs is its arena, quoted from
                // section 5 of onnx-and-tensorrt.md for the CUDA path.
                std::printf("  memory    session 1 %+.0f KiB, session 2 separate %+.0f KiB, "
                            "holder of the shared one %+.0f KiB\n",
                            static_cast<double>(afterOne - before) / 1024.0,
                            static_cast<double>(afterTwo - afterOne) / 1024.0,
                            static_cast<double>(afterHolder - beforeHolder) / 1024.0);
            }
        } catch (const std::exception& e) {
            std::printf("  memory    not measured: %s\n", e.what());
        }
        third.reset();
    }

    TestPremultiplication();

    TestPacking(planar, channels, width, height);
    TestWhole(*runner, planar, golden, channels, width, height);

    std::vector<float> whole(golden.size(), 0.0f);
    TestImage full = MakeImage(planar, channels, width, height, 0, false);
    aiofx::RunWhole(*runner, full.base, channels, width, height, full.rowBytes, whole.data());
    TestTiling(*runner, planar, whole, channels, width, height);

    // Backlog row 54: the graph optimiser runs once per model, not once per
    // launch. The model is copied into the temp folder first - a .ort written
    // into models/ would be a build artifact in the source tree, and the copy is
    // what a host's install folder looks like to the runner anyway.
    {
        std::error_code ec;
        const bool ownCopy = extraModel.empty();
        const std::filesystem::path tempDir = std::filesystem::temp_directory_path(ec);
        const std::filesystem::path copy =
            ownCopy ? tempDir / ("ofx-graph-cache-" +
                                 std::to_string(static_cast<long long>(ProcessId())) + ".onnx")
                    : std::filesystem::path(extraModel);
        const std::filesystem::path ort = copy.string() + ".ort";
        if (ownCopy) {
            std::filesystem::copy_file(std::filesystem::path(dir) / "test_conv.onnx", copy,
                                       std::filesystem::copy_options::overwrite_existing, ec);
            Check(!ec, "the cache test has a model of its own to optimise");
        }
        std::filesystem::remove(ort, ec);

        aiofx::SessionRequest request;
        request.intraThreads = 1;
        request.cacheGraph = true;

        const auto coldStart = std::chrono::steady_clock::now();
        std::shared_ptr<aiofx::ModelRunner> cold =
            aiofx::AcquireSharedRunner(copy.string(), request);
        const double coldMs =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - coldStart)
                .count();
        const std::string coldState = cold->GraphCache();
        Check(coldState.compare(0, 7, "written") == 0,
              "the first creation writes the optimised graph beside the model");
        Check(std::filesystem::is_regular_file(ort, ec),
              "the optimised graph is a file, not a claim in the label");
        cold.reset();

        const auto warmStart = std::chrono::steady_clock::now();
        std::shared_ptr<aiofx::ModelRunner> warm =
            aiofx::AcquireSharedRunner(copy.string(), request);
        const double warmMs =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - warmStart)
                .count();
        const std::string warmState = warm->GraphCache();
        Check(warmState.compare(0, 3, "hit") == 0,
              "the next creation reads the optimised graph instead of optimising again");

        // The cache must not change the answer: same graph, same pixels, bit for
        // bit. A session that loads a different arithmetic and still passes every
        // shape check is the failure this line exists for. Only the fixture fits
        // the harness's shape, so a supplied model is timed and not run.
        if (ownCopy) {
            std::vector<float> cachedFrame(whole.size(), 0.0f);
            aiofx::RunWhole(*warm, full.base, channels, width, height, full.rowBytes,
                            cachedFrame.data());
            Check(std::memcmp(cachedFrame.data(), whole.data(),
                              whole.size() * sizeof(float)) == 0,
                  "the cached graph computes the same frame");
        }
        warm.reset();

        // What a launch pays today, measured last so that the .onnx is in the OS
        // cache exactly like the .ort. No cache, so the optimiser runs in this
        // process and in every process after it. The session has to be gone
        // before the cached one is asked for, because the registry returns the
        // session that exists and the first caller decided how it was built.
        aiofx::SessionRequest plainRequest = request;
        plainRequest.cacheGraph = false;
        const auto plainStart = std::chrono::steady_clock::now();
        std::shared_ptr<aiofx::ModelRunner> plain =
            aiofx::AcquireSharedRunner(copy.string(), plainRequest);
        const double plainMs =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - plainStart)
                .count();
        Check(plain->GraphCache() == "off", "the cache stays off when it is not asked for");
        plain.reset();

        std::printf("  cache     cold %.1f ms (%s), warm %.1f ms (%s), plain %.1f ms (off)\n",
                    coldMs, coldState.c_str(), warmMs, warmState.c_str(), plainMs);

        std::filesystem::remove(ort, ec);
        if (ownCopy) {
            std::filesystem::remove(copy, ec);
        }
    }

    if (g_failures == 0) {
        std::printf("\nPASS: inference pipeline behaves as specified\n");
        return 0;
    }
    std::printf("\nFAIL: %d check(s) failed\n", g_failures);
    return 1;
}
