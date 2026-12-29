// SPDX-License-Identifier: BSD-3-Clause
//
// Implementation of the fake host declared in fake_host.h. Everything here is
// deliberately small and readable: the point is a harness an author can debug,
// not a host implementation.

#include "fake_host.h"

#if defined(OFXPLUGIN_WITH_CUDA)
// The CUDA runtime API, not the driver API: cudaMalloc/cudaMemcpy are what a host
// handing device pointers to a plug-in does, and the runtime is what the toolkit
// installs a linkable library for. Guarded because every other template compiles
// this file into a contract binary that has no CUDA at all.
#include <cuda_runtime.h>
#endif

#include "cl_host.h"

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "ofxGPURender.h"
#include "ofxMemory.h"
#include "ofxMessage.h"
#include "ofxMultiThread.h"
#include "ofxParam.h"
#include "ofxProgress.h"
#include "ofxProperty.h"

namespace testkit {

// One row per shape, and every profile-dependent property is written from it.
// Spelling the rows out means a captured log names the host shape that produced
// it, and a new shape is a row rather than a fourth ternary in three places.
//
// What the differences rest on:
//   nuke     the full shape: tiles and multi-resolution, temporal access, a UI.
//   resolve  README-hosts.txt's Resolve Lite 16 dump - API 1.4, no tiles; the
//            free version also has no temporal access, so both are off.
//   natron   tiles and multi-resolution like nuke, but a background renderer:
//            kOfxImageEffectHostPropIsBackground=1, no UI. This is the mode
//            NatronRenderer runs in, and the only host mode that has actually
//            rendered a bundle here.
//
// The API version is part of the shape, not a constant: the dumps give Nuke 10
// 1.2 and Resolve Lite 16 1.4, so a plug-in that branches on the host's API
// number now meets both. Natron has no dump in README-hosts.txt and keeps 1.5,
// the level this harness was written against; that is a gap in the evidence, not
// a claim that Natron reports 1.5.
//
// What the rows carry, in order: key, label, apiMajor, apiMinor, tiles,
// multi-resolution, temporal access, background.
namespace {
const HostShape kShapes[] = {
    {"nuke", "Testkit Fake Host (nuke: tiles, multi-resolution, API 1.2)", 1, 2, true, true,
     true, false},
    {"resolve", "Testkit Fake Host (resolve: no tiles, no multi-resolution, API 1.4)", 1, 4,
     false, false, false, false},
    {"natron", "Testkit Fake Host (natron: tiles, background renderer)", 1, 5, true, true, true,
     true},
};
} // namespace

const HostShape& hostShape(HostProfile profile) {
  switch (profile) {
    case HostProfile::Nuke: return kShapes[0];
    case HostProfile::Resolve: return kShapes[1];
    case HostProfile::Natron: return kShapes[2];
  }
  return kShapes[0];
}

const char* hostProfileName(HostProfile profile) { return hostShape(profile).label; }

namespace {

enum ValueKind { kString = 1, kInt = 2, kDouble = 3, kPointer = 4 };
enum OwnerKind { kEffect = 1, kClip = 2, kParam = 3, kImage = 4 };

struct Value {
  int kind = 0;
  std::string s;
  int i = 0;
  double d = 0.0;
  void* p = nullptr;
};

// Every handle this host hands out is a PropSet*. That is a simplification of
// the real OFX object model (where a clip handle and its property set are
// distinct), and the only place it matters is code that assumes a handle is
// not a property set - which the Support library never does.
struct PropSet {
  std::map<std::string, std::vector<Value>> props;
  void* owner = nullptr;
  int ownerKind = 0;
};

struct ImageObj;
struct ClipObj {
  std::string name;
  PropSet props;
  ImageObj* image = nullptr;
};

struct ParamObj {
  std::string name;
  std::string type;
  PropSet props;
  bool isSet = false;
  double d = 0.0;
  int i = 0;
  std::string s;
  double color[4] = {0.0, 0.0, 0.0, 0.0};
  // An animation curve for a double parameter, kept in time order: the value at
  // a time is linear between two keys and held outside them. Empty means the
  // parameter is not animated and every read is its current value, which is
  // what every suite before references/testing-layers.md §11 relied on.
  std::vector<std::pair<double, double>> keys;
};

struct ImageObj {
  PropSet props;
  int w = 0;
  int h = 0;
  int boundsInset = 0; // published RoD is inset by this much inside the buffer
  // Where the published bounds start in frame coordinates: 0 for the whole
  // frame, the render window's origin when the image was cropped to that window.
  int originX = 0;
  int originY = 0;
  long long rowBytes = 0;
  void* data = nullptr;
  ImageDepth depth = ImageDepth::Float;
  // kOfxImageEffectPropComponents for this image: RGBA everywhere except a
  // mask, which a host may hand over as Alpha (one channel per pixel).
  std::string componentKind = kOfxImageComponentRGBA;
  std::vector<float> floats;          // Float images
  std::vector<unsigned char> raw;     // Half and Byte images, byte per byte
  // Read-back view: the first row of the declared region and the stride to the
  // next one, in bytes, whatever the depth. snapshotImage() decodes through it.
  const char* readData = nullptr;
  long long readPitch = 0;
  long long bpp = 16;
  // CUDA handover: a mirror of the host block (canaries included, so a device
  // write past the pixels is still caught) and the pointer published as
  // kOfxImagePropData while a device render is in flight.
  void* cudaBlock = nullptr;
  long long cudaBlockBytes = 0;
  bool cudaUploaded = false;
  // OpenCL Buffers mode: the cl_mem handed over instead of a host pointer, and
  // the size of the allocation it carries. Null when the host has no device or
  // when setOpenCL(false) released it.
  testkit::cl::cl_mem clBuffer = nullptr;
  // The images handover: a 2D image owned by the host, handed over in
  // kOfxImageEffectPropOpenCLImage. Mutually exclusive with clBuffer.
  testkit::cl::cl_mem clImage = nullptr;
  long long allocBytes = 0;
  // Byte offset from the start of `floats`/`raw` to the first pixel, non-zero
  // for a destination image with canary bytes either side of the pixels. Zero
  // for every source image, so `data`/`readData` need no change.
  long long guardOffset = 0;
};

// One effect instance. Parameters live here, not in Impl: two live instances
// must be able to hold different values for the same parameter, because that is
// exactly what a host does when it renders two clips at once.
struct EffectObj {
  PropSet props;
  PropSet paramSet;
  std::map<std::string, ParamObj*> params;
};

constexpr int kPadPixels = 5; // padding so rowBytes != width*16

long long bytesPerPixel(ImageDepth depth)
{
  return depth == ImageDepth::Float ? 16 : depth == ImageDepth::Half ? 8 : 4;
}

const char* depthFromImage(ImageDepth depth)
{
  return depth == ImageDepth::Half    ? kOfxBitDepthHalf
         : depth == ImageDepth::Byte  ? kOfxBitDepthByte
                                      : kOfxBitDepthFloat;
}

/// binary16 <-> binary32, round to nearest even. The kernels convert through
/// float the same way, so an image stored here is the image a plug-in would
/// receive from a host that allocated it in half.
unsigned short floatToHalf(float value)
{
  unsigned int f = 0;
  std::memcpy(&f, &value, sizeof(f));
  const unsigned int sign = (f >> 16) & 0x8000u;
  f &= 0x7fffffffu;
  if (f >= 0x47800000u) {
    if (f > 0x7f800000u) return static_cast<unsigned short>(sign | 0x7e00u);
    return static_cast<unsigned short>(sign | 0x7c00u);
  }
  if (f < 0x38800000u) {
    const unsigned int shift = 126u - (f >> 23);
    if (shift > 25u) return static_cast<unsigned short>(sign);
    unsigned int mantissa = (f & 0x7fffffu) | 0x800000u;
    unsigned int half = mantissa >> shift;
    const unsigned int rest = mantissa & ((1u << shift) - 1u);
    const unsigned int halfway = 1u << (shift - 1u);
    if (rest > halfway || (rest == halfway && (half & 1u))) ++half;
    return static_cast<unsigned short>(sign | half);
  }
  unsigned int half = sign | ((f >> 13) - (112u << 10));
  const unsigned int rest = f & 0x1fffu;
  if (rest > 0x1000u || (rest == 0x1000u && (half & 1u))) ++half;
  return static_cast<unsigned short>(half);
}

float halfToFloat(unsigned short bits)
{
  const unsigned int sign = (bits & 0x8000u) ? 0x80000000u : 0u;
  const unsigned int exponent = (bits >> 10) & 0x1fu;
  unsigned int mantissa = bits & 0x3ffu;
  unsigned int out = 0;
  if (exponent == 0) {
    if (mantissa == 0) {
      out = sign;
    } else {
      unsigned int e = 113u;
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

unsigned char quantiseByte(float value)
{
  const float rounded = std::nearbyint(value);
  if (!(rounded > 0.0f)) return 0;
  if (rounded > 255.0f) return 255;
  return static_cast<unsigned char>(rounded);
}

float decodeComponent(const char* p, ImageDepth depth)
{
  if (depth == ImageDepth::Float) {
    float v = 0.0f;
    std::memcpy(&v, p, sizeof(v));
    return v;
  }
  if (depth == ImageDepth::Half) {
    unsigned short bits = 0;
    std::memcpy(&bits, p, sizeof(bits));
    return halfToFloat(bits);
  }
  return static_cast<float>(*reinterpret_cast<const unsigned char*>(p));
}

void encodeComponent(char* p, ImageDepth depth, float value)
{
  if (depth == ImageDepth::Float) {
    std::memcpy(p, &value, sizeof(value));
  } else if (depth == ImageDepth::Half) {
    const unsigned short bits = floatToHalf(value);
    std::memcpy(p, &bits, sizeof(bits));
  } else {
    *reinterpret_cast<unsigned char*>(p) = quantiseByte(value);
  }
}

} // namespace

const char* imageDepthName(ImageDepth depth)
{
  return depth == ImageDepth::Half ? "half" : depth == ImageDepth::Byte ? "byte" : "float";
}

bool parseImageDepth(const std::string& name, ImageDepth* out)
{
  if (name == "float") {
    *out = ImageDepth::Float;
  } else if (name == "half") {
    *out = ImageDepth::Half;
  } else if (name == "byte") {
    *out = ImageDepth::Byte;
  } else {
    return false;
  }
  return true;
}

float quantiseToDepth(float value, ImageDepth depth)
{
  if (depth == ImageDepth::Half) return halfToFloat(floatToHalf(value));
  if (depth == ImageDepth::Byte) return static_cast<float>(quantiseByte(value));
  return value;
}

namespace {

/// Allocates an image's storage and returns its first byte. Float images keep
/// their floats in a vector<float> (the frame the harness prints and compares);
/// half and byte images are raw bytes.
char* allocatePixels(ImageObj* img, long long bytes)
{
  if (img->depth == ImageDepth::Float) {
    img->floats.assign(static_cast<size_t>(bytes / 4) + 4, 0.0f);
    return reinterpret_cast<char*>(img->floats.data());
  }
  img->raw.assign(static_cast<size_t>(bytes) + 16, 0);
  return reinterpret_cast<char*>(img->raw.data());
}

/// How many bytes of canary sit either side of a destination allocation, and
/// what they hold. 0xa5 is not a float that a gain can produce and not a byte
/// code value a render would write, so "still 0xa5" means untouched.
constexpr long long kCanaryBytes = 64;
constexpr unsigned char kCanaryByte = 0xa5;

/// The allocation's first pixel byte: past the leading canary when there is one.
char* pixelStorage(ImageObj* img)
{
  char* block = img->depth == ImageDepth::Float
                    ? reinterpret_cast<char*>(img->floats.data())
                    : reinterpret_cast<char*>(img->raw.data());
  return block + img->guardOffset;
}

/// Whether both canary runs still hold 0xa5. A breach names the side and the
/// byte: "the buffer moved" is not a report anyone can act on.
bool canaryIntact(const ImageObj* img, std::string* detail)
{
  // No destination yet is the ordinary case for a render that stopped before it
  // asked for output, and for every source image: no canary to read.
  if (img == nullptr || img->guardOffset <= 0) return true;
  const unsigned char* block = img->depth == ImageDepth::Float
                                   ? reinterpret_cast<const unsigned char*>(img->floats.data())
                                   : img->raw.data();
  const unsigned char* after = block + img->guardOffset + img->allocBytes;
  char text[200];
  for (long long i = 0; i < kCanaryBytes; ++i) {
    if (block[i] != kCanaryByte) {
      std::snprintf(text, sizeof text,
                    "byte %lld of %lld before the first row is 0x%02x, not 0xa5" ,
                    i, kCanaryBytes, block[i]);
      *detail = text;
      return false;
    }
    if (after[i] != kCanaryByte) {
      std::snprintf(text, sizeof text,
                    "byte %lld of %lld after the last row is 0x%02x, not 0xa5" ,
                    i, kCanaryBytes, after[i]);
      *detail = text;
      return false;
    }
  }
  return true;
}

/// The assertion every render goes through. It aborts rather than returning a
/// status: a write past the allocation is not the plug-in's answer to the
/// render, it is a fault in the plug-in's buffer arithmetic, and a suite that
/// carried on would be reading memory the write already stepped on. stdout is
/// flushed first so the check stream stops at the last check that ran, and the
/// line names the side and the byte so the run says what happened.
void assertCanary(const ImageObj* img, const char* after)
{
  std::string detail;
  if (canaryIntact(img, &detail)) return;
  std::fflush(stdout);
  std::fprintf(stderr, "fake_host: destination canary broken after %s: %s\n", after,
               detail.c_str());
  std::fflush(stderr);
  std::abort();
}

} // namespace

namespace {

// Property names this "host" answers with kOfxStatErrUnknown, the way Resolve
// 21.2.0.5 answers kOfxImageEffectPropCPURenderSupported. Empty by default: a
// fake host that refuses nothing cannot tell a guarded capability write from a
// guard that was never executed.
std::vector<std::string> gRejectedProperties;

bool propertyIsRejected(const char* name) {
  for (const std::string& rejected : gRejectedProperties) {
    if (rejected == name) return true;
  }
  return false;
}

} // namespace

#if defined(OFXPLUGIN_WITH_CUDA)
/// Frees an image's device mirror. Called from every path that throws an image
/// away, so a device allocation cannot outlive the host copy it mirrors.
void releaseCudaMirror(ImageObj* img) {
  if (!img || !img->cudaBlock) return;
  cudaFree(img->cudaBlock);
  img->cudaBlock = nullptr;
  img->cudaBlockBytes = 0;
  img->cudaUploaded = false;
}

/// Bytes the mirror carries: the host block's leading guard, the pixels, and the
/// trailing canary run, so a device write past the last row still lands in a byte
/// this harness compares.
long long cudaMirrorBytes(const ImageObj* img) {
  return img->guardOffset + img->allocBytes + kCanaryBytes;
}

/// Allocates (or reallocates) the mirror and uploads the host block. Idempotent:
/// a render fetches the same image more than once, and re-uploading a source that
/// has not changed would be pure cost.
bool ensureCudaMirror(ImageObj* img) {
  if (!img) return false;
  const long long bytes = cudaMirrorBytes(img);
  if (bytes <= 0) return false;
  if (img->cudaBlock != nullptr && img->cudaBlockBytes != bytes) {
    releaseCudaMirror(img);
  }
  if (img->cudaBlock == nullptr) {
    if (cudaMalloc(&img->cudaBlock, static_cast<size_t>(bytes)) != cudaSuccess) {
      img->cudaBlock = nullptr;
      return false;
    }
    img->cudaBlockBytes = bytes;
  }
  if (!img->cudaUploaded) {
    char* block = pixelStorage(img) - img->guardOffset;
    if (cudaMemcpy(img->cudaBlock, block, static_cast<size_t>(bytes),
                   cudaMemcpyHostToDevice) != cudaSuccess) {
      return false;
    }
    img->cudaUploaded = true;
  }
  return true;
}

/// Enqueues the same copy on `stream` instead of performing it: the caller waits
/// for an event rather than for the device, which is what lets the transfer run
/// beside other work.
bool enqueueCudaMirrorDownload(const ImageObj* img, cudaStream_t stream) {
  if (!img || !img->cudaBlock) return false;
  char* block = pixelStorage(const_cast<ImageObj*>(img)) - img->guardOffset;
  return cudaMemcpyAsync(block, img->cudaBlock, static_cast<size_t>(img->cudaBlockBytes),
                         cudaMemcpyDeviceToHost, stream) == cudaSuccess;
}

/// Copies the pixels back out of the mirror, canaries included.
bool downloadCudaMirror(const ImageObj* img) {
  if (!img || !img->cudaBlock) return false;
  char* block = pixelStorage(const_cast<ImageObj*>(img)) - img->guardOffset;
  return cudaMemcpy(block, img->cudaBlock, static_cast<size_t>(img->cudaBlockBytes),
                    cudaMemcpyDeviceToHost) == cudaSuccess;
}
#else
// No download twins: the two callers (readBackCuda's stream and blocking
// branches) compile only with OFXPLUGIN_WITH_CUDA, so stubs here are unused
// functions and GCC's -Werror=unused-function refuses them (linux.yml's suites
// job, reference template, 2026-12-03). releaseCudaMirror and ensureCudaMirror
// stay: the CPU paths call those.
void releaseCudaMirror(ImageObj*) {}
bool ensureCudaMirror(ImageObj*) { return false; }
#endif

struct Impl {
  OfxHost host{};
  PropSet hostProps;

  OfxPropertySuiteV1 propSuite{};
  OfxImageEffectSuiteV1 effectSuite{};
  OfxParameterSuiteV1 paramSuite{};
  OfxMultiThreadSuiteV1 threadSuite{};
  OfxMemorySuiteV1 memorySuite{};
  OfxMessageSuiteV1 messageSuite{};
  OfxMessageSuiteV2 messageSuiteV2{};
  // V1 only: fetching version 2 returns nullptr, so a plug-in that asks for V2
  // then V1 exercises the fallback the header prescribes.
  OfxProgressSuiteV1 progressSuite{};

  EffectObj pluginDesc;
  std::vector<EffectObj*> instances;
  EffectObj* current = nullptr; // instance that receives host actions
  // True only while renderConcurrently() runs: each worker then gets its own
  // source/destination images instead of the shared ones.
  bool parallel = false;

  std::vector<ClipObj*> clips;
  std::vector<ParamObj*> params;
  std::map<std::string, ClipObj*> clipByName;

  // The host shape this process presents; see FakeHost::setHostProfile.
  HostProfile profile = HostProfile::Nuke;

  // images
  int imgW = 64;
  int imgH = 48;
  bool padded = true;
  bool negativePitch = false;
  ImageOrigin origin = ImageOrigin::Bottom;
  bool byteDst = false;
  ImageDepth depth = ImageDepth::Float;
  // See FakeHost::setImageDepth: both images at this depth.
  int srcInset = 0; // see FakeHost::setSourceBoundsInset
  int dstInset = 0; // see FakeHost::setDestinationBoundsInset
  // See FakeHost::setSourceCroppedToWindow: the source is published as the last
  // render window instead of the whole frame.
  bool cropSource = false;
  OfxRectI lastWindow{0, 0, 64, 48};
  std::vector<float> srcRGBA; // tight, top-down
  ImageObj* srcImage = nullptr;
  ImageObj* dstImage = nullptr;
  // See FakeHost::setSourceTimeScale. Non-zero makes the source clip a sequence:
  // the frame at time t is the base frame times (1 + sourceTimeScale * t), and
  // each time asked for keeps its own image, because a temporal plug-in holds the
  // neighbour frame and the current one at the same time.
  double sourceTimeScale = 0.0;
  std::map<double, ImageObj*> sourceFrames;
  bool refuseOtherTimes = false;
  mutable std::mutex fetchMutex;
  std::vector<FakeHost::FetchRecord> fetchLog;
  std::map<std::string, std::pair<double, double>> clipFrameRanges;
  bool projectSizeExplicit = false;
  double projectW = 64.0;
  double projectH = 48.0;
  double projectPar = 1.0;
  // The mask clip: see FakeHost::setMaskConnected. One image, shared by every
  // render and never written by the host after it is built.
  bool maskOn = false;
  MaskComponents maskKind = MaskComponents::Alpha;
  int maskInset = 0;
  ImageObj* maskImage = nullptr;

  // OpenCL device, opened by setOpenCL(); see FakeHost::setOpenCL.
  cl::DeviceInfo clInfo;
  bool clOn = false;
  OpenCLHandover handover = OpenCLHandover::Buffers;
  cl::cl_context clContext = nullptr;
  cl::cl_command_queue clQueue = nullptr;

  // CUDA device, opened by setCuda(); see FakeHost::setCuda.
  bool cudaOn = false;
  bool cudaStreamOn = false;
  void* cudaStream = nullptr;
  // Recorded after the readback copies on the host's stream and waited on before a
  // pixel is read: one event, reused, because a host that renders in a loop would
  // otherwise create one per frame.
  void* cudaWaitEvent = nullptr;
  // Frame-benchmark stage timing (FakeHost::setStageTiming): two events bracket
  // the kernel and two bracket the destination download; the samples are the
  // D2H copy duration and the host wait in the synchronisation call.
  bool stageTiming = false;
  void* stageKernelStart = nullptr;
  void* stageKernelEnd = nullptr;
  void* stageCopyStart = nullptr;
  void* stageCopyEnd = nullptr;
  std::vector<double> stageTransferMs;
  std::vector<double> stageSynchronisationMs;
  // The host-stream probe (references/cuda-streams-and-memory.md §2). streamProbeOn is set once and the
  // work is re-queued before every render, because the host's own readback drains
  // the stream after each one. The scratch buffer carries that work - no pixel is
  // read from it and none is written into the frame.
  bool streamProbeOn = false;
  bool streamProbeChecked = false;
  std::atomic<bool> streamProbeWaited{false};
  int streamProbeQueued = 0;
  int streamProbeQuery = -1;
  double streamProbeMs = 0.0;
  void* streamProbeScratch = nullptr;

  std::vector<std::string> messages;

  // Progress suite V1 and abort() state, guarded by progressMutex so a
  // FullySafe plug-in's concurrent renders cannot race the harness's counters.
  std::mutex progressMutex;
  int progressStartCalls = 0;
  int progressStarts = 0;
  int progressEnds = 0;
  bool progressActive = false;
  bool progressProtocolViolation = false;
  bool progressCancel = false;
  bool progressFailNextStart = false;
  std::string progressLabel;
  std::vector<double> progressUpdates;
  int abortPolls = 0;
  int abortAfter = 0;

  Impl();
  void reset();

  // Deletes an image and the cl_mem it carried. Every path that throws an image
  // away goes through here, so a device buffer cannot outlive its host copy.
  // Frees the per-time source frames a temporal run asked for. Every path that
  // throws the layout away goes through it, for the same reason as releaseImage.
  void releaseSourceFrames() {
    for (auto& entry : sourceFrames) releaseImage(entry.second);
    sourceFrames.clear();
  }

  void releaseImage(ImageObj*& img) {
    if (!img) return;
    releaseCudaMirror(img);
    if (img->clBuffer && clInfo.api.ReleaseMemObject) clInfo.api.ReleaseMemObject(img->clBuffer);
    img->clBuffer = nullptr;
    if (img->clImage && clInfo.api.ReleaseMemObject) clInfo.api.ReleaseMemObject(img->clImage);
    img->clImage = nullptr;
    delete img;
    img = nullptr;
  }

  ~Impl() {
    for (EffectObj* e : instances) delete e;
    for (ClipObj* c : clips) delete c;
    for (ParamObj* p : params) delete p;
    releaseImage(srcImage);
    releaseImage(dstImage);
    releaseImage(maskImage);
    releaseSourceFrames();
    if (clQueue) clInfo.api.ReleaseCommandQueue(clQueue);
    if (clContext) clInfo.api.ReleaseContext(clContext);
#if defined(OFXPLUGIN_WITH_CUDA)
    for (void* event : {stageKernelStart, stageKernelEnd, stageCopyStart, stageCopyEnd}) {
      if (event != nullptr) cudaEventDestroy(static_cast<cudaEvent_t>(event));
    }
    if (cudaStream != nullptr) cudaStreamDestroy(static_cast<cudaStream_t>(cudaStream));
#endif
  }
};

namespace {

Impl* g = nullptr;

// The effect a call belongs to when it arrives from a render worker; see
// renderConcurrently(). Empty on the host thread, where Impl::current decides.
thread_local EffectObj* tlsEffect = nullptr;
struct ThreadImages {
  ImageObj* src = nullptr;
  ImageObj* dst = nullptr;
};
thread_local ThreadImages tlsImages;

/// Whether the last OpenCL render on *this* thread wrote the destination.
///
/// It used to live in Impl, which every worker of renderConcurrently() shares:
/// two renders then wrote the same byte, and ThreadSanitizer reported it as a
/// data race in FakeHost::render (fake_host.cpp:1990, linux.yml's
/// thread-sanitizer job, 2026-12-03) - and before TSan said so, worker A could
/// read worker B's answer through openclDestinationWritten(). The destination a
/// concurrent render writes is tlsImages.dst, so the flag that names it is per
/// thread for the same reason.
thread_local bool tlsClDstWritten = false;

/// The render time of the action a worker is running; clipGetImage consults it
/// for the refusal policy and the fetch log. Thread-local so a concurrent render
/// never sees another worker's time.
thread_local bool tlsInRender = false;
thread_local double tlsRenderTime = 0.0;

struct RenderTimeScope {
  double previousTime = 0.0;
  bool previousInRender = false;
  RenderTimeScope(double time, bool active) {
    previousTime = tlsRenderTime;
    previousInRender = tlsInRender;
    tlsRenderTime = time;
    tlsInRender = active;
  }
  ~RenderTimeScope() {
    tlsRenderTime = previousTime;
    tlsInRender = previousInRender;
  }
};

#if defined(OFXPLUGIN_WITH_CUDA)
/// Creates the four stage-timing events once; false leaves stage timing off.
bool ensureStageEvents(Impl* impl) {
  if (impl->stageKernelStart != nullptr && impl->stageKernelEnd != nullptr &&
      impl->stageCopyStart != nullptr && impl->stageCopyEnd != nullptr) {
    return true;
  }
  cudaEvent_t events[4] = {nullptr, nullptr, nullptr, nullptr};
  for (int i = 0; i < 4; ++i) {
    if (cudaEventCreate(&events[i]) != cudaSuccess) {
      for (int j = 0; j < i; ++j) cudaEventDestroy(events[j]);
      return false;
    }
  }
  impl->stageKernelStart = events[0];
  impl->stageKernelEnd = events[1];
  impl->stageCopyStart = events[2];
  impl->stageCopyEnd = events[3];
  return true;
}

void destroyStageEvents(Impl* impl) {
  void* events[4] = {impl->stageKernelStart, impl->stageKernelEnd, impl->stageCopyStart,
                     impl->stageCopyEnd};
  for (void* event : events) {
    if (event != nullptr) cudaEventDestroy(static_cast<cudaEvent_t>(event));
  }
  impl->stageKernelStart = nullptr;
  impl->stageKernelEnd = nullptr;
  impl->stageCopyStart = nullptr;
  impl->stageCopyEnd = nullptr;
}
#endif

/// Frees every device mirror the harness still holds, host storage untouched.
///
/// Called before the plug-in's module is unmapped, not at process exit: a plug-in
/// that links its own copy of the CUDA runtime takes its context down with the
/// DLL, and the host's cudaFree after that is an access violation in the host -
/// measured, a segfault after the last check of an otherwise green run. The order
/// is also the honest one: a host hands its buffers back before it unloads the
/// plug-in, and the pixel checks that follow read host memory either way.
void releaseDeviceMirrors(Impl* impl) {
  if (!impl) return;
#if defined(OFXPLUGIN_WITH_CUDA)
  impl->stageTiming = false;
  destroyStageEvents(impl);
  // The stream is the host's too, and cudaStreamDestroy after the module unloaded
  // crashes for the same reason the frees did (measured: every check green, then
  // a segfault, in the run that passed --cuda-stream). Synchronise first: the
  // plug-in may have left work queued on it.
  if (impl->cudaWaitEvent != nullptr) {
    cudaEventDestroy(static_cast<cudaEvent_t>(impl->cudaWaitEvent));
    impl->cudaWaitEvent = nullptr;
  }
  if (impl->cudaStream != nullptr) {
    cudaStreamSynchronize(static_cast<cudaStream_t>(impl->cudaStream));
    cudaStreamDestroy(static_cast<cudaStream_t>(impl->cudaStream));
    impl->cudaStream = nullptr;
  }
  if (impl->streamProbeScratch != nullptr) {
    cudaFree(impl->streamProbeScratch);
    impl->streamProbeScratch = nullptr;
  }
  impl->streamProbeOn = false;
#endif
  releaseCudaMirror(impl->srcImage);
  releaseCudaMirror(impl->dstImage);
  releaseCudaMirror(impl->maskImage);
  for (auto& entry : impl->sourceFrames) releaseCudaMirror(entry.second);
  releaseCudaMirror(tlsImages.src);
  releaseCudaMirror(tlsImages.dst);
}

// messageFn() can be called from any render thread; the vector behind it is
// shared host state, so it gets a lock even though nothing else here needs one.
std::mutex gMessageMutex;

// ---------------------------------------------------------------- property set

PropSet* ps(OfxPropertySetHandle h) { return reinterpret_cast<PropSet*>(h); }
PropSet* ps(OfxParamHandle h) { return reinterpret_cast<PropSet*>(h); }
PropSet* ps(OfxImageClipHandle h) { return reinterpret_cast<PropSet*>(h); }
PropSet* ps(OfxParamSetHandle h) { return reinterpret_cast<PropSet*>(h); }

template <typename T>
OfxPropertySetHandle handleOf(T* p) {
  return reinterpret_cast<OfxPropertySetHandle>(p);
}

std::vector<Value>* slot(PropSet* s, const char* name, int index) {
  if (!s || !name || index < 0) return nullptr;
  std::vector<Value>& vec = s->props[name];
  if (static_cast<int>(vec.size()) <= index) vec.resize(index + 1);
  return &vec;
}

const Value* slotConst(PropSet* s, const char* name, int index) {
  if (!s || !name || index < 0) return nullptr;
  auto it = s->props.find(name);
  if (it == s->props.end() || static_cast<int>(it->second.size()) <= index) return nullptr;
  return &it->second[index];
}

OfxStatus setString(PropSet* s, const char* n, int i, const char* v) {
  if (propertyIsRejected(n)) return kOfxStatErrUnknown;
  std::vector<Value>* vec = slot(s, n, i);
  if (!vec) return kOfxStatErrBadHandle;
  Value& val = (*vec)[i];
  val.kind = kString;
  val.s = v ? v : "";
  return kOfxStatOK;
}
OfxStatus setInt(PropSet* s, const char* n, int i, int v) {
  std::vector<Value>* vec = slot(s, n, i);
  if (!vec) return kOfxStatErrBadHandle;
  Value& val = (*vec)[i];
  val.kind = kInt;
  val.i = v;
  return kOfxStatOK;
}
OfxStatus setDouble(PropSet* s, const char* n, int i, double v) {
  std::vector<Value>* vec = slot(s, n, i);
  if (!vec) return kOfxStatErrBadHandle;
  Value& val = (*vec)[i];
  val.kind = kDouble;
  val.d = v;
  return kOfxStatOK;
}
OfxStatus setPointer(PropSet* s, const char* n, int i, void* v) {
  std::vector<Value>* vec = slot(s, n, i);
  if (!vec) return kOfxStatErrBadHandle;
  Value& val = (*vec)[i];
  val.kind = kPointer;
  val.p = v;
  return kOfxStatOK;
}

// Missing properties read as zero/empty rather than failing. A conformant host
// returns kOfxStatErrUnknown; the Support library's wrappers then either throw
// or substitute a default depending on the call site, which turns a harness
// omission into an exception from three frames away. Zero is easier to debug,
// and the harness never depends on a property it did not set.
OfxStatus getString(PropSet* s, const char* n, int i, char** v) {
  const Value* val = slotConst(s, n, i);
  static char empty[] = "";
  if (!v) return kOfxStatErrBadHandle;
  *v = (val && val->kind == kString) ? const_cast<char*>(val->s.c_str()) : empty;
  return kOfxStatOK;
}
OfxStatus getInt(PropSet* s, const char* n, int i, int* v) {
  const Value* val = slotConst(s, n, i);
  if (!v) return kOfxStatErrBadHandle;
  *v = (val && val->kind == kInt) ? val->i : 0;
  return kOfxStatOK;
}
OfxStatus getDouble(PropSet* s, const char* n, int i, double* v) {
  const Value* val = slotConst(s, n, i);
  if (!v) return kOfxStatErrBadHandle;
  *v = (val && val->kind == kDouble) ? val->d : 0.0;
  return kOfxStatOK;
}
OfxStatus getPointer(PropSet* s, const char* n, int i, void** v) {
  const Value* val = slotConst(s, n, i);
  if (!v) return kOfxStatErrBadHandle;
  *v = (val && val->kind == kPointer) ? val->p : nullptr;
  return kOfxStatOK;
}

// ------------------------------------------------------------------ the suites

OfxStatus propSetPointerFn(OfxPropertySetHandle h, const char* n, int i, void* v) {
  return setPointer(ps(h), n, i, v);
}
OfxStatus propSetStringFn(OfxPropertySetHandle h, const char* n, int i, const char* v) {
  return setString(ps(h), n, i, v);
}
OfxStatus propSetDoubleFn(OfxPropertySetHandle h, const char* n, int i, double v) {
  return setDouble(ps(h), n, i, v);
}
OfxStatus propSetIntFn(OfxPropertySetHandle h, const char* n, int i, int v) {
  return setInt(ps(h), n, i, v);
}
OfxStatus propSetPointerNFn(OfxPropertySetHandle h, const char* n, int count, void* const* v) {
  for (int i = 0; i < count; ++i) setPointer(ps(h), n, i, v[i]);
  return kOfxStatOK;
}
OfxStatus propSetStringNFn(OfxPropertySetHandle h, const char* n, int count, const char* const* v) {
  for (int i = 0; i < count; ++i) setString(ps(h), n, i, v[i]);
  return kOfxStatOK;
}
OfxStatus propSetDoubleNFn(OfxPropertySetHandle h, const char* n, int count, const double* v) {
  for (int i = 0; i < count; ++i) setDouble(ps(h), n, i, v[i]);
  return kOfxStatOK;
}
OfxStatus propSetIntNFn(OfxPropertySetHandle h, const char* n, int count, const int* v) {
  for (int i = 0; i < count; ++i) setInt(ps(h), n, i, v[i]);
  return kOfxStatOK;
}
OfxStatus propGetPointerFn(OfxPropertySetHandle h, const char* n, int i, void** v) {
  return getPointer(ps(h), n, i, v);
}
OfxStatus propGetStringFn(OfxPropertySetHandle h, const char* n, int i, char** v) {
  return getString(ps(h), n, i, v);
}
OfxStatus propGetDoubleFn(OfxPropertySetHandle h, const char* n, int i, double* v) {
  return getDouble(ps(h), n, i, v);
}
OfxStatus propGetIntFn(OfxPropertySetHandle h, const char* n, int i, int* v) {
  return getInt(ps(h), n, i, v);
}
OfxStatus propGetPointerNFn(OfxPropertySetHandle h, const char* n, int count, void** v) {
  for (int i = 0; i < count; ++i) getPointer(ps(h), n, i, &v[i]);
  return kOfxStatOK;
}
OfxStatus propGetStringNFn(OfxPropertySetHandle h, const char* n, int count, char** v) {
  for (int i = 0; i < count; ++i) getString(ps(h), n, i, &v[i]);
  return kOfxStatOK;
}
OfxStatus propGetDoubleNFn(OfxPropertySetHandle h, const char* n, int count, double* v) {
  for (int i = 0; i < count; ++i) getDouble(ps(h), n, i, &v[i]);
  return kOfxStatOK;
}
OfxStatus propGetIntNFn(OfxPropertySetHandle h, const char* n, int count, int* v) {
  for (int i = 0; i < count; ++i) getInt(ps(h), n, i, &v[i]);
  return kOfxStatOK;
}
OfxStatus propResetFn(OfxPropertySetHandle h, const char* n) {
  PropSet* s = ps(h);
  if (!s || !n) return kOfxStatErrBadHandle;
  s->props.erase(n);
  return kOfxStatOK;
}
OfxStatus propGetDimensionFn(OfxPropertySetHandle h, const char* n, int* count) {
  PropSet* s = ps(h);
  if (!s || !n || !count) return kOfxStatErrBadHandle;
  auto it = s->props.find(n);
  *count = (it == s->props.end()) ? 0 : static_cast<int>(it->second.size());
  return kOfxStatOK;
}

// ------------------------------------------------------------------ parameters

EffectObj* effectOf(OfxPropertySetHandle h) {
  if (!h) return nullptr;
  PropSet* s = ps(h);
  return (s->ownerKind == kEffect) ? static_cast<EffectObj*>(s->owner) : nullptr;
}

// Descriptor-level parameters are templates; an instance gets its own copy the
// first time it asks for the handle, with the same defaults and an unset value.
ParamObj* ensureParam(EffectObj* effect, const std::string& name) {
  if (!effect) return nullptr;
  auto it = effect->params.find(name);
  if (it != effect->params.end()) return it->second;
  auto tmpl = g->pluginDesc.params.find(name);
  if (tmpl == g->pluginDesc.params.end()) return nullptr;
  ParamObj* copy = new ParamObj(*tmpl->second);
  copy->props.owner = copy; // the copy must not point at the template
  copy->props.ownerKind = kParam;
  copy->isSet = false;
  g->params.push_back(copy);
  effect->params[name] = copy;
  return copy;
}

ParamObj* paramOf(OfxParamHandle p) {
  if (!p) return nullptr;
  PropSet* s = ps(p);
  return (s->ownerKind == kParam) ? static_cast<ParamObj*>(s->owner) : nullptr;
}

double paramDouble(ParamObj* p) {
  if (p->isSet) return p->d;
  const Value* def = slotConst(&p->props, kOfxParamPropDefault, 0);
  return (def && def->kind == kDouble) ? def->d : 0.0;
}

// The value a parameter has at `time`. An unanimated parameter is its current
// value at every time (the behaviour the whole suite was written against); an
// animated one is linear between its keys and held at the ends. This is the
// expression paramGetValueAtTimeFn answers with, so a plug-in that reads at a
// time gets the same number the key suite reports.
double paramDoubleAt(ParamObj* p, double time) {
  if (p->keys.empty()) return paramDouble(p);
  const std::vector<std::pair<double, double>>& keys = p->keys;
  if (time <= keys.front().first) return keys.front().second;
  if (time >= keys.back().first) return keys.back().second;
  for (size_t i = 1; i < keys.size(); ++i) {
    if (time > keys[i].first) continue;
    const double span = keys[i].first - keys[i - 1].first;
    if (!(span > 0.0)) return keys[i].second;
    const double u = (time - keys[i - 1].first) / span;
    return keys[i - 1].second + u * (keys[i].second - keys[i - 1].second);
  }
  return keys.back().second;
}
int paramInt(ParamObj* p) {
  if (p->isSet) return p->i;
  const Value* def = slotConst(&p->props, kOfxParamPropDefault, 0);
  return (def && def->kind == kInt) ? def->i : 0;
}
std::string paramString(ParamObj* p) {
  if (p->isSet) return p->s;
  const Value* def = slotConst(&p->props, kOfxParamPropDefault, 0);
  return (def && def->kind == kString) ? def->s : std::string();
}

// Colour components: the value once set, otherwise the descriptor's default
// slots (kOfxParamPropDefault is dimension 3 for RGB and 4 for RGBA).
void paramColor(ParamObj* p, double* out, int count) {
  for (int c = 0; c < count; ++c) {
    if (p->isSet) {
      out[c] = p->color[c];
    } else {
      const Value* def = slotConst(&p->props, kOfxParamPropDefault, c);
      out[c] = (def && def->kind == kDouble) ? def->d : 0.0;
    }
  }
}

bool isType(const ParamObj* p, const char* t) { return p->type == t; }

// A host that silently refuses a parameter type makes the harness blame the
// plug-in: the failing action is render and nothing names the parameter. Say
// which parameter and type, and put it in messages() so a test can assert it.
void reportUnsupportedParam(const ParamObj* p, const char* action) {
  char line[512];
  std::snprintf(line, sizeof(line), "fake host: %s of parameter '%s' (%s) is not modelled",
                action, p->name.c_str(), p->type.c_str());
  std::fprintf(stderr, "%s\n", line);
  std::lock_guard<std::mutex> lock(gMessageMutex);
  g->messages.push_back(std::string("[host] ") + line);
}

OfxStatus paramDefineFn(OfxParamSetHandle paramSet, const char* paramType, const char* name,
                        OfxPropertySetHandle* propertySet) {
  if (!paramType || !name || !propertySet) return kOfxStatErrBadHandle;
  EffectObj* effect = effectOf(reinterpret_cast<OfxPropertySetHandle>(paramSet));
  if (!effect) return kOfxStatErrBadHandle;
  ParamObj* p = new ParamObj();
  p->name = name;
  p->type = paramType;
  p->props.owner = p;
  p->props.ownerKind = kParam;
  setString(&p->props, kOfxParamPropType, 0, paramType);
  setString(&p->props, kOfxPropName, 0, name);
  setString(&p->props, kOfxPropLabel, 0, name);
  g->params.push_back(p);
  effect->params[name] = p;
  *propertySet = handleOf(&p->props);
  return kOfxStatOK;
}

OfxStatus paramGetHandleFn(OfxParamSetHandle paramSet, const char* name, OfxParamHandle* param,
                           OfxPropertySetHandle* propertySet) {
  if (!name) return kOfxStatErrBadHandle;
  EffectObj* effect = effectOf(reinterpret_cast<OfxPropertySetHandle>(paramSet));
  ParamObj* p = ensureParam(effect, name);
  if (!p) return kOfxStatErrBadHandle;
  if (param) *param = reinterpret_cast<OfxParamHandle>(&p->props);
  if (propertySet) *propertySet = handleOf(&p->props);
  return kOfxStatOK;
}

OfxStatus paramSetGetPropertySetFn(OfxParamSetHandle paramSet, OfxPropertySetHandle* prop) {
  if (!paramSet || !prop) return kOfxStatErrBadHandle;
  *prop = handleOf(ps(paramSet));
  return kOfxStatOK;
}

OfxStatus paramGetPropertySetFn(OfxParamHandle param, OfxPropertySetHandle* prop) {
  if (!param || !prop) return kOfxStatErrBadHandle;
  *prop = handleOf(ps(param));
  return kOfxStatOK;
}

OfxStatus paramGetValueFn(OfxParamHandle param, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  va_list ap;
  va_start(ap, param);
  OfxStatus st = kOfxStatErrUnsupported;
  if (isType(p, kOfxParamTypeDouble)) {
    *va_arg(ap, double*) = paramDouble(p);
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeInteger) || isType(p, kOfxParamTypeBoolean) ||
             isType(p, kOfxParamTypeChoice)) {
    *va_arg(ap, int*) = paramInt(p);
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeString)) {
    thread_local std::string s; // render workers read string parameters too
    s = paramString(p);
    *va_arg(ap, char**) = const_cast<char*>(s.c_str());
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGB)) {
    double c[3];
    paramColor(p, c, 3);
    for (double v : c) *va_arg(ap, double*) = v;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGBA)) {
    double c[4];
    paramColor(p, c, 4);
    for (double v : c) *va_arg(ap, double*) = v;
    st = kOfxStatOK;
  }
  va_end(ap);
  if (st != kOfxStatOK) reportUnsupportedParam(p, "read");
  return st;
}

OfxStatus paramGetValueAtTimeFn(OfxParamHandle param, OfxTime time, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  va_list ap;
  va_start(ap, time);
  OfxStatus st = kOfxStatErrUnsupported;
  if (isType(p, kOfxParamTypeDouble)) {
    // The one line references/testing-layers.md §11 was about: the time decides the answer for a keyed
    // parameter, and an unanimated one still reads as itself at every frame.
    *va_arg(ap, double*) = paramDoubleAt(p, time);
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeInteger) || isType(p, kOfxParamTypeBoolean) ||
             isType(p, kOfxParamTypeChoice)) {
    *va_arg(ap, int*) = paramInt(p);
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeString)) {
    thread_local std::string s; // render workers read string parameters too
    s = paramString(p);
    *va_arg(ap, char**) = const_cast<char*>(s.c_str());
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGB)) {
    double c[3];
    paramColor(p, c, 3);
    for (double v : c) *va_arg(ap, double*) = v;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGBA)) {
    double c[4];
    paramColor(p, c, 4);
    for (double v : c) *va_arg(ap, double*) = v;
    st = kOfxStatOK;
  }
  va_end(ap);
  if (st != kOfxStatOK) reportUnsupportedParam(p, "read at time");
  return st;
}

