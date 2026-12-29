// SPDX-License-Identifier: BSD-3-Clause
//
// A hand-written OFX host, small enough to read in one sitting.
//
// It serves the five suites the OpenFX Support library insists on
// (kOfxPropertySuite, kOfxImageEffectSuite, kOfxParameterSuite,
// kOfxMultiThreadSuite, kOfxMemorySuite) plus the message suite, and it
// implements the object model those suites address: one plug-in descriptor,
// any number of effect instances each with its own parameter values, the clips
// declared once through the descriptor, and the source/destination images
// handed to a render.
//
// What it is for: driving a real .ofx through describe, describeInContext,
// createInstance, isIdentity, render, destroyInstance and unload inside a
// process with no host application, so a plug-in's declarations, status codes
// and pixels can be asserted in CI. It holds more than one instance at a time
// and can render them from several threads, because the declared render thread
// safety is a claim about exactly that.
//
// The property set it publishes is the subset its own suites read; the full
// list an OFX 1.4 plug-in may read is in references/testing-layers.md §5 item 6,
// and a plug-in that probes past this host gets a missing property, not a wrong
// one. What it is not: a conformant host. See references/testing-layers.md L3 for what it
// cannot prove (clip preferences, proxy arithmetic, and how a real host presents
// errors). The host shape is an input, not a constant - setHostProfile presents
// the tiles + multi-resolution host or the one that reports neither - but a
// profile is still this harness talking, not the host application. It is a
// contract test, not a certification.

#pragma once

#include <map>
#include <string>
#include <vector>

#include "ofxCore.h"
#include "ofxImageEffect.h"

namespace testkit {

struct Impl; // defined in fake_host.cpp

// Which row `kOfxImagePropData` addresses. This is a separate axis from the
// stride's sign: a host may hand out a top-down framebuffer while `bounds`
// still starts at y1 (what a plug-in that assumes top-down gets wrong, and a
// plug-in that trusts the pointer gets right), so the two have to be settable
// independently to build that layout at all.
enum class ImageOrigin { Bottom, Top };

// The pixel layout of the images a run hands over. OFX names four depths; the
// three below are the ones a plug-in can realistically declare and render, and
// the harness can present any of them. "Declares RGBA16F" is not a claim until a
// half image actually arrives, and neither is "declares RGBA8".
//
// A half image is stored as its 16-bit pattern and converted through float on
// the way in and out, which is exact in both directions. A byte image carries
// code values: OFX leaves their meaning to the host's colour management, so the
// harness treats the frame's floats as code values (round to nearest, clamp to
// [0, 255]) - the same rule the plug-in's byte path applies.
enum class ImageDepth { Float, Half, Byte };

// The --depth value ("float", "half", "byte") and back; nullptr/unknown for
// anything else, so a typo is a usage error rather than a silent default.
const char* imageDepthName(ImageDepth depth);
bool parseImageDepth(const std::string& name, ImageDepth* out);
// The value as an image at this depth would store it, for a test that computes
// what a render must produce.
float quantiseToDepth(float value, ImageDepth depth);

// Which of the two OpenCL handovers ofxGPURender.h defines the host presents.
// Buffers put a cl_mem in kOfxImagePropData and keep rowBytes; Images put a
// cl_mem image2d_t in kOfxImageEffectPropOpenCLImage and have no row stride at
// all. A host may support either, so the harness has to be able to be both.
enum class OpenCLHandover { Buffers, Images };

// The host shape a run presents. Real hosts disagree about this, and the
// disagreement is in the dumps: `openfx-misc`'s `README-hosts.txt` records
// Resolve Lite 16 as API 1.4 with `supportsTiles=0` (and no multi-resolution),
// Nuke 10 as API 1.2 with `supportsTiles=1` and `temporalClipAccess=1`. A
// plug-in that only ever meets one shape is only tested against one host, so
// the profile is an axis of the run rather than a constant in the harness.
//
// One process can hold one host (OFX's OfxSetHost ignores every call after the
// first), so a run covers one profile; a suite that wants both runs the
// harness twice, once per profile.
// The host shapes this harness can present. Not invented: the two that differ
// in tiling come from openfx-misc's README-hosts.txt dumps (Resolve Lite 16:
// no tiles, no multi-resolution), and the third is the background-renderer shape
// NatronRenderer presents - the one host that has actually rendered a bundle
// here (evidence/2026-11-24-windows/), where isBackground is 1 because there is
// no UI to talk to.
enum class HostProfile { Nuke, Resolve, Natron };

// A profile as data, so the property set and the assertion in the contract read
// the same table instead of a chain of ternaries drifting apart.
struct HostShape {
  const char* key;      // the --host-profile value
  const char* label;    // kOfxPropLabel
  // kOfxPropAPIVersion, from the host's own dump where one exists: Resolve Lite
  // 16 reports 1.4 and Nuke 10 reports 1.2, and a plug-in that branches on the
  // number has to meet both. Natron's dump is not in README-hosts.txt, so its
  // profile keeps the level this harness was written against.
  int apiMajor;
  int apiMinor;
  bool tiles;           // kOfxImageEffectPropSupportsTiles
  bool multiResolution; // kOfxImageEffectPropSupportsMultiResolution
  bool temporalAccess;  // kOfxImageEffectPropTemporalClipAccess
  bool background;      // kOfxImageEffectHostPropIsBackground
};

const HostShape& hostShape(HostProfile profile);
const char* hostProfileName(HostProfile profile);

// Which component set a mask image carries. Alpha (one float per pixel) and Rgba
// (four, the mask in the alpha channel) are the two a plug-in can read; Rgb is the
// third, an unsupported mask that a plug-in must refuse rather than read through
// the wrong channel count. See FakeHost::setMaskComponents.
enum class MaskComponents { Alpha, Rgba, Rgb };

class FakeHost {
public:
  FakeHost();
  ~FakeHost();
  FakeHost(const FakeHost&) = delete;
  FakeHost& operator=(const FakeHost&) = delete;

