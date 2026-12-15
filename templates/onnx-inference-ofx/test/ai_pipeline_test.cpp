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
//   5. A real model, given on the command line (`--model path [--size WxH]
//      [--iterations N] [--profile]`): the shipped 611-byte fixture cannot
//      exhaust a card, and a provider that passes the fixture can still be
//      wrong on a graph whose weights fill a card's memory. This mode loads
//      the model, requires the CUDA provider unless it is missing, and prints
//      the provider label, the protocol's checksum of the output (two runs are
//      repeatable when the checksums match) and a median frame time that came
//      from the run. It is not part of the exit-status suite below because a
//      GPU and the model are not in the repository.
//
// Exit status 0 only if every case behaves as expected.

#include <algorithm>
#include <numeric>
#include <chrono>
#include <cstdlib>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "AiCore.h"
#include "ModelRunner.h"
#include "Preset.h"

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

    std::printf("[4/4] negative controls: no halo, negative halo, bad rect\n");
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
        acc.Add(aiofx::TileRect{ 0, 0, 4, 4 }, aiofx::TileRect{ 0, 0, 6, 6 }, tile.data(), 3);
    } catch (const std::invalid_argument&) {
        refused = true;
    }
    Check(refused, "Add rejects a core rect outside its data rect");
}

/// references/onnx-and-tensorrt.md §4: a model with two inputs - an image and a one-channel mask,
/// the shape a LaMa-style inpainting graph has. The plug-in derives the mask
/// from the source's alpha (`1 - alpha`), and the fixture computes
/// `image * (1 - mask)`, so an opaque frame asks for the image back and a
/// transparent one asks for black. Both answers are exact, which is what makes
/// a mask plane that went missing or arrived from the wrong buffer visible as
/// pixels instead of as a shape that still happens to fit.
void TestTwoInputModel(const std::string& dir, aiofx::ModelRunner& singleInput)
{
    const std::string path = dir + "/mask_2in_3ch.onnx";
    aiofx::SessionRequest request;
    // The CPU provider on purpose: this test is about the plane plumbing, and a
    // device that is not there must not decide whether it runs.
    request.provider = "cpu";

    std::unique_ptr<aiofx::ModelRunner> runner;
    try {
        runner.reset(new aiofx::ModelRunner(path, request));
    } catch (const std::exception& e) {
        std::printf("  %-56s FAIL\n", "the two-input fixture loads");
        std::printf("       %s\n", e.what());
        ++g_failures;
        return;
    }

    Check(runner->InputCount() == 2, "the two-input fixture reports two inputs");
    Check(runner->InputChannels(0) == 3, "input 0 is the RGB image");
    Check(runner->InputChannels(1) == 1, "input 1 is the one-channel mask");

    bool refused = false;
    try {
        runner->InputChannels(2);
    } catch (const std::exception&) {
        refused = true;
    }
    Check(refused, "asking for a third input throws instead of answering");

    // A frame whose alpha ramps from 0 to just under 1, so every mask value in
    // (0,1] appears once. RGB is its own ramp, so image and mask cannot be
    // confused for one another.
    const int w = 8;
    const int h = 6;
    const int c = 3;
    const long long pitch = static_cast<long long>(w) * 4 * static_cast<long long>(sizeof(float));
    std::vector<float> rgba(static_cast<size_t>(w) * static_cast<size_t>(h) * 4);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int index = y * w + x;
            float* pixel = rgba.data() + static_cast<size_t>(index) * 4;
            pixel[0] = 0.10f + 0.001f * static_cast<float>(index);
            pixel[1] = 0.20f + 0.002f * static_cast<float>(index);
            pixel[2] = 0.30f + 0.003f * static_cast<float>(index);
            pixel[3] = static_cast<float>(index) / static_cast<float>(w * h);
        }
    }

    const auto maxDeviation = [&](const std::vector<float>& got, const std::vector<float>& want) {
        double worst = 0.0;
        for (size_t i = 0; i < got.size() && i < want.size(); ++i) {
            worst = std::max(worst, std::fabs(static_cast<double>(got[i]) - static_cast<double>(want[i])));
        }
        return worst;
    };
    const auto expected = [&]() {
        std::vector<float> want(static_cast<size_t>(c) * static_cast<size_t>(w) *
                                static_cast<size_t>(h));
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const int index = y * w + x;
                const float* pixel = rgba.data() + static_cast<size_t>(index) * 4;
                for (int channel = 0; channel < c; ++channel) {
                    want[static_cast<size_t>(channel) * static_cast<size_t>(w) *
                             static_cast<size_t>(h) +
                         static_cast<size_t>(index)] = pixel[channel] * pixel[3];
                }
            }
        }
        return want;
    }();

    std::vector<float> whole(expected.size(), 0.0f);
    aiofx::RunWhole(*runner, rgba.data(), c, w, h, pitch, whole.data(), false, true);
    Check(maxDeviation(whole, expected) < 1e-6, "whole-frame run: out = image * (1 - mask)",
          maxDeviation(whole, expected));

    aiofx::TiledOptions opts;
    opts.tileSize = 4;
    opts.halo = 1;
    std::vector<float> tiled(expected.size(), 0.0f);
    aiofx::RunTiled(*runner, rgba.data(), c, w, h, pitch, opts, tiled.data(), false, true);
    Check(maxDeviation(tiled, expected) < 1e-6, "tiled run gives the same frame as the whole one",
          maxDeviation(tiled, expected));

    // The packer itself, on a case where the convention is the whole answer: an
    // opaque frame is "nothing to replace" and a transparent one "all of it".
    std::vector<float> mask(static_cast<size_t>(w) * static_cast<size_t>(h), -1.0f);
    std::vector<float> opaque(rgba);
    for (size_t i = 3; i < opaque.size(); i += 4) {
        opaque[i] = 1.0f;
    }
    aiofx::PackMaskFromAlpha(opaque.data(), pitch, 0, 0, w, h, mask.data());
    const double zeroMask = std::accumulate(
        mask.begin(), mask.end(), 0.0, [](double acc, float value) {
            return std::max(acc, std::fabs(static_cast<double>(value)));
        });
    Check(zeroMask < 1e-6, "an opaque frame packs as a mask of zeros", zeroMask);

    std::vector<float> transparent(rgba);
    for (size_t i = 3; i < transparent.size(); i += 4) {
        transparent[i] = 0.0f;
    }
    aiofx::PackMaskFromAlpha(transparent.data(), pitch, 0, 0, w, h, mask.data());
    const double oneMask = std::accumulate(
        mask.begin(), mask.end(), 1.0, [](double acc, float value) {
            return std::min(acc, std::fabs(static_cast<double>(value) - 1.0));
        });
    Check(oneMask < 1e-6, "a transparent frame packs as a mask of ones", oneMask);

    // Both wrong ways round are refusals, not guesses: a one-plane call on a
    // two-input model, and two planes on a one-input model.
    refused = false;
    try {
        runner->Run(whole.data(), c, h, w, whole.data());
    } catch (const std::exception&) {
        refused = true;
    }
    Check(refused, "one plane into a two-input model is refused");

    refused = false;
    try {
        const float* planes[2] = { whole.data(), whole.data() };
        singleInput.Run(std::vector<const float*>(planes, planes + 2), h, w, whole.data());
    } catch (const std::exception&) {
        refused = true;
    }
    Check(refused, "two planes into the one-input model are refused");
}

