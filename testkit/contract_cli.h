// SPDX-License-Identifier: BSD-3-Clause
// Command-line state and parsing for the contract harness.
#ifndef TESTKIT_CONTRACT_CLI_H
#define TESTKIT_CONTRACT_CLI_H

#include <string>
#include <utility>
#include <vector>

#include "fake_host.h"

struct Spec {
  std::string path;
  std::string id;
  std::string api = kOfxImageEffectPluginApi;
  std::string context = kOfxImageEffectContextFilter;
  // --host-profile nuke|resolve|natron: the shape the fake host presents, after
  // the dumps in openfx-misc's README-hosts.txt (nuke, resolve) and the
  // background-renderer shape NatronRenderer presents (natron). A process holds
  // one host, so a suite that wants all three shapes runs the harness three
  // times.
  testkit::HostProfile profile = testkit::HostProfile::Nuke;
  // --reject-property NAME (repeatable): a property this host answers with
  // kOfxStatErrUnknown, so a suite can prove the plug-in's guard around a
  // capability write actually runs. A plug-in without the guard fails describe
  // here; with it, every check still has to pass.
  std::vector<std::string> rejectedProperties;
  // --spatial-aware: the plug-in is a neighbourhood effect, so its descriptor
  // leaves kOfxImageEffectPropNoSpatialAwareness unset (or says "false").
  bool spatialAware = false;
  int apiVersion = 1;
  int versionMajor = 1;
  int versionMinor = 0;
  std::vector<std::pair<std::string, std::string>> params; // name -> full type string
  std::vector<std::string> clips;
  std::vector<std::pair<std::string, std::string>> sets;
  std::string srcFile;
  std::string goldenFile;
  // --golden-tolerance T: a bound for a one-off run. Normally the bound belongs
  // to the reference (a `name.<fuzz>.fuzz` file beside it, see resolveReference),
  // so a suite does not choose one tolerance for every platform and provider.
  double goldenTolerance = 0.0;
  bool goldenToleranceSet = false;
  // --metrics-only: compare the golden with the metric bounds but not with a
  // pixel bound. It is how the fixture matrix calibrates a threshold: the
  // degraded reference is *supposed* to differ, and the number is the point.
  bool metricsOnly = false;
  // --psnr-min D / --ssim-min D: a written bound per fixture, checked in the
  // same golden comparison the pixel bound uses, so a lossy path has a
  // perceptual number and not only a max-pixel one.
  double psnrMin = 0.0;
  bool psnrMinSet = false;
  double ssimMin = 0.0;
  bool ssimMinSet = false;
  // --json FILE: the run's machine-readable result, metrics included. A matrix
  // runner parses this instead of scraping the TAP stream.
  std::string jsonFile;
  // --frame-out FILE: the rendered frame as a `.frame` file (little-endian
  // float32 RGBA), the format tools/check-parity.py reads. A suite uses it to
  // compare one bundle's frame with another's - the inference template's CPU and
  // CUDA sessions (references/testing-layers.md §6).
  std::string frameOut;
  // --fuzz NAME: read the bound from the reference's `<name>.<NAME>.fuzz` file.
  // A missing sidecar is a warning and an exact comparison, not a silent bound.
  std::string fuzzName;
  int width = 64;
  int height = 48;
  bool expectIdentity = false;
  // --non-identity: the plug-in has work to do and must say so. The other flag
  // is the short circuit; this one is the absence of it, which is what a plug-in
  // with a model to run owes a host that asks before it spends a frame.
  bool expectNonIdentity = false;
  bool expectNotIdentityAfterSet = false;
  bool byteDstRejected = false;
  // --plugin-index N: which registered plug-in the host asks for. A module's
  // export table always holds the same two entry points; how many plug-ins it
  // registers is an answer those functions give, so only a host that walks the
  // indexes sees the difference.
  int pluginIndex = 0;
  // --render-status NAME: the render is expected to fail with this status. The
  // identity and non-identity flags expect success, and a failing render has no
  // frame to compare against the golden or the parameter change.
  bool renderStatusGiven = false;
  OfxStatus renderStatus = kOfxStatOK;
  // --depth half|byte: hand the plug-in source and destination images of that
  // depth and require the frame it produces. Repeatable, so one run covers every
  // depth a plug-in declares. The expectation is the source as the image stores
  // it, times the gain, quantised back to the same depth - the plug-in's own
  // arithmetic, with only the depth conversion supplied by the harness.
  std::vector<testkit::ImageDepth> depths;
  // --src-bounds-inset: publish a source region of definition inset inside the
  // buffer, so the render window covers pixels the source does not have.
  int srcBoundsInset = 0;
  // --dst-bounds-inset: publish a destination region of definition inset inside
  // its buffer, so the render window covers pixels the destination does not
  // have.
  int dstBoundsInset = 0;
  // --mask alpha|rgba: connect a mask clip and require the plug-in to compose it
  // into the frame. The host publishes the mask with its own image, its own
  // components and its own pitch (references/generators.md §2).
  std::string maskSpec;
  // --mask-inset N: the mask's bounds are inset N pixels inside the frame, so the
  // window contains pixels no mask pixel covers.
  int maskInset = 0;
  // --roi-expand: the plug-in must answer GetRegionsOfInterest with the
  // requested region grown by this many pixels on every side, clamped to the
  // source region of definition. Negative disables the check.
  int roiExpand = -1;
  // --roi-context: prove the declared region is used, with pixels rather than a
  // rectangle. An inset window has to match the whole-frame render bit for bit
  // when the host hands over the surrounding pixels, and must stop matching when
  // it hands over the window alone.
  bool roiContext = false;
  // --roi-context-tolerance T: the same comparison with a bound instead of
  // bit-equality, for a render the plug-in splits into tiles. TileAccumulator
  // feathers the overlap, so the same neighbourhood is reached through different
  // weights; the declaration still has to keep the window within T of the
  // whole-frame render, and losing it has to push it beyond T.
  double roiContextTolerance = 0.0;
  // --label-param NAME[=VALUE]: a string parameter the plug-in fills in itself
  // (a read-only label). Checked after the first render: it must be set, and the
  // check's name carries the value, because a script has no other way to read
  // what the plug-in wrote. With =VALUE the value must also match, which is how
  // a run asserts what the plug-in read rather than only that it read something.
  std::string labelParam;
  std::string labelExpected;
  // --label-contains NAME=TEXT (repeatable): the same parameter, read after the
  // first render, has to contain TEXT. The runners used to grep the harness
  // output for a phrase - one `findstr` in the .bat, one `grep` in the .sh - to
  // assert "nodes left on CPU" and "fallback: ". Two implementations of one
  // assertion, and neither could print the value it read. Here it is one check
  // with the label in its name, and NAME must be the parameter --label-param
  // chose, because a second label would be a second read nobody asserted.
  std::vector<std::pair<std::string, std::string>> labelContains;
  // --clip-prop NAME=VALUE: a string property on the source clip's property set,
  // the way a host names the media a clip currently carries. Repeatable.
  std::vector<std::pair<std::string, std::string>> clipProps;
  // --clip-prop-change NAME=VALUE: the same property written again after the
  // first render, followed by a second render on the same clip handle. A plug-in
  // that keys a cache on the handle and never re-reads keeps answering with the
  // old media, which the follow-up label check names.
  bool hasClipPropChange = false;
  std::string clipPropChangeName;
  std::string clipPropChangeValue;
  bool negativePitch = false;
  bool topOrigin = false;
  // --cuda: hand the plug-in device pointers (kOfxImageEffectPropCudaEnabled=1,
  // and kOfxImagePropData pointing at a device block). --cuda-stream also
  // supplies kOfxImageEffectPropCudaStream, so the plug-in's "host stream" branch
  // is the one that runs. Without a device the run fails instead of quietly
  // rendering on the CPU: a fallback that looks like a pass is what
  // references/cuda-streams-and-memory.md §2 is about.
  bool cuda = false;
  bool cudaStream = false;
  // --mark X,Y: the plug-in draws a mark at this image position. Asserted in
  // frame coordinates, so a layout whose pointer claims to start at the frame's
  // top shows the mark at the mirrored row instead. The sentinel is the value
  // negative-controls/stub_roi_context.c writes under -DDRAW_MARK.
  bool hasMark = false;
  int markX = 0;
  int markY = 0;
  // --set-status-only: render after --set, but assert only the status and that
  // each write was accepted. The default also compares the frame to
  // src x atof(value), which only holds for a gain-like parameter.
  bool setStatusOnly = false;
  // Multi-instance and thread-safety checks. `concurrencyThreads == 0` turns
  // them off; `scaleParam` names a numeric parameter that is given a different
  // value on each instance (e.g. "gain").
  int concurrencyThreads = 4;
  int concurrencyIterations = 3;
  std::string scaleParam;
  // --temporal-neighbours: grade the picture of a temporal effect. The fake host
  // serves source frame t as the base frame times (1 + t), the plug-in asks for
  // frames t-1..t, and each render must be the mean of those two frames. A host
  // that dropped the time made every request the same frame, which is why the
  // temporal checks before this one graded a parameter read and never the picture
  // (references/temporal-effects.md section 3).
  bool temporalNeighbours = false;
  // --temporal-fallback: the same sequence, but the host refuses fetchImage for
  // any time other than the rendered frame. The plug-in must still render the
  // current frame and the fetch log proves the refused neighbour and current
  // fetch actually happened (testkit/FakeHost::setRefuseOtherTimes).
  bool temporalFallback = false;
  // --refuse-other-times: apply the refusal switch without a temporal plan.
  bool refuseOtherTimes = false;
  // --source-frame-range FIRST:LAST: publish the source clip frame range, so a
  // clip-start skip or a fractional-range test can be posed.
  bool hasSourceFrameRange = false;
  double sourceRangeFirst = 0.0;
  double sourceRangeLast = 0.0;
  // --project-size WxH|source and --project-par D: project resolution reported
  // before createInstance; source/timeline means the image (source) size,
  // resolved in runCycle so --size can appear in any order.
  bool hasProjectSize = false;
  bool projectSizeFromImage = false;
  double projectWidth = 0.0;
  double projectHeight = 0.0;
  double projectPar = 1.0;
  bool projectParSet = false;
  // --sequence NAME: key a gain-like numeric parameter at times 0, 1 and 2 with
  // 1, 2 and 3 and render each frame on the same instance. The check a still
  // cannot make: a plug-in (or host) that reads the parameter's current value
  // instead of its value at kOfxPropTime produces the same frame at every time,
  // which is what the fake host itself did until references/testing-layers.md §11.
  std::string sequenceParam;
  // --progress LABEL: a successful render opens one progress bar with this exact
  // label, rises inside 0..1 and ends at 1.0, and closes once; then the stop
  // paths (host abort, Cancel), a clean retry and a failed progressStart run.
  // See references/progress-and-abort.md §7.
  std::string progressLabel;
};

bool normalizeContext(const std::string& value, std::string* out);
std::string canonicalType(const std::string& t);
bool isKnownType(const std::string& type);
int parseSpec(int argc, char** argv, Spec* spec);

#endif