  // The host shape this process presents. Must happen before attach(): the
  // properties are read during describe.
  //
  // The profile is what the plug-in *sees*, not what the harness is allowed to
  // do: a host that reports supportsTiles=0 still renders windows that are not
  // the whole frame when its own region of definition is smaller (a crop, a
  // proxy), so the harness keeps every window check and the profile only
  // changes the host's declared capabilities.
  void setHostProfile(HostProfile profile);

  // Make every property write of this name fail with kOfxStatErrUnknown, which
  // is what a host that does not know a 1.5.1 or GPU capability answers (Resolve
  // 21.2.0.5 does exactly that for kOfxImageEffectPropCPURenderSupported). Call
  // before attach(): the write happens during describe.
  void rejectProperty(const char* name);
  HostProfile hostProfile() const;
  bool hostSupportsTiles() const;
  bool hostSupportsMultiResolution() const;
  // A host property as the plug-in reads it through the property suite. Used to
  // prove the profile reached the property set instead of being assumed. `index`
  // addresses a two-component property like kOfxPropAPIVersion, which is why the
  // API version can be asserted whole rather than only its major.
  int hostInteger(const char* property, int index = 0) const;

  // Calls the plug-in's setHost(). Must happen before load().
  void attach(OfxPlugin* plugin);

  OfxStatus load();
  OfxStatus describe();
  OfxStatus describeInContext(const char* context);
  OfxStatus createInstance(const char* context);
  // Creates one more instance and returns its index, or -1 when the plug-in
  // refuses. A host really does hold several instances at once; the contract
  // test uses this to check that two instances keep separate parameter values.
  int createInstanceIndexed(const char* context);
  // Makes the instance at `index` the one that receives isIdentity/render/
  // destroyInstance; -1 (or an out-of-range index) selects none.
  void selectInstance(int index);
  int instanceCount() const;
  // What the host wrote on the current instance's property set, read back
  // through the property suite a plug-in uses (`references/testing-layers.md` §5).
  bool instanceHas(const char* property) const;
  std::string instanceString(const char* property, int index = 0) const;
  int instanceInt(const char* property, int index = 0) const;
  double instanceDouble(const char* property, int index = 0) const;
  const void* instancePointer(const char* property) const;
  OfxStatus destroyInstanceAt(int index);