OfxStatus paramGetDerivativeFn(OfxParamHandle param, OfxTime time, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  (void)time;
  va_list ap;
  va_start(ap, time);
  if (isType(p, kOfxParamTypeDouble)) {
    *va_arg(ap, double*) = 0.0;
  } else if (isType(p, kOfxParamTypeInteger)) {
    *va_arg(ap, int*) = 0;
  }
  va_end(ap);
  return kOfxStatOK;
}

OfxStatus paramGetIntegralFn(OfxParamHandle param, OfxTime time1, OfxTime time2, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  (void)time1;
  (void)time2;
  va_list ap;
  va_start(ap, time2);
  if (isType(p, kOfxParamTypeDouble)) {
    *va_arg(ap, double*) = 0.0;
  } else if (isType(p, kOfxParamTypeInteger)) {
    *va_arg(ap, int*) = 0;
  }
  va_end(ap);
  return kOfxStatOK;
}

OfxStatus paramSetValueFn(OfxParamHandle param, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  va_list ap;
  va_start(ap, param);
  OfxStatus st = kOfxStatErrUnsupported;
  // OFX passes scalars by value: Support calls paramSetValue(handle, v) with
  // the double/int itself, and only strings as a pointer. Reading a `double*`
  // here interprets the value's bits as an address and crashes on the first
  // write a plug-in makes (1.0 is 0x3FF0000000000000).
  if (isType(p, kOfxParamTypeDouble)) {
    p->d = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeInteger) || isType(p, kOfxParamTypeBoolean) ||
             isType(p, kOfxParamTypeChoice)) {
    p->i = va_arg(ap, int);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeString)) {
    const char* v = va_arg(ap, const char*);
    p->s = v ? v : "";
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGB)) {
    // Support passes colour components by value, not by pointer.
    for (int c = 0; c < 3; ++c) p->color[c] = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGBA)) {
    for (int c = 0; c < 4; ++c) p->color[c] = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  }
  va_end(ap);
  if (st != kOfxStatOK) reportUnsupportedParam(p, "write");
  return st;
}