/// Whether a provider label admits that a node ran on `name`.
///
/// Separate from the trace walk because it is the half that can be wrong in the
/// dangerous direction: a label that admits everything passes every run, so the
/// rule is checked against labels that lie as well as against the one this
/// machine produced.
bool LabelAdmitsProvider(const std::string& label, const std::string& name)
{
    if (name == "CPUExecutionProvider") {
        // "nodes left on CPU" is the label saying some node did not fit on the
        // device, which is the only case where a CUDA label may also have CPU
        // events behind it.
        return label.compare(0, 3, "CPU") == 0 ||
               label.find("nodes left on CPU") != std::string::npos;
    }
    const std::string family = name.substr(0, name.find("ExecutionProvider"));
    return !family.empty() && label.find(family) != std::string::npos;
}

/// references/onnx-and-tensorrt.md §6: a session that loads is not a session that runs.
///
/// The CUDA provider without cuDNN builds a session and fails on the first
/// convolution, which in a host is a render that dies mid-frame; the same class
/// of failure is reproducible without a GPU, because a graph can be accepted by
/// shape inference and still be impossible to execute. Two checks: the
/// constructor really performs one inference (proved by the profile trace having
/// node events before the caller asked for a frame), and a model that loads but
/// cannot run is refused at load time with the runtime's own message.
void TestWarmUp(const std::string& dir)
{
    {
        aiofx::SessionRequest request;
        request.provider = "cpu";
        request.profile = true;
        std::unique_ptr<aiofx::ModelRunner> runner;
        try {
            runner.reset(new aiofx::ModelRunner(dir + "/test_conv.onnx", request));
        } catch (const std::exception& e) {
            std::printf("  %-56s FAIL\n", "the warm-up fixture loads");
            std::printf("       %s\n", e.what());
            ++g_failures;
            return;
        }
        // The trace is written by a run, and the caller has not asked for one.
        Check(!runner->ProviderEvents().empty(),
              "construction runs one inference before any frame");
    }

    // The Gather fixture's index is out of bounds for a batch of one. Shape
    // inference cannot reject it (the batch dimension is symbolic), so the
    // session builds; only an inference finds out.
    aiofx::SessionRequest request;
    request.provider = "cpu";
    bool refused = false;
    std::string message;
    try {
        aiofx::ModelRunner probe(dir + "/gather_oob_3ch.onnx", request);
        (void)probe;
    } catch (const std::exception& e) {
        refused = true;
        message = e.what();
    }
    Check(refused, "a model that loads but cannot run is refused at load time");
    if (refused) {
        std::printf("       %s\n", message.c_str());
    }
}

