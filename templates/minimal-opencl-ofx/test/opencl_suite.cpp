// SPDX-License-Identifier: BSD-3-Clause
//
// The OpenCL template's test: drive the real .ofx through the shared fake host,
// with the host handing over a real OpenCL context, command queue and cl_mem
// buffers from PoCL (or whatever OPENCL_LOADER_LIB names).
//
// What this proves that the CPU contract suite cannot:
//
//   * the plug-in advertises OpenCL Buffers render only in the shape the header
//     describes, and keeps the CPU path as its fallback;
//   * with kOfxImageEffectPropOpenCLEnabled=1 the plug-in actually writes
//     through the cl_mem it was handed - openclDestinationWritten() is false for
//     a plug-in that quietly wrote to a host pointer it never got;
//   * the kernel's addressing follows kOfxImagePropRowBytes and the bounds
//     origin, not width: a sub-window render changes only the window, checked
//     against the previous full-frame result;
//   * a negative row pitch is refused rather than walked backwards, which is
//     what kOfxImagePropRowBytes says about OpenCL Buffers.
//
// What it does not prove: anything about a GPU. PoCL is a CPU device; these are
// real driver semantics, not real hardware throughput.
//
//   ./opencl_suite <plugin.ofx>
//
// Exit status: 0 all checks passed, 1 a check failed, 64 a usage error, 77 no
// OpenCL device (the suite did not run - say so, do not call it a pass).

#if defined(_WIN32)
// windows.h defines min/max as macros, which breaks std::max in this
// file; NOMINMAX is the documented way out and costs nothing here.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "ofxCore.h"
#include "ofxGPURender.h"
#include "ofxImageEffect.h"

#include "fake_host.h"
#include "GainKernelGenerator.h"
#include "GainMaths.h"

namespace {

// Loading the module under test is the one platform-specific step here: POSIX
// dlopen/dlsym versus LoadLibraryA/GetProcAddress. The OpenCL side is already
// portable through testkit/cl_host.h, so only these three helpers are guarded.
void* loadModule(const char* path)
{
#if defined(_WIN32)
    return ::LoadLibraryA(path);
#else
    return dlopen(path, RTLD_NOW | RTLD_LOCAL);
#endif
}

void* moduleSymbol(void* module, const char* name)
{
#if defined(_WIN32)
    return reinterpret_cast<void*>(
        reinterpret_cast<std::uintptr_t>(::GetProcAddress(static_cast<HMODULE>(module), name)));
#else
    return dlsym(module, name);
#endif
}

std::string moduleError(const char* path)
{
#if defined(_WIN32)
    return std::string("LoadLibrary(") + path + ") failed, error " +
           std::to_string(::GetLastError());
#else
    // The path is in the message on POSIX too: it is the one thing the caller
    // has and the loader's message does not, and naming it is also what keeps
    // the parameter used (GCC's -Werror=unused-parameter refused the previous
    // form in linux.yml's suites job on 2026-12-03).
    const char* message = dlerror();
    return std::string("dlopen(") + path + ") failed: " +
           (message != nullptr ? message : std::string("no dlerror"));
#endif
}

int gChecks = 0;
int gFailed = 0;

void check(bool ok, const std::string& what)
{
    ++gChecks;
    if (!ok) ++gFailed;
    std::printf("  %s %d - %s\n", ok ? "ok" : "FAIL", gChecks, what.c_str());
}

std::vector<float> gradient(int width, int height)
{
    // Powers of two only, so the expected frame is exact in float and a
    // mismatch is addressing or arithmetic, never rounding.
    std::vector<float> rgba(static_cast<size_t>(width) * height * 4, 0.0f);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const size_t i = (static_cast<size_t>(y) * width + x) * 4;
            rgba[i + 0] = static_cast<float>(x) * 0.125f;
            rgba[i + 1] = static_cast<float>(y) * 0.0625f;
            rgba[i + 2] = static_cast<float>(x + y) * 0.03125f;
            rgba[i + 3] = 1.0f;
        }
    }
    return rgba;
}