OfxStatus paramSetValueAtTimeFn(OfxParamHandle param, OfxTime time, ...) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  (void)time;
  va_list ap;
  va_start(ap, time);
  OfxStatus st = kOfxStatErrUnsupported;
  // Scalars by value, as in paramSetValueFn above; RGB/RGBA components are
  // scalars too.
  if (isType(p, kOfxParamTypeDouble)) {
    p->d = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeInteger) || isType(p, kOfxParamTypeBoolean) ||
             isType(p, kOfxParamTypeChoice)) {
    p->i = va_arg(ap, int);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeString)) {
    const char* v = va_arg(ap, const char*);
    p->s = v ? v : "";
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGB)) {
    for (int c = 0; c < 3; ++c) p->color[c] = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  } else if (isType(p, kOfxParamTypeRGBA)) {
    for (int c = 0; c < 4; ++c) p->color[c] = va_arg(ap, double);
    p->isSet = true;
    st = kOfxStatOK;
  }
  va_end(ap);
  if (st != kOfxStatOK) reportUnsupportedParam(p, "write at time");
  return st;
}

OfxStatus paramGetNumKeysFn(OfxParamHandle param, unsigned int* n) {
  ParamObj* p = paramOf(param);
  if (!p || !n) return kOfxStatErrBadHandle;
  *n = static_cast<unsigned int>(p->keys.size());
  return kOfxStatOK;
}
OfxStatus paramGetKeyTimeFn(OfxParamHandle param, unsigned int nth, OfxTime* time) {
  ParamObj* p = paramOf(param);
  if (!p || !time) return kOfxStatErrBadHandle;
  if (nth >= p->keys.size()) return kOfxStatErrBadIndex;
  *time = p->keys[nth].first;
  return kOfxStatOK;
}
// direction 0 asks for the key exactly at `time`, negative for the last key
// before it and positive for the first one after it, as ofxParam.h defines.
OfxStatus paramGetKeyIndexFn(OfxParamHandle param, OfxTime time, int direction, int* index) {
  ParamObj* p = paramOf(param);
  if (!p || !index) return kOfxStatErrBadHandle;
  int found = -1;
  for (size_t i = 0; i < p->keys.size(); ++i) {
    if (direction == 0 && p->keys[i].first == time) {
      *index = static_cast<int>(i);
      return kOfxStatOK;
    }
    if (direction < 0 && p->keys[i].first < time) found = static_cast<int>(i);
    if (direction > 0 && p->keys[i].first > time) {
      found = static_cast<int>(i);
      break;
    }
  }
  if (found < 0) return kOfxStatErrBadIndex;
  *index = found;
  return kOfxStatOK;
}
// Deletion answers for the curve paramGetNumKeys now reports: a host that said
// OK before removing anything would make "no keys left" a claim a plug-in could
// not check, which is the same lie the read-at-time call had before references/testing-layers.md §11.
OfxStatus paramDeleteKeyFn(OfxParamHandle param, OfxTime time) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  for (std::vector<std::pair<double, double>>::iterator it = p->keys.begin();
       it != p->keys.end(); ++it) {
    if (it->first == time) {
      p->keys.erase(it);
      return kOfxStatOK;
    }
  }
  return kOfxStatErrBadIndex;
}
OfxStatus paramDeleteAllKeysFn(OfxParamHandle param) {
  ParamObj* p = paramOf(param);
  if (!p) return kOfxStatErrBadHandle;
  p->keys.clear();
  return kOfxStatOK;
}
OfxStatus paramCopyFn(OfxParamHandle, OfxParamHandle, OfxTime, const OfxRangeD*) { return kOfxStatOK; }
OfxStatus paramEditBeginFn(OfxParamSetHandle, const char*) { return kOfxStatOK; }
OfxStatus paramEditEndFn(OfxParamSetHandle) { return kOfxStatOK; }

// --------------------------------------------------------------- image effect

ClipObj* clipOf(OfxImageClipHandle c) {
  if (!c) return nullptr;
  PropSet* s = ps(c);
  return (s->ownerKind == kClip) ? static_cast<ClipObj*>(s->owner) : nullptr;
}

// Carries `img`'s allocation on a cl_mem the plug-in will be handed.
//
// COPY_HOST_PTR, not USE_HOST_PTR: the harness keeps reading its own vector for
// every pixel check, and a device mapping the same memory would make a plug-in's
// write visible without a readback - which is exactly the evidence
// openclDestinationWritten() needs to be separate.
//
// The destination is seeded with a byte pattern the plug-in would have to
// overwrite: a gain of 0 leaves 0x7f000000-ish floats, so "the buffer still
// holds the seed" means nobody wrote through the device.
/// Creates the image2d_t the Images handover needs and fills it from the host's
/// own copy: the source with the frame's row pitch, the destination with the
/// seed pattern so a write is observable. There is no pitch in an image, which
/// is exactly the difference this handover tests - the plug-in cannot step a
/// pointer here, it has to use image coordinates.
void attachClImage(ImageObj* img, bool seed)
{
  if (img->clImage) {
    g->clInfo.api.ReleaseMemObject(img->clImage);
    img->clImage = nullptr;
  }
  if (!g->clOn || g->handover != OpenCLHandover::Images || !g->clInfo.imageSupport) return;
  if (img->depth != ImageDepth::Float || img->w <= 0 || img->h <= 0) return;

  cl::cl_image_format format{cl::CL_RGBA, cl::CL_FLOAT};
  cl::cl_int err = cl::CL_SUCCESS;
  img->clImage = g->clInfo.api.CreateImage2D(g->clContext, cl::CL_MEM_READ_WRITE, &format,
                                             static_cast<std::size_t>(img->w),
                                             static_cast<std::size_t>(img->h), 0, nullptr, &err);
  if (err != cl::CL_SUCCESS || img->clImage == nullptr) {
    img->clImage = nullptr;
    return;
  }
  const std::size_t origin[3] = {0, 0, 0};
  const std::size_t region[3] = {static_cast<std::size_t>(img->w),
                                 static_cast<std::size_t>(img->h), 1};
  if (seed) {
    std::vector<unsigned char> pattern(static_cast<std::size_t>(img->w) * img->h * 16, 0x7f);
    g->clInfo.api.EnqueueWriteImage(g->clQueue, img->clImage, cl::CL_TRUE, origin, region, 0, 0,
                                    pattern.data(), 0, nullptr, nullptr);
  } else {
    // An image has no row pitch: copy the logical rows through readData/readPitch,
    // which already accounts for ImageOrigin and a negative pitch, into a tight
    // block in image row order. Passing rowBytes directly broke both.
    const std::size_t width = static_cast<std::size_t>(img->w);
    const std::size_t height = static_cast<std::size_t>(img->h);
    const std::size_t pixelBytes = width * 16;
    std::vector<unsigned char> tight(pixelBytes * height, 0);
    for (std::size_t y = 0; y < height; ++y) {
      std::memcpy(tight.data() + y * pixelBytes,
                  img->readData + static_cast<long long>(y) * img->readPitch, pixelBytes);
    }
    g->clInfo.api.EnqueueWriteImage(g->clQueue, img->clImage, cl::CL_TRUE, origin, region, 0, 0,
                                    tight.data(), 0, nullptr, nullptr);
  }
}

void attachClBuffer(ImageObj* img, bool seed)
{
  if (img->clBuffer) {
    g->clInfo.api.ReleaseMemObject(img->clBuffer);
    img->clBuffer = nullptr;
  }
  if (!g->clOn || img->depth != ImageDepth::Float || img->allocBytes <= 0) return;
  if (g->handover == OpenCLHandover::Images) {
    attachClImage(img, seed);
    return;
  }
  cl::cl_int err = cl::CL_SUCCESS;
  img->clBuffer = g->clInfo.api.CreateBuffer(
      g->clContext, cl::CL_MEM_READ_WRITE | cl::CL_MEM_COPY_HOST_PTR,
      static_cast<std::size_t>(img->allocBytes), pixelStorage(img), &err);
  if (err != cl::CL_SUCCESS) {
    img->clBuffer = nullptr;
    return;
  }
  if (!seed) return;
  std::vector<unsigned char> pattern(static_cast<std::size_t>(img->allocBytes), 0x7f);
  g->clInfo.api.EnqueueWriteBuffer(g->clQueue, img->clBuffer, cl::CL_TRUE, 0,
                                   pattern.size(), pattern.data(), 0, nullptr, nullptr);
}

// Fills `img` from the frame's pixels inside `rect` (frame coordinates) and
// publishes exactly that rect as the bounds. The full frame is the ordinary
// case; the render window is what a host that ignores the declared region
// hands over.
// `colourScale` multiplies the three colour channels and leaves alpha alone: it
// is how the host builds the frame at another time (see FakeHost::setSourceTimeScale),
// through the same depth, pitch and origin code as the frame at the current one.
void buildSourceImage(ImageObj* img, const OfxRectI& rect, float colourScale = 1.0f) {
  // New host storage below: the old mirror mirrors bytes nobody will read again.
  releaseCudaMirror(img);
  const int x0 = rect.x1;
  const int y0 = rect.y1;
  img->w = rect.x2 - rect.x1;
  img->h = rect.y2 - rect.y1;
  img->boundsInset = g->srcInset;
  img->originX = x0;
  img->originY = y0;
  img->depth = g->depth;
  img->bpp = bytesPerPixel(img->depth);
  const int pitchPixels = g->padded ? img->w + kPadPixels : img->w;
  const long long bytesPerRow = static_cast<long long>(pitchPixels) * img->bpp;
  const bool negative = g->negativePitch;
  // Image row y sits at memory row (h-1-y) when exactly one of the two axes -
  // where the pointer starts and which way the stride runs - is "from the end".
  const bool reversed = (g->origin == ImageOrigin::Top) != negative;
  char* base = allocatePixels(img, static_cast<long long>(pitchPixels) * img->h * img->bpp);
  const long long unit = img->bpp / 4;
  for (int y = 0; y < img->h; ++y) {
    const int memRow = reversed ? (img->h - 1 - y) : y;
    char* row = base + static_cast<long long>(memRow) * bytesPerRow;
    const size_t framePixel = (static_cast<size_t>(y0 + y) * g->imgW + static_cast<size_t>(x0));
    for (int x = 0; x < img->w; ++x) {
      for (int c = 0; c < 4; ++c) {
        const float value = g->srcRGBA[(framePixel + static_cast<size_t>(x)) * 4 + c];
        encodeComponent(row + static_cast<long long>(x) * img->bpp + c * unit, img->depth,
                        c < 3 ? value * colourScale : value);
      }
    }
    // Poison the padding so a plug-in that steps by width instead of rowBytes
    // shows up as a mismatch rather than passing on coincidentally-equal values.
    for (int x = img->w; x < pitchPixels; ++x) {
      for (int c = 0; c < 4; ++c) {
        encodeComponent(row + static_cast<long long>(x) * img->bpp + c * unit, img->depth,
                        -12345.0f);
      }
    }
  }
  // Read-back walks image rows, not the way the plug-in's pointer happens to.
  const int readRow = reversed ? (img->h - 1) : 0;
  img->readData = base + static_cast<long long>(readRow) * bytesPerRow;
  img->readPitch = bytesPerRow * (reversed ? -1 : 1);
  // The pointer a plug-in sees: its row follows the pitch sign only, so the Top
  // origin hands out the last row while bounds still starts at y1.
  const int dataRow = negative ? (img->h - 1) : 0;
  img->data = base + static_cast<long long>(dataRow) * bytesPerRow;
  img->rowBytes = negative ? -bytesPerRow : bytesPerRow;
  img->allocBytes = static_cast<long long>(pitchPixels) * img->h * img->bpp;
  attachClBuffer(img, /*seed=*/false);
}