/// references/onnx-and-tensorrt.md §4: the provider label is a claim about which engine ran the
/// nodes, and a session that silently fell back to the CPU EP renders the same
/// pixels as one that did not - so nothing about the frame can falsify it. ORT's
/// own profile trace can: every node event carries the provider that executed
/// it. This checks the label against that trace in both directions, on whichever
/// providers this machine has (here: the CPU one, because no provider DLL ships
/// in the repository).
void TestProviderTrace(const std::string& dir)
{
    aiofx::SessionRequest request;
    // "cpu" is what makes the answer deterministic on a machine whose device
    // would otherwise win: the trace then has to be all CPU, and a label that
    // said CUDA would be the bug this test exists to catch.
    request.provider = "cpu";
    request.profile = true;

    std::unique_ptr<aiofx::ModelRunner> runner;
    try {
        runner.reset(new aiofx::ModelRunner(dir + "/test_conv.onnx", request));
    } catch (const std::exception& e) {
        std::printf("  %-56s FAIL\n", "the profiled session loads");
        std::printf("       %s\n", e.what());
        ++g_failures;
        return;
    }

    const int w = 8;
    const int h = 6;
    const int c = 3;
    std::vector<float> in(static_cast<size_t>(c) * w * h, 0.5f);
    std::vector<float> out(static_cast<size_t>(c) * w * h, 0.0f);
    try {
        runner->Run(in.data(), c, h, w, out.data());
    } catch (const std::exception& e) {
        std::printf("  %-56s FAIL\n", "the profiled run completes");
        std::printf("       %s\n", e.what());
        ++g_failures;
        return;
    }

    const std::map<std::string, int>& events = runner->ProviderEvents();
    Check(!events.empty(), "a profiled run logs one event per node");

    const std::string label = runner->Provider();
    const bool labelCuda = label.compare(0, 4, "CUDA") == 0;
    const bool allowsCpuNodes = label.find("nodes left on CPU") != std::string::npos;

    // Direction one: nothing ran anywhere the label does not admit to. A
    // provider the label never names is a node on an engine nobody was told
    // about, which is exactly the silent fallback the row is about.
    bool unaccounted = false;
    bool cudaEvents = false;
    for (const auto& entry : events) {
        const std::string& name = entry.first;
        if (name == "CUDAExecutionProvider") {
            cudaEvents = true;
        }
        if (!LabelAdmitsProvider(label, name)) {
            unaccounted = true;
            std::printf("       %s ran %d node event(s) and the label does not say so\n",
                        name.c_str(), entry.second);
        }
    }
    Check(!unaccounted, "no node ran on a provider the label does not name");

    // Direction two: a label that claims the device has to show a device node.
    if (labelCuda && !allowsCpuNodes) {
        Check(cudaEvents, "a label that says CUDA has CUDA node events behind it");
    } else {
        std::printf("  %-56s skip\n", "device label checked against the trace");
        std::printf("       label is '%s'; no device provider on this machine\n",
                    label.c_str());
    }

    // The rule itself, against labels that lie. Without these the check above is
    // only known to pass: a rule that admits everything would read exactly the
    // same on a correct run.
    Check(!LabelAdmitsProvider("CUDA (device 0, 1 thread, tf32 off, arena kSameAsRequested, "
                               "all nodes on CUDA)",
                               "CPUExecutionProvider"),
          "a CUDA-only label does not admit a CPU node");
    Check(!LabelAdmitsProvider("CPU (1 thread)", "CUDAExecutionProvider"),
          "a CPU label does not admit a CUDA node");
    Check(LabelAdmitsProvider("CUDA (device 0, 1 thread, nodes left on CPU)",
                              "CPUExecutionProvider"),
          "a label that says nodes were left on the CPU admits one");
}