  // Sets a parameter on one instance without changing the selected instance.
  bool setParamForInstance(int index, const std::string& name, const std::string& value);

  // One render performed by renderConcurrently(); `pixels` is the destination
  // read back tightly packed, top-down, RGBA float.
  struct RenderRecord {
    int instance = -1;
    double time = 0.0;
    OfxStatus status = kOfxStatOK;
    std::vector<float> pixels;
  };
  // Renders `iterations` frames on one thread per entry of `instances`, each
  // thread bound to that instance (the same index repeated means the same
  // instance from several threads). Each worker gets its own source and
  // destination images, so a race reported here belongs to the plug-in.
  std::vector<RenderRecord> renderConcurrently(const std::vector<int>& instances, int iterations,
                                               const OfxRectI& window);
  // On kOfxStatOK the identity clip name is written to *identityClip (the
  // host-side outArgs property is kOfxPropName).
  OfxStatus isIdentity(double time, const OfxRectI& window, std::string* identityClip);
  OfxStatus render(double time, const OfxRectI& window);
  // The same render with the two hints OFX 1.5.1 added set the way a host that
  // is filling a thumbnail sets them: kOfxImageEffectPropThumbnailRender and
  // kOfxImageEffectPropNoSpatialAwareness, both "true". A plug-in that declared
  // support for the second has to keep going and keep the frame the same.
  OfxStatus renderThumbnail(double time, const OfxRectI& window);
  // Sends kOfxImageEffectActionGetRegionsOfInterest and reads the answer for the
  // source clip. The plug-in reports the answer through the Support library as
  // one property per clip ("OfxImageClipPropRoI_<clip>"), so this is the only
  // way a test sees it: `sourceRoi` is written only when the action answered
  // kOfxStatOK, i.e. when the plug-in actually set a region. A plug-in that
  // leaves the region alone answers kOfxStatReplyDefault and is visible as such.
  OfxStatus getRegionsOfInterest(double time, const OfxRectD& requested, OfxRectD* sourceRoi);

  struct FrameRangeRequest {
    double start = 0.0;
    double end = 0.0;
  };
  struct FramesNeeded {
    // kOfxStatOK when the plug-in set a range, kOfxStatReplyDefault when it
    // left the initialized current-frame range alone, or an error status.
    OfxStatus status = kOfxStatErrBadHandle;
    // The outArgs ranges in the order the plug-in wrote them, defaulted to
    // time..time before the call exactly as the SDK requires.
    std::vector<FrameRangeRequest> ranges;
  };
  // Sends kOfxImageEffectActionGetFramesNeeded for `clip` and records what the
  // plug-in asks for. The outArgs property is initialized to the current frame
  // (time..time) before the call, which is the SDK's required default, so a
  // plug-in that answers default still leaves an observable request.
  FramesNeeded getFramesNeeded(double time,
                               const std::string& clip = kOfxImageEffectSimpleSourceClipName);
  OfxStatus destroyInstance();
  OfxStatus unload();

  // Declarations observed during describeInContext: parameter name -> the type
  // string passed to paramDefine, and clip names in declaration order.
  std::map<std::string, std::string> declaredParams() const;
  std::vector<std::string> declaredClips() const;

  // Reads a property the plug-in set on its descriptor (e.g.
  // kOfxImageEffectPropSupportedContexts, kOfxImageEffectPropCudaRenderSupported).
  std::string descriptorString(const char* property, int index = 0) const;
  int descriptorInt(const char* property, int index = 0) const;