void buildDstImage(ImageObj* img) {
  releaseCudaMirror(img);
  img->w = g->imgW;
  img->h = g->imgH;
  img->depth = g->byteDst ? ImageDepth::Byte : g->depth;
  img->bpp = bytesPerPixel(img->depth);
  img->boundsInset = g->dstInset;
  img->originX = 0;
  img->originY = 0;
  const int inset = img->boundsInset;
  // An inset destination is smaller than the window a test asks for, and a
  // plug-in that ignores the inset addresses before the declared region. Give
  // the buffer that margin on every side, so that write stays inside the
  // allocation: the check is "was anything written outside the bounds", which a
  // readback can see, and not "did the heap survive", which needs a sanitizer
  // and a coin flip.
  const int rows = img->h + 2 * inset;
  const int pitchPixels = img->w + 2 * inset + (g->padded ? kPadPixels : 0);
  const long long bytesPerRow = static_cast<long long>(pitchPixels) * img->bpp;
  const bool negative = g->negativePitch;
  const bool reversed = (g->origin == ImageOrigin::Top) != negative;
  // The pixels get 0xa5 either side, inside the same allocation so that a write
  // past the first or last row lands in the canary instead of in another object.
  // On Windows there is no AddressSanitizer to catch it, and every ordinary
  // check reads inside the buffer, so without these bytes the one-row-past
  // mistake is silent on the platform whose suites run last.
  //
  // A run is at least one whole row wide, not just 64 bytes: the fault this
  // guards against writes a row, and 64 bytes of canary followed by free heap
  // would corrupt the allocator before the check could name it. The first 64
  // bytes of each run are the ones compared, so the report still points at the
  // byte a write stepped on.
  const long long pixelBytes = static_cast<long long>(pitchPixels) * rows * img->bpp;
  const long long runBytes = bytesPerRow > kCanaryBytes ? bytesPerRow : kCanaryBytes;
  char* block = allocatePixels(img, runBytes + pixelBytes + runBytes);
  std::memset(block, kCanaryByte, static_cast<size_t>(runBytes));
  std::memset(block + runBytes + pixelBytes, kCanaryByte, static_cast<size_t>(runBytes));
  img->guardOffset = runBytes;
  char* base = block + runBytes;
  const int dataRow = negative ? (rows - 1) : 0;
  img->data = base + static_cast<size_t>(dataRow) * bytesPerRow;
  img->rowBytes = negative ? -bytesPerRow : bytesPerRow;
  // Read-back starts on the same memory row it always did, moved inwards by the
  // margin: the declared region occupies rows [inset, inset + h), so the row that
  // holds image row 0 is `inset + readRow` from the base pointer.
  const int readRow = reversed ? (img->h - 1) : 0;
  img->readData = base + static_cast<long long>(readRow + inset) * bytesPerRow;
  img->readPitch = bytesPerRow * (reversed ? -1 : 1);
  img->allocBytes = pixelBytes;
  attachClBuffer(img, /*seed=*/true);
  assertCanary(img, "the allocation itself");
}

// The mask's value at a frame pixel. Three values, all exact in binary16 and
// binary32, and none of them 0: a 0 in the composed frame can only mean "outside
// the mask's bounds", which is the rule the harness asserts
// (references/generators.md section 2). The row term makes a row mixed up with
// its neighbour visible, exactly as the source's colour pattern does.
float maskValue(int x, int y) {
  return 0.25f * static_cast<float>(1 + (x + 3 * y) % 3);
}

// The mask image: its own components, its own pitch, its own bounds.
//
// An Alpha mask carries one float per pixel. An RGBA mask carries four, with the
// mask value in the alpha channel and three markers elsewhere, so a plug-in that
// reads the first channel instead of the alpha one composes a constant 0.125 and
// the check names it. The pitch is padded like every other image here, so the
// mask's row stride is not the output's (`4` or `16` bytes a pixel against 16),
// and a plug-in that steps with the output's stride reads the wrong row.
void buildMaskImage(ImageObj* img) {
  releaseCudaMirror(img);
  const int inset = g->maskInset;
  const int w = g->imgW - 2 * inset;
  const int h = g->imgH - 2 * inset;
  img->w = w > 0 ? w : 0;
  img->h = h > 0 ? h : 0;
  img->boundsInset = 0;
  img->originX = inset;
  img->originY = inset;
  img->depth = ImageDepth::Float;
  img->componentKind = g->maskKind == MaskComponents::Alpha ? kOfxImageComponentAlpha
                      : g->maskKind == MaskComponents::Rgba ? kOfxImageComponentRGBA
                                                            : kOfxImageComponentRGB;
  const int channels = g->maskKind == MaskComponents::Alpha ? 1
                       : g->maskKind == MaskComponents::Rgba ? 4
                                                            : 3;
  img->bpp = 4 * channels;
  if (img->w <= 0 || img->h <= 0) {
    img->data = nullptr;
    img->readData = nullptr;
    img->rowBytes = 0;
    img->readPitch = 0;
    img->allocBytes = 0;
    return;
  }
  // The padding is this image's own, and larger than the other images': an RGBA
  // mask has the output's 16 bytes a pixel, so an equal pitch would leave the
  // "read through the mask's own rowBytes" rule untested.
  const int pitchPixels = g->padded ? img->w + kPadPixels + 2 : img->w;
  const long long bytesPerRow = static_cast<long long>(pitchPixels) * img->bpp;
  char* base = allocatePixels(img, static_cast<long long>(pitchPixels) * img->h * img->bpp);
  for (int y = 0; y < img->h; ++y) {
    char* row = base + static_cast<long long>(y) * bytesPerRow;
    for (int x = 0; x < img->w; ++x) {
      const float m = maskValue(img->originX + x, img->originY + y);
      char* px = row + static_cast<long long>(x) * img->bpp;
      // The mask value is the last component - the alpha channel of an RGBA
      // mask, the only channel of an Alpha one - and the channels before it are
      // markers a plug-in that reads the wrong one picks up.
      const float marker[3] = {0.125f, 0.375f, 0.625f};
      for (int c = 0; c < channels; ++c) {
        encodeComponent(px + c * 4, ImageDepth::Float,
                        c == channels - 1 ? m : marker[c]);
      }
    }
    // Same poison as the source: a plug-in that steps by width instead of the
    // mask's rowBytes reads -12345, which no comparison accepts.
    for (int x = img->w; x < pitchPixels; ++x) {
      for (int c = 0; c < channels; ++c) {
        encodeComponent(row + static_cast<long long>(x) * img->bpp + c * 4, ImageDepth::Float,
                        -12345.0f);
      }
    }
  }
  // Bottom-up memory, positive pitch: the variant this image exists to test is
  // its components and its stride, not the row layout, which the source and
  // destination already cover in both shapes.
  img->readData = base;
  img->readPitch = bytesPerRow;
  img->data = base;
  img->rowBytes = bytesPerRow;
  img->allocBytes = static_cast<long long>(pitchPixels) * img->h * img->bpp;
}

ImageObj* imageFor(ClipObj* clip) {
  const bool isSource = clip->name == kOfxImageEffectSimpleSourceClipName;
  const bool isOutput = clip->name == kOfxImageEffectOutputClipName;
  if (!isSource && !isOutput) {
    // The mask clip. Its image is the same for every render and is never
    // written, so it is built once per layout and shared, not per thread.
    if (!g->maskOn) return nullptr;
    if (g->maskImage == nullptr) {
      g->maskImage = new ImageObj();
      buildMaskImage(g->maskImage);
    }
    return g->maskImage;
  }
  // Which pixels the source image covers: the whole frame, or - when the host
  // ignores the plug-in's declared region - just the window it asked for.
  OfxRectI rect{0, 0, g->imgW, g->imgH};
  if (isSource && g->cropSource) {
    rect = g->lastWindow;
    rect.x1 = std::max(rect.x1, 0);
    rect.y1 = std::max(rect.y1, 0);
    rect.x2 = std::min(rect.x2, g->imgW);
    rect.y2 = std::min(rect.y2, g->imgH);
  }
  const int wantW = rect.x2 - rect.x1;
  const int wantH = rect.y2 - rect.y1;
  // A render worker gets its own images: two threads writing one destination
  // buffer would test the host, not the plug-in.
  if (g->parallel) {
    ImageObj*& img = isSource ? tlsImages.src : tlsImages.dst;
    if (!img) img = new ImageObj();
    if (img->w != wantW || img->h != wantH || img->originX != rect.x1 ||
        img->originY != rect.y1) {
      if (isSource) {
        buildSourceImage(img, rect);
      } else {
        buildDstImage(img);
      }
    }
    return img;
  }
  ImageObj*& img = isSource ? g->srcImage : g->dstImage;
  if (!img) img = new ImageObj();
  if (img->w != wantW || img->h != wantH || img->originX != rect.x1 ||
      img->originY != rect.y1) {
    if (isSource) {
      buildSourceImage(img, rect);
    } else {
      buildDstImage(img);
    }
  }
  return img;
}

// The frame the source clip serves at `time`: the base frame times
// (1 + sourceTimeScale * time). Built once per time and kept, because a plug-in
// asks for the neighbour frame and the current one before it renders either.
ImageObj* sourceFrameAtTime(double time) {
  auto found = g->sourceFrames.find(time);
  if (found != g->sourceFrames.end()) return found->second;
  OfxRectI rect{0, 0, g->imgW, g->imgH};
  if (g->cropSource) {
    rect = g->lastWindow;
    rect.x1 = std::max(rect.x1, 0);
    rect.y1 = std::max(rect.y1, 0);
    rect.x2 = std::min(rect.x2, g->imgW);
    rect.y2 = std::min(rect.y2, g->imgH);
  }
  ImageObj* frame = new ImageObj();
  buildSourceImage(frame, rect, static_cast<float>(1.0 + g->sourceTimeScale * time));
  g->sourceFrames[time] = frame;
  return frame;
}

void publishImageProps(ImageObj* img, ClipObj* clip) {
  // kOfxImagePropData addresses the pixel at (bounds.x1, bounds.y1), so an inset
  // source publishes a buffer pointer that moves with the inset. Anything outside
  // the published bounds is then what Image::getPixelAddress() refuses.
  const int inset = img->boundsInset;
  // With the CUDA handover on, the published pointer is the device mirror - that
  // is the whole point: a plug-in reading kOfxImagePropData then writes pixels the
  // device owns, and kOfxImageEffectPropCudaEnabled=1 in the render's inArgs is
  // how it is told so. The mirror is created (and uploaded) here because this is
  // the first moment the image exists at all.
  char* data = static_cast<char*>(img->data) +
               static_cast<long long>(inset) * img->rowBytes +
               static_cast<long long>(inset) * img->bpp;
  if (g != nullptr && g->cudaOn && ensureCudaMirror(img) && img->cudaBlock != nullptr) {
    // The same byte, on the device: the mirror is a byte-for-byte copy of the
    // host block, so the published host pointer's offset within that block is the
    // published device pointer's offset within the mirror. Copying the host
    // arithmetic instead of the offset is how the first version of this line
    // dropped `img->data`'s own row - which only a negative pitch or a Top origin
    // makes non-zero - and handed the plug-in a pointer one image above the one it
    // was meant to write: measured, the kernel wrote the leading canary full of
    // zeros and the run died with "byte 0 of 64 before the first row is 0x00".
    char* const block = pixelStorage(img) - img->guardOffset;
    data = static_cast<char*>(img->cudaBlock) + (data - block);
  }
  // In OpenCL Buffers mode kOfxImagePropData carries a cl_mem, not a pointer to
  // floats: ofxGPURender.h says "when OpenCL Buffers are being used ... the clip
  // image property kOfxImagePropData will be set and non-null". The host's own
  // copy of the frame stays private to the harness; the plug-in never sees it.
  if (img->clBuffer != nullptr) {
    setPointer(&img->props, kOfxImagePropData, 0, reinterpret_cast<void*>(img->clBuffer));
  } else {
    setPointer(&img->props, kOfxImagePropData, 0, data);
  }
  // The Images handover: a cl_mem image2d_t in its own property, while
  // kOfxImagePropData keeps pointing at the host's copy (ofxGPURender.h asks for
  // the image property to be the one that decides, which is what the plug-in
  // reads). kOfxImagePropRowBytes stays published and is not used by an image.
  if (img->clImage != nullptr) {
    setPointer(&img->props, kOfxImageEffectPropOpenCLImage, 0,
               reinterpret_cast<void*>(img->clImage));
  }
  setInt(&img->props, kOfxImagePropRowBytes, 0, static_cast<int>(img->rowBytes));
  setInt(&img->props, kOfxImagePropBounds, 0, img->originX + inset);
  setInt(&img->props, kOfxImagePropBounds, 1, img->originY + inset);
  setInt(&img->props, kOfxImagePropBounds, 2, img->originX + img->w - inset);
  setInt(&img->props, kOfxImagePropBounds, 3, img->originY + img->h - inset);
  setString(&img->props, kOfxImageEffectPropPixelDepth, 0, depthFromImage(img->depth));
  setString(&img->props, kOfxImageEffectPropComponents, 0, img->componentKind.c_str());
  setDouble(&img->props, kOfxImagePropPixelAspectRatio, 0, 1.0);
  setString(&img->props, kOfxImageEffectPropPreMultiplication, 0,
            kOfxImagePreMultiplied);
  setString(&img->props, kOfxPropName, 0, clip->name.c_str());
}

OfxStatus getPropertySetFn(OfxImageEffectHandle handle, OfxPropertySetHandle* prop) {
  if (!handle || !prop) return kOfxStatErrBadHandle;
  *prop = handleOf(handle); // every effect handle here is a property set handle
  return kOfxStatOK;
}

OfxStatus getParamSetFn(OfxImageEffectHandle handle, OfxParamSetHandle* paramSet) {
  if (!paramSet) return kOfxStatErrBadHandle;
  EffectObj* effect = effectOf(reinterpret_cast<OfxPropertySetHandle>(handle));
  if (!effect) return kOfxStatErrBadHandle;
  *paramSet = reinterpret_cast<OfxParamSetHandle>(&effect->paramSet);
  return kOfxStatOK;
}

OfxStatus clipDefineFn(OfxImageEffectHandle, const char* name, OfxPropertySetHandle* propertySet) {
  if (!name) return kOfxStatErrBadHandle;
  ClipObj* clip = new ClipObj();
  clip->name = name;
  clip->props.owner = clip;
  clip->props.ownerKind = kClip;
  setString(&clip->props, kOfxPropName, 0, name);
  setString(&clip->props, kOfxImageEffectPropPixelDepth, 0, kOfxBitDepthFloat);
  setString(&clip->props, kOfxImageEffectPropComponents, 0, kOfxImageComponentRGBA);
  // A clip with no range yet is a one-frame still at 0; setClipFrameRange can
  // replace this before or after the clip is defined.
  double firstFrame = 0.0;
  double lastFrame = 0.0;
  auto pending = g->clipFrameRanges.find(name);
  if (pending != g->clipFrameRanges.end()) {
    firstFrame = pending->second.first;
    lastFrame = pending->second.second;
  }
  setDouble(&clip->props, kOfxImageEffectPropFrameRange, 0, firstFrame);
  setDouble(&clip->props, kOfxImageEffectPropFrameRange, 1, lastFrame);
  setDouble(&clip->props, kOfxImageEffectPropUnmappedFrameRange, 0, firstFrame);
  setDouble(&clip->props, kOfxImageEffectPropUnmappedFrameRange, 1, lastFrame);
  // Source and output are both connected; a plug-in that checks
  // kOfxImageClipPropConnected on the source must see it as live. Any other
  // clip is the mask, and it is connected only when the run asked for one -
  // which is what makes an optional mask clip's absent case real.
  const bool isSource = std::string(name) == kOfxImageEffectSimpleSourceClipName;
  const bool isOutput = std::string(name) == kOfxImageEffectOutputClipName;
  if (!isSource && !isOutput && g->maskOn) {
    setString(&clip->props, kOfxImageEffectPropComponents, 0,
              g->maskKind == MaskComponents::Alpha ? kOfxImageComponentAlpha
              : g->maskKind == MaskComponents::Rgba ? kOfxImageComponentRGBA
                                                    : kOfxImageComponentRGB);
  }
  setInt(&clip->props, kOfxImageClipPropConnected, 0,
         (isSource || isOutput || g->maskOn) ? 1 : 0);
  g->clips.push_back(clip);
  g->clipByName[name] = clip;
  if (propertySet) *propertySet = handleOf(&clip->props);
  return kOfxStatOK;
}

OfxStatus clipGetHandleFn(OfxImageEffectHandle, const char* name, OfxImageClipHandle* clip,
                          OfxPropertySetHandle* propertySet) {
  if (!name) return kOfxStatErrBadHandle;
  auto it = g->clipByName.find(name);
  if (it == g->clipByName.end()) return kOfxStatErrBadHandle;
  if (clip) *clip = reinterpret_cast<OfxImageClipHandle>(&it->second->props);
  if (propertySet) *propertySet = handleOf(&it->second->props);
  return kOfxStatOK;
}

OfxStatus clipGetPropertySetFn(OfxImageClipHandle clip, OfxPropertySetHandle* prop) {
  if (!clip || !prop) return kOfxStatErrBadHandle;
  *prop = handleOf(ps(clip));
  return kOfxStatOK;
}

OfxStatus clipGetImageFn(OfxImageClipHandle clipHandle, OfxTime time, const OfxRectD*,
                         OfxPropertySetHandle* imageHandle) {
  ClipObj* clip = clipOf(clipHandle);
  if (!clip || !imageHandle) return kOfxStatErrBadHandle;
  // The refusal policy and the fetch log: the current render time lives in a
  // thread-local, so a concurrent render's fetch is judged against its own time.
  const bool otherTime = !tlsInRender || std::fabs(time - tlsRenderTime) > 1e-9;
  const bool refused = g->refuseOtherTimes && otherTime;
  {
    std::lock_guard<std::mutex> lock(g->fetchMutex);
    FakeHost::FetchRecord record;
    record.clip = clip->name;
    record.time = time;
    record.renderTime = tlsInRender ? tlsRenderTime : 0.0;
    record.refused = refused;
    g->fetchLog.push_back(record);
  }
  if (refused) return kOfxStatFailed;
  ImageObj* img = imageFor(clip);
  // A declared clip with no image is a host that cannot deliver it: the OFX
  // contract for a fetch that fails, which a plug-in must report instead of
  // rendering without the input (references/generators.md section 2).
  if (img == nullptr) return kOfxStatFailed;
  // The time the plug-in asked for, not the one it happens to be rendering:
  // before this the argument was dropped, so a temporal effect asking for its
  // neighbour frame got the current one and its picture could not be graded
  // (references/temporal-effects.md section 3).
  if (g->sourceTimeScale != 0.0 && clip->name == kOfxImageEffectSimpleSourceClipName) {
    img = sourceFrameAtTime(time);
  }
  publishImageProps(img, clip);
  // A host updates the clip instance's declared depth/components to match the
  // image it is about to hand over; a plug-in that checks the clip and then the
  // image would otherwise see two different answers. In a parallel render the
  // clip object is shared, so the write is skipped: a real host announces the
  // format before the render action, not inside clipGetImage.
  if (!g->parallel) {
    setString(&clip->props, kOfxImageEffectPropPixelDepth, 0, depthFromImage(img->depth));
    setString(&clip->props, kOfxImageEffectPropComponents, 0, img->componentKind.c_str());
  }
  *imageHandle = handleOf(&img->props);
  return kOfxStatOK;
}

OfxStatus clipReleaseImageFn(OfxPropertySetHandle) { return kOfxStatOK; }

OfxStatus clipGetRegionOfDefinitionFn(OfxImageClipHandle clip, OfxTime, OfxRectD* bounds) {
  if (!clip || !bounds) return kOfxStatErrBadHandle;
  bounds->x1 = 0;
  bounds->y1 = 0;
  bounds->x2 = g->imgW;
  bounds->y2 = g->imgH;
  return kOfxStatOK;
}

int abortFn(OfxImageEffectHandle handle) {
  if (!handle || !effectOf(reinterpret_cast<OfxPropertySetHandle>(handle))) return 0;
  std::lock_guard<std::mutex> lock(g->progressMutex);
  ++g->abortPolls;
  if (g->abortAfter > 0 && g->abortPolls > g->abortAfter) return 1;
  return 0;
}

OfxStatus progressStartFn(void* handle, const char* label) {
  if (!handle || !label) return kOfxStatErrBadHandle;
  if (!effectOf(reinterpret_cast<OfxPropertySetHandle>(handle))) return kOfxStatErrBadHandle;
  std::lock_guard<std::mutex> lock(g->progressMutex);
  ++g->progressStartCalls;
  if (g->progressFailNextStart) {
    g->progressFailNextStart = false;
    return kOfxStatFailed;
  }
  if (g->progressActive) {
    g->progressProtocolViolation = true;
    return kOfxStatFailed;
  }
  g->progressActive = true;
  ++g->progressStarts;
  g->progressLabel = label;
  return kOfxStatOK;
}

OfxStatus progressUpdateFn(void* handle, double progress) {
  if (!handle || !effectOf(reinterpret_cast<OfxPropertySetHandle>(handle))) {
    return kOfxStatErrBadHandle;
  }
  std::lock_guard<std::mutex> lock(g->progressMutex);
  if (!g->progressActive) {
    g->progressProtocolViolation = true;
    return kOfxStatErrBadHandle;
  }
  g->progressUpdates.push_back(progress);
  return g->progressCancel ? kOfxStatReplyNo : kOfxStatOK;
}