/// Parses `WxH` (as in `--size 256x256`) into `width` and `height`.
///
/// Not sscanf: MSVC deprecates it (C4996) in every translation unit that
/// includes <cstdio>, and a warning in a suite that builds with MSVC's defaults
/// is noise a reader learns to ignore. Both numbers have to be there, be
/// positive, and be the whole argument.
bool ParseSize(const char* text, int& width, int& height)
{
    char* end = nullptr;
    const long w = std::strtol(text, &end, 10);
    if (end == text || (*end != 'x' && *end != 'X')) {
        return false;
    }
    char* second = nullptr;
    const long h = std::strtol(end + 1, &second, 10);
    if (second == end + 1 || *second != '\0') {
        return false;
    }
    if (w <= 0 || h <= 0 || w > 65535 || h > 65535) {
        return false;
    }
    width = static_cast<int>(w);
    height = static_cast<int>(h);
    return true;
}

/// references/onnx-and-tensorrt.md §4: one real model, on this machine's device.
///
/// The fixture in the repository is 611 bytes. It proves the plumbing and says
/// nothing about a model whose weights are gigabytes: a session that loads and
/// runs the fixture can still fail to fit a graph whose weights fill the card,
/// and a provider label that is true for one convolution is not evidence about
/// a graph with a tile-memory path. This mode takes a model on the command
/// line, so the numbers printed here come from a real graph, and refuses a CPU
/// session rather than reporting a slow frame as a working one.
///
/// Two runs are repeatable when the printed checksums match: the checksum is
/// FNV-1a over the output's bytes, computed from the frame the runtime
/// returned, not from a golden file.
int RunRealModel(const std::string& modelPath, int width, int height, int iterations,
                 bool profile)
{
    std::printf("model : %s\n", modelPath.c_str());
    std::printf("frame : %dx%d\n", width, height);

    aiofx::SessionRequest request;
    request.intraThreads = 1;
    request.profile = profile;
    const auto loadBegin = std::chrono::steady_clock::now();
    std::unique_ptr<aiofx::ModelRunner> runner;
    try {
        runner.reset(new aiofx::ModelRunner(modelPath, request));
    } catch (const std::exception& e) {
        std::printf("FAIL: the model did not load: %s\n", e.what());
        std::printf("real-model checks: 0 of 1, there is no session\n");
        return 2;
    }
    const double loadMs = std::chrono::duration<double, std::milli>(
                              std::chrono::steady_clock::now() - loadBegin).count();
    std::printf("load  : %.1f ms\n", loadMs);

    const std::string provider = runner->Provider();
    const std::string reason = runner->ProviderReason();
    std::printf("provider : %s\n", provider.c_str());
    if (!reason.empty()) {
        std::printf("reason : %s\n", reason.c_str());
    }

    // The point of the mode: a CPU session here would print a frame time that
    // is 25x the device's and call it measured. It is not a measurement of
    // what this mode exists to measure, so it is a failure, not a fallback.
    if (provider.compare(0, 4, "CUDA") != 0) {
        std::printf("FAIL: the session is '%s', not the device: build against a GPU\n"
                    "      ONNX Runtime, put its CUDA DLLs on PATH (or next to the\n"
                    "      executable) and pass a model the device can run\n",
                    provider.c_str());
        return 2;
    }

    Check(runner->InputChannels() == 3, "the real model takes 3 channels");
    Check(provider.find("kSameAsRequested") != std::string::npos,
          "the CUDA label names the arena strategy");
    Check(provider.find("arena NOT applied") == std::string::npos,
          "the CUDA label does not report the arena strategy as dropped");
    Check(provider.find("tf32 off") != std::string::npos,
          "the CUDA label names fp32 arithmetic");

    // A label is what the plug-in shows a user; the trace is what ran. The
    // fixture checks this on the CPU path; here the same rule is applied to a
    // real graph, where one node left on the CPU is a frame that is silently
    // slower and, on a host, a deadline that is missed.
    if (profile) {
        const std::map<std::string, int>& events = runner->ProviderEvents();
        Check(!events.empty(), "a profiled run logs one event per node");
        bool unaccounted = false;
        bool cudaEvents = false;
        for (const auto& entry : events) {
            if (entry.first == "CUDAExecutionProvider") {
                cudaEvents = true;
            }
            if (!LabelAdmitsProvider(provider, entry.first)) {
                unaccounted = true;
                std::printf("       %s ran %d node event(s) and the label does not say so\n",
                            entry.first.c_str(), entry.second);
            }
        }
        Check(!unaccounted, "no node ran on a provider the label does not name");
        Check(cudaEvents, "a label that says CUDA has CUDA node events behind it");
    } else {
        std::printf("  %-56s skip\n", "per-node placement checked against the trace");
        std::printf("       pass --profile to make the runtime report it\n");
    }

    const int channels = runner->InputChannels();
    const size_t elements = static_cast<size_t>(channels) *
                            static_cast<size_t>(width) * static_cast<size_t>(height);
    std::vector<float> in(elements, 0.0f);
    std::vector<float> out(elements, 0.0f);
    for (size_t i = 0; i < elements; ++i) {
        in[i] = static_cast<float>((i * 37) % 251) / 251.0f;
    }

    try {
        runner->Run(in.data(), channels, height, width, out.data());
    } catch (const std::exception& e) {
        std::printf("FAIL: the model loaded and did not run: %s\n", e.what());
        return 2;
    }

    // The template's warm-up policy on a real graph: the first frame after a
    // load pays for cuDNN workspace planning, and a frame time measured from
    // it is not the steady state.
    for (int i = 0; i < 3; ++i) {
        runner->Run(in.data(), channels, height, width, out.data());
    }

    std::vector<double> times;
    for (int i = 0; i < iterations; ++i) {
        const auto begin = std::chrono::steady_clock::now();
        runner->Run(in.data(), channels, height, width, out.data());
        times.push_back(
            std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - begin).count());
    }
    std::sort(times.begin(), times.end());
    const double medianMs = times[times.size() / 2];

    // FNV-1a over the bytes of the output: the value two runs compare, and
    // the only honest way to say "the same frame" without a golden that a
    // generated model cannot have.
    unsigned long long hash = 1469598103934665603ull;
    for (size_t i = 0; i < elements; ++i) {
        unsigned int bits = 0;
        std::memcpy(&bits, &out[i], sizeof(bits));
        for (int byte = 0; byte < 4; ++byte) {
            hash ^= (bits >> (8 * byte)) & 0xFFu;
            hash *= 1099511628211ull;
        }
    }

    std::printf("run   : %d frame(s), median %.3f ms\n", iterations, medianMs);
    std::printf("output : %016llx  (FNV-1a over %zu float32 values)\n", hash, elements);

    const int failures = g_failures;
    if (failures == 0) {
        std::printf("PASS: the real model ran on the device\n");
        return 0;
    }
    std::printf("FAIL: %d check(s) failed\n", failures);
    return 1;
}