  // Image setup. The default is a 64x48 RGBA32F constant-colour source.
  void setImageSize(int width, int height);
  // Publishes a source region of definition inset by `pixels` on every side
  // while the buffer keeps its size, the way a cropped or transition input
  // arrives. Image::getPixelAddress() then refuses the margin, so a render
  // window over the full buffer covers pixels the source does not have. The
  // destination image is left alone, so a test can compare its pixels across a
  // rejected render.
  void setSourceBoundsInset(int pixels);
  // Publishes a destination region of definition inset by `pixels` on every
  // side while the render window still covers the full frame, the way a proxy or
  // wrong bounds looks from the write side. A plug-in that addresses the
  // destination through (window - bounds) then writes outside the pixels it was
  // given; the buffer carries a margin, so that write is a pixel change the test
  // can see instead of a heap overflow. destinationBuffer() reads it back.
  void setDestinationBoundsInset(int pixels);
  // A host that ignores the region the plug-in declared in
  // kOfxImageEffectActionGetRegionsOfInterest hands over only the window it asked
  // for: the source image is cropped to that window, so a plug-in that reads
  // outside it reads pixels the host never supplied. Off by default - the host
  // then hands over the whole frame, which is the context a host that honours
  // the declaration gives. Host thread only (not for renderConcurrently).
  void setSourceCroppedToWindow(bool on);
  // The mask clip. Any clip a plug-in declares that is neither the source nor the
  // output is the mask here: `on` makes it connected and gives it an image; off
  // (the default) leaves the clip declared with kOfxImageClipPropConnected=0, so
  // the optional-clip path is the one that runs. An Alpha mask carries one float
  // per pixel; an RGBA mask carries four, with the mask value in the alpha
  // channel and markers elsewhere. `pixels` insets the mask's bounds inside the
  // frame on every side, so a plug-in has to map the mask's bounds into the
  // destination's coordinates instead of assuming they cover the window.
  //
  // The image's pitch is padded and is not the destination's: 4, 12 or 16 bytes a
  // pixel against 16 with a different row stride, so a plug-in that steps with
  // the output's rowBytes reads the wrong row (references/generators.md §2).
  void setMaskConnected(bool on);
  void setMaskComponents(MaskComponents kind);
  void setMaskBoundsInset(int pixels);
  bool hasMaskImage() const;
  std::string maskComponents() const;
  OfxRectI maskBounds() const;
  long long maskRowBytes() const;
  // The value the mask image holds at frame pixel (x, y), decoded through its own
  // pitch and alpha channel; -1 when the pixel is outside the mask's bounds.
  float maskValueAt(int x, int y) const;
  void setSourcePlanar(const float* rgb, int width, int height); // 3 channels
  void setSourceConstant(float r, float g, float b, float a);
  void setPaddedRows(bool on);           // rowBytes > width*16, poisoned margin
  void setNegativePitch(bool on);        // rowBytes < 0
  void setImageOrigin(ImageOrigin o);    // which row kOfxImagePropData addresses
  void setDestinationByteImage(bool on); // hand the plug-in a byte image
  // Both images - source and destination - at `depth`. The clip properties are
  // updated with them, the way a host announces the working format before the
  // render action, and the cached images are rebuilt.
  void setImageDepth(ImageDepth depth);
  ImageDepth imageDepth() const;

  // Replaces the source frame with `rgba` (tight, top-down, RGBA float) at
  // `width` x `height`. The default is one constant colour over 64x48, which
  // cannot show an addressing mistake: every pixel is the same, so a plug-in
  // that reads the wrong one still matches. A test that cares about addressing
  // sets a gradient and computes the expected frame from sourcePixels().
  void setSourcePixels(const std::vector<float>& rgba, int width, int height);
  std::vector<float> sourcePixels() const;

  // Teaches the host that its source clip is a sequence, not a still: with a
  // non-zero `scale`, the frame served for the source clip at time t is the base
  // frame times (1 + scale * t), so the frame at t-1 differs from the frame at t.
  // That is what a temporal effect needs before its picture can be graded frame
  // to frame - the clip fetch honoured no time before this, so a plug-in asking
  // for its neighbour frame got the current one and only its parameter reads
  // could be graded (references/temporal-effects.md section 3).
  //
  // One image per time is built on first request and kept until the layout
  // changes, because a plug-in holds two frames at once. Host thread only, and
  // not for renderConcurrently: one image per time is shared, not per worker.
  // 0, the default, leaves every existing run on the still it had.
  void setSourceTimeScale(double scale);