OfxStatus progressEndFn(void* handle) {
  if (!handle || !effectOf(reinterpret_cast<OfxPropertySetHandle>(handle))) {
    return kOfxStatErrBadHandle;
  }
  std::lock_guard<std::mutex> lock(g->progressMutex);
  if (!g->progressActive) {
    g->progressProtocolViolation = true;
    return kOfxStatErrBadHandle;
  }
  g->progressActive = false;
  ++g->progressEnds;
  return kOfxStatOK;
}

OfxStatus imageMemoryAllocFn(OfxImageEffectHandle, size_t nBytes, OfxImageMemoryHandle* handle) {
  if (!handle) return kOfxStatErrBadHandle;
  *handle = reinterpret_cast<OfxImageMemoryHandle>(std::malloc(nBytes ? nBytes : 1));
  return *handle ? kOfxStatOK : kOfxStatErrMemory;
}
OfxStatus imageMemoryFreeFn(OfxImageMemoryHandle handle) {
  std::free(handle);
  return kOfxStatOK;
}
OfxStatus imageMemoryLockFn(OfxImageMemoryHandle handle, void** ptr) {
  if (!ptr) return kOfxStatErrBadHandle;
  *ptr = handle;
  return kOfxStatOK;
}
OfxStatus imageMemoryUnlockFn(OfxImageMemoryHandle) { return kOfxStatOK; }

// ------------------------------------------------------------- thread / memory

// The OFX multi-thread suite is what ImageProcessor's row splitting rides on.
// Returning 1 CPU made every plug-in run its pixel loop single-threaded, so a
// race in multiThreadProcessImages could never show up here. These are real
// worker threads, and the TLS index is what the Support library asks for.
thread_local unsigned int t_threadIndex = 0;
thread_local bool t_isSpawned = false;

OfxStatus multiThreadFn(OfxThreadFunctionV1 func, unsigned int nThreads, void* data) {
  if (!func) return kOfxStatErrBadHandle;
  if (nThreads <= 1) {
    t_threadIndex = 0;
    t_isSpawned = false;
    func(0, 1, data);
    return kOfxStatOK;
  }
  std::vector<std::thread> workers;
  workers.reserve(nThreads);
  for (unsigned int i = 0; i < nThreads; ++i) {
    workers.emplace_back([func, nThreads, data, i]() {
      t_threadIndex = i;
      t_isSpawned = true;
      func(i, nThreads, data);
    });
  }
  for (std::thread& worker : workers) {
    worker.join();
  }
  t_isSpawned = false;
  return kOfxStatOK;
}
OfxStatus numCPUsFn(unsigned int* n) {
  if (!n) return kOfxStatErrBadHandle;
  // Enough threads to split an image into slices, few enough that a CI box
  // with many cores does not spend the test in thread setup.
  const unsigned int hardware = std::thread::hardware_concurrency();
  *n = hardware >= 2 ? (hardware > 4 ? 4u : hardware) : 1u;
  return kOfxStatOK;
}
OfxStatus threadIndexFn(unsigned int* i) {
  if (!i) return kOfxStatErrBadHandle;
  *i = t_threadIndex;
  return kOfxStatOK;
}
int isSpawnedFn(void) { return t_isSpawned ? 1 : 0; }
OfxStatus mutexCreateFn(OfxMutexHandle* mutex, int /*lockCount*/) {
  if (!mutex) return kOfxStatErrBadHandle;
  *mutex = reinterpret_cast<OfxMutexHandle>(new std::mutex());
  return kOfxStatOK;
}
OfxStatus mutexDestroyFn(const OfxMutexHandle mutex) {
  delete reinterpret_cast<std::mutex*>(mutex);
  return kOfxStatOK;
}
OfxStatus mutexLockFn(const OfxMutexHandle mutex) {
  reinterpret_cast<std::mutex*>(mutex)->lock();
  return kOfxStatOK;
}
OfxStatus mutexUnlockFn(const OfxMutexHandle mutex) {
  reinterpret_cast<std::mutex*>(mutex)->unlock();
  return kOfxStatOK;
}
OfxStatus mutexTryLockFn(const OfxMutexHandle mutex) {
  return reinterpret_cast<std::mutex*>(mutex)->try_lock() ? kOfxStatOK : kOfxStatFailed;
}

OfxStatus memoryAllocFn(void*, size_t nBytes, void** data) {
  if (!data) return kOfxStatErrBadHandle;
  *data = std::malloc(nBytes ? nBytes : 1);
  return *data ? kOfxStatOK : kOfxStatErrMemory;
}
OfxStatus memoryFreeFn(void* data) {
  std::free(data);
  return kOfxStatOK;
}

OfxStatus messageFn(void*, const char* messageType, const char* messageId, const char* format,
                    ...) {
  char buffer[4096];
  va_list ap;
  va_start(ap, format);
  std::vsnprintf(buffer, sizeof(buffer), format ? format : "", ap);
  va_end(ap);
  std::string line = "[";
  line += messageType ? messageType : "message";
  line += "] ";
  line += buffer;
  if (messageId && *messageId) {
    line += " (";
    line += messageId;
    line += ")";
  }
  {
    std::lock_guard<std::mutex> lock(gMessageMutex);
    g->messages.push_back(line);
  }
  return kOfxStatOK;
}

// Message suite v2: the channel a plug-in uses for a user-visible error, and the
// reason Support's setPersistentMessage throws when the host offers only v1.
OfxStatus persistentMessageFn(void*, const char* messageType, const char* messageId,
                              const char* format, ...) {
  char buffer[4096];
  va_list ap;
  va_start(ap, format);
  std::vsnprintf(buffer, sizeof(buffer), format ? format : "", ap);
  va_end(ap);
  std::string line = "[persistent:";
  line += messageType ? messageType : "message";
  line += "] ";
  line += buffer;
  if (messageId && *messageId) {
    line += " (";
    line += messageId;
    line += ")";
  }
  {
    std::lock_guard<std::mutex> lock(gMessageMutex);
    g->messages.push_back(line);
  }
  return kOfxStatOK;
}

OfxStatus clearPersistentMessageFn(void*) {
  std::lock_guard<std::mutex> lock(gMessageMutex);
  g->messages.push_back("[persistent] cleared");
  return kOfxStatOK;
}

// -------------------------------------------------------------------- the host

const void* fetchSuite(OfxPropertySetHandle, const char* suiteName, int suiteVersion) {
  if (!suiteName) return nullptr;
  const std::string name(suiteName);
  if (name == kOfxPropertySuite && suiteVersion == 1) return &g->propSuite;
  if (name == kOfxImageEffectSuite && suiteVersion == 1) return &g->effectSuite;
  if (name == kOfxParameterSuite && suiteVersion == 1) return &g->paramSuite;
  if (name == kOfxMultiThreadSuite && suiteVersion == 1) return &g->threadSuite;
  if (name == kOfxMemorySuite && suiteVersion == 1) return &g->memorySuite;
  if (name == kOfxMessageSuite && suiteVersion == 1) return &g->messageSuite;
  if (name == kOfxMessageSuite && suiteVersion == 2) return &g->messageSuiteV2;
  // Progress V1 only: version 2 returns nullptr so the fallback is exercised.
  if (name == kOfxProgressSuite && suiteVersion == 1) return &g->progressSuite;
  return nullptr; // every optional suite: the plug-in must cope with nullptr
}

void setHostInteger(PropSet* s, const char* name, int value) { setInt(s, name, 0, value); }

void initHostProps(PropSet* s, HostProfile profile) {
  const HostShape& shape = hostShape(profile);
  setString(s, kOfxPropName, 0, "testkit-fake-host");
  setString(s, kOfxPropLabel, 0, shape.label);
  setInt(s, kOfxPropAPIVersion, 0, shape.apiMajor);
  setInt(s, kOfxPropAPIVersion, 1, shape.apiMinor);
  setInt(s, kOfxPropVersion, 0, 1);
  setInt(s, kOfxPropVersion, 1, 0);
  setInt(s, kOfxPropVersion, 2, 0);
  setString(s, kOfxPropVersionLabel, 0, "1.0.0");
  setHostInteger(s, kOfxImageEffectHostPropIsBackground, shape.background ? 1 : 0);
  setHostInteger(s, kOfxImageEffectPropSupportsOverlays, 0);
  setHostInteger(s, kOfxImageEffectPropSupportsMultiResolution, shape.multiResolution ? 1 : 0);
  setHostInteger(s, kOfxImageEffectPropSupportsTiles, shape.tiles ? 1 : 0);
  setHostInteger(s, kOfxImageEffectPropTemporalClipAccess, shape.temporalAccess ? 1 : 0);
  setHostInteger(s, kOfxImageEffectPropSupportsMultipleClipDepths, 1);
  setHostInteger(s, kOfxImageEffectPropSupportsMultipleClipPARs, 1);
  setHostInteger(s, kOfxImageEffectPropSetableFrameRate, 0);
  setHostInteger(s, kOfxImageEffectPropSetableFielding, 0);
  const char* contexts[] = {kOfxImageEffectContextFilter, kOfxImageEffectContextGeneral};
  for (int i = 0; i < 2; ++i) setString(s, kOfxImageEffectPropSupportedContexts, i, contexts[i]);
  const char* depths[] = {kOfxBitDepthFloat, kOfxBitDepthHalf, kOfxBitDepthByte};
  for (int i = 0; i < 3; ++i) setString(s, kOfxImageEffectPropSupportedPixelDepths, i, depths[i]);
  setString(s, kOfxImageEffectPropSupportedComponents, 0, kOfxImageComponentRGBA);
  // The parameter-host half. A plug-in that probes these got a missing property
  // here and a working value in a real host, which is a difference the contract
  // should not have (`references/testing-layers.md` §5). The paged layout is one column, ten rows:
  // a shape a plug-in has to survive rather than the widest one.
  setHostInteger(s, kOfxParamHostPropSupportsStrChoice, 1);
  setHostInteger(s, kOfxParamHostPropSupportsStrChoiceAnimation, 1);
  setInt(s, kOfxParamHostPropPageRowColumnCount, 0, 1);
  setInt(s, kOfxParamHostPropPageRowColumnCount, 1, 10);
}

} // namespace

// ----------------------------------------------------------------- public API

Impl& state() {
  // One host per process, never destroyed: OFX::Private::OfxSetHost() ignores
  // every setHost() after the first, so a plug-in that a host re-scans keeps
  // the pointer it was given the first time. A per-test host object that went
  // out of scope would leave that pointer dangling (that is exactly what the
  // second load/unload cycle exposed).
  static Impl instance;
  return instance;
}

Impl::Impl() {
  g = this;
  propSuite.propSetPointer = propSetPointerFn;
  propSuite.propSetString = propSetStringFn;
  propSuite.propSetDouble = propSetDoubleFn;
  propSuite.propSetInt = propSetIntFn;
  propSuite.propSetPointerN = propSetPointerNFn;
  propSuite.propSetStringN = propSetStringNFn;
  propSuite.propSetDoubleN = propSetDoubleNFn;
  propSuite.propSetIntN = propSetIntNFn;
  propSuite.propGetPointer = propGetPointerFn;
  propSuite.propGetString = propGetStringFn;
  propSuite.propGetDouble = propGetDoubleFn;
  propSuite.propGetInt = propGetIntFn;
  propSuite.propGetPointerN = propGetPointerNFn;
  propSuite.propGetStringN = propGetStringNFn;
  propSuite.propGetDoubleN = propGetDoubleNFn;
  propSuite.propGetIntN = propGetIntNFn;
  propSuite.propReset = propResetFn;
  propSuite.propGetDimension = propGetDimensionFn;

  effectSuite.getPropertySet = getPropertySetFn;
  effectSuite.getParamSet = getParamSetFn;
  effectSuite.clipDefine = clipDefineFn;
  effectSuite.clipGetHandle = clipGetHandleFn;
  effectSuite.clipGetPropertySet = clipGetPropertySetFn;
  effectSuite.clipGetImage = clipGetImageFn;
  effectSuite.clipReleaseImage = clipReleaseImageFn;
  effectSuite.clipGetRegionOfDefinition = clipGetRegionOfDefinitionFn;
  effectSuite.abort = abortFn;
  effectSuite.imageMemoryAlloc = imageMemoryAllocFn;
  effectSuite.imageMemoryFree = imageMemoryFreeFn;
  effectSuite.imageMemoryLock = imageMemoryLockFn;
  effectSuite.imageMemoryUnlock = imageMemoryUnlockFn;

  paramSuite.paramDefine = paramDefineFn;
  paramSuite.paramGetHandle = paramGetHandleFn;
  paramSuite.paramSetGetPropertySet = paramSetGetPropertySetFn;
  paramSuite.paramGetPropertySet = paramGetPropertySetFn;
  paramSuite.paramGetValue = paramGetValueFn;
  paramSuite.paramGetValueAtTime = paramGetValueAtTimeFn;
  paramSuite.paramGetDerivative = paramGetDerivativeFn;
  paramSuite.paramGetIntegral = paramGetIntegralFn;
  paramSuite.paramSetValue = paramSetValueFn;
  paramSuite.paramSetValueAtTime = paramSetValueAtTimeFn;
  paramSuite.paramGetNumKeys = paramGetNumKeysFn;
  paramSuite.paramGetKeyTime = paramGetKeyTimeFn;
  paramSuite.paramGetKeyIndex = paramGetKeyIndexFn;
  paramSuite.paramDeleteKey = paramDeleteKeyFn;
  paramSuite.paramDeleteAllKeys = paramDeleteAllKeysFn;
  paramSuite.paramCopy = paramCopyFn;
  paramSuite.paramEditBegin = paramEditBeginFn;
  paramSuite.paramEditEnd = paramEditEndFn;

  threadSuite.multiThread = multiThreadFn;
  threadSuite.multiThreadNumCPUs = numCPUsFn;
  threadSuite.multiThreadIndex = threadIndexFn;
  threadSuite.multiThreadIsSpawnedThread = isSpawnedFn;
  threadSuite.mutexCreate = mutexCreateFn;
  threadSuite.mutexDestroy = mutexDestroyFn;
  threadSuite.mutexLock = mutexLockFn;
  threadSuite.mutexUnLock = mutexUnlockFn;
  threadSuite.mutexTryLock = mutexTryLockFn;

  memorySuite.memoryAlloc = memoryAllocFn;
  memorySuite.memoryFree = memoryFreeFn;

  messageSuite.message = messageFn;
  messageSuiteV2.message = messageFn;
  messageSuiteV2.setPersistentMessage = persistentMessageFn;
  messageSuiteV2.clearPersistentMessage = clearPersistentMessageFn;

  progressSuite.progressStart = progressStartFn;
  progressSuite.progressUpdate = progressUpdateFn;
  progressSuite.progressEnd = progressEndFn;

  initHostProps(&hostProps, profile);
  pluginDesc.props.owner = &pluginDesc;
  pluginDesc.props.ownerKind = kEffect;
  pluginDesc.paramSet.owner = &pluginDesc;
  pluginDesc.paramSet.ownerKind = kEffect;

  host.host = handleOf(&hostProps);
  host.fetchSuite = fetchSuite;

  srcRGBA.assign(static_cast<size_t>(imgW) * imgH * 4, 0.0f);
  for (int i = 0; i < imgW * imgH; ++i) {
    srcRGBA[static_cast<size_t>(i) * 4 + 0] = 0.25f;
    srcRGBA[static_cast<size_t>(i) * 4 + 1] = 0.50f;
    srcRGBA[static_cast<size_t>(i) * 4 + 2] = 0.75f;
    srcRGBA[static_cast<size_t>(i) * 4 + 3] = 1.00f;
  }
}

void Impl::reset() {
  for (EffectObj* e : instances) delete e;
  instances.clear();
  current = nullptr;
  for (ClipObj* c : clips) delete c;
  for (ParamObj* p : params) delete p;
  clips.clear();
  params.clear();
  clipByName.clear();
  // Through releaseImage: the images may carry a CUDA mirror or a cl_mem from
  // the suite that ran before this host was built, and a raw delete would drop
  // those handles on the floor.
  releaseImage(srcImage);
  releaseImage(dstImage);
  releaseSourceFrames();
  sourceTimeScale = 0.0;
  refuseOtherTimes = false;
  fetchLog.clear();
  clipFrameRanges.clear();
  projectSizeExplicit = false;
  projectW = 64.0;
  projectH = 48.0;
  projectPar = 1.0;
  pluginDesc.props.props.clear();
  pluginDesc.params.clear();
  pluginDesc.paramSet.props.clear();
  messages.clear();
  progressStartCalls = 0;
  progressStarts = 0;
  progressEnds = 0;
  progressActive = false;
  progressProtocolViolation = false;
  progressCancel = false;
  progressFailNextStart = false;
  progressLabel.clear();
  progressUpdates.clear();
  abortPolls = 0;
  abortAfter = 0;
  parallel = false;
  padded = true;
  negativePitch = false;
  origin = ImageOrigin::Bottom;
  byteDst = false;
  srcInset = 0;
  dstInset = 0;
  cropSource = false;
  lastWindow = OfxRectI{0, 0, 64, 48};
  imgW = 64;
  imgH = 48;
  srcRGBA.assign(static_cast<size_t>(imgW) * imgH * 4, 0.0f);
  for (int i = 0; i < imgW * imgH; ++i) {
    srcRGBA[static_cast<size_t>(i) * 4 + 0] = 0.25f;
    srcRGBA[static_cast<size_t>(i) * 4 + 1] = 0.50f;
    srcRGBA[static_cast<size_t>(i) * 4 + 2] = 0.75f;
    srcRGBA[static_cast<size_t>(i) * 4 + 3] = 1.00f;
  }
}


FakeHost::FakeHost() : impl_(&state()) {
  impl_->reset();
  g = impl_;
}

FakeHost::~FakeHost() {
  // The host state outlives every FakeHost (see state()).
}

void FakeHost::rejectProperty(const char* name) {
  if (name == nullptr || *name == '\0') return;
  gRejectedProperties.emplace_back(name);
  // The identifier in the headers is `kOfxImageEffectPropCPURenderSupported`;
  // the value the property suite sees is `OfxImageEffectPropCPURenderSupported`.
  // Both spellings are accepted, because handing a suite the wrong one is a
  // green run that tests nothing.
  if (name[0] == 'k' && std::strncmp(name + 1, "Ofx", 3) == 0) {
    gRejectedProperties.emplace_back(name + 1);
  }
}

void FakeHost::attach(OfxPlugin* plugin) {
  plugin_ = plugin;
  if (plugin && plugin->setHost) plugin->setHost(&impl_->host);
}

OfxStatus FakeHost::mainEntry(const char* action, void* outArgs, void* inArgs) {
  if (!plugin_ || !plugin_->mainEntry) return kOfxStatErrBadHandle;
  // A render worker names its own effect; otherwise the selected instance does.
  EffectObj* effect = tlsEffect ? tlsEffect : impl_->current;
  const void* handle = effect ? static_cast<const void*>(&effect->props)
                              : static_cast<const void*>(&impl_->pluginDesc.props);
  return plugin_->mainEntry(action, handle, reinterpret_cast<OfxPropertySetHandle>(inArgs),
                            reinterpret_cast<OfxPropertySetHandle>(outArgs));
}

OfxStatus FakeHost::pluginMain(const char* action) { return mainEntry(action, nullptr, nullptr); }

OfxStatus FakeHost::pluginMainWithContext(const char* action, const char* context) {
  PropSet inArgs;
  setString(&inArgs, kOfxImageEffectPropContext, 0, context);
  return mainEntry(action, nullptr, &inArgs);
}

OfxStatus FakeHost::load() { return pluginMain(kOfxActionLoad); }
OfxStatus FakeHost::describe() { return pluginMain(kOfxActionDescribe); }

OfxStatus FakeHost::describeInContext(const char* context) {
  return pluginMainWithContext(kOfxImageEffectActionDescribeInContext, context);
}

OfxStatus FakeHost::createInstance(const char* context) {
  return createInstanceIndexed(context) >= 0 ? kOfxStatOK : kOfxStatFailed;
}