std::string FormatDoubleForTest(double value)
{
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.17g", value);
    return std::string(buffer);
}

void TestPreset(const std::string& dir)
{
    std::printf("\n[preset]\n");
    const std::filesystem::path tmp =
        std::filesystem::temp_directory_path() /
        ("aiofx-preset-" + std::to_string(ProcessId()));
    std::error_code ec;
    std::filesystem::create_directories(tmp, ec);

    const std::string roundTripPath = (tmp / "roundtrip.preset").string();
    std::string prompt = "a prompt with trailing spaces  ";
    std::string mode = "Mix";
    double mix = 0.375;
    bool mixVisible = true;
    bool refreshCalled = false;
    auto refresh = [&] {
        mixVisible = (mode == "Mix");
        refreshCalled = true;
    };
    std::vector<aiofx::PresetControl> controls;
    controls.push_back(aiofx::PresetControl{
        "prompt", aiofx::PresetKind::String, {}, [&] { return prompt; },
        [&](const std::string& value) { prompt = value; }});
    controls.push_back(aiofx::PresetControl{
        "mode", aiofx::PresetKind::Choice, {"None", "Mix"}, [&] { return mode; },
        [&](const std::string& value) { mode = value; }});
    controls.push_back(aiofx::PresetControl{
        "mix", aiofx::PresetKind::Double, {}, [&] { return FormatDoubleForTest(mix); },
        [&](const std::string& value) { mix = std::strtod(value.c_str(), nullptr); }});

    std::string error;
    Check(aiofx::WritePreset(roundTripPath, controls, &error),
          "preset writer writes the round-trip file");
    const std::string text = [&] {
        std::ifstream in(roundTripPath.c_str(), std::ios::binary);
        return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    }();
    Check(text.find("prompt=string=a prompt with trailing spaces  \n") != std::string::npos,
          "the writer keeps the string value's trailing spaces");
    Check(text.find("mode=choice=Mix\n") != std::string::npos &&
              text.find("mode=choice=1") == std::string::npos,
          "a choice is written as its option text, not its index");

    // Change every value, including the control hidden while mode is None.
    prompt = "changed";
    mode = "None";
    mix = 1.0;
    refresh();
    Check(!mixVisible, "the dependent control is hidden while its mode is None");
    aiofx::PresetLoadReport report;
    Check(aiofx::ReadPreset(roundTripPath, controls, refresh, &report),
          "preset reader reads the round-trip file");
    // cppcheck-suppress knownConditionTrueFalse
    Check(mode == "Mix", "the choice round-trips by option text");
    // cppcheck-suppress knownConditionTrueFalse
    Check(prompt == "a prompt with trailing spaces  ",
          "the string value round-trips with its trailing spaces");
    // cppcheck-suppress knownConditionTrueFalse
    Check(std::fabs(mix - 0.375) < 1e-15, "the double round-trips");
    Check(mixVisible && refreshCalled, "the load path refreshes hidden-control visibility");
    Check(report.applied == 3 && report.skippedIntegers == 0 && report.skippedChoices == 0 &&
              report.skippedUnknown == 0 && report.skippedMalformed == 0,
          "the round trip applies all three controls without skips");

    int tileSize = 64;
    int halo = 4;
    int deviceMode = 0;
    int precision = 0;
    aiofx::InferencePresetCallbacks callbacks;
    callbacks.getTileSize = [&] { return tileSize; };
    callbacks.setTileSize = [&](int value) { tileSize = value; };
    callbacks.getHalo = [&] { return halo; };
    callbacks.setHalo = [&](int value) { halo = value; };
    callbacks.getDeviceMode = [&] { return deviceMode; };
    callbacks.setDeviceMode = [&](int value) { deviceMode = value; };
    callbacks.getPrecision = [&] { return precision; };
    callbacks.setPrecision = [&](int value) { precision = value; };
    std::vector<aiofx::PresetControl> inferenceControls =
        aiofx::MakeInferencePresetControls(callbacks);
    const std::string badPath = (tmp / "bad.preset").string();
    {
        std::ofstream out(badPath.c_str(), std::ios::binary | std::ios::trunc);
        out << "# ofx-plugin-preset 1\n"
               "tileSize=int=999999999999999999999\n"
               "halo=int=12\n"
               "deviceMode=choice=2\n"
               "precision=choice=TF32\n"
               "unknown=string=x\n"
               "not a preset line\n";
    }
    aiofx::PresetLoadReport badReport;
    Check(aiofx::ReadPreset(badPath, inferenceControls, {}, &badReport),
          "reader reads a file with skipped values");
    Check(tileSize == 64, "an integer that does not fit int is skipped, not wrapped");
    Check(halo == 12, "a valid control after a skipped one is still applied");
    Check(deviceMode == 0, "a choice written as an index is refused");
    Check(precision == 1, "a choice written as option text is applied");
    Check(badReport.applied == 2 && badReport.skippedIntegers == 1 &&
              badReport.skippedChoices == 1 && badReport.skippedUnknown == 1 &&
              badReport.skippedMalformed == 1,
          "every skipped value is counted");

    const std::filesystem::path goldenPath =
        std::filesystem::path(dir).parent_path() / "test" / "presets" / "reference.preset";
    tileSize = 0;
    halo = 0;
    deviceMode = 2;
    precision = 1;
    aiofx::PresetLoadReport goldenReport;
    Check(aiofx::ReadPreset(goldenPath.string(), inferenceControls, {}, &goldenReport),
          "the golden preset loads");
    // cppcheck-suppress knownConditionTrueFalse
    // cppcheck-suppress knownArgument
    Check(tileSize == 128 && halo == 4 && deviceMode == 0 && precision == 0 &&
              goldenReport.applied == 4,
          "the golden preset restores every engine control");
    const std::string goldenText = [&] {
        std::ifstream in(goldenPath.string().c_str(), std::ios::binary);
        return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    }();
    Check(aiofx::FormatPreset(inferenceControls) == goldenText,
          "the writer reproduces the golden preset byte for byte");

    std::filesystem::remove_all(tmp, ec);
}

} // namespace