// Largest absolute difference over the pixels inside `window`, plus the same
// outside it when `outside` is asked for. Both images are read tightly packed,
// top-down, which is how the harness publishes them.
struct Delta {
    double inside = 0.0;
    double outside = 0.0;
};

Delta compare(const std::vector<float>& got, const std::vector<float>& want, int width, int height,
              const OfxRectI& window)
{
    Delta d;
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const bool in = x >= window.x1 && x < window.x2 && y >= window.y1 && y < window.y2;
            for (int c = 0; c < 4; ++c) {
                const size_t i = (static_cast<size_t>(y) * width + x) * 4 + c;
                const double diff = std::fabs(static_cast<double>(got[i]) - want[i]);
                if (in) {
                    d.inside = std::max(d.inside, diff);
                } else {
                    d.outside = std::max(d.outside, diff);
                }
            }
        }
    }
    return d;
}

// The frame a gain must produce: RGB scaled, alpha carried over. Written once so
// every stage states the same rule; scaling alpha here would hide exactly the bug
// the alpha checks below look for.
std::vector<float> scale(const std::vector<float>& src, float gain)
{
    std::vector<float> out(src.size());
    for (size_t i = 0; i + 3 < src.size(); i += 4) {
        for (int c = 0; c < oclgain::gainmaths::kColourChannels; ++c) {
            out[i + c] = oclgain::gainmaths::colour(src[i + c], gain);
        }
        out[i + 3] = oclgain::gainmaths::alpha(src[i + 3]);
    }
    return out;
}

/// True when every alpha in `got` equals the one in `src`: the gain must not touch
/// coverage, and comparing against a scaled reference would not say so on its own.
bool alphaUnchanged(const std::vector<float>& got, const std::vector<float>& src)
{
    if (got.size() != src.size()) return false;
    for (size_t i = 3; i < got.size(); i += 4) {
        if (got[i] != src[i]) return false;
    }
    return true;
}

bool sameBits(const std::vector<float>& a, const std::vector<float>& b)
{
    if (a.size() != b.size()) return false;
    return std::memcmp(a.data(), b.data(), a.size() * sizeof(float)) == 0;
}

// references/testing-layers.md §6: the two frames, for tools/check-parity.py. The in-memory
// checks above already compare them exactly; this writes them down so the
// declared `opencl-float` tolerance is applied to the same bytes by a check
// that is not this file's own comparison, and so a machine can compare a frame
// it did not compile this suite for. Two header lines, then little-endian
// float32 (x86 and x64 on both platforms this template builds on).
bool writeFrame(const std::string& path, const std::vector<float>& rgba, int width, int height)
{
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (file == nullptr) return false;
    std::fprintf(file, "PFRAME 1\n%d %d 4 float32\n", width, height);
    const bool wrote = std::fwrite(rgba.data(), sizeof(float), rgba.size(), file) == rgba.size();
    std::fclose(file);
    return wrote;
}

} // namespace