int FakeHost::createInstanceIndexed(const char* context) {
  if (!plugin_) return -1;
  EffectObj* effect = new EffectObj();
  effect->props.owner = effect;
  effect->props.ownerKind = kEffect;
  effect->paramSet.owner = effect;
  effect->paramSet.ownerKind = kEffect;
  const std::string name = "testkit-instance-" + std::to_string(impl_->instances.size());
  setString(&effect->props, kOfxImageEffectPropContext, 0, context);
  setString(&effect->props, kOfxPropName, 0, name.c_str());
  // Both are plugin-instance properties the host owns: the handle is the same
  // for every instance of a plug-in, and the duration is the effect's length in
  // frames. A plug-in that reads either one at createInstance met a missing
  // property before this line (`references/testing-layers.md` §5).
  setPointer(&effect->props, kOfxImageEffectPropPluginHandle, 0, &impl_->pluginDesc.props);
  setDouble(&effect->props, kOfxImageEffectInstancePropEffectDuration, 0, 1.0);
  const double projectWidth = impl_->projectSizeExplicit ? impl_->projectW : impl_->imgW;
  const double projectHeight = impl_->projectSizeExplicit ? impl_->projectH : impl_->imgH;
  setDouble(&effect->props, kOfxImageEffectPropProjectExtent, 0, projectWidth);
  setDouble(&effect->props, kOfxImageEffectPropProjectExtent, 1, projectHeight);
  setDouble(&effect->props, kOfxImageEffectPropProjectSize, 0, projectWidth);
  setDouble(&effect->props, kOfxImageEffectPropProjectSize, 1, projectHeight);
  setDouble(&effect->props, kOfxImageEffectPropProjectOffset, 0, 0.0);
  setDouble(&effect->props, kOfxImageEffectPropProjectOffset, 1, 0.0);
  setDouble(&effect->props, kOfxImageEffectPropProjectPixelAspectRatio, 0,
            impl_->projectPar);
  impl_->instances.push_back(effect);
  impl_->current = effect;
  const int index = static_cast<int>(impl_->instances.size()) - 1;
  if (pluginMain(kOfxActionCreateInstance) != kOfxStatOK) {
    impl_->instances.pop_back();
    impl_->current = impl_->instances.empty() ? nullptr : impl_->instances.back();
    delete effect;
    return -1;
  }
  return index;
}

void FakeHost::selectInstance(int index) {
  impl_->current = (index >= 0 && index < static_cast<int>(impl_->instances.size()))
                       ? impl_->instances[static_cast<size_t>(index)]
                       : nullptr;
}

int FakeHost::instanceCount() const { return static_cast<int>(impl_->instances.size()); }

// Read back what the host wrote, through the suite a plug-in uses, so a test
// cannot pass on a value that only this file's bookkeeping knows about.
namespace {
// OfxPropertySetHandle is `struct OfxPropertySetStruct*`, and this file's PropSet
// is its own type, so the handle is a reinterpret_cast - the same one mainEntry
// makes when it hands the property set to the plug-in.
OfxPropertySetHandle currentHandle(Impl* impl) {
  return impl->current
             ? reinterpret_cast<OfxPropertySetHandle>(&impl->current->props)
             : nullptr;
}
} // namespace

bool FakeHost::instanceHas(const char* property) const {
  OfxPropertySetHandle handle = currentHandle(impl_);
  int dimension = 0;
  return handle &&
         impl_->propSuite.propGetDimension(handle, property, &dimension) == kOfxStatOK &&
         dimension > 0;
}

std::string FakeHost::instanceString(const char* property, int index) const {
  OfxPropertySetHandle handle = currentHandle(impl_);
  char* value = nullptr;
  if (!handle || impl_->propSuite.propGetString(handle, property, index, &value) != kOfxStatOK ||
      !value) {
    return std::string();
  }
  return std::string(value);
}

int FakeHost::instanceInt(const char* property, int index) const {
  OfxPropertySetHandle handle = currentHandle(impl_);
  int value = 0;
  if (!handle || impl_->propSuite.propGetInt(handle, property, index, &value) != kOfxStatOK) return 0;
  return value;
}

double FakeHost::instanceDouble(const char* property, int index) const {
  OfxPropertySetHandle handle = currentHandle(impl_);
  double value = 0.0;
  if (!handle || impl_->propSuite.propGetDouble(handle, property, index, &value) != kOfxStatOK) return 0.0;
  return value;
}

const void* FakeHost::instancePointer(const char* property) const {
  OfxPropertySetHandle handle = currentHandle(impl_);
  void* value = nullptr;
  if (!handle || impl_->propSuite.propGetPointer(handle, property, 0, &value) != kOfxStatOK) {
    return nullptr;
  }
  return value;
}

OfxStatus FakeHost::destroyInstanceAt(int index) {
  if (index < 0 || index >= static_cast<int>(impl_->instances.size())) return kOfxStatErrBadHandle;
  EffectObj* effect = impl_->instances[static_cast<size_t>(index)];
  EffectObj* saved = impl_->current;
  impl_->current = effect;
  const OfxStatus st = pluginMain(kOfxActionDestroyInstance);
  impl_->instances.erase(impl_->instances.begin() + index);
  if (saved == effect) {
    impl_->current = nullptr;
  } else {
    impl_->current = saved;
  }
  delete effect;
  return st;
}

OfxStatus FakeHost::isIdentity(double time, const OfxRectI& window, std::string* identityClip) {
  PropSet inArgs;
  PropSet outArgs;
  setInt(&inArgs, kOfxImageEffectPropOpenCLEnabled, 0, 0);
  setInt(&inArgs, kOfxImageEffectPropCudaEnabled, 0, 0);
  setInt(&inArgs, kOfxImageEffectPropMetalEnabled, 0, 0);
  fillTimeArgs(&inArgs, time, window);
  // A full sequence render, not a GUI scrub: the property the spec puts in the
  // action's inArgs and that a plug-in may branch on (`references/testing-layers.md` §5).
  setInt(&inArgs, kOfxPropIsInteractive, 0, 0);
  OfxStatus st = mainEntry(kOfxImageEffectActionIsIdentity, &outArgs, &inArgs);
  if (st == kOfxStatOK && identityClip) {
    char* name = nullptr;
    getString(&outArgs, kOfxPropName, 0, &name);
    *identityClip = name ? name : "";
  }
  return st;
}

#if defined(OFXPLUGIN_WITH_CUDA)
namespace {
/// 256 MiB written 32 times: 8 GiB of queued device traffic, about 26 ms at the
/// write rate the 3060 answers with (references/cuda-streams-and-memory.md section
/// 4) against a warm render of a 1080p frame, which is well under a millisecond.
/// The harness renders once before arming the probe, so the margin is against that
/// warm render and not against the first launch, which initialises the context and
/// loads the module: measured at 428 ms, and the reason 4 GiB queued before a
/// first render was already drained when it returned.
constexpr std::size_t kStreamProbeBytes = 256u * 1024u * 1024u;
constexpr int kStreamProbeWrites = 32;

/// Queues the probe's work on the host's stream, behind everything the host
/// already queued there and in front of the kernel the plug-in is about to launch.
/// A plug-in that waits on the stream then has to wait for this as well.
int enqueueStreamProbeWork(Impl* impl) {
  if (impl->cudaStream == nullptr || impl->streamProbeScratch == nullptr) return 0;
  cudaStream_t stream = static_cast<cudaStream_t>(impl->cudaStream);
  int queued = 0;
  for (int i = 0; i < kStreamProbeWrites; ++i) {
    if (cudaMemsetAsync(impl->streamProbeScratch, i, kStreamProbeBytes, stream) != cudaSuccess) {
      break;
    }
    ++queued;
  }
  return queued;
}
} // namespace
#endif

OfxStatus FakeHost::render(double time, const OfxRectI& window) {
  PropSet inArgs;
  PropSet outArgs;
  setInt(&inArgs, kOfxImageEffectPropOpenCLEnabled, 0, impl_->clOn ? 1 : 0);
  // The one authority on where the pixels are (ofxGPURender.h): 1 means the
  // pointers this render is handed are device pointers.
  setInt(&inArgs, kOfxImageEffectPropCudaEnabled, 0, impl_->cudaOn ? 1 : 0);
  setInt(&inArgs, kOfxImageEffectPropMetalEnabled, 0, 0);
  if (impl_->cudaStream != nullptr) {
    // The host's own stream: the plug-in must enqueue on it and return without
    // synchronising, and the harness finishes the work before it reads pixels.
    setPointer(&inArgs, kOfxImageEffectPropCudaStream, 0, impl_->cudaStream);
  }
  if (impl_->clOn) {
    // The queue is the host's, and the plug-in is told not to wait on it; the
    // harness finishes the queue itself before it looks at the pixels.
    setPointer(&inArgs, kOfxImageEffectPropOpenCLCommandQueue, 0, impl_->clQueue);
  }
  tlsClDstWritten = false;
  fillTimeArgs(&inArgs, time, window);
  setInt(&inArgs, kOfxPropIsInteractive, 0, 0);
#if defined(OFXPLUGIN_WITH_CUDA)
  // The probe is queued, not sampled, before the call: the work it leaves on the
  // host's stream is what an early return is measured against (references/cuda-streams-and-memory.md §2). One
  // render per arming carries it, and the harness arms the probe only after a
  // render, so the context and the module are already warm.
  const bool probeThisRender = impl_->streamProbeOn && !impl_->streamProbeChecked;
  if (probeThisRender) impl_->streamProbeQueued = enqueueStreamProbeWork(impl_);
  const bool stageThisRender = impl_->stageTiming && impl_->cudaOn &&
                               impl_->cudaStream != nullptr &&
                               impl_->stageKernelStart != nullptr &&
                               impl_->stageKernelEnd != nullptr;
  if (stageThisRender) {
    cudaEventRecord(static_cast<cudaEvent_t>(impl_->stageKernelStart),
                    static_cast<cudaStream_t>(impl_->cudaStream));
  }
  const auto probeStart = std::chrono::steady_clock::now();
#endif
  OfxStatus st = kOfxStatOK;
  {
    RenderTimeScope renderTime(time, true);
    st = mainEntry(kOfxImageEffectActionRender, &outArgs, &inArgs);
  }
#if defined(OFXPLUGIN_WITH_CUDA)
  if (stageThisRender) {
    cudaEventRecord(static_cast<cudaEvent_t>(impl_->stageKernelEnd),
                    static_cast<cudaStream_t>(impl_->cudaStream));
  }
  // Sampled here, before readBackCuda() drains the stream: a plug-in that waited
  // on the host's stream itself has already completed the probe's 8 GiB by now.
  if (probeThisRender) {
    const cudaError_t query = cudaStreamQuery(static_cast<cudaStream_t>(impl_->cudaStream));
    impl_->streamProbeWaited = query == cudaSuccess;
    impl_->streamProbeQuery = static_cast<int>(query);
    impl_->streamProbeMs = std::chrono::duration<double, std::milli>(
                               std::chrono::steady_clock::now() - probeStart)
                               .count();
    impl_->streamProbeChecked = true;
  }
#endif
  if (impl_->cudaOn) readBackCuda();
  if (impl_->clOn) readBackOpenCL();
  // After every render, before any check reads the pixels: a write past the
  // allocation is a fault of the plug-in's buffer arithmetic, not a render
  // result, and the line names the side and the byte it stepped on.
  assertCanary(impl_->dstImage, "a render");
  return st;
}

void FakeHost::readBackCuda() {
  // Both destinations: the host thread's own image, and - during a concurrent
  // render - the calling worker's, which is the one the plug-in wrote. Downloading
  // only impl_->dstImage left every worker's host copy untouched, and the check
  // that compares the workers' pixels read the pre-render bytes: measured as
  // "concurrent instances kept their own parameter values: max deviation 1.875".
  ImageObj* const destinations[2] = {impl_->dstImage, tlsImages.dst};
#if defined(OFXPLUGIN_WITH_CUDA)
  // The plug-in returned with its kernel possibly still in flight (that is what a
  // supplied stream means), so the wait belongs here, before any byte is read.
  //
  // With a stream, the copies are enqueued *on that stream* and one event joins
  // them, instead of a stream-wide synchronise followed by blocking copies. The
  // difference is what a host does with the wait: this harness reads the pixels
  // immediately, so it pays the same, but a host with an analysis pass of its own
  // can leave the copy running beside the next kernel and join it later - the
  // shape testkit/measure-readback.cu measures, 16.4% of the frame at 1080p and
  // 12.5% at 4K (evidence/2026-12-01-windows/async-analysis-copy.log). Without a
  // stream there is nothing to enqueue against and the blocking path stays, which
  // is also the path a plug-in that waits on the default stream itself needs.
  if (impl_->cudaStream != nullptr) {
    cudaStream_t stream = static_cast<cudaStream_t>(impl_->cudaStream);
    const bool stage = impl_->stageTiming && impl_->stageCopyStart != nullptr &&
                       impl_->stageCopyEnd != nullptr &&
                       impl_->stageKernelStart != nullptr &&
                       impl_->stageKernelEnd != nullptr;
    double kernelWaitMs = 0.0;
    if (stage) {
      // Wait for the plug-in's kernel first: this is the host synchronisation
      // wait, kept separate from the destination copy that follows. The normal
      // path enqueues the copy behind the kernel and blocks in the pageable copy
      // itself, where a wait around the copy would read as near-zero overhead.
      const auto kernelWaitStart = std::chrono::steady_clock::now();
      cudaEventSynchronize(static_cast<cudaEvent_t>(impl_->stageKernelEnd));
      kernelWaitMs = std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - kernelWaitStart)
                         .count();
      cudaEventRecord(static_cast<cudaEvent_t>(impl_->stageCopyStart), stream);
    }
    bool queued = true;
    for (ImageObj* dst : destinations) {
      if (dst == nullptr || dst->cudaBlock == nullptr) continue;
      if (!enqueueCudaMirrorDownload(dst, stream)) queued = false;
    }
    if (stage && queued) {
      cudaEventRecord(static_cast<cudaEvent_t>(impl_->stageCopyEnd), stream);
    }
    if (impl_->cudaWaitEvent == nullptr) {
      cudaEvent_t event = nullptr;
      if (cudaEventCreateWithFlags(&event, cudaEventDisableTiming) != cudaSuccess) queued = false;
      impl_->cudaWaitEvent = event;
    }
    if (queued && impl_->cudaWaitEvent != nullptr) {
      if (stage) {
        cudaEventSynchronize(static_cast<cudaEvent_t>(impl_->stageCopyEnd));
        float copyMs = 0.0f;
        const cudaError_t copyStatus = cudaEventElapsedTime(
            &copyMs, static_cast<cudaEvent_t>(impl_->stageCopyStart),
            static_cast<cudaEvent_t>(impl_->stageCopyEnd));
        if (copyStatus == cudaSuccess) {
          impl_->stageTransferMs.push_back(static_cast<double>(copyMs));
          impl_->stageSynchronisationMs.push_back(kernelWaitMs);
        }
      } else {
        cudaEvent_t event = static_cast<cudaEvent_t>(impl_->cudaWaitEvent);
        cudaEventRecord(event, stream);
        cudaEventSynchronize(event);
      }
    } else {
      // Anything that failed above falls back to the blocking form rather than
      // leaving a host copy that no copy ever filled.
      cudaStreamSynchronize(stream);
      for (ImageObj* dst : destinations) {
        if (dst != nullptr && dst->cudaBlock != nullptr) downloadCudaMirror(dst);
      }
    }
  } else {
    cudaDeviceSynchronize();
    for (ImageObj* dst : destinations) {
      if (dst == nullptr || dst->cudaBlock == nullptr) continue;
      if (!downloadCudaMirror(dst)) {
        std::lock_guard<std::mutex> lock(gMessageMutex);
        g->messages.push_back("[host] cuda: could not copy the destination back from the device");
      }
    }
  }
#else
  (void)destinations;
#endif
}

void FakeHost::readBackOpenCL() {
  ImageObj* dst = impl_->dstImage;
  if (!dst) return;
  cl::Api& api = impl_->clInfo.api;
  api.Finish(impl_->clQueue);

  if (dst->clImage != nullptr) {
    // An image has no pitch: the readback is a tight w*h*16 block, and what
    // counts as a write is any pixel that is not the seed pattern - there is no
    // row padding to scribble into, so the whole image is the check.
    const std::size_t width = static_cast<std::size_t>(dst->w);
    const std::size_t height = static_cast<std::size_t>(dst->h);
    std::vector<unsigned char> tight(width * height * 16, 0);
    const std::size_t origin[3] = {0, 0, 0};
    const std::size_t region[3] = {width, height, 1};
    if (api.EnqueueReadImage(impl_->clQueue, dst->clImage, cl::CL_TRUE, origin, region, 0, 0,
                             tight.data(), 0, nullptr, nullptr) != cl::CL_SUCCESS) {
      return;
    }
    tlsClDstWritten = false;
    for (unsigned char byte : tight) {
      if (byte != 0x7f) {
        tlsClDstWritten = true;
        break;
      }
    }
    char* base = const_cast<char*>(dst->readData);
    for (std::size_t y = 0; y < height; ++y) {
      std::memcpy(base + static_cast<long long>(y) * dst->readPitch,
                  tight.data() + y * width * 16, width * 16);
    }
    return;
  }

  if (!dst->clBuffer) return;
  std::vector<unsigned char> read(static_cast<std::size_t>(dst->allocBytes), 0);
  if (api.EnqueueReadBuffer(impl_->clQueue, dst->clBuffer, cl::CL_TRUE, 0, read.size(),
                            read.data(), 0, nullptr, nullptr) != cl::CL_SUCCESS) {
    return;
  }
  // Anything but the seed pattern is the plug-in's write. The whole allocation
  // is compared, not the window: a kernel that also scribbled over the row
  // padding changed the buffer too, and that is a finding, not a pass.
  bool untouched = true;
  for (unsigned char byte : read) {
    if (byte != 0x7f) {
      untouched = false;
      break;
    }
  }
  tlsClDstWritten = !untouched;
  std::memcpy(pixelStorage(dst), read.data(), read.size());
  assertCanary(dst, "the OpenCL readback");
}

OfxStatus FakeHost::renderThumbnail(double time, const OfxRectI& window) {
  PropSet inArgs;
  PropSet outArgs;
  setInt(&inArgs, kOfxImageEffectPropOpenCLEnabled, 0, 0);
  // A thumbnail is a render, so it has to answer the same question the full
  // render does: with the CUDA handover on, the images were published as device
  // pointers, and a host that said 0 here would tell the plug-in to walk a device
  // address with its CPU loop. Measured: exactly that, a segfault inside the
  // thumbnail render, before this line was copied from FakeHost::render.
  setInt(&inArgs, kOfxImageEffectPropCudaEnabled, 0, impl_->cudaOn ? 1 : 0);
  setInt(&inArgs, kOfxImageEffectPropMetalEnabled, 0, 0);
  if (impl_->cudaStream != nullptr) {
    setPointer(&inArgs, kOfxImageEffectPropCudaStream, 0, impl_->cudaStream);
  }
  // "true"/"false", and a host that sent 1 here would be outside the spec.
  setString(&inArgs, kOfxImageEffectPropThumbnailRender, 0, "true");
  setString(&inArgs, kOfxImageEffectPropNoSpatialAwareness, 0, "true");
  fillTimeArgs(&inArgs, time, window);
  setInt(&inArgs, kOfxPropIsInteractive, 0, 0);
  OfxStatus st = kOfxStatOK;
  {
    RenderTimeScope renderTime(time, true);
    st = mainEntry(kOfxImageEffectActionRender, &outArgs, &inArgs);
  }
  if (impl_->cudaOn) readBackCuda();
  assertCanary(impl_->dstImage, "a thumbnail render");
  return st;
}