  // Refuses `clipGetImage` for any time other than the one the current render
  // was asked for (`kOfxStatFailed`). A host that does not allow random
  // temporal access answers that way; a temporal plug-in's fallback branch then
  // has a real test. Off by default: every existing run keeps the permissive
  // host that serves any time.
  void setRefuseOtherTimes(bool on);
  bool refuseOtherTimes() const;

  // One source/clip image fetch, in call order. `renderTime` is the time of the
  // render that made the call (0 when fetched outside a render). A cache test
  // reads these counts and times instead of assuming a fetch happened.
  struct FetchRecord {
    std::string clip;
    double time = 0.0;
    double renderTime = 0.0;
    bool refused = false;
  };
  std::vector<FetchRecord> fetchLog() const;
  void clearFetchLog();

  // Sets the clip's published frame range (`OfxImageEffectPropFrameRange`, and
  // the unmapped range) the way a host states where a clip has images. The
  // range can be fractional; the property set keeps it verbatim. Returns false
  // for a non-finite bound or last < first. A clip that is not defined yet is
  // kept as a pending range and applied when describeInContext defines it.
  bool setClipFrameRange(const std::string& clip, double first, double last);
  bool clipFrameRange(const std::string& clip, double* first, double* last) const;

  // The project resolution reported on every instance before createInstance:
  // kOfxImageEffectPropProjectExtent, ProjectSize, ProjectOffset and
  // ProjectPixelAspectRatio. Without this call the project size follows the
  // image size (the source/timeline-default case); an explicit call reports a
  // timeline resolution different from the source image, which is what a
  // full-frame plug-in reads from a scaled or cropped source.
  void setProjectSize(double width, double height, double pixelAspect = 1.0);

  // Hands the plug-in a real OpenCL device: `on` opens the loader named by
  // OPENCL_LOADER_LIB (default libOpenCL.so.1), creates one context and one
  // command queue, and from then on every image is carried by a cl_mem handed
  // over in kOfxImagePropData, with the queue in
  // kOfxImageEffectPropOpenCLCommandQueue and kOfxImageEffectPropOpenCLEnabled=1
  // on every render - the OpenCL Buffers shape of ofxGPURender.h. Returns false,
  // leaving the host as it was, when the machine has no platform or device.
  //
  // The host keeps its own copy of every frame: the cl_mem is created with
  // CL_MEM_COPY_HOST_PTR, and render() reads the destination buffer back after
  // the plug-in returns, so destination() stays the harness's view. The
  // destination buffer is seeded with a byte pattern before the render, which is
  // what makes openclDestinationWritten() answerable.
  bool setOpenCL(bool on);
  bool openclEnabled() const;
  // Hands the plug-in device pointers instead of host ones: every image gets a
  // CUDA block on the device, kOfxImageEffectPropCudaEnabled is 1 in the render's
  // inArgs, and the pixels are copied in before and back after the render. False
  // when no device answers, which a run has to treat as a failure rather than as
  // a CPU fallback - a plug-in that quietly renders on the CPU looks identical.
  //
  // This is what references/cuda-streams-and-memory.md §2 is about: until it existed, no contract run
  // had ever written the CUDA branch of a plug-in, so the label could say
  // CUDA_ONLY in a policy test and never in a render.
  bool setCuda(bool on);
  bool cudaEnabled() const;
  // Also supply kOfxImageEffectPropCudaStream, so the "host stream vs own
  // stream" half of the stream contract has a run behind it. Needs setCuda.
  bool setCudaStream(bool on);
  // Per-render CUDA stage samples for the frame benchmark: with a host stream,
  // render() brackets the plug-in call and the destination download with timing
  // events, records the GPU duration of the D2H copy, and records the host wall
  // time spent blocked in cudaEventSynchronize. Needs setCuda(true) and
  // setCudaStream(true); false leaves stage timing off (no device stream to time).
  // The samples are for a single benchmark thread, not concurrent renders.
  bool setStageTiming(bool on);
  void clearStageSamples();
  std::vector<double> stageTransferSamples() const;
  std::vector<double> stageSynchronisationSamples() const;
  std::string stageMethod() const;
  // The half of the stream contract a host cannot read from the pixels
  // (references/cuda-streams-and-memory.md §2): with a stream supplied, a render that waits on it - a stream, a
  // device or an event synchronisation - is a violation, and the frame is correct
  // either way. armStreamSyncProbe() queues device work on that stream that takes
  // milliseconds, before every render that follows it, and render() samples
  // right after the plug-in returns whether the work had already completed.
  // hostStreamSynchronised() answers true when it had, which is the only way a
  // returning render can see that work done. False when there is no stream or no
  // device memory for the probe, so a harness reports that it did not run
  // instead of counting it as a pass.
  bool armStreamSyncProbe();
  bool hostStreamSyncProbeArmed() const;
  bool hostStreamSynchronised() const;
  int hostStreamSyncProbeQueued() const;
  // The CUDA status of the sample, and how long the render took, for a failing
  // check that names both.
  int hostStreamSyncProbeQuery() const;
  double hostStreamSyncProbeMs() const;
  // The device the harness is using, for the log line a run prints.
  const char* cudaDeviceName() const;
  // Hands every device buffer, timing event and the stream back. releaseDeviceMemory() is
  // public and idempotent because the *harness* has to call it twice: once when
  // the plug-in is still loaded (FakeHost::unload) and once from a scope guard
  // that runs before the module is unmapped, which is also the path a *failing*
  // run takes. Freeing after the DLL is gone is an access violation in the host:
  // measured here, a negative-control run that should have exited 1 exited 139.
  void releaseDeviceMemory();
  // Which handover the next render uses. Must be set before the images are
  // rebuilt, which this does; switching while a device is open is legal.
  void setOpenCLHandover(OpenCLHandover handover);
  OpenCLHandover openclHandover() const;
  // True when the device can carry image2d_t (CL_DEVICE_IMAGE_SUPPORT and the
  // image entry points). When false, an Images run cannot be made at all and the
  // suite has to say so instead of failing.
  bool openclImageSupport() const;
  // True when the last OpenCL render left the destination cl_mem carrying
  // anything but the seed pattern, i.e. the plug-in wrote through the device.
  // A plug-in that quietly fell back to a host pointer it was not given fails
  // this, which is the check that keeps the device path from being decorative.
  bool openclDestinationWritten() const;
  std::string openclPlatformName() const;
  std::string openclDeviceName() const;

