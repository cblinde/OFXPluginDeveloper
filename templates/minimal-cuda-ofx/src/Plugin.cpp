// SPDX-License-Identifier: BSD-3-Clause
//
// Minimal CUDA OpenFX image effect.
//
// Layout of this file:
//   1. constants and param names
//   2. GainProcessor  - the pixel work (CUDA + CPU)
//   3. GainPlugin     - the effect instance (render / isIdentity)
//   4. Factory        - describe / describeInContext / createInstance
//   5. OFX::Plugin::getPluginIDs - the one registration hook the Support
//      library requires; it generates OfxGetNumberOfPlugins/OfxGetPlugin.
#include "Plugin.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>
#include <string>

#include "ofxsLog.h"
// ofxGPURender.h is NOT pulled in by ofxsImageEffect.h. It is the header that
// defines kOfxImageEffectPropCudaStream and the GPU status codes
// (kOfxStatGPURenderFailed, kOfxStatGPUOutOfMemory).
#include "ofxGPURender.h"

#include "Environment.h"
#include "ExecutionMode.h"
#include "Kernel.cuh"

namespace mcofx {
namespace {

constexpr int kVersionMajor = 1;
constexpr int kVersionMinor = 0;

// A default of 1.0 makes isIdentity() true, and a host is then entitled to skip
// `render()` - so a host-side proof of the pixel path cannot use it. The
// Resolve scripting API cannot set an OFX parameter (references/resolve-
// automation.md §15.5), so the harness builds the value in instead:
//   cmake -S . -B build -DGAIN_DEFAULT=2.0
#ifndef GAIN_DEFAULT
#define GAIN_DEFAULT 1.0
#endif
constexpr double kDefaultGain = GAIN_DEFAULT;

// The same lever for the analysis pass: the Resolve scripting API cannot set an
// OFX parameter either (references/resolve-automation.md §15.5), so a host run
// that needs CPU_CUDA_HYBRID builds the default in:
//   cmake -S . -B build -DANALYSIS_DEFAULT=1
#ifndef ANALYSIS_DEFAULT
#define ANALYSIS_DEFAULT 0
#endif

const char* const kPluginIdentifier = "com.ofxplugindeveloper.minimalcudagain";
const char* const kPluginName = "Minimal CUDA Gain";
const char* const kPluginGrouping = "OFX Plugin Developer";
const char* const kPluginDescription =
    "Per-channel gain with a zero-copy CUDA render path and a CPU fallback. "
    "Reference implementation for pitch-accurate OFX GPU plugins.";

const char* const kParamGain = "gain";
const char* const kParamGainAlpha = "gainAlpha";
const char* const kParamAnalysis = "analyse";
const char* const kParamDevice = "device";

/// Records which pixel path a render took, for a harness that cannot ask the host.
///
/// Pixels cannot tell the two paths apart - the CPU loop and the kernel apply the
/// same four multiplies, which is the point of having both - and Resolve writes
/// its own OFX lines to its log but not what a plug-in passes to
/// OFX::Log::print (measured 2026-11-26: the host log names the bundle at load
/// time and nothing the plug-in printed). So when MCOFX_PATH_LOG names a file,
/// each render appends one line to it. Unset, which is the normal case, nothing
/// is written and no file is created.
// OFXPLUGIN_GPU_MODE=auto|cpu|cuda|hybrid. Read once per process: an env var
// that changes mid-render would make the declaration line describe a different
// render than the pixels. An unknown word is reported, not silently treated as
// auto - a typo'd override is how a run gets reported as hybrid while it never
// left CUDA_ONLY.
#ifdef OFXPLUGIN_WITH_CUDA
// The facts the gates read, gathered once per render. inputOnDevice is true by
// construction: kOfxImageEffectPropCudaEnabled is the host saying the image
// pointers are device pointers, so this path never copies a frame.
//
// Compiled only with the CUDA path: DeviceMemoryFreeBytes() is declared inside
// Kernel.cuh's OFXPLUGIN_WITH_CUDA block, and this function is called from
// processImagesCuda(), which is in the same block. A CPU-only build (CPU_ONLY=1,
// which windows.yml's CPU step and both runners use) has no device to query, and
// calling the declaration there is what broke that build until 2026-11-28.
FrameFacts RenderFacts(int width, int height, std::int64_t bytesPerPixel,
                       bool analysisPassOn)
{
    FrameFacts facts;
    facts.hostHandedDevicePointers = true; // processImagesCuda() only runs then
    facts.inputOnDevice = true;
    facts.frameBytes = static_cast<std::int64_t>(width) * height * bytesPerPixel;
    // The fact gate 4 reads. It was hard-coded false here until 2026-12-01, which
    // is why auto could never choose CPU_CUDA_HYBRID for any template (see
    // references/cuda-streams-and-memory.md §4): the effect has an analysis pass now, and whether it runs is the
    // `analyse` parameter, not an assumption.
    facts.hasIndependentCpuTask = analysisPassOn;
    // Gate 4 also requires a kernel worth overlapping. Without an estimate the
    // gate could not fire even with the analysis on, so the frame size is turned
    // into one at the measured pixel rate (ExecutionMode.h, kKernelNsPerPixel).
    facts.estimatedKernelMs = EstimatedKernelMs(static_cast<std::int64_t>(width) * height);
    std::int64_t freeBytes = 0;
    std::int64_t totalBytes = 0;
    facts.deviceQueryable = DeviceMemoryFreeBytes(&freeBytes, &totalBytes);
    facts.deviceFreeBytes = freeBytes;
    return facts;
}
#endif // OFXPLUGIN_WITH_CUDA

#ifdef OFXPLUGIN_WITH_CUDA
// Guarded like its caller in Render(): with OFXPLUGIN_WITH_CUDA off nothing
// calls it, and GCC's -Werror=unused-function refuses a definition nobody
// uses (measured on linux.yml's suites job, which builds the CPU shim). MSVC
// builds with the toolkit and never saw it.
ExecutionMode RequestedMode()
{
    static const ExecutionMode requested = [] {
        const std::string text = mcofx::env::Value("OFXPLUGIN_GPU_MODE");
        bool recognised = true;
        const ExecutionMode mode =
            ParseModeOverride(text.empty() ? nullptr : text.c_str(), &recognised);
        if (!recognised && !text.empty()) {
            OFX::Log::print("Minimal CUDA Gain: OFXPLUGIN_GPU_MODE='%s' is not "
                            "auto|cpu|cuda|hybrid; using auto",
                            text.c_str());
        }
        return mode;
    }();
    return requested;
}
#endif // OFXPLUGIN_WITH_CUDA

/// One line per render into $MCOFX_PATH_LOG, so a host run can be read back
/// afterwards. Pixels cannot answer two questions a host run is asked: which
/// path produced the frame, and whether the host supplied
/// kOfxImageEffectPropCudaStream. OFX::Log::print does not survive Resolve's own
/// log (measured 2026-11-26), and a claim about a stream nobody can see is an
/// assumption - so the stream is recorded here, per render, with its address or
/// the word "none".
void recordPath(const char* path, int width, int height, const void* stream, bool cudaPath)
{
    const std::string target = mcofx::env::Value("MCOFX_PATH_LOG");
    if (target.empty()) {
        return;
    }
    std::ofstream log(target.c_str(), std::ios::app);
    if (!log) {
        return;
    }
    log << path << ' ' << width << 'x' << height << " stream=";
    if (!cudaPath) {
        log << "n/a";  // the CPU path has no CUDA stream to ask about
    } else if (stream == nullptr) {
        log << "none";  // kOfxImageEffectPropCudaStream was not supplied
    } else {
        char address[32] = {0};
        std::snprintf(address, sizeof address, "%p", stream);
        log << address;
    }
    log << '\n';
}

/// One line per render call into $MCOFX_RENDER_LOG: what the render actually
/// did. On the CPU path a multithreaded or tiled host calls the window writer
/// once per window, so its record is per window - one render, one window on every
/// host this harness presents.
///
/// Why it exists (references/performance-model.md §7): $MCOFX_PATH_LOG says which path produced
/// the frame and $MCOFX_ANALYSIS_LOG says what the analysis copy read, and
/// neither says what the render cost. These are the numbers a host run cannot
/// ask the plug-in for afterwards: passes is the number of GPU kernel launches
/// this render enqueued, srcCopied the bytes the analysis fetch copied off the
/// device, dstCopied and uploaded the bytes this plug-in staged (both 0 on both
/// paths - it writes the destination in place and never uploads a frame),
/// tiles the windows this render covered, overlap the pixels it rendered more
/// than once, and allocs the allocations it made.
///
/// They are counters, not timings: a duration would be a measurement of this
/// machine, and the claim the caller asserts is "zero copies, zero uploads, one
/// tile, no new allocation", which a count states exactly.
void recordDiagnostics(const char* path, int width, int height, int passes,
                       std::int64_t srcCopied, std::int64_t dstCopied,
                       std::int64_t uploaded, int tiles, int overlap,
                       int allocations)
{
    const std::string target = mcofx::env::Value("MCOFX_RENDER_LOG");
    if (target.empty()) {
        return;
    }
    std::ofstream log(target.c_str(), std::ios::app);
    if (!log) {
        return;
    }
    log << path << ' ' << width << 'x' << height
        << " passes=" << passes
        << " srcCopied=" << srcCopied
        << " dstCopied=" << dstCopied
        << " uploaded=" << uploaded
        << " tiles=" << tiles
        << " overlap=" << overlap
        << " allocs=" << allocations
        << '\n';
}

/// Bytes per pixel for each depth the plug-in declares. Every pointer offset in
/// this file is expressed in terms of the depth's value, so a mixed-depth mistake
/// is a named constant away rather than a bare 16.
constexpr std::int64_t kPixelBytesRGBA32F = 4 * sizeof(float);
constexpr std::int64_t kPixelBytesRGBA16F = 4 * sizeof(std::uint16_t);
constexpr std::int64_t kPixelBytesRGBA8 = 4 * sizeof(std::uint8_t);

std::int64_t pixelBytes(OFX::BitDepthEnum depth)
{
    switch (depth) {
    case OFX::eBitDepthFloat:
        return kPixelBytesRGBA32F;
    case OFX::eBitDepthHalf:
        return kPixelBytesRGBA16F;
    case OFX::eBitDepthUByte:
        return kPixelBytesRGBA8;
    default:
        return 0;
    }
}

/// IEEE 754 binary16 -> binary32. Exact: every half is a float.
float halfToFloat(std::uint16_t bits)
{
    const std::uint32_t sign = (bits & 0x8000u) ? 0x80000000u : 0u;
    const std::uint32_t exponent = (bits >> 10) & 0x1fu;
    std::uint32_t mantissa = bits & 0x3ffu;
    std::uint32_t out = 0;
    if (exponent == 0) {
        if (mantissa == 0) {
            out = sign;
        } else {
            // Subnormal half: renormalise into a normal float.
            std::uint32_t e = 113u;
            while ((mantissa & 0x400u) == 0) {
                mantissa <<= 1;
                --e;
            }
            out = sign | (e << 23) | ((mantissa & 0x3ffu) << 13);
        }
    } else if (exponent == 0x1fu) {
        out = sign | 0x7f800000u | (mantissa << 13);
    } else {
        out = sign | ((exponent - 15u + 127u) << 23) | (mantissa << 13);
    }
    float value = 0.0f;
    std::memcpy(&value, &out, sizeof(value));
    return value;
}

/// binary32 -> binary16 with round-to-nearest-even, the mode of every CUDA
/// half conversion and of __float2int_rn in the byte kernel. The device path
/// converts through float as well (ScaleHalf2), so this keeps the CPU fallback
/// and the kernel agreeing bit for bit on a half image.
std::uint16_t floatToHalf(float value)
{
    std::uint32_t f = 0;
    std::memcpy(&f, &value, sizeof(f));
    const std::uint32_t sign = (f >> 16) & 0x8000u;
    f &= 0x7fffffffu;
    if (f >= 0x47800000u) {
        // Overflow, infinity or NaN. 0x7e00 is the canonical quiet NaN.
        if (f > 0x7f800000u) return static_cast<std::uint16_t>(sign | 0x7e00u);
        return static_cast<std::uint16_t>(sign | 0x7c00u);
    }
    if (f < 0x38800000u) {
        // Result is a half subnormal (or zero): the unit is 2^-24, so the
        // mantissa is shifted right by (126 - biasedExponent) bits.
        const std::uint32_t shift = 126u - (f >> 23);
        if (shift > 25u) return static_cast<std::uint16_t>(sign);
        std::uint32_t mantissa = (f & 0x7fffffu) | 0x800000u;
        std::uint32_t half = mantissa >> shift;
        const std::uint32_t rest = mantissa & ((1u << shift) - 1u);
        const std::uint32_t halfway = 1u << (shift - 1u);
        if (rest > halfway || (rest == halfway && (half & 1u))) ++half;
        return static_cast<std::uint16_t>(sign | half);
    }
    std::uint32_t half = sign | ((f >> 13) - (112u << 10));
    const std::uint32_t rest = f & 0x1fffu;
    if (rest > 0x1000u || (rest == 0x1000u && (half & 1u))) ++half;
    return static_cast<std::uint16_t>(half);
}

/// The byte kernel's quantisation, on the host: round to nearest even, then
/// saturate at 255 rather than wrapping. Same rule as ScaleByte.
unsigned char quantiseByte(float value)
{
    const float rounded = std::nearbyint(value);
    if (!(rounded > 0.0f)) return 0;  // also catches NaN
    if (rounded > 255.0f) return 255;
    return static_cast<unsigned char>(rounded);
}

/// What the analysis pass produces: per-channel mean, minimum and maximum over the
/// render window. Small on purpose - the point of the pass is that it is real work
/// on the CPU, not that a gain needs statistics.
struct AnalysisResult
{
    double mean[4];
    double low[4];
    double high[4];
};

/// One line per analysis pass into $MCOFX_ANALYSIS_LOG: the per-channel mean,
/// minimum and maximum the CPU read from the pinned source. A host run cannot
/// read an OFX parameter back (§15.5), so this is the channel that proves what
/// the analysis copy read - the label only says the pass ran.
#ifdef OFXPLUGIN_WITH_CUDA
void RecordAnalysis(const char* path, int width, int height, const AnalysisResult& stats)
{
    const std::string target = mcofx::env::Value("MCOFX_ANALYSIS_LOG");
    if (target.empty()) {
        return;
    }
    std::ofstream log(target.c_str(), std::ios::app);
    if (!log) {
        return;
    }
    log.precision(9);
    log << path << ' ' << width << 'x' << height << " mean";
    for (int c = 0; c < 4; ++c) {
        log << ' ' << stats.mean[c];
    }
    log << " min";
    for (int c = 0; c < 4; ++c) {
        log << ' ' << stats.low[c];
    }
    log << " max";
    for (int c = 0; c < 4; ++c) {
        log << ' ' << stats.high[c];
    }
    log << '\n';
}
#endif

/// The hybrid's independent CPU work: per-channel mean, minimum and maximum over
/// the render window, from the pinned host copy BeginAnalysisFetch put there.
///
/// It reads the *source* window and writes nothing, so the kernel's output is not
/// touched and no result of the kernel is read here. Rows are visited in address
/// order, which is why a flipped image (negative pitch) needs no special case: a
/// sum, a minimum and a maximum do not care in which order the rows arrive.
///
/// Returns false for a depth that has no reader here; the caller then reports the
/// analysis as failed rather than inventing statistics.
#ifdef OFXPLUGIN_WITH_CUDA
// The same guard as RequestedMode: only the hybrid path in Render() calls it,
// and a CPU-only build has no use for it.
bool AnalyseWindow(const void* hostPixels, int width, int height, std::int64_t pitch,
                   OFX::BitDepthEnum depth, AnalysisResult* out)
{
    if (hostPixels == nullptr || width <= 0 || height <= 0 || pitch == 0 || out == nullptr) {
        return false;
    }
    const std::int64_t rowBytes = pitch < 0 ? -pitch : pitch;
    const unsigned char* base = static_cast<const unsigned char*>(hostPixels);

    // float accumulators, not double: at 8.29 M components a frame the extra
    // precision buys a scope nothing, and the pass stays memory bound.
    //
    // One loop per depth, not one loop with a switch inside it: the switch was in
    // the per-pixel body until 2026-12-01 and held this pass at 1.7 GB/s (19 ms for
    // a 1080p frame, measured), which is a "CPU work" that can only ever dominate
    // the kernel it is supposed to hide behind. Seeding the extremes from the
    // first pixel and then comparing unconditionally removes the second branch.
    float sum[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    float low[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    float high[4] = {0.0f, 0.0f, 0.0f, 0.0f};

    switch (depth) {
    case OFX::eBitDepthFloat: {
        // OFX hands over a byte pointer (`kOfxImagePropData`); this clip is
        // float32, which is the depth this branch just tested for, so the byte
        // pointer addresses floats by contract.
        // cppcheck-suppress invalidPointerCast
        const float* firstPixel = reinterpret_cast<const float*>(base);
        for (int c = 0; c < 4; ++c) {
            low[c] = firstPixel[c];
            high[c] = firstPixel[c];
        }
        for (int y = 0; y < height; ++y) {
            // The same byte-to-float contract per row, with the host's stride.
            // cppcheck-suppress invalidPointerCast
            const float* row = reinterpret_cast<const float*>(base + static_cast<std::int64_t>(y) * rowBytes);
            for (int x = 0; x < width; ++x) {
                const float* pixel = row + static_cast<std::int64_t>(x) * 4;
                for (int c = 0; c < 4; ++c) {
                    const float v = pixel[c];
                    sum[c] += v;
                    if (v < low[c]) low[c] = v;
                    if (v > high[c]) high[c] = v;
                }
            }
        }
        break;
    }
    case OFX::eBitDepthHalf: {
        const std::uint16_t* firstPixel = reinterpret_cast<const std::uint16_t*>(base);
        for (int c = 0; c < 4; ++c) {
            low[c] = halfToFloat(firstPixel[c]);
            high[c] = low[c];
        }
        for (int y = 0; y < height; ++y) {
            const std::uint16_t* row =
                reinterpret_cast<const std::uint16_t*>(base + static_cast<std::int64_t>(y) * rowBytes);
            for (int x = 0; x < width; ++x) {
                const std::uint16_t* pixel = row + static_cast<std::int64_t>(x) * 4;
                for (int c = 0; c < 4; ++c) {
                    const float v = halfToFloat(pixel[c]);
                    sum[c] += v;
                    if (v < low[c]) low[c] = v;
                    if (v > high[c]) high[c] = v;
                }
            }
        }
        break;
    }
    case OFX::eBitDepthUByte: {
        for (int c = 0; c < 4; ++c) {
            low[c] = static_cast<float>(base[c]);
            high[c] = low[c];
        }
        for (int y = 0; y < height; ++y) {
            const unsigned char* row = base + static_cast<std::int64_t>(y) * rowBytes;
            for (int x = 0; x < width; ++x) {
                const unsigned char* pixel = row + static_cast<std::int64_t>(x) * 4;
                for (int c = 0; c < 4; ++c) {
                    const float v = static_cast<float>(pixel[c]);
                    sum[c] += v;
                    if (v < low[c]) low[c] = v;
                    if (v > high[c]) high[c] = v;
                }
            }
        }
        break;
    }
    default:
        return false;
    }

    const double pixels = static_cast<double>(width) * static_cast<double>(height);
    for (int c = 0; c < 4; ++c) {
        out->mean[c] = sum[c] / pixels;
        out->low[c] = low[c];
        out->high[c] = high[c];
    }
    return true;
}
#endif // OFXPLUGIN_WITH_CUDA

} // namespace

////////////////////////////////////////////////////////////////////////////////
// 2. Processor
////////////////////////////////////////////////////////////////////////////////

GainProcessor::GainProcessor(OFX::ImageEffect& effect)
    : OFX::ImageProcessor(effect)
    , _src(nullptr)
{
    _gain[0] = _gain[1] = _gain[2] = _gain[3] = 1.0f;
}

void GainProcessor::setSrcImg(OFX::Image* src)
{
    _src = src;
}

void GainProcessor::setGain(const float gain[4])
{
    for (int c = 0; c < 4; ++c) {
        _gain[c] = gain[c];
    }
}

void GainProcessor::processImagesCuda()
{
#ifdef OFXPLUGIN_WITH_CUDA
    // kOfxImageEffectPropCudaEnabled (surfaced as isEnabledCudaRender) is the
    // only authority on where the pixels live for THIS render. The descriptor's
    // kOfxImageEffectPropCudaRenderSupported string just says what we can do.
    // OFX::ImageProcessor already routes on it; assert it so a future refactor
    // cannot start treating host pointers as device pointers.
    if (!_isEnabledCudaRender) {
        OFX::Log::print("%s", "Minimal CUDA Gain: CUDA path entered without kOfxImageEffectPropCudaEnabled");
        OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
    }

    const OfxRectI window = _renderWindow;
    const int width = window.x2 - window.x1;
    const int height = window.y2 - window.y1;
    // references/performance-model.md §7 and references/cuda-streams-and-memory.md §4: what this render is about to do, so its own
    // record can say it. The allocation count is read before anything is
    // enqueued, and the analysis bytes are set only if the copy was actually
    // enqueued below.
    const int allocationsAtStart = AnalysisAllocationCount();
    std::int64_t analysisBytesCopied = 0;
    // render() rejects an unconnected source before it gets here, so _src is
    // never null. Checking for it and returning would leave the destination
    // unwritten - the failure mode the silent-image bugs are made of.
    if (width <= 0 || height <= 0 || _dstImg == nullptr) {
        return;
    }

    const OfxRectI& srcBounds = _src->getBounds();
    const OfxRectI& dstBounds = _dstImg->getBounds();

    // The host hands us base pointers for the WHOLE image, not for the window.
    // Both the row origin (y) and the column origin (x) have to be applied by
    // hand. Doing this on a device pointer is safe: it is integer arithmetic on
    // the handle, no dereference happens on the CPU. rowBytes is signed and may
    // be negative, hence the int64_t widening of both the pitch and the row.
    const std::int64_t srcPitch = _src->getRowBytes();
    const std::int64_t dstPitch = _dstImg->getRowBytes();

    // The column offset is in pixels of this render's depth, so it comes from the
    // same place the kernel choice does. A depth without a pixel size has no
    // path here - render() already refused it, this is the belt to that brace.
    const std::int64_t bytesPerPixel = pixelBytes(_depth);
    if (bytesPerPixel == 0) {
        OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
    }

    // Execution-mode gates (src/ExecutionMode.h, references/cuda-streams-and-
    // memory.md §4). With the analysis pass on, this effect has independent CPU
    // work to overlap and a frame large enough for the kernel to be worth it, so
    // auto selects CPU_CUDA_HYBRID; with it off (the default) auto stays CUDA_ONLY,
    // which is what every CUDA profile of the contract suite asserts.
    const ModeDecision decision = DecideMode(RequestedMode(), RenderFacts(
        width, height, static_cast<std::int64_t>(bytesPerPixel), _analysisEnabled));
    if (decision.mode == ExecutionMode::CpuOnly) {
        // processImagesCuda() only runs when the host set kOfxImageEffectPropCudaEnabled,
        // so kOfxImagePropData is a device pointer. Running the CPU loop here would
        // dereference device memory from the host thread. A CPU-only host reaches
        // multiThreadProcessImages() without entering this function at all.
        const std::string why = PathLabel(decision) +
            "; the host handed device pointers, so the CPU loop cannot read them";
        OFX::Log::print("Minimal CUDA Gain: %s", why.c_str());
        static_cast<GainPlugin&>(_effect).setDeviceLabel(why);
        OFX::throwSuiteStatusException(kOfxStatGPURenderFailed);
    }

    const char* srcOrigin = static_cast<const char*>(_src->getPixelData())
                          + static_cast<std::int64_t>(window.y1 - srcBounds.y1) * srcPitch
                          + static_cast<std::int64_t>(window.x1 - srcBounds.x1) * bytesPerPixel;
    char* dstOrigin = static_cast<char*>(_dstImg->getPixelData())
                    + static_cast<std::int64_t>(window.y1 - dstBounds.y1) * dstPitch
                    + static_cast<std::int64_t>(window.x1 - dstBounds.x1) * bytesPerPixel;

    // CPU_CUDA_HYBRID: the analysis pass's copy is enqueued on a stream of its own
    // BEFORE the kernel goes out, so the device is copying while the kernel runs
    // and the host is reading pixels while the kernel is still running. The copy is
    // of the source window; nothing here touches a pixel the kernel writes, and no
    // result of the kernel is read before the host's own synchronisation at the end
    // of this function.
    void* analysisPixels = nullptr;
    void* analysisStream = nullptr;
    int analysisStatus = kLaunchOK;
    if (decision.mode == ExecutionMode::CpuCudaHybrid) {
        // A flipped image has a negative pitch, so the window's first row is the
        // highest address and the contiguous block starts at its last row. The
        // analysis does not care about row order (see AnalyseWindow).
        const std::int64_t pitchBytes = srcPitch < 0 ? -srcPitch : srcPitch;
        // Start at the lowest address that holds a window pixel and stop after the
        // last row's last window pixel. height * pitchBytes over-reads by
        // (window.x1 - bounds.x1) bytes when the window starts inside a row.
        const std::int64_t fetchBytes =
            static_cast<std::int64_t>(height - 1) * pitchBytes +
            static_cast<std::int64_t>(width) * bytesPerPixel;
        const char* fetchFrom =
            srcPitch < 0 ? srcOrigin + static_cast<std::int64_t>(height - 1) * srcPitch : srcOrigin;
        analysisStatus = BeginAnalysisFetch(fetchFrom, _pCudaStream, fetchBytes, &analysisPixels, &analysisStream);
        if (analysisStatus != kLaunchOK) {
            OFX::Log::print("Minimal CUDA Gain: analysis fetch failed: %s",
                            StatusMessage(analysisStatus));
        } else {
            analysisBytesCopied = fetchBytes;
        }
    }

    // One entry point per depth, chosen from the image the host handed over.
    // 32F has a scalar fallback inside its launcher (a float4 access needs
    // 16-byte addressability); the other two have one path each.
    int status = kLaunchOK;
    switch (_depth) {
    case OFX::eBitDepthFloat:
        status = LaunchGainRGBA32F(_pCudaStream, srcOrigin, dstOrigin, width, height,
                                   srcPitch, dstPitch, _gain);
        break;
    case OFX::eBitDepthHalf:
        status = LaunchGainRGBA16F(_pCudaStream, srcOrigin, dstOrigin, width, height,
                                   srcPitch, dstPitch, _gain);
        break;
    case OFX::eBitDepthUByte:
        status = LaunchGainRGBA8(_pCudaStream, srcOrigin, dstOrigin, width, height,
                                 srcPitch, dstPitch, _gain);
        break;
    default:
        OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
    }
    if (status != kLaunchOK) {
        OFX::Log::print("Minimal CUDA Gain: kernel launch failed: %s", StatusMessage(status));
        OFX::throwSuiteStatusException(kOfxStatGPURenderFailed);
    }

#ifdef OFXPLUGIN_SYNC_HOST_STREAM
    // Negative control for the host-stream probe (references/cuda-streams-and-memory.md §2), not a code
    // path: the spec forbids waiting on the host's stream, and the contract
    // harness must catch a build that does. Only a build configured with
    // -DOFXPLUGIN_SYNC_HOST_STREAM=ON contains this line; the default build has
    // no synchronisation on the supplied stream at all.
    if (_pCudaStream != nullptr) {
        (void)WaitForHostStream(_pCudaStream);
    }
#endif

    // The other half of the overlap: wait for the copy (not for the kernel), then
    // do the CPU work while the kernel is still on the device. A fetch that failed
    // leaves the pixels untouched - the kernel's frame is correct either way - so
    // this reports the failure instead of pretending the analysis ran.
    std::string analysisNote;
    if (decision.mode == ExecutionMode::CpuCudaHybrid) {
        AnalysisResult stats;
        bool analysed = false;
        const auto analysisStart = std::chrono::steady_clock::now();
        if (analysisStatus == kLaunchOK) {
            analysisStatus = FinishAnalysisFetch(analysisStream);
            if (analysisStatus == kLaunchOK) {
                analysed = AnalyseWindow(analysisPixels, width, height, srcPitch, _depth, &stats);
            }
        }
        // The pass's own duration (copy wait included), in the label: a hybrid run
        // that did no CPU work would otherwise read exactly like this one, and the
        // number the measurement quotes is then the plug-in's, not the harness's.
        const double analysisMs = std::chrono::duration<double, std::milli>(
                                      std::chrono::steady_clock::now() - analysisStart)
                                      .count();
        char text[256];
        if (analysed) {
            RecordAnalysis("CUDA", width, height, stats);
            std::snprintf(text, sizeof(text),
                          "; analysis %.1f ms, mean %.3f %.3f %.3f %.3f, min %.3f, max %.3f, %lld px",
                          analysisMs,
                          stats.mean[0], stats.mean[1], stats.mean[2], stats.mean[3],
                          stats.low[0], stats.high[0],
                          static_cast<long long>(width) * static_cast<long long>(height));
            OFX::Log::print("Minimal CUDA Gain: analysis pass on the host beside the kernel%s", text);
        } else {
            std::snprintf(text, sizeof(text), "; analysis pass failed: %s",
                          analysisStatus == kLaunchOK ? "depth has no CPU reader"
                                                      : StatusMessage(analysisStatus));
            OFX::Log::print("Minimal CUDA Gain: %s", text + 2);
        }
        analysisNote = text;
    }

    // One line per render, so the host's log says which path produced the frame.
    // Pixels alone cannot: the CPU loop and the kernel apply the same multiplies,
    // which is the point of having both. This is the declaration §8 of
    // references/resolve-automation.md asks for, and the only proof a test can
    // read back when it cannot see the host's GPU preference.
    const char* depthName = _depth == OFX::eBitDepthHalf     ? "RGBA16F"
                            : _depth == OFX::eBitDepthUByte ? "RGBA8"
                                                            : "RGBA32F";
    OFX::Log::print("Minimal CUDA Gain: %s, %s %dx%d, stream %s (%s)",
                    ModeName(decision.mode), depthName, width, height,
                    _pCudaStream == nullptr ? "not supplied by the host" : "supplied by the host",
                    decision.reason);
    recordPath("CUDA", width, height, _pCudaStream, true);
    // What the render did, beside the path that did it (references/performance-model.md §7): the
    // two lines are read back by the contract harness, which compares them with
    // the frame it asked for - passes=1 on this path, no staged copies and no
    // upload, one tile, and the allocations this render made.
    recordDiagnostics("CUDA", width, height, 1, analysisBytesCopied,
                      0,  // destination written in place: zero copy
                      0,  // nothing uploaded by the plug-in: the host mirrors the frame
                      1,  // one window is one tile: this effect declares no tiling
                      0,  // and no pixel is rendered twice
                      AnalysisAllocationCount() - allocationsAtStart);
    // The analysis numbers ride in the label because that is the one channel a host
    // keeps (see the Device parameter): a hybrid run that did no CPU work would
    // otherwise read exactly like this one.
    static_cast<GainPlugin&>(_effect).setDeviceLabel(PathLabel(decision) + analysisNote);

    // The OFX contract is asymmetric and this branch is the whole contract:
    //   * host supplied kOfxImageEffectPropCudaStream -> return immediately,
    //     the host will order its own work against that stream;
    //   * no stream -> our work must have completed before render returns.
    if (_pCudaStream == nullptr) {
        const int sync = WaitForDefaultStream();
        if (sync != 0) {
            OFX::Log::print("Minimal CUDA Gain: stream sync failed: %s", StatusMessage(sync));
            OFX::throwSuiteStatusException(kOfxStatGPURenderFailed);
        }
    }
#else
    // Built without a CUDA toolchain. The descriptor never advertises CUDA in
    // that configuration, so reaching here means the host ignored the flags.
    OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
#endif
}

void GainProcessor::multiThreadProcessImages(OfxRectI window)
{
    // The CPU half of the same declaration: a run whose declaration file has
    // neither line rendered pixels somewhere this code does not know about. No
    // OFX::Log::print here - a tiled or multithreaded host would call this once
    // per window, and the file is the channel the harness can read.
    recordPath("CPU", window.x2 - window.x1, window.y2 - window.y1, nullptr, false);
    // The CPU path's record (references/performance-model.md §7): no kernel launch, no copy, no
    // upload, one tile, no overlap and no allocation. The harness asserts these
    // against the same frame the render was handed, so a label is not the only
    // thing that has to be honest about the path.
    recordDiagnostics("CPU", window.x2 - window.x1, window.y2 - window.y1, 0, 0, 0, 0,
                      1, 0, 0);
    static_cast<GainPlugin&>(_effect).setDeviceLabelOnce(WithOverride(
        "CPU_ONLY - the host did not set kOfxImageEffectPropCudaEnabled, so the pixels are host pointers"));

    for (int y = window.y1; y < window.y2; ++y) {
        if (_effect.abort()) {
            break;
        }

        // Destination is guaranteed to be inside its bounds here:
        // ImageProcessor::process() validates the render window against them.
        //
        // One call per ROW, not per pixel: OFX::Image::getPixelAddress is
        // declared in the header but defined out of line in the Support library,
        // so calling it inside the x loop pays a function call per pixel. The
        // pixel arithmetic below is unchanged - only the addressing is hoisted.
        //
        // The loop is chosen by depth, and each one applies the same rule its
        // kernel does: float arithmetic, half through float with one rounding,
        // byte on the stored code value with saturation. That is what lets the
        // contract harness expect the same frame from a host with a GPU and one
        // without.
        switch (_depth) {
        case OFX::eBitDepthFloat: {
            float* dstRow = static_cast<float*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            // render() rejects an unconnected source, so _src is always set here.
            const float* srcRow = static_cast<const float*>(_src->getPixelAddress(window.x1, y));
            for (int x = window.x1; x < window.x2; ++x, dstRow += 4, srcRow += 4) {
                dstRow[0] = srcRow[0] * _gain[0];
                dstRow[1] = srcRow[1] * _gain[1];
                dstRow[2] = srcRow[2] * _gain[2];
                dstRow[3] = srcRow[3] * _gain[3];
            }
            break;
        }
        case OFX::eBitDepthHalf: {
            std::uint16_t* dstRow =
                static_cast<std::uint16_t*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            const std::uint16_t* srcRow =
                static_cast<const std::uint16_t*>(_src->getPixelAddress(window.x1, y));
            for (int x = window.x1; x < window.x2; ++x, dstRow += 4, srcRow += 4) {
                for (int c = 0; c < 4; ++c) {
                    dstRow[c] = floatToHalf(halfToFloat(srcRow[c]) * _gain[c]);
                }
            }
            break;
        }
        case OFX::eBitDepthUByte: {
            unsigned char* dstRow =
                static_cast<unsigned char*>(_dstImg->getPixelAddress(window.x1, y));
            if (dstRow == nullptr) {
                continue;
            }
            const unsigned char* srcRow =
                static_cast<const unsigned char*>(_src->getPixelAddress(window.x1, y));
            for (int x = window.x1; x < window.x2; ++x, dstRow += 4, srcRow += 4) {
                for (int c = 0; c < 4; ++c) {
                    dstRow[c] = quantiseByte(static_cast<float>(srcRow[c]) * _gain[c]);
                }
            }
            break;
        }
        default:
            // render() refused this depth before any pixel was touched.
            break;
        }
    }
}

////////////////////////////////////////////////////////////////////////////////
// 3. Effect instance
////////////////////////////////////////////////////////////////////////////////

GainPlugin::GainPlugin(OfxImageEffectHandle handle)
    : OFX::ImageEffect(handle)
    , _dstClip(nullptr)
    , _srcClip(nullptr)
    , _gain(nullptr)
    , _gainAlpha(nullptr)
    , _analyse(nullptr)
    , _device(nullptr)
{
    _dstClip = fetchClip(kOfxImageEffectOutputClipName);
    _srcClip = fetchClip(kOfxImageEffectSimpleSourceClipName);
    _gain = fetchDoubleParam(kParamGain);
    _gainAlpha = fetchDoubleParam(kParamGainAlpha);
    _analyse = fetchBooleanParam(kParamAnalysis);
    _device = fetchStringParam(kParamDevice);

    if (_dstClip == nullptr || _srcClip == nullptr || _gain == nullptr || _gainAlpha == nullptr ||
        _analyse == nullptr || _device == nullptr) {
        OFX::throwSuiteStatusException(kOfxStatErrMissingHostFeature);
    }
}

void GainPlugin::render(const OFX::RenderArguments& args)
{
    // Reject anything we did not declare support for, loudly. Silently writing
    // the wrong pixel format is the most common source of "the plugin renders
    // black" reports. The three depths below are the ones describe() advertises;
    // eBitDepthUShort is the one OFX depth they do not cover, and it is refused
    // here rather than misinterpreted as bytes.
    if (_dstClip->getPixelComponents() != OFX::ePixelComponentRGBA ||
        pixelBytes(_dstClip->getPixelDepth()) == 0) {
        OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
    }

    _labelWritten = false;
    // One read per render: a host that turns the analysis on mid-session gets the
    // hybrid from the next frame, and the facts and the work are the same boolean.
    GainProcessor processor(*this);
    processor.setAnalysisEnabled(_analyse != nullptr && _analyse->getValue());
    setupAndProcess(processor, args);
}

/// A host may refuse a write to a read-only parameter during create; the label is
/// a diagnostic, not a contract, and a refused write is remembered so the next
/// render retries.
void GainPlugin::setDeviceLabel(const std::string& text)
{
    _labelWritten = true;
    if (text == _label) {
        return;
    }
    try {
        _device->setValue(text);
        _label = text;
    } catch (const OFX::Exception::Suite&) {
    }
}

void GainPlugin::setDeviceLabelOnce(const std::string& text)
{
    if (_labelWritten) {
        return;
    }
    setDeviceLabel(text);
}

bool GainPlugin::getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args,
                                       OfxRectD& rod)
{
    if (!_srcClip->isConnected()) {
        return false;
    }
    rod = _srcClip->getRegionOfDefinition(args.time);
    return true;
}

bool GainPlugin::isIdentity(const OFX::IsIdentityArguments& args,
                            OFX::Clip*& identityClip,
                            double& identityTime)
{
    const double gain = _gain->getValueAtTime(args.time);
    const double gainAlpha = _gainAlpha->getValueAtTime(args.time);

    if (gain == 1.0 && gainAlpha == 1.0) {
        identityClip = _srcClip;
        identityTime = args.time;
        return true;
    }
    return false;
}

void GainPlugin::setupAndProcess(GainProcessor& processor, const OFX::RenderArguments& args)
{
    // fetchImage() returns an owning pointer: wrap in unique_ptr immediately so
    // every error path below releases the host image.
    std::unique_ptr<OFX::Image> dst(_dstClip->fetchImage(args.time));
    if (dst == nullptr) {
        if (abort()) {
            return;
        }
        OFX::throwSuiteStatusException(kOfxStatFailed);
    }

    std::unique_ptr<OFX::Image> src;
    if (_srcClip->isConnected()) {
        src.reset(_srcClip->fetchImage(args.time));
    }
    if (src == nullptr) {
        if (abort()) {
            return;
        }
        OFX::throwSuiteStatusException(kOfxStatFailed);
    }

    if (src->getPixelDepth() != dst->getPixelDepth() ||
        src->getPixelComponents() != dst->getPixelComponents()) {
        OFX::throwSuiteStatusException(kOfxStatErrValue);
    }

    // Image::getPixelAddress() returns nullptr outside the image bounds, and a
    // host may hand over a render window the image does not cover (a crop, a
    // transition, wrong bounds). Both the CPU loop and the CUDA kernel would then
    // read or write where the plug-in has no pixel. ImageProcessor::process()
    // does compare the window with the destination bounds, but it answers with a
    // bare return and its assert is compiled out of a release build: the host
    // would get kOfxStatOK and an untouched frame. The branch is
    // .ofx-ref/Support/include/ofxsProcessing.h:150-157 - assert first, then
    // `return` before preProcess(), so no status leaves the process. Refuse both
    // windows here, where the status is ours to choose.
    const OfxRectI& sb = src->getBounds();
    if (args.renderWindow.x1 < sb.x1 || args.renderWindow.y1 < sb.y1 ||
        args.renderWindow.x2 > sb.x2 || args.renderWindow.y2 > sb.y2) {
        OFX::throwSuiteStatusException(kOfxStatErrValue);
    }
    const OfxRectI& db = dst->getBounds();
    if (args.renderWindow.x1 < db.x1 || args.renderWindow.y1 < db.y1 ||
        args.renderWindow.x2 > db.x2 || args.renderWindow.y2 > db.y2) {
        OFX::throwSuiteStatusException(kOfxStatErrValue);
    }

    float gain[4];
    gain[0] = gain[1] = gain[2] = static_cast<float>(_gain->getValueAtTime(args.time));
    gain[3] = static_cast<float>(_gainAlpha->getValueAtTime(args.time));

    processor.setDstImg(dst.get());
    processor.setSrcImg(src.get());
    processor.setGain(gain);
    processor.setDepth(dst->getPixelDepth());

    // Must be called before process(): this is what tells ImageProcessor which
    // GPU API (if any) the host enabled for this render, plus the stream.
    processor.setGPURenderArgs(args);
    processor.setRenderWindow(args.renderWindow);

    processor.process();
}

////////////////////////////////////////////////////////////////////////////////
// 4. Factory
////////////////////////////////////////////////////////////////////////////////

GainPluginFactory::GainPluginFactory()
    : OFX::PluginFactoryHelper<GainPluginFactory>(kPluginIdentifier, kVersionMajor, kVersionMinor)
{
}

void GainPluginFactory::describe(OFX::ImageEffectDescriptor& desc)
{
    desc.setLabels(kPluginName, kPluginName, kPluginName);
    desc.setPluginGrouping(kPluginGrouping);
    desc.setPluginDescription(kPluginDescription);

    desc.addSupportedContext(OFX::eContextFilter);
    desc.addSupportedContext(OFX::eContextGeneral);

    // The three depths the kernels cover. Half and byte are not decoration: each
    // has its own device kernel and its own CPU loop, and a host that hands over
    // such an image gets that path or a refusal, never a guess.
    desc.addSupportedBitDepth(OFX::eBitDepthFloat);
    desc.addSupportedBitDepth(OFX::eBitDepthHalf);
    desc.addSupportedBitDepth(OFX::eBitDepthUByte);

    desc.setSingleInstance(false);
    desc.setHostFrameThreading(false);
    desc.setSupportsMultiResolution(false);
    desc.setSupportsTiles(false);
    desc.setTemporalClipAccess(false);
    desc.setRenderTwiceAlways(false);
    desc.setSupportsMultipleClipPARs(false);
    desc.setSupportsMultipleClipDepths(false);

    // eRenderInstanceSafe means: one render per instance at a time, but several
    // instances may render concurrently on different threads (verified against
    // RenderSafetyEnum in ofxsImageEffect.h). That is the honest answer here -
    // a render touches only its own images, params are read through
    // getValueAtTime(), and the one piece of cross-render state is the calling
    // thread's current CUDA device, which DeviceGuard saves and restores.
    // eRenderFullySafe would additionally promise concurrent renders of the SAME
    // instance, which would require every allocation to be keyed per render.
    desc.setRenderThreadSafety(OFX::eRenderInstanceSafe);

    // OFX 1.5.1: the CPU fallback is a supported path, not a debugging mode, so
    // a host may fall back to it; and there is no spatial parameter to disable
    // when a host wants a spatial-free render, so both answers are "true".
    // OFX 1.5.1 added this, and a host is not required to know it: the write
    // then throws, and an unguarded one takes the whole descriptor down with
    // it. Resolve Studio 21.2 does exactly that - every context creation fails
    // and the plug-in never renders (2026-11-27,
    // evidence/2026-11-27-windows/opencl-host-resolve.log). The property's
    // default is already "true", so a host that ignores the write sees the
    // same answer.
    try {
        desc.getPropertySet().propSetString(kOfxImageEffectPropCPURenderSupported, "true");
    } catch (const OFX::Exception::PropertyUnknownToHost&) {
    } catch (const OFX::Exception::Suite& e) {
        // MissingHostFeature: the host does not implement the property at
        // all. The support library maps only ErrUnknown/ErrUnsupported to
        // PropertyUnknownToHost, so this status arrives as Suite.
        if (e.status() != kOfxStatErrMissingHostFeature) {
            throw;
        }
    }
    // A host that has never heard of the property answers with an unknown
    // status, and the support library turns that into a failed describe - the
    // whole plug-in then never loads (Resolve 21.2.0.5, measured 2026-11-27).
    try {
        desc.getPropertySet().propSetString(kOfxImageEffectPropNoSpatialAwareness, "true");
    } catch (const OFX::Exception::PropertyUnknownToHost&) {
    } catch (const OFX::Exception::Suite& e) {
        // MissingHostFeature: the host does not implement the property at
        // all. The support library maps only ErrUnknown/ErrUnsupported to
        // PropertyUnknownToHost, so this status arrives as Suite.
        if (e.status() != kOfxStatErrMissingHostFeature) {
            throw;
        }
    }

#ifdef OFXPLUGIN_WITH_CUDA
    // Advertising CUDA makes the host pass device pointers. Only do it when a
    // CUDA path is actually compiled in, otherwise every frame renders black.
    desc.setSupportsCudaRender(true);
    desc.setSupportsCudaStream(true);
#endif
}

void GainPluginFactory::describeInContext(OFX::ImageEffectDescriptor& desc, OFX::ContextEnum context)
{
    if (context != OFX::eContextFilter && context != OFX::eContextGeneral) {
        OFX::throwSuiteStatusException(kOfxStatErrUnsupported);
    }

    OFX::ClipDescriptor* srcClip = desc.defineClip(kOfxImageEffectSimpleSourceClipName);
    srcClip->addSupportedComponent(OFX::ePixelComponentRGBA);
    srcClip->setTemporalClipAccess(false);
    srcClip->setSupportsTiles(false);
    srcClip->setIsMask(false);

    OFX::ClipDescriptor* dstClip = desc.defineClip(kOfxImageEffectOutputClipName);
    dstClip->addSupportedComponent(OFX::ePixelComponentRGBA);
    dstClip->setSupportsTiles(false);

    OFX::PageParamDescriptor* page = desc.definePageParam("Controls");

    OFX::GroupParamDescriptor* group = desc.defineGroupParam("gainGroup");
    group->setLabels("Gain", "Gain", "Gain");
    group->setHint("Per-channel multipliers");
    page->addChild(*group);

    OFX::DoubleParamDescriptor* gainParam = desc.defineDoubleParam(kParamGain);
    gainParam->setLabels("Gain", "Gain", "Gain");
    gainParam->setScriptName(kParamGain);
    gainParam->setHint("Multiplies R, G and B");
    gainParam->setDefault(kDefaultGain);
    gainParam->setRange(0.0, 8.0);
    gainParam->setDisplayRange(0.0, 4.0);
    gainParam->setIncrement(0.01);
    gainParam->setDoubleType(OFX::eDoubleTypeScale);
    gainParam->setParent(*group);
    page->addChild(*gainParam);

    OFX::DoubleParamDescriptor* alphaParam = desc.defineDoubleParam(kParamGainAlpha);
    alphaParam->setLabels("Alpha Gain", "Alpha", "Alpha Gain");
    alphaParam->setScriptName(kParamGainAlpha);
    alphaParam->setHint("Multiplies the alpha channel independently");
    alphaParam->setDefault(1.0);
    alphaParam->setRange(0.0, 8.0);
    alphaParam->setDisplayRange(0.0, 4.0);
    alphaParam->setIncrement(0.01);
    alphaParam->setDoubleType(OFX::eDoubleTypeScale);
    alphaParam->setParent(*group);
    page->addChild(*alphaParam);

    // The analysis pass the hybrid mode overlaps with the kernel. Off by default,
    // because a gain has nothing else to compute: with it off auto stays CUDA_ONLY
    // (the CUDA profiles of the contract suite assert exactly that label), and with
    // it on gate 4 sees the independent CPU work and selects CPU_CUDA_HYBRID.
    OFX::BooleanParamDescriptor* analyseParam =
        desc.defineBooleanParam(kParamAnalysis);
    analyseParam->setLabels("Analysis pass", "Analysis", "Analysis pass");
    analyseParam->setScriptName(kParamAnalysis);
    analyseParam->setHint("Computes the frame's per-channel statistics on the CPU while the kernel runs");
    analyseParam->setDefault(ANALYSIS_DEFAULT != 0);
    analyseParam->setParent(*group);
    page->addChild(*analyseParam);

    // Which path the last render took, or why the CPU loop ran instead. Read-only,
    // and the only channel a host keeps: OFX::Log::print does not survive Resolve's
    // own log, so an unrecognised OFXPLUGIN_GPU_MODE would otherwise be reported to
    // nobody (references/cuda-streams-and-memory.md section 4).
    OFX::StringParamDescriptor* device = desc.defineStringParam(kParamDevice);
    device->setLabels("Device", "Device", "Device");
    device->setScriptName(kParamDevice);
    device->setHint("Which CUDA path rendered, or why the CPU loop ran instead");
    device->setStringType(OFX::eStringTypeLabel);
    device->setDefault("");
    device->setEnabled(false);
    page->addChild(*device);
}

OFX::ImageEffect* GainPluginFactory::createInstance(OfxImageEffectHandle handle, OFX::ContextEnum context)
{
    (void)context;
    return new GainPlugin(handle);
}

} // namespace mcofx

////////////////////////////////////////////////////////////////////////////////
// 5. Registration
////////////////////////////////////////////////////////////////////////////////
//
// The Support library implements OfxGetNumberOfPlugins/OfxGetPlugin/OfxSetHost
// and asks the plugin which factories exist through this one function.
// The factory must outlive the module, hence the static storage duration.
void OFX::Plugin::getPluginIDs(OFX::PluginFactoryArray& ids)
{
    static mcofx::GainPluginFactory factory;
    ids.push_back(&factory);
}