OfxStatus FakeHost::getRegionsOfInterest(double time, const OfxRectD& requested,
                                         OfxRectD* sourceRoi) {
  PropSet inArgs;
  PropSet outArgs;
  setDouble(&inArgs, kOfxPropTime, 0, time);
  setDouble(&inArgs, kOfxImageEffectPropRenderScale, 0, 1.0);
  setDouble(&inArgs, kOfxImageEffectPropRenderScale, 1, 1.0);
  setDouble(&inArgs, kOfxImageEffectPropRegionOfInterest, 0, requested.x1);
  setDouble(&inArgs, kOfxImageEffectPropRegionOfInterest, 1, requested.y1);
  setDouble(&inArgs, kOfxImageEffectPropRegionOfInterest, 2, requested.x2);
  setDouble(&inArgs, kOfxImageEffectPropRegionOfInterest, 3, requested.y2);
  const OfxStatus st =
      mainEntry(kOfxImageEffectActionGetRegionsOfInterest, &outArgs, &inArgs);
  if (st == kOfxStatOK && sourceRoi) {
    // Not a kOfx* property: Support names the outArgs entry after the clip, see
    // `_clipROIPropNames` in ofxsImageEffect.cpp. Reading it here is what makes
    // a wrong RoI visible instead of silent.
    const std::string prop =
        std::string("OfxImageClipPropRoI_") + kOfxImageEffectSimpleSourceClipName;
    double v[4] = {0.0, 0.0, 0.0, 0.0};
    for (int i = 0; i < 4; ++i) getDouble(&outArgs, prop.c_str(), i, &v[i]);
    sourceRoi->x1 = v[0];
    sourceRoi->y1 = v[1];
    sourceRoi->x2 = v[2];
    sourceRoi->y2 = v[3];
  }
  return st;
}

FakeHost::FramesNeeded FakeHost::getFramesNeeded(double time, const std::string& clip) {
  FramesNeeded answer;
  PropSet inArgs;
  PropSet outArgs;
  setDouble(&inArgs, kOfxPropTime, 0, time);
  // The SDK requires every frame range in outArgs to start at the current frame:
  // a plug-in that answers kOfxStatReplyDefault is then asking for exactly it.
  const std::string prop = std::string("OfxImageClipPropFrameRange_") + clip;
  setDouble(&outArgs, prop.c_str(), 0, time);
  setDouble(&outArgs, prop.c_str(), 1, time);
  answer.status = mainEntry(kOfxImageEffectActionGetFramesNeeded, &outArgs, &inArgs);
  int dimension = 0;
  if (propGetDimensionFn(reinterpret_cast<OfxPropertySetHandle>(&outArgs), prop.c_str(),
                          &dimension) != kOfxStatOK ||
      dimension < 2) {
    return answer;
  }
  for (int i = 0; i + 1 < dimension; i += 2) {
    FrameRangeRequest range;
    getDouble(&outArgs, prop.c_str(), i, &range.start);
    getDouble(&outArgs, prop.c_str(), i + 1, &range.end);
    answer.ranges.push_back(range);
  }
  return answer;
}

OfxStatus FakeHost::destroyInstance() {
  for (int i = 0; i < instanceCount(); ++i) {
    if (impl_->instances[static_cast<size_t>(i)] == impl_->current) return destroyInstanceAt(i);
  }
  return pluginMain(kOfxActionDestroyInstance);
}

OfxStatus FakeHost::unload() {
  const OfxStatus st = pluginMain(kOfxActionUnload);
  releaseDeviceMemory();
  return st;
}

void FakeHost::releaseDeviceMemory() { releaseDeviceMirrors(impl_); }

void FakeHost::fillTimeArgs(void* inArgsPtr, double time, const OfxRectI& window) {
  PropSet* inArgs = static_cast<PropSet*>(inArgsPtr);
  setDouble(inArgs, kOfxPropTime, 0, time);
  setDouble(inArgs, kOfxImageEffectPropRenderScale, 0, 1.0);
  setDouble(inArgs, kOfxImageEffectPropRenderScale, 1, 1.0);
  setInt(inArgs, kOfxImageEffectPropRenderWindow, 0, window.x1);
  setInt(inArgs, kOfxImageEffectPropRenderWindow, 1, window.y1);
  setInt(inArgs, kOfxImageEffectPropRenderWindow, 2, window.x2);
  setInt(inArgs, kOfxImageEffectPropRenderWindow, 3, window.y2);
  setString(inArgs, kOfxImageEffectPropFieldToRender, 0, kOfxImageFieldBoth);
  // The window a host would crop a declared region to; see
  // FakeHost::setSourceCroppedToWindow. Parallel workers keep their own, so this
  // is the host-thread window only.
  if (!impl_->parallel) impl_->lastWindow = window;
}

void FakeHost::setRefuseOtherTimes(bool on) { impl_->refuseOtherTimes = on; }

bool FakeHost::refuseOtherTimes() const { return impl_->refuseOtherTimes; }

std::vector<FakeHost::FetchRecord> FakeHost::fetchLog() const {
  std::lock_guard<std::mutex> lock(impl_->fetchMutex);
  return impl_->fetchLog;
}

void FakeHost::clearFetchLog() {
  std::lock_guard<std::mutex> lock(impl_->fetchMutex);
  impl_->fetchLog.clear();
}

bool FakeHost::setClipFrameRange(const std::string& clip, double first, double last) {
  if (!std::isfinite(first) || !std::isfinite(last) || last < first) return false;
  impl_->clipFrameRanges[clip] = std::make_pair(first, last);
  auto it = impl_->clipByName.find(clip);
  if (it == impl_->clipByName.end() || !it->second) return true;
  PropSet* props = &it->second->props;
  setDouble(props, kOfxImageEffectPropFrameRange, 0, first);
  setDouble(props, kOfxImageEffectPropFrameRange, 1, last);
  setDouble(props, kOfxImageEffectPropUnmappedFrameRange, 0, first);
  setDouble(props, kOfxImageEffectPropUnmappedFrameRange, 1, last);
  return true;
}

bool FakeHost::clipFrameRange(const std::string& clip, double* first, double* last) const {
  auto it = impl_->clipByName.find(clip);
  if (it == impl_->clipByName.end() || !it->second) return false;
  double lo = 0.0;
  double hi = 0.0;
  getDouble(&it->second->props, kOfxImageEffectPropFrameRange, 0, &lo);
  getDouble(&it->second->props, kOfxImageEffectPropFrameRange, 1, &hi);
  if (first) *first = lo;
  if (last) *last = hi;
  return true;
}

void FakeHost::setProjectSize(double width, double height, double pixelAspect) {
  impl_->projectW = width;
  impl_->projectH = height;
  impl_->projectPar = pixelAspect;
  impl_->projectSizeExplicit = true;
  for (EffectObj* effect : impl_->instances) {
    if (!effect) continue;
    setDouble(&effect->props, kOfxImageEffectPropProjectExtent, 0, width);
    setDouble(&effect->props, kOfxImageEffectPropProjectExtent, 1, height);
    setDouble(&effect->props, kOfxImageEffectPropProjectSize, 0, width);
    setDouble(&effect->props, kOfxImageEffectPropProjectSize, 1, height);
    setDouble(&effect->props, kOfxImageEffectPropProjectPixelAspectRatio, 0, pixelAspect);
  }
}

void FakeHost::invalidateImages() {
  impl_->releaseImage(impl_->srcImage);
  impl_->releaseImage(impl_->dstImage);
  impl_->releaseImage(impl_->maskImage);
  impl_->releaseSourceFrames();
}

bool FakeHost::setOpenCL(bool on) {
  if (!on) {
    impl_->clOn = false;
    invalidateImages();
    if (impl_->clQueue) impl_->clInfo.api.ReleaseCommandQueue(impl_->clQueue);
    if (impl_->clContext) impl_->clInfo.api.ReleaseContext(impl_->clContext);
    impl_->clQueue = nullptr;
    impl_->clContext = nullptr;
    return true;
  }
  if (impl_->clOn) return true;

  cl::DeviceInfo info = cl::openDevice();
  if (!info.ok) {
    std::fprintf(stderr, "testkit: no OpenCL device: %s\n", info.error.c_str());
    return false;
  }
  cl::cl_int err = cl::CL_SUCCESS;
  cl::cl_context context = info.api.CreateContext(nullptr, 1, &info.device, nullptr, nullptr, &err);
  if (context == nullptr || err != cl::CL_SUCCESS) {
    std::fprintf(stderr, "testkit: clCreateContext failed (%d)\n", err);
    return false;
  }
  cl::cl_command_queue queue = info.api.CreateCommandQueue(context, info.device, 0, &err);
  if (queue == nullptr || err != cl::CL_SUCCESS) {
    std::fprintf(stderr, "testkit: clCreateCommandQueue failed (%d)\n", err);
    info.api.ReleaseContext(context);
    return false;
  }
  impl_->clInfo = info;
  impl_->clContext = context;
  impl_->clQueue = queue;
  impl_->clOn = true;
  // Both capabilities go on the host property set before describe, because the
  // Support library only lets a descriptor claim a handover the host advertises
  // (ofxsImageEffect.cpp:669-683). A host that offers both is the only shape in
  // which a plug-in can be asked to choose, and that is what the suite needs.
  setString(&impl_->hostProps, kOfxImageEffectPropOpenCLRenderSupported, 0, "true");
  setString(&impl_->hostProps, kOfxImageEffectPropOpenCLSupported, 0, "true");
  invalidateImages();
  return true;
}

bool FakeHost::openclEnabled() const { return impl_->clOn; }

#if defined(OFXPLUGIN_WITH_CUDA)
bool FakeHost::setCuda(bool on) {
  if (!on) {
    impl_->cudaOn = false;
    impl_->releaseImage(impl_->srcImage);
    impl_->releaseImage(impl_->dstImage);
    return true;
  }
  int devices = 0;
  if (cudaGetDeviceCount(&devices) != cudaSuccess || devices <= 0) {
    impl_->cudaOn = false;
    return false;
  }
  impl_->cudaOn = true;
  // The images are rebuilt on the next fetch, which is what attaches mirrors to
  // them; freeing them here keeps a mirror from an earlier, non-device run.
  impl_->releaseImage(impl_->srcImage);
  impl_->releaseImage(impl_->dstImage);
  return true;
}

bool FakeHost::cudaEnabled() const { return impl_->cudaOn; }

bool FakeHost::setCudaStream(bool on) {
  if (!on) {
    impl_->stageTiming = false;
    destroyStageEvents(impl_);
    if (impl_->cudaStream != nullptr) {
      cudaStreamDestroy(static_cast<cudaStream_t>(impl_->cudaStream));
      impl_->cudaStream = nullptr;
    }
    impl_->cudaStreamOn = false;
    return true;
  }
  if (!impl_->cudaOn) return false;
  if (impl_->cudaStream == nullptr) {
    cudaStream_t stream = nullptr;
    if (cudaStreamCreate(&stream) != cudaSuccess) return false;
    impl_->cudaStream = stream;
  }
  impl_->cudaStreamOn = true;
  return true;
}

bool FakeHost::setStageTiming(bool on) {
  if (!on) {
    impl_->stageTiming = false;
    destroyStageEvents(impl_);
    return true;
  }
  if (!impl_->cudaOn || impl_->cudaStream == nullptr) return false;
  if (!ensureStageEvents(impl_)) return false;
  impl_->stageTiming = true;
  return true;
}

void FakeHost::clearStageSamples() {
  impl_->stageTransferMs.clear();
  impl_->stageSynchronisationMs.clear();
}

std::vector<double> FakeHost::stageTransferSamples() const {
  return impl_->stageTransferMs;
}

std::vector<double> FakeHost::stageSynchronisationSamples() const {
  return impl_->stageSynchronisationMs;
}

std::string FakeHost::stageMethod() const {
  return "CUDA events: sync = host wall ms in cudaEventSynchronize waiting for "
         "the plug-in kernel; transfer = destination D2H copy GPU ms after it";
}

bool FakeHost::armStreamSyncProbe() {
  if (impl_->cudaStream == nullptr) return false;
  if (impl_->streamProbeScratch == nullptr) {
    void* scratch = nullptr;
    if (cudaMalloc(&scratch, kStreamProbeBytes) != cudaSuccess) return false;
    impl_->streamProbeScratch = scratch;
  }
  impl_->streamProbeOn = true;
  impl_->streamProbeChecked = false;
  impl_->streamProbeWaited = false;
  impl_->streamProbeQueued = 0;
  return true;
}

bool FakeHost::hostStreamSyncProbeArmed() const { return impl_->streamProbeOn; }

int FakeHost::hostStreamSyncProbeQueued() const { return impl_->streamProbeQueued; }

int FakeHost::hostStreamSyncProbeQuery() const { return impl_->streamProbeQuery; }

double FakeHost::hostStreamSyncProbeMs() const { return impl_->streamProbeMs; }

bool FakeHost::hostStreamSynchronised() const { return impl_->streamProbeWaited; }

const char* FakeHost::cudaDeviceName() const {
  // A fixed buffer, so the caller can print it after this object is gone from the
  // stack frame: the name belongs to the device, not to this host.
  static std::string name;
  cudaDeviceProp props;
  int device = 0;
  if (cudaGetDevice(&device) != cudaSuccess ||
      cudaGetDeviceProperties(&props, device) != cudaSuccess) {
    return "unknown CUDA device";
  }
  name = props.name;
  return name.c_str();
}
#else
bool FakeHost::setCuda(bool) { return false; }
bool FakeHost::cudaEnabled() const { return false; }
bool FakeHost::setCudaStream(bool) { return false; }
bool FakeHost::setStageTiming(bool) { return false; }
void FakeHost::clearStageSamples() {}
std::vector<double> FakeHost::stageTransferSamples() const { return {}; }
std::vector<double> FakeHost::stageSynchronisationSamples() const { return {}; }
std::string FakeHost::stageMethod() const { return "not applicable: no CUDA in this build"; }
bool FakeHost::armStreamSyncProbe() { return false; }
bool FakeHost::hostStreamSyncProbeArmed() const { return false; }
int FakeHost::hostStreamSyncProbeQueued() const { return 0; }
int FakeHost::hostStreamSyncProbeQuery() const { return -1; }
double FakeHost::hostStreamSyncProbeMs() const { return 0.0; }
bool FakeHost::hostStreamSynchronised() const { return false; }
const char* FakeHost::cudaDeviceName() const { return "no CUDA in this build"; }
#endif

void FakeHost::setOpenCLHandover(OpenCLHandover handover) {
  impl_->handover = handover;
  // The images are rebuilt for the new handover: a stale cl_mem from the other
  // mode would be published under a property the plug-in is not reading.
  invalidateImages();
}

OpenCLHandover FakeHost::openclHandover() const { return impl_->handover; }

bool FakeHost::openclImageSupport() const { return impl_->clInfo.imageSupport; }

bool FakeHost::openclDestinationWritten() const { return tlsClDstWritten; }

std::string FakeHost::openclPlatformName() const { return impl_->clInfo.platformName; }

std::string FakeHost::openclDeviceName() const {
  return impl_->clInfo.ok ? impl_->clInfo.deviceName + " (" + impl_->clInfo.deviceVersion + ")"
                          : std::string();
}

bool FakeHost::openclBufferFootprint(unsigned long long* bytes, int* objects) const {
  if (bytes != nullptr) *bytes = 0;
  if (objects != nullptr) *objects = 0;
  if (!impl_->clOn || impl_->clInfo.api.GetMemObjectInfo == nullptr) return false;
  // The size is asked per object, never derived from the frame geometry: the
  // driver rounds a cl_mem up to its own granularity, and that rounding is
  // part of what the path holds.
  const ImageObj* frames[2] = {impl_->srcImage, impl_->dstImage};
  unsigned long long total = 0;
  int count = 0;
  for (const ImageObj* img : frames) {
    if (img == nullptr) continue;
    const cl::cl_mem handle = img->clBuffer != nullptr ? img->clBuffer : img->clImage;
    if (handle == nullptr) continue;
    std::size_t size = 0;
    if (impl_->clInfo.api.GetMemObjectInfo(handle, cl::CL_MEM_SIZE, sizeof(size), &size,
                                          nullptr) != cl::CL_SUCCESS) {
      continue;
    }
    total += size;
    ++count;
  }
  if (count == 0) return false;
  if (bytes != nullptr) *bytes = total;
  if (objects != nullptr) *objects = count;
  return true;
}

void FakeHost::setSourceTimeScale(double scale) {
  impl_->sourceTimeScale = scale;
  // Frames built for the old answer are not this host's frames any more.
  invalidateImages();
}

void FakeHost::setSourcePixels(const std::vector<float>& rgba, int width, int height) {
  impl_->imgW = width;
  impl_->imgH = height;
  impl_->srcRGBA = rgba;
  impl_->srcRGBA.resize(static_cast<size_t>(width) * height * 4, 0.0f);
  invalidateImages();
}

std::vector<float> FakeHost::sourcePixels() const { return impl_->srcRGBA; }

std::map<std::string, std::string> FakeHost::declaredParams() const {
  std::map<std::string, std::string> out;
  for (ParamObj* p : impl_->params) out[p->name] = p->type;
  return out;
}

std::vector<std::string> FakeHost::declaredClips() const {
  std::vector<std::string> out;
  for (ClipObj* c : impl_->clips) out.push_back(c->name);
  return out;
}

std::string FakeHost::descriptorString(const char* property, int index) const {
  char* value = nullptr;
  getString(const_cast<PropSet*>(&impl_->pluginDesc.props), property, index, &value);
  return value ? value : "";
}

int FakeHost::descriptorInt(const char* property, int index) const {
  int value = 0;
  getInt(const_cast<PropSet*>(&impl_->pluginDesc.props), property, index, &value);
  return value;
}

void FakeHost::setHostProfile(HostProfile profile) {
  impl_->profile = profile;
  const HostShape& shape = hostShape(profile);
  // The constructor already wrote the defaults, and the property set is the
  // plug-in's whole view of the host: rewrite the shape's entries rather than
  // leaving a second source of truth.
  setHostInteger(&impl_->hostProps, kOfxImageEffectPropSupportsTiles, shape.tiles ? 1 : 0);
  setHostInteger(&impl_->hostProps, kOfxImageEffectPropSupportsMultiResolution,
                 shape.multiResolution ? 1 : 0);
  setHostInteger(&impl_->hostProps, kOfxImageEffectPropTemporalClipAccess,
                 shape.temporalAccess ? 1 : 0);
  setHostInteger(&impl_->hostProps, kOfxImageEffectHostPropIsBackground,
                 shape.background ? 1 : 0);
  // The API version belongs to the shape too. It was a constant when this
  // function was written, and the contract caught the omission at once: the
  // resolve run presented `supportsTiles=0` with Nuke's 1.2.
  setInt(&impl_->hostProps, kOfxPropAPIVersion, 0, shape.apiMajor);
  setInt(&impl_->hostProps, kOfxPropAPIVersion, 1, shape.apiMinor);
  setString(&impl_->hostProps, kOfxPropLabel, 0, shape.label);
}

HostProfile FakeHost::hostProfile() const { return impl_->profile; }

bool FakeHost::hostSupportsTiles() const { return hostShape(impl_->profile).tiles; }

bool FakeHost::hostSupportsMultiResolution() const {
  return hostShape(impl_->profile).multiResolution;
}

int FakeHost::hostInteger(const char* property, int index) const {
  int value = 0;
  getInt(const_cast<PropSet*>(&impl_->hostProps), property, index, &value);
  return value;
}

void FakeHost::setImageSize(int width, int height) {
  impl_->imgW = width;
  impl_->imgH = height;
  impl_->srcRGBA.assign(static_cast<size_t>(width) * height * 4, 1.0f);
  invalidateImages();
}

void FakeHost::setSourcePlanar(const float* rgb, int width, int height) {
  impl_->imgW = width;
  impl_->imgH = height;
  impl_->srcRGBA.assign(static_cast<size_t>(width) * height * 4, 0.0f);
  for (int i = 0; i < width * height; ++i) {
    impl_->srcRGBA[static_cast<size_t>(i) * 4 + 0] = rgb[static_cast<size_t>(i)];
    impl_->srcRGBA[static_cast<size_t>(i) * 4 + 1] = rgb[static_cast<size_t>(i) + size_t(width) * height];
    impl_->srcRGBA[static_cast<size_t>(i) * 4 + 2] =
        rgb[static_cast<size_t>(i) + size_t(width) * height * 2];
    impl_->srcRGBA[static_cast<size_t>(i) * 4 + 3] = 1.0f;
  }
  invalidateImages();
}