int main(int argc, char** argv)
{
    // Unbuffered, so a crash still leaves the last check that started visible: a
    // block-buffered stdout loses the whole run when a provider or a driver dies
    // mid-frame, which is exactly the failure this harness exists to localise.
    std::setvbuf(stdout, nullptr, _IONBF, 0);

    // Mode 5: a real model from the command line. Parsed before the fixture
    // path because `--model` is not a directory and would fail as one.
    if (argc > 1 && std::string(argv[1]) == "--model") {
        std::string modelPath;
        int width = 64;
        int height = 64;
        int iterations = 5;
        bool profile = false;
        for (int i = 2; i < argc; ++i) {
            const std::string arg = argv[i];
            if (arg == "--size" && i + 1 < argc) {
                if (!ParseSize(argv[++i], width, height)) {
                    std::printf("FAIL: --size wants WxH, got '%s'\n", argv[i]);
                    return 2;
                }
            } else if (arg == "--iterations" && i + 1 < argc) {
                iterations = std::atoi(argv[++i]);
                if (iterations <= 0) {
                    std::printf("FAIL: --iterations wants a positive count\n");
                    return 2;
                }
            } else if (arg == "--profile") {
                profile = true;
            } else if (!arg.empty() && arg[0] == '-') {
                std::printf("FAIL: unknown option '%s' (try --size WxH, "
                            "--iterations N, --profile)\n", arg.c_str());
                return 2;
            } else if (modelPath.empty()) {
                modelPath = arg;
            } else {
                std::printf("FAIL: one model per run\n");
                return 2;
            }
        }
        if (modelPath.empty()) {
            std::printf("FAIL: --model wants a path, e.g. --model model.onnx "
                        "--size 256x256\n");
            return 2;
        }
        return RunRealModel(modelPath, width, height, iterations, profile);
    }

    const std::string dir = argc > 1 ? argv[1] : "models";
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

    // references/onnx-and-tensorrt.md §4: a second instance shares the first one's session, and the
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
                // Read, not just held: without this the variable is only a
                // lifetime, and cppcheck 2.19 calls it unread.
                Check(holder != nullptr, "the shared session was acquired");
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
    TestPreset(dir);

    TestPacking(planar, channels, width, height);
    TestWhole(*runner, planar, golden, channels, width, height);
    TestTwoInputModel(dir, *runner);
    TestProviderTrace(dir);
    TestWarmUp(dir);

    std::vector<float> whole(golden.size(), 0.0f);
    TestImage full = MakeImage(planar, channels, width, height, 0, false);
    aiofx::RunWhole(*runner, full.base, channels, width, height, full.rowBytes, whole.data());
    TestTiling(*runner, planar, whole, channels, width, height);

    if (g_failures == 0) {
        std::printf("\nPASS: inference pipeline behaves as specified\n");
        return 0;
    }
    std::printf("\nFAIL: %d check(s) failed\n", g_failures);
    return 1;
}