int main(int argc, char** argv)
{
    // Unbuffered, so a run redirected to a log keeps the checks it already made
    // when the next one crashes: measured 2026-12-05, an access violation lost
    // every line of a run that had printed nine sections into a file.
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <plugin.ofx> [--frames N]\n", argv[0]);
        return 64; // a usage error, so a missing device is not the only 2 either
    }
    const char* path = argv[1];
    // The timed section at the end renders 1080p frames; 120 of them cost a
    // fraction of a second on any device this suite runs on, and the argument
    // exists so a machine can ask for more without a rebuild.
    int benchFrames = 120;
    const char* parityDir = nullptr;
    bool parityWritten = false;
    for (int i = 2; i < argc; ++i) {
        if (std::strcmp(argv[i], "--frames") == 0 && i + 1 < argc) {
            benchFrames = std::atoi(argv[++i]);
        } else if (std::strcmp(argv[i], "--parity-out") == 0 && i + 1 < argc) {
            // The directory the runner made: the CPU and device frames of the
            // [4/9] render, for tools/check-parity.py --tolerance opencl-float.
            parityDir = argv[++i];
        } else {
            std::fprintf(stderr, "unknown option '%s' (try --frames N, --parity-out DIR)\n",
                         argv[i]);
            return 64;
        }
    }

    std::printf("[1/9] loading %s\n", path);
    void* lib = loadModule(path);
    if (lib == nullptr) {
        std::fprintf(stderr, "FAIL: %s\n", moduleError(path).c_str());
        return 1;
    }
    auto count = reinterpret_cast<int (*)()>(moduleSymbol(lib, "OfxGetNumberOfPlugins"));
    auto get = reinterpret_cast<OfxPlugin* (*)(int)>(moduleSymbol(lib, "OfxGetPlugin"));
    if (count == nullptr || get == nullptr) {
        std::fprintf(stderr, "FAIL: the module does not export the two OFX entry points\n");
        return 1;
    }
    check(count() == 1, "OfxGetNumberOfPlugins() is 1");
    OfxPlugin* plugin = get(0);
    check(plugin != nullptr && std::strcmp(plugin->pluginIdentifier,
                                          "com.ofxplugindeveloper.openclgain") == 0,
          "the module identifies itself as com.ofxplugindeveloper.openclgain");

    testkit::FakeHost host;
    std::printf("[2/9] opening an OpenCL device for the host to hand over\n");
    if (!host.setOpenCL(true)) {
        std::fprintf(stderr,
                     "no OpenCL device: nothing to test (set OPENCL_LOADER_LIB / OCL_ICD_VENDORS)\n");
        // 77, not 2: the runners also use 2 for a missing toolchain and for a
        // requested-but-missing valgrind, and a caller cannot tell them apart.
        return 77;
    }
    std::printf("  platform: %s\n  device  : %s\n", host.openclPlatformName().c_str(),
                host.openclDeviceName().c_str());

    host.attach(plugin);
    check(host.load() == kOfxStatOK, "load answered kOfxStatOK");
    check(host.describe() == kOfxStatOK, "describe answered kOfxStatOK");
    check(host.descriptorString(kOfxImageEffectPropOpenCLRenderSupported) == "true",
          "the descriptor advertises OpenCL Buffers render");
    check(host.descriptorString(kOfxImageEffectPropOpenCLSupported) == "true",
          "the descriptor advertises OpenCL Images render");
    check(host.descriptorString(kOfxImageEffectPropCPURenderSupported) == "true",
          "the descriptor keeps the CPU path advertised");

    const char* context = kOfxImageEffectContextFilter;
    check(host.describeInContext(context) == kOfxStatOK, "describeInContext answered kOfxStatOK");
    const int instance = host.createInstanceIndexed(context);
    check(instance >= 0, "createInstance answered a handle");
    if (instance < 0) return 1;
    check(host.setParam("gain", "2.0"), "the host set gain to 2.0");

    constexpr int kWidth = 64;
    constexpr int kHeight = 48;
    const std::vector<float> src = gradient(kWidth, kHeight);
    host.setSourcePixels(src, kWidth, kHeight);
    const OfxRectI full{0, 0, kWidth, kHeight};

    // The case `references/opencl-backend.md` §1 is about: the host is in CUDA mode, so it enables no
    // OpenCL and hands no queue, and the plug-in still renders on a device -
    // the one it opens for itself. The label is the evidence that this branch
    // ran rather than the CPU loop: the frame alone cannot tell them apart,
    // because both compute the same arithmetic.
    std::printf("[3/9] the plug-in's own device, with the host offering no queue\n");
    host.setOpenCL(false);
    const OfxStatus ownStatus = host.render(0.0, full);
    check(ownStatus == kOfxStatOK,
          "render answered kOfxStatOK without a host queue (got " +
              std::to_string(static_cast<int>(ownStatus)) + ")");
    const std::vector<float> own = host.destination();
    check(sameBits(own, scale(src, 2.0f)),
          "the own-device frame is the source times two, bit for bit");
    check(!host.openclDestinationWritten(),
          "the host's cl_mem stayed untouched: the plug-in used buffers of its own");
    const std::string ownLabel = host.paramValue("device");
    check(ownLabel.find("the plug-in's own OpenCL device") != std::string::npos,
          "the Device label names the plug-in's own device (" + ownLabel + ")");

    std::printf("[4/9] the same render with the device enabled\n");
    check(host.setOpenCL(true), "the host re-opened the device");
    const OfxStatus hostStatus = host.render(0.0, full);
    check(hostStatus == kOfxStatOK,
          "render answered kOfxStatOK with OpenCL enabled (got " +
              std::to_string(static_cast<int>(hostStatus)) + ")");
    check(host.openclDestinationWritten(),
          "the plug-in wrote through the cl_mem it was handed, not a host pointer");
    const std::vector<float> device = host.destination();
    const Delta fullDelta = compare(device, scale(src, 2.0f), kWidth, kHeight, full);
    check(fullDelta.inside == 0.0,
          "the device frame is the source times two, bit for bit (max delta " +
              std::to_string(fullDelta.inside) + ")");
    check(alphaUnchanged(device, src), "alpha is untouched by the gain (Buffers handover)");

    // Row 135: the plugin's OpenCL source is generated from GainMaths.h, so this
    // is the parity assertion before the generator is widened to more shapes or
    // templates. The expected frame is `scale`, now itself a lowering of the same
    // GainMaths.h the generator reads.
    std::printf("[4b/9] the generated kernel matches the CPU maths\n");
    const std::string generated = ocl::gainKernelSource();
    check(generated.find("pixel.xyz = pixel.xyz * gain;") != std::string::npos,
          "the generator emitted the shared RGB multiply");
    check(generated.find("pixel.w = pixel.w;") != std::string::npos,
          "the generator emitted the unchanged alpha");
    const Delta mathsDelta = compare(device, scale(src, 2.0f), kWidth, kHeight, full);
    check(mathsDelta.inside == 0.0,
          "the generated kernel matches the CPU maths (max delta " +
              std::to_string(mathsDelta.inside) + ")");

    std::printf("[5/9] a render window smaller than the frame\n");
    check(host.setParam("gain", "3.0"), "the host set gain to 3.0");
    const OfxRectI window{5, 7, 29, 31};
    check(host.render(0.0, window) == kOfxStatOK, "render answered kOfxStatOK for the window");
    const std::vector<float> partial = host.destination();
    const Delta inWindow = compare(partial, scale(src, 3.0f), kWidth, kHeight, window);
    const Delta outWindow = compare(partial, scale(src, 2.0f), kWidth, kHeight, window);
    check(inWindow.inside == 0.0, "inside the window the frame is the source times three");
    check(outWindow.outside == 0.0,
          "outside the window the previous frame is untouched (the kernel wrote no padding)");

    // The same window through the plug-in's own device: the host hands host
    // memory, so the plug-in allocates its own buffers and copies both images
    // in. Only the window may change - reading the whole allocation back would
    // replace every pixel outside it with whatever the device buffer held,
    // which is how the window read-back defect the 2026-12-05 review found looked.
    std::printf("[5b/9] the plug-in's own device, with a render window\n");
    host.setOpenCL(false);
    check(host.setParam("gain", "2.0"), "the host set gain to 2.0 for the own-device window");
    check(host.render(0.0, full) == kOfxStatOK,
          "the own device rendered the full frame before the window");
    check(host.setParam("gain", "3.0"), "the host set gain to 3.0 for the own-device window");
    const OfxRectI ownWindow{9, 6, 37, 33};
    check(host.render(0.0, ownWindow) == kOfxStatOK,
          "the own device answered kOfxStatOK for a window");
    const std::vector<float> ownWindowFrame = host.destination();
    const Delta ownWindowIn = compare(ownWindowFrame, scale(src, 3.0f), kWidth, kHeight, ownWindow);
    const Delta ownWindowOut = compare(ownWindowFrame, scale(src, 2.0f), kWidth, kHeight, ownWindow);
    check(ownWindowIn.inside == 0.0,
          "own device: inside the window the frame is the source times three");
    check(ownWindowOut.outside == 0.0,
          "own device: outside the window the previous frame is untouched");
    const std::string ownWindowLabel = host.paramValue("device");
    check(ownWindowLabel.find("the plug-in's own OpenCL device") != std::string::npos,
          "the own-device window label names the plug-in's own device (" + ownWindowLabel + ")");

    // A source whose bounds - and therefore whose row pitch and bounds origin -
    // differ from the destination's. The kernel takes one pitch and one origin
    // for both buffers, so this has to demote to the CPU loop instead of
    // writing the destination at the source's rows.
    std::printf("[5c/9] the own device, a source with its own pitch and origin\n");
    host.setSourceBoundsInset(2);
    check(host.setParam("gain", "2.0"), "the host set gain to 2.0 for the inset source");
    const OfxRectI insetBounds{2, 2, 62, 46};
    check(host.render(0.0, insetBounds) == kOfxStatOK,
          "the inset source rendered its declared bounds");
    const std::vector<float> insetBefore = host.destination();
    check(host.setParam("gain", "3.0"), "the host set gain to 3.0 for the inset window");
    const OfxRectI insetWindow{6, 7, 29, 31};
    check(host.render(0.0, insetWindow) == kOfxStatOK,
          "the inset source answered kOfxStatOK for a window");
    const std::vector<float> insetFrame = host.destination();
    const Delta insetIn = compare(insetFrame, scale(src, 3.0f), kWidth, kHeight, insetWindow);
    const Delta insetOut = compare(insetFrame, insetBefore, kWidth, kHeight, insetWindow);
    check(insetIn.inside == 0.0,
          "the frame is the source times three inside the window");
    check(insetOut.outside == 0.0,
          "the inset source keeps everything outside the window");
    const std::string insetLabel = host.paramValue("device");
    check(insetLabel.find("cannot take this buffer") != std::string::npos,
          "the differing pitch demoted to the CPU loop (" + insetLabel + ")");
    host.setSourceBoundsInset(0);
    check(host.setOpenCL(true), "the host re-opened the device after the own-device windows");

    std::printf("[6/9] the Images handover: image2d_t in kOfxImageEffectPropOpenCLImage\n");
    if (!host.openclImageSupport()) {
        std::printf("  NOT RUN: the device reports no image support (nothing to test)\n");
    } else {
        // The same frame through the other half of ofxGPURender.h: no cl_mem
        // buffer, no rowBytes - a 2D image and coordinates. The plug-in has to
        // notice from the property alone, which is what the header asks for.
        host.setOpenCLHandover(testkit::OpenCLHandover::Images);
        check(host.setParam("gain", "2.0"), "the host set gain to 2.0 for the Images pass");
        check(host.render(0.0, full) == kOfxStatOK, "render answered kOfxStatOK over image2d_t");
        check(host.openclDestinationWritten(),
              "the plug-in wrote through the image it was handed");
        const std::vector<float> imageFrame = host.destination();
        const Delta imageDelta = compare(imageFrame, scale(src, 2.0f), kWidth, kHeight, full);
        check(imageDelta.inside == 0.0,
              "the image frame is the source times two, bit for bit (max delta " +
                  std::to_string(imageDelta.inside) + ")");
        check(alphaUnchanged(imageFrame, src), "alpha is untouched by the gain (Images handover)");

        // A window that is not the whole image: the image kernel addresses with
        // coordinates, so a wrong offset would land on the wrong pixels rather
        // than smash a pointer.
        check(host.setParam("gain", "3.0"), "the host set gain to 3.0 for the image window");
        const OfxRectI imageWindow{11, 3, 45, 41};
        check(host.render(0.0, imageWindow) == kOfxStatOK,
              "render answered kOfxStatOK for an image window");
        const std::vector<float> imagePartial = host.destination();
        const Delta imageIn = compare(imagePartial, scale(src, 3.0f), kWidth, kHeight, imageWindow);
        const Delta imageOut = compare(imagePartial, scale(src, 2.0f), kWidth, kHeight, imageWindow);
        check(imageIn.inside == 0.0, "inside the image window the frame is the source times three");
        check(alphaUnchanged(imagePartial, src),
              "alpha is untouched inside and outside the image window");
        check(imageOut.outside == 0.0,
              "outside the image window the previous frame is untouched");

        // Back to buffers: the two programs have to coexist for a host that
        // offers both and changes its mind.
        host.setOpenCLHandover(testkit::OpenCLHandover::Buffers);
        check(host.setParam("gain", "2.0"), "the host set gain back to 2.0");
        check(host.render(0.0, full) == kOfxStatOK &&
                  host.openclDestinationWritten(),
              "the buffers handover still renders after the image one");
    }

    std::printf("[7/9] a negative row pitch is refused, not walked backwards\n");
    host.setNegativePitch(true);
    host.setParam("gain", "2.0");
    const OfxStatus refused = host.render(0.0, full);
    check(refused != kOfxStatOK, "render refused a negative row pitch on an OpenCL buffer");
    check(!host.openclDestinationWritten(), "the refusal wrote nothing into the device buffer");

    // The 2026-12-06 OpenEmulsion review found an OpenCL kernel that indexed
    // with `y * width + x` and ignored rowBytes, while its CPU path honoured
    // pitch and bounds. The first half is the shape that catches the packed-row
    // assumption: padded rows with the same origin, rendered through the device
    // and compared with the host's pitched read-back. The second half combines
    // padded rows with a negative pitch and a common nonzero bounds origin -
    // legal for a CPU image, not for OpenCL Buffers - and requires the render
    // to refuse rather than walk backwards or read the wrong origin.
    std::printf("[7b/9] padded rows, then a negative pitch at a nonzero bounds origin\n");
    host.setNegativePitch(false);
    host.setPaddedRows(true);
    host.setSourceBoundsInset(0);
    host.setDestinationBoundsInset(0);
    check(host.setParam("gain", "2.0"), "the host set gain to 2.0 for the padded rows");
    const OfxStatus paddedStatus = host.render(0.0, full);
    check(paddedStatus == kOfxStatOK,
          "padded rows rendered on the device (got " +
              std::to_string(static_cast<int>(paddedStatus)) + ")");
    check(host.openclDestinationWritten(),
          "the padded-row render wrote through the host's cl_mem");
    const std::vector<float> padded = host.destination();
    const Delta paddedDelta = compare(padded, scale(src, 2.0f), kWidth, kHeight, full);
    check(paddedDelta.inside == 0.0,
          "padded rows address by rowBytes, not width (max delta " +
              std::to_string(paddedDelta.inside) + ")");

    host.setSourceBoundsInset(2);
    host.setDestinationBoundsInset(2);
    host.setNegativePitch(true);
    const OfxRectI originWindow{2, 2, 62, 46};
    const OfxStatus shapeRefused = host.render(0.0, originWindow);
    check(shapeRefused != kOfxStatOK,
          "padded rows, a negative pitch and a nonzero bounds origin are refused");
    check(!host.openclDestinationWritten(),
          "the refused host shape wrote nothing into the device buffer");
    host.setPaddedRows(false);
    host.setSourceBoundsInset(0);
    host.setDestinationBoundsInset(0);
    host.setNegativePitch(false);

    // Row 132: a failed kernel build or enqueue has to surface as an error,
    // not as a history frame or a silent black image. A successful render is
    // the baseline; each injected fault must leave exactly those pixels.
    std::printf("[7c/9] a build or enqueue failure is named, and no black frame\n");
    const auto setFault = [](const char* value) {
#if defined(_WIN32)
        return ::SetEnvironmentVariableA("OFXPLUGIN_OPENCL_FAIL", *value ? value : nullptr) != 0;
#else
        return setenv("OFXPLUGIN_OPENCL_FAIL", value, 1) == 0;
#endif
    };
    check(host.setParam("gain", "2.0"), "the host set gain to 2.0 for the baseline");
    check(host.render(0.0, full) == kOfxStatOK, "the baseline rendered before faulting");
    const std::vector<float> stable = host.destination();
    const bool stableColour = std::any_of(stable.begin(), stable.end(), [](float value) {
        return value != 0.0f;
    });
    check(stableColour, "the baseline is a coloured frame, so a black result is distinguishable");

    check(setFault("build"), "the suite set the build failure switch");
    check(host.setParam("gain", "3.0"), "the host set gain to 3.0 for the failed build");
    const OfxStatus buildStatus = host.render(0.0, full);
    const std::string buildLabel = host.paramValue("device");
    check(buildStatus != kOfxStatOK, "a kernel build failure is reported, not swallowed");
    check(buildLabel.find("OpenCL - failed") != std::string::npos &&
              buildLabel.find("injected clBuildProgram failure") != std::string::npos,
          "the build failure names the injected clBuildProgram error (" + buildLabel + ")");
    const std::vector<float> afterBuild = host.destination();
    const Delta buildSame = compare(afterBuild, stable, kWidth, kHeight, full);
    check(buildSame.inside == 0.0,
          "a failed build leaves the previous frame, not black (max delta " +
              std::to_string(buildSame.inside) + ")");
    check(std::any_of(afterBuild.begin(), afterBuild.end(), [](float value) {
              return value != 0.0f;
          }),
          "a failed build did not publish an all-black frame");

    check(setFault("enqueue"), "the suite set the enqueue failure switch");
    check(host.setParam("gain", "4.0"), "the host set gain to 4.0 for the failed enqueue");
    const OfxStatus enqueueStatus = host.render(0.0, full);
    const std::string enqueueLabel = host.paramValue("device");
    check(enqueueStatus != kOfxStatOK, "a kernel enqueue failure is reported, not swallowed");
    check(enqueueLabel.find("OpenCL - failed") != std::string::npos &&
              enqueueLabel.find("injected clEnqueueNDRangeKernel failure") !=
                  std::string::npos,
          "the enqueue failure names the injected clEnqueueNDRangeKernel error (" +
              enqueueLabel + ")");
    const std::vector<float> afterEnqueue = host.destination();
    const Delta enqueueSame = compare(afterEnqueue, stable, kWidth, kHeight, full);
    check(enqueueSame.inside == 0.0,
          "a failed enqueue leaves the previous frame, not black (max delta " +
              std::to_string(enqueueSame.inside) + ")");

    check(setFault(""), "the suite cleared the injected failure switch");
    check(host.setParam("gain", "2.0"), "the host set gain back to 2.0");
    check(host.render(0.0, full) == kOfxStatOK,
          "the same instance renders after clearing the injected fault");

    std::printf("[8/9] the two handovers at 1080p, timed\n");
    // The row this closes asked whether image2d_t is the fast path or a hidden
    // copy. Same pixels, same gain, same bytes to move; the only difference is
    // which kernel and which cl_mem the plug-in is handed. What is timed is the
    // round trip FakeHost::render() makes - the plug-in's enqueue, the host's
    // clFinish and the blocking readback - because the kernel alone is not
    // separable through that door. Both handovers pay that readback, so the
    // difference between the two lines is the transport; these are not the CUDA
    // rows' kernel-only figures and must not be read against them.
    {
        constexpr int kBenchWidth = 1920;
        constexpr int kBenchHeight = 1080;
        const OfxRectI benchRect{0, 0, kBenchWidth, kBenchHeight};
        // The refusal check above left the host offering a backwards row pitch.
        host.setNegativePitch(false);
        const double moved =
            2.0 * kBenchWidth * kBenchHeight * 4 * static_cast<double>(sizeof(float));
        host.setParam("gain", "2.0");
        const std::vector<float> benchSource = gradient(kBenchWidth, kBenchHeight);
        host.setSourcePixels(benchSource, kBenchWidth, kBenchHeight);

        auto bench = [&](testkit::OpenCLHandover handover, const char* label) {
            host.setOpenCLHandover(handover);
            // One frame before the clock: the program compile, the allocation and
            // the driver's first touch are setup, not transport.
            if (host.render(0.0, benchRect) != kOfxStatOK) {
                std::printf("  NOT RUN: the %s handover refused a %dx%d frame\n", label,
                            kBenchWidth, kBenchHeight);
                return;
            }
            // references/testing-layers.md §6: the parity frames come from this 1080p render,
            // the same geometry the Resolve matrix compares, not from the
            // 64x48 frame at [4/9]. Written once, after the warm-up render
            // and before the timed loop, so the clock is not touched.
            if (parityDir != nullptr && !parityWritten &&
                handover == testkit::OpenCLHandover::Buffers) {
                const std::string cpuPath = std::string(parityDir) + "/opencl-cpu.frame";
                const std::string devicePath = std::string(parityDir) + "/opencl-device.frame";
                check(writeFrame(cpuPath, scale(benchSource, 2.0f), kBenchWidth, kBenchHeight),
                      "the CPU frame was written for check-parity.py (" + cpuPath + ")");
                check(writeFrame(devicePath, host.destination(), kBenchWidth, kBenchHeight),
                      "the device frame was written for check-parity.py (" + devicePath + ")");
                parityWritten = true;
            }
            const auto start = std::chrono::steady_clock::now();
            for (int i = 0; i < benchFrames; ++i) host.render(static_cast<double>(i), benchRect);
            const auto stop = std::chrono::steady_clock::now();
            const double ms =
                std::chrono::duration<double, std::milli>(stop - start).count() / benchFrames;
            const double gbs = moved / (ms * 1e6);
            std::printf("  %-8s %d frames, %.3f ms/frame, %.1f GB/s "
                        "(%.1f MB read + %.1f MB written)\n",
                        label, benchFrames, ms, gbs, moved / 2e6, moved / 2e6);
        };

        bench(testkit::OpenCLHandover::Buffers, "buffers");
        if (host.openclImageSupport()) {
            bench(testkit::OpenCLHandover::Images, "images");
        } else {
            std::printf("  images   NOT RUN: the device reports no image support\n");
        }

        // Row 108: what the path holds on the device, from the driver rather
        // than from the frame arithmetic. clGetMemObjectInfo is the only
        // memory question OpenCL answers about an allocated object, and both
        // objects are the host's - the plug-in creates no cl_mem of its own
        // (§1 of that document), which is why this is the whole OpenCL footprint here.
        unsigned long long heldBytes = 0;
        int heldObjects = 0;
        if (host.openclBufferFootprint(&heldBytes, &heldObjects)) {
            std::printf("  device   %.1f MiB in %d cl_mem(s), clGetMemObjectInfo "
                        "CL_MEM_SIZE (the host's two frames; the plug-in allocates none)\n",
                        heldBytes / (1024.0 * 1024.0), heldObjects);
        } else {
            std::printf("  device   unavailable: clGetMemObjectInfo answered no object\n");
        }
    }

    // A host that loads the plug-in also lets it go: destroy the instance (so
    // the runtime releases the programs and kernels it built) and unload (so the
    // factory map goes). Without this the suite leaves several megabytes behind,
    // which is a leak in the test, not in the plug-in.
    std::printf("[9/9] the host destroys the instance and unloads the plug-in\n");
    check(host.destroyInstance() == kOfxStatOK,
          "kOfxActionDestroyInstance answered kOfxStatOK");
    check(host.unload() == kOfxStatOK, "kOfxActionUnload answered kOfxStatOK");

    std::printf("opencl_suite: %d checks, %d failed\n", gChecks, gFailed);
    return gFailed == 0 ? 0 : 1;
}