void FakeHost::setSourceConstant(float r, float g, float b, float a) {
  const size_t n = static_cast<size_t>(impl_->imgW) * impl_->imgH;
  impl_->srcRGBA.assign(n * 4, 0.0f);
  for (size_t i = 0; i < n; ++i) {
    impl_->srcRGBA[i * 4 + 0] = r;
    impl_->srcRGBA[i * 4 + 1] = g;
    impl_->srcRGBA[i * 4 + 2] = b;
    impl_->srcRGBA[i * 4 + 3] = a;
  }
  invalidateImages();
}

void FakeHost::setSourceBoundsInset(int pixels) {
  impl_->srcInset = pixels > 0 ? pixels : 0;
  // Only the source changes shape. The destination image and the pixels a
  // previous render left in it stay: a test compares them before and after a
  // rejected render, which is how "half written, then an error" shows up.
  impl_->releaseImage(impl_->srcImage);
}

void FakeHost::setDestinationBoundsInset(int pixels) {
  impl_->dstInset = pixels > 0 ? pixels : 0;
  // Only the destination changes shape, mirroring the source case: the source
  // image stays, and the buffer is rebuilt with a margin so a plug-in that
  // writes outside the declared bounds stays inside the allocation.
  impl_->releaseImage(impl_->dstImage);
}

std::vector<float> FakeHost::destinationBuffer() const {
  if (!impl_->dstImage || impl_->dstImage->depth != ImageDepth::Float) return {};
  // The whole allocation in memory order, margins included. destination() walks
  // the declared bounds; this one shows a write that landed outside them.
  // The canary bytes either side are not part of the answer - they are checked
  // by the guard, and a caller comparing sizes wants the pixels.
  assertCanary(impl_->dstImage, "destinationBuffer()");
  const std::vector<float>& all = impl_->dstImage->floats;
  const size_t first = static_cast<size_t>(impl_->dstImage->guardOffset / 4);
  const size_t count = static_cast<size_t>(impl_->dstImage->allocBytes / 4);
  if (first + count > all.size()) return {};
  return std::vector<float>(all.begin() + static_cast<long>(first),
                            all.begin() + static_cast<long>(first + count));
}

void FakeHost::setMaskConnected(bool on) {
  impl_->maskOn = on;
  // The clip property a plug-in reads with isConnected(), not just the image the
  // host would hand over: a run that renders a baseline without the mask has to
  // leave both answers agreeing.
  for (auto& entry : impl_->clipByName) {
    const std::string& name = entry.first;
    if (name == kOfxImageEffectSimpleSourceClipName || name == kOfxImageEffectOutputClipName) {
      continue;
    }
    setInt(&entry.second->props, kOfxImageClipPropConnected, 0, on ? 1 : 0);
  }
  // Only the mask image changes with the mask's state. The destination is not
  // rebuilt: a run that renders a baseline, then the refused frame, compares the
  // same buffer before and after (references/generators.md §2).
  impl_->releaseImage(impl_->maskImage);
}

void FakeHost::setMaskComponents(MaskComponents kind) {
  impl_->maskKind = kind;
  invalidateImages();
}

void FakeHost::setMaskBoundsInset(int pixels) {
  impl_->maskInset = pixels;
  invalidateImages();
}

bool FakeHost::hasMaskImage() const { return impl_->maskOn && impl_->maskImage != nullptr; }

std::string FakeHost::maskComponents() const {
  return impl_->maskImage ? impl_->maskImage->componentKind : std::string();
}

OfxRectI FakeHost::maskBounds() const {
  const ImageObj* img = impl_->maskImage;
  if (!img || img->w <= 0) return OfxRectI{0, 0, 0, 0};
  return OfxRectI{img->originX, img->originY, img->originX + img->w, img->originY + img->h};
}

long long FakeHost::maskRowBytes() const {
  return impl_->maskImage ? impl_->maskImage->rowBytes : 0;
}

float FakeHost::maskValueAt(int x, int y) const {
  const ImageObj* img = impl_->maskImage;
  if (!img || img->w <= 0 || img->readData == nullptr) return -1.0f;
  if (x < img->originX || x >= img->originX + img->w || y < img->originY ||
      y >= img->originY + img->h) {
    return -1.0f;
  }
  // Decoded the way the plug-in could have read it: through the image's own
  // read-back pitch, from the alpha channel (the last component), not channel 0.
  const int channels = img->componentKind == kOfxImageComponentRGBA ? 4
                       : img->componentKind == kOfxImageComponentRGB ? 3
                                                                     : 1;
  if (channels == 3) return -1.0f;   // no alpha channel: not a mask a plug-in can read
  const char* row = img->readData + static_cast<long long>(y - img->originY) * img->readPitch;
  const char* px = row + static_cast<long long>(x - img->originX) * img->bpp;
  return decodeComponent(px + (channels - 1) * 4, ImageDepth::Float);
}

void FakeHost::setSourceCroppedToWindow(bool on) {
  impl_->cropSource = on;
  // The source changes shape with the window, so the cached image goes.
  impl_->releaseImage(impl_->srcImage);
}

void FakeHost::setPaddedRows(bool on) {
  impl_->padded = on;
  invalidateImages();
}

void FakeHost::setNegativePitch(bool on) {
  impl_->negativePitch = on;
  invalidateImages();
}

void FakeHost::setImageOrigin(ImageOrigin o) {
  impl_->origin = o;
  invalidateImages();
}

void FakeHost::setImageDepth(ImageDepth depth) {
  impl_->depth = depth;
  // A host announces the format on the clips before the render action; a plug-in
  // that validates the clip instead of the image has to see the same answer.
  for (const char* name : {kOfxImageEffectSimpleSourceClipName, kOfxImageEffectOutputClipName}) {
    auto it = impl_->clipByName.find(name);
    if (it != impl_->clipByName.end()) {
      setString(&it->second->props, kOfxImageEffectPropPixelDepth, 0, depthFromImage(depth));
    }
  }
  invalidateImages();
}

ImageDepth FakeHost::imageDepth() const { return impl_->depth; }

void FakeHost::setDestinationByteImage(bool on) {
  impl_->byteDst = on;
  // The host announces the output format on the clip before the render action,
  // not when the image is fetched; a plug-in that validates the clip first
  // would otherwise see a stale depth.
  auto it = impl_->clipByName.find(kOfxImageEffectOutputClipName);
  if (it != impl_->clipByName.end()) {
    setString(&it->second->props, kOfxImageEffectPropPixelDepth, 0,
              on ? kOfxBitDepthByte : kOfxBitDepthFloat);
  }
  invalidateImages();
}

int FakeHost::imageWidth() const { return impl_->imgW; }
int FakeHost::imageHeight() const { return impl_->imgH; }

long long FakeHost::destinationRowBytes() const {
  return impl_->dstImage ? impl_->dstImage->rowBytes : 0;
}

namespace {

std::vector<float> snapshotImage(const ImageObj* img) {
  if (!img || img->w <= 0 || img->readData == nullptr) return {};
  std::vector<float> out(static_cast<size_t>(img->w) * img->h * 4, 0.0f);
  const long long unit = img->bpp / 4;
  for (int y = 0; y < img->h; ++y) {
    const char* row = img->readData + static_cast<long long>(y) * img->readPitch;
    for (int x = 0; x < img->w; ++x) {
      for (int c = 0; c < 4; ++c) {
        out[(static_cast<size_t>(y) * img->w + x) * 4 + c] =
            decodeComponent(row + static_cast<long long>(x) * img->bpp + c * unit, img->depth);
      }
    }
  }
  return out;
}

} // namespace

std::vector<float> FakeHost::destination() const {
  assertCanary(impl_->dstImage, "destination()");
  return snapshotImage(impl_->dstImage);
}

std::vector<FakeHost::RenderRecord> FakeHost::renderConcurrently(
    const std::vector<int>& instances, int iterations, const OfxRectI& window) {
  std::vector<RenderRecord> out;
  if (instances.empty() || iterations <= 0) return out;

  impl_->parallel = true;
  std::vector<std::vector<RenderRecord>> perWorker(instances.size());
  std::vector<std::thread> workers;
  workers.reserve(instances.size());
  for (size_t t = 0; t < instances.size(); ++t) {
    const int index = instances[t];
    workers.emplace_back([this, t, index, iterations, window, &perWorker]() {
      tlsEffect = (index >= 0 && index < static_cast<int>(impl_->instances.size()))
                      ? impl_->instances[static_cast<size_t>(index)]
                      : nullptr;
      tlsImages = ThreadImages{};
      for (int k = 0; k < iterations; ++k) {
        RenderRecord record;
        record.instance = index;
        // Distinct times per worker: a host renders different frames at once,
        // and a plug-in that caches per-time state shows up here.
        record.time = 1.0 + static_cast<double>(k) + 0.125 * static_cast<double>(t);
        record.status = render(record.time, window);
        // render() checks its own thread's image; the record keeps the pixels,
        // so a breach that happened between the render and this copy would go
        // unseen without a second look at this thread's destination.
        assertCanary(tlsImages.dst, "a concurrent render");
        record.pixels = snapshotImage(tlsImages.dst);
        perWorker[t].push_back(std::move(record));
      }
      impl_->releaseImage(tlsImages.src);
      impl_->releaseImage(tlsImages.dst);
      tlsImages = ThreadImages{};
      tlsEffect = nullptr;
    });
  }
  for (std::thread& worker : workers) worker.join();
  impl_->parallel = false;

  for (std::vector<RenderRecord>& records : perWorker) {
    for (RenderRecord& record : records) out.push_back(std::move(record));
  }
  return out;
}

bool FakeHost::setClipProperty(const std::string& clip, const std::string& name,
                               const std::string& value) {
  auto it = impl_->clipByName.find(clip);
  if (it == impl_->clipByName.end() || !it->second) return false;
  return setString(&it->second->props, name.c_str(), 0, value.c_str()) == kOfxStatOK;
}

std::string FakeHost::clipProperty(const std::string& clip, const std::string& name) const {
  auto it = impl_->clipByName.find(clip);
  if (it == impl_->clipByName.end() || !it->second) return std::string();
  char* value = nullptr;
  if (getString(&it->second->props, name.c_str(), 0, &value) != kOfxStatOK || !value) {
    return std::string();
  }
  return std::string(value);
}

bool FakeHost::setParam(const std::string& name, const std::string& value) {
  ParamObj* p = ensureParam(impl_->current, name);
  if (!p) return false;
  // Go through the parameter suite instead of writing ParamObj's fields. This
  // is the call Support's OFX::DoubleParam::setValueAtTime makes, so a suite
  // that reads its arguments wrongly fails a normal --set test instead of
  // waiting for a plug-in that writes a parameter back.
  OfxParamHandle handle = reinterpret_cast<OfxParamHandle>(&p->props);
  if (p->type == kOfxParamTypeDouble) {
    return paramSetValueAtTimeFn(handle, 0.0, std::atof(value.c_str())) == kOfxStatOK;
  }
  if (p->type == kOfxParamTypeInteger || p->type == kOfxParamTypeBoolean ||
      p->type == kOfxParamTypeChoice) {
    return paramSetValueAtTimeFn(handle, 0.0, std::atoi(value.c_str())) == kOfxStatOK;
  }
  if (p->type == kOfxParamTypeString) {
    return paramSetValueAtTimeFn(handle, 0.0, value.c_str()) == kOfxStatOK;
  }
  if (p->type == kOfxParamTypeRGB || p->type == kOfxParamTypeRGBA) {
    const bool rgba = p->type == kOfxParamTypeRGBA;
    double c[4] = {0.0, 0.0, 0.0, 0.0};
    if (std::sscanf(value.c_str(), "%lf,%lf,%lf,%lf", &c[0], &c[1], &c[2], &c[3]) <
        (rgba ? 4 : 3)) {
      return false;
    }
    return rgba ? paramSetValueAtTimeFn(handle, 0.0, c[0], c[1], c[2], c[3]) == kOfxStatOK
                : paramSetValueAtTimeFn(handle, 0.0, c[0], c[1], c[2]) == kOfxStatOK;
  }
  return false;
}

bool FakeHost::setParamKeyframes(const std::string& name, const std::vector<double>& times,
                                 const std::vector<double>& values) {
  ParamObj* p = ensureParam(impl_->current, name);
  if (!p || p->type != kOfxParamTypeDouble) return false;
  if (times.empty() || times.size() != values.size()) return false;
  for (size_t i = 1; i < times.size(); ++i) {
    if (!(times[i] > times[i - 1])) return false;
  }
  p->keys.clear();
  for (size_t i = 0; i < times.size(); ++i) p->keys.emplace_back(times[i], values[i]);
  return true;
}

bool FakeHost::paramValueAtTime(const std::string& name, double time, double* value) const {
  const ParamObj* p = nullptr;
  if (impl_->current) {
    auto it = impl_->current->params.find(name);
    if (it != impl_->current->params.end()) p = it->second;
  }
  if (!p) {
    auto tmpl = impl_->pluginDesc.params.find(name);
    if (tmpl != impl_->pluginDesc.params.end()) p = tmpl->second;
  }
  if (!p || !value) return false;
  // Through the suite, not through the field: this is the call a plug-in makes.
  OfxParamHandle handle =
      reinterpret_cast<OfxParamHandle>(&const_cast<ParamObj*>(p)->props);
  return paramGetValueAtTimeFn(handle, time, value) == kOfxStatOK;
}

bool FakeHost::pressParam(const std::string& name) {
  if (impl_->instances.empty() || !impl_->current) return false;
  ParamObj* p = ensureParam(impl_->current, name);
  if (!p) return false;
  // The action a host sends when a user clicks a button. The property set is
  // what Support's InstanceChangedArgs reads: type and name of the changed
  // object, the reason, the time and the render scale. A push button also has
  // to be declared with kOfxPropIsInteractive; that is the plug-in's job.
  PropSet inArgs;
  setString(&inArgs, kOfxPropType, 0, kOfxTypeParameter);
  setString(&inArgs, kOfxPropName, 0, name.c_str());
  setString(&inArgs, kOfxPropChangeReason, 0, kOfxChangeUserEdited);
  setDouble(&inArgs, kOfxPropTime, 0, 0.0);
  setDouble(&inArgs, kOfxImageEffectPropRenderScale, 0, 1.0);
  setDouble(&inArgs, kOfxImageEffectPropRenderScale, 1, 1.0);
  const OfxStatus st = mainEntry(kOfxActionInstanceChanged, nullptr, &inArgs);
  // A notification is a success unless the plug-in rejects it; Support answers
  // kOfxStatReplyDefault when the action was handled.
  return st != kOfxStatFailed && st != kOfxStatErrBadHandle;
}

bool FakeHost::paramIsSet(const std::string& name) const {
  const ParamObj* p = nullptr;
  if (impl_->current) {
    auto it = impl_->current->params.find(name);
    if (it != impl_->current->params.end()) p = it->second;
  }
  if (!p) {
    auto tmpl = impl_->pluginDesc.params.find(name);
    if (tmpl != impl_->pluginDesc.params.end()) p = tmpl->second;
  }
  return p != nullptr && p->isSet;
}

bool FakeHost::paramSecret(const std::string& name) const {
  const ParamObj* p = nullptr;
  if (impl_->current) {
    auto it = impl_->current->params.find(name);
    if (it != impl_->current->params.end()) p = it->second;
  }
  if (!p) {
    auto tmpl = impl_->pluginDesc.params.find(name);
    if (tmpl != impl_->pluginDesc.params.end()) p = tmpl->second;
  }
  if (!p) return false;
  int value = 0;
  getInt(const_cast<PropSet*>(&p->props), kOfxParamPropSecret, 0, &value);
  return value != 0;
}

std::string FakeHost::paramValue(const std::string& name) const {
  const ParamObj* p = nullptr;
  if (impl_->current) {
    auto it = impl_->current->params.find(name);
    if (it != impl_->current->params.end()) p = it->second;
  }
  if (!p) {
    auto tmpl = impl_->pluginDesc.params.find(name);
    if (tmpl != impl_->pluginDesc.params.end()) p = tmpl->second;
  }
  if (!p) return std::string();
  char text[256];
  ParamObj* mutableParam = const_cast<ParamObj*>(p);
  if (p->type == kOfxParamTypeDouble) {
    std::snprintf(text, sizeof(text), "%g", paramDouble(mutableParam));
    return text;
  }
  if (p->type == kOfxParamTypeInteger || p->type == kOfxParamTypeBoolean ||
      p->type == kOfxParamTypeChoice) {
    std::snprintf(text, sizeof(text), "%d", paramInt(mutableParam));
    return text;
  }
  if (p->type == kOfxParamTypeString) {
    return paramString(mutableParam);
  }
  if (p->type == kOfxParamTypeRGB || p->type == kOfxParamTypeRGBA) {
    const int count = (p->type == kOfxParamTypeRGBA) ? 4 : 3;
    double c[4] = {0.0, 0.0, 0.0, 0.0};
    paramColor(mutableParam, c, count);
    if (count == 4) {
      std::snprintf(text, sizeof(text), "%g,%g,%g,%g", c[0], c[1], c[2], c[3]);
    } else {
      std::snprintf(text, sizeof(text), "%g,%g,%g", c[0], c[1], c[2]);
    }
    return text;
  }
  return std::string();
}

std::vector<std::string> FakeHost::paramOptions(const std::string& name) const {
  std::vector<std::string> out;
  const ParamObj* p = nullptr;
  auto tmpl = impl_->pluginDesc.params.find(name);
  if (tmpl != impl_->pluginDesc.params.end()) {
    p = tmpl->second;
  } else if (impl_->current) {
    auto it = impl_->current->params.find(name);
    if (it != impl_->current->params.end()) p = it->second;
  }
  if (!p) return out;
  for (int i = 0;; ++i) {
    const Value* v = slotConst(const_cast<PropSet*>(&p->props), kOfxParamPropChoiceOption, i);
    if (!v || v->kind != kString) break;
    out.push_back(v->s);
  }
  return out;
}

bool FakeHost::setParamForInstance(int index, const std::string& name, const std::string& value) {
  if (index < 0 || index >= static_cast<int>(impl_->instances.size())) return false;
  EffectObj* saved = impl_->current;
  impl_->current = impl_->instances[static_cast<size_t>(index)];
  const bool ok = setParam(name, value);
  impl_->current = saved;
  return ok;
}

std::vector<std::string> FakeHost::messages() const {
  std::lock_guard<std::mutex> lock(gMessageMutex);
  return impl_->messages;
}

std::string FakeHost::messageText() const {
  std::string out;
  for (const std::string& m : impl_->messages) {
    out += m;
    out += '\n';
  }
  return out;
}

void FakeHost::resetProgress() {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  impl_->progressStartCalls = 0;
  impl_->progressStarts = 0;
  impl_->progressEnds = 0;
  impl_->progressActive = false;
  impl_->progressProtocolViolation = false;
  // progressFailNextStart is configuration, not a counter: a caller sets it
  // immediately before the render it wants to fail, so resetProgress keeps it.
  impl_->progressLabel.clear();
  impl_->progressUpdates.clear();
}

void FakeHost::resetAbortPolls() {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  impl_->abortPolls = 0;
}

void FakeHost::setAbortAfter(int polls) {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  impl_->abortAfter = polls > 0 ? polls : 0;
}

void FakeHost::setProgressCancel(bool on) {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  impl_->progressCancel = on;
}

void FakeHost::failNextProgressStart() {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  impl_->progressFailNextStart = true;
}

int FakeHost::progressStartCalls() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressStartCalls;
}

int FakeHost::progressStarts() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressStarts;
}

int FakeHost::progressEnds() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressEnds;
}

bool FakeHost::progressActive() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressActive;
}

bool FakeHost::progressProtocolViolation() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressProtocolViolation;
}

std::string FakeHost::progressLabel() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressLabel;
}

std::vector<double> FakeHost::progressUpdates() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->progressUpdates;
}

int FakeHost::abortPolls() const {
  std::lock_guard<std::mutex> lock(impl_->progressMutex);
  return impl_->abortPolls;
}

} // namespace testkit