  // What the OpenCL frames in flight occupy on the device, asked of the
  // driver with clGetMemObjectInfo(CL_MEM_SIZE): the source and destination
  // cl_mem of the last render (buffers, or their image2d_t counterparts).
  // False when no device is open or neither object exists. The plug-in
  // allocates no device memory of its own, so these two objects are the whole
  // device footprint of an OpenCL render in this host (references/performance-model.md §7).
  bool openclBufferFootprint(unsigned long long* bytes, int* objects) const;

  // Destination read back tightly packed, top-down, RGBA float.
  std::vector<float> destination() const;
  // The whole destination allocation in memory order, margins included; use it
  // to prove that nothing was written outside the declared bounds.
  std::vector<float> destinationBuffer() const;
  int imageWidth() const;
  int imageHeight() const;
  long long destinationRowBytes() const;

  // Sets a string property on a declared clip's property set, the way a host
  // names the media a clip currently carries (a file name, a media id). The clip
  // handle stays the same; only the string changes, which is what a plug-in has
  // to notice to invalidate a cache keyed on the handle. Returns false when the
  // clip name is unknown.
  bool setClipProperty(const std::string& clip, const std::string& name,
                       const std::string& value);
  // Reads that property back through the property suite; empty when the clip or
  // the property is unknown.
  std::string clipProperty(const std::string& clip, const std::string& name) const;

  // Sets a parameter's value from its declared type (numeric or string), the
  // same call a host makes through paramSetValueAtTime.
  bool setParam(const std::string& name, const std::string& value);

  // Clicks a parameter the way a host does for a push button: sends
  // kOfxActionInstanceChanged with kOfxPropType=parameter, the parameter's
  // name, kOfxChangeUserEdited and the render scale Support reads. Returns
  // false only when the plug-in rejects the action (kOfxStatFailed or
  // kOfxStatErrBadHandle); kOfxStatReplyDefault is a handled notification.
  bool pressParam(const std::string& name);

  // Keys a numeric parameter on the current instance: `times` and `values` are
  // an animation curve, and paramGetValueAtTime answers piecewise-linearly
  // between the keys and holds the first/last value outside them. Until references/testing-layers.md §11
  // the suite's paramGetValueAtTime took the time and dropped it, so every frame
  // of a sequence read the same value and a flicker or a moving animation could
  // not be expressed, let alone detected. Only a double parameter can be keyed;
  // empty, mismatched or unsorted input is refused rather than sorted quietly.
  bool setParamKeyframes(const std::string& name, const std::vector<double>& times,
                         const std::vector<double>& values);
  // What the parameter suite answers at `time` - the same call a plug-in makes
  // through OFX::DoubleParam::getValueAtTime, so a check on this is a check on
  // the host rather than on a field the harness wrote.
  bool paramValueAtTime(const std::string& name, double time, double* value) const;

  // A parameter's current value as text, for a test that has to see what the
  // plug-in wrote: doubles as %g, ints/booleans/choices as the index, strings
  // verbatim, colours as r,g,b[,a]. Empty when the name is unknown or the type
  // has no textual form (push button, group).
  std::string paramValue(const std::string& name) const;

  // True once the plug-in itself wrote this parameter. A declared default is
  // not evidence: a label that still carries it has never been set by anyone,
  // which is exactly the failure a "the label must name the provider" check is
  // meant to catch.
  bool paramIsSet(const std::string& name) const;

  // Whether the plug-in marked the parameter secret (hidden). A control whose
  // visibility depends on another parameter is read back through the property
  // suite, the same way the plug-in wrote it.
  bool paramSecret(const std::string& name) const;

  // The kOfxParamPropChoiceOption strings a parameter was declared with, in
  // order; empty when the name is unknown or the parameter is not a choice.
  std::vector<std::string> paramOptions(const std::string& name) const;

  std::vector<std::string> messages() const;
  std::string messageText() const;

  // ---- progress suite and host abort -------------------------------------
  // The host serves OfxProgressSuiteV1 only; a fetch of V2 returns nullptr, so
  // the Support library's V2-then-V1 fallback is the path under test. It
  // records one bar per render, the label, every update value and whether a
  // call violated the suite contract (start while active, update or end while
  // no bar is open). See references/progress-and-abort.md §7.
  // resetProgress clears the counters and recorded calls; it leaves the
  // setAbortAfter, setProgressCancel and failNextProgressStart configuration
  // alone, so a caller can arm a stop and then reset the record.
  void resetProgress();
  void resetAbortPolls();
  // First `polls` abort() calls answer 0; every call after that answers 1.
  // 0 (the default) never aborts.
  void setAbortAfter(int polls);
  // progressUpdate answers kOfxStatReplyNo while set, which is a user Cancel.
  void setProgressCancel(bool on);
  // The next progressStart answers kOfxStatFailed once, for the negative check
  // that a plug-in still renders and calls no update or end after a failed start.
  void failNextProgressStart();
  int progressStartCalls() const;
  int progressStarts() const;
  int progressEnds() const;
  bool progressActive() const;
  bool progressProtocolViolation() const;
  std::string progressLabel() const;
  std::vector<double> progressUpdates() const;
  int abortPolls() const;

private:
  Impl* impl_;
  OfxPlugin* plugin_ = nullptr;

  OfxStatus mainEntry(const char* action, void* outArgs, void* inArgs);
  OfxStatus pluginMain(const char* action);
  OfxStatus pluginMainWithContext(const char* action, const char* context);
  void fillTimeArgs(void* inArgs, double time, const OfxRectI& window);
  void invalidateImages();
  // Fills the destination cl_mem of the last render and answers whether the
  // plug-in wrote into it; see FakeHost::openclDestinationWritten.
  void readBackOpenCL();
  // Waits for the device and copies the destination mirror back, so the pixels
  // every existing check reads are the ones the kernel produced.
  void readBackCuda();
};

} // namespace testkit
