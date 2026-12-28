// SPDX-License-Identifier: BSD-3-Clause
//
// Contract test for a built .ofx bundle: loads the binary the way a host does,
// resolves the two mandated entry points, checks the OfxPlugin struct, and then
// drives the plug-in through a hand-written host (testkit/fake_host.*) covering
// describe, describeInContext, createInstance, isIdentity, render,
// destroyInstance and unload - twice, so the load/unload cycle is exercised more
// than once in one process.
//
// Every check prints one line and the process exits non-zero on the first
// failure, naming the assertion. Run it against a deliberately broken plug-in
// (testkit/negative-controls) to see that behaviour.
//
// Linux/macOS use dlopen/dlsym. Windows uses LoadLibraryExW + GetProcAddress on
// the same two names. Both paths are built: an OFX host on Windows is doing the
// LoadLibraryExW half of this, so leaving it untested meant the platform the
// template claims to support had no loader-level verification at all.

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <process.h>
#else
#include <dlfcn.h>
#include <unistd.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <string>
#include <vector>

#include "fake_host.h"
// kOfxImageEffectPropCPURenderSupported is declared here, not in ofxImageEffect.h
// (see the note in templates/minimal-ofx/src/Plugin.cpp).
#include "ofxGPURender.h"

namespace {

int g_checks = 0;
int g_skips = 0;
int g_failed = 0;

void ok(const std::string& what) {
  ++g_checks;
  std::printf("ok %d - %s\n", g_checks, what.c_str());
}

// A check that did not run is not a check that passed (2026-11-30). It gets
// its own line and its own counter, so "N checks" is an assertion count and a
// reader can see what the run did not exercise. The TAP line is `skip N - ...`,
// numbered in the same stream as the passes, and the summary prints the three
// numbers separately.
void skip(const std::string& what) {
  ++g_skips;
  std::printf("skip %d - %s\n", g_skips, what.c_str());
}

bool check(const std::string& what, bool condition, const std::string& detail = std::string()) {
  ++g_checks;
  if (condition) {
    std::printf("ok %d - %s\n", g_checks, what.c_str());
    return true;
  }
  ++g_failed;
  std::printf("FAIL %s%s%s\n", what.c_str(), detail.empty() ? "" : ": ", detail.c_str());
  std::fflush(stdout);
  return false;
}

// Phase markers for a run that stops answering. stderr on purpose: stdout is the
// check stream a script compares, and a stage line must never look like a result.
void stage(const char* what) {
  std::fprintf(stderr, "[stage] %s\n", what);
  std::fflush(stderr);
}

std::string statusName(OfxStatus s) {
  switch (s) {
    case kOfxStatOK: return "kOfxStatOK";
    case kOfxStatFailed: return "kOfxStatFailed";
    case kOfxStatErrFatal: return "kOfxStatErrFatal";
    case kOfxStatErrUnknown: return "kOfxStatErrUnknown";
    case kOfxStatErrMissingHostFeature: return "kOfxStatErrMissingHostFeature";
    case kOfxStatErrUnsupported: return "kOfxStatErrUnsupported";
    case kOfxStatErrExists: return "kOfxStatErrExists";
    case kOfxStatErrFormat: return "kOfxStatErrFormat";
    case kOfxStatErrMemory: return "kOfxStatErrMemory";
    case kOfxStatErrBadHandle: return "kOfxStatErrBadHandle";
    case kOfxStatErrBadIndex: return "kOfxStatErrBadIndex";
    case kOfxStatErrValue: return "kOfxStatErrValue";
    case kOfxStatGPUOutOfMemory: return "kOfxStatGPUOutOfMemory";
    case kOfxStatGPURenderFailed: return "kOfxStatGPURenderFailed";
    case kOfxStatReplyYes: return "kOfxStatReplyYes";
    case kOfxStatReplyNo: return "kOfxStatReplyNo";
    case kOfxStatReplyDefault: return "kOfxStatReplyDefault";
    default: break;
  }
  return "status " + std::to_string(s);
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
    // A Windows OFX binary is a DLL with a .ofx extension. LOAD_WITH_ALTERED_SEARCH_PATH
    // makes the loader search the bundle first, which is how a host finds a
    // cudart shipped next to the plug-in.
    const int wide = ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
    std::wstring wpath(static_cast<size_t>(wide > 0 ? wide - 1 : 0), L'\0');
    if (wide > 1) {
      ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, &wpath[0], wide);
    }
    HMODULE h = ::LoadLibraryExW(wpath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    handle = h;
    if (!h) {
      *error = lastLoaderError();
      return false;
    }
    // Both names are mandated by OFX; a bundle missing either is not loadable.
    numberOfPlugins =
        reinterpret_cast<int (*)()>(::GetProcAddress(h, "OfxGetNumberOfPlugins"));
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
    return true;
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

// `--context` accepts either the OFX constant value or its short name. A short
// word used to reach describeInContext unchanged and fail there with
// kOfxStatFailed, which blamed the plug-in for the command line; normalising it
// here (and refusing an unknown value before the module loads) makes that
// mistake a usage error instead.
bool normalizeContext(const std::string& value, std::string* out) {
  static const char* const contexts[] = {
      kOfxImageEffectContextGenerator, kOfxImageEffectContextFilter,
      kOfxImageEffectContextTransition, kOfxImageEffectContextPaint,
      kOfxImageEffectContextGeneral, kOfxImageEffectContextRetimer};
  for (const char* full : contexts) {
    const std::string name(full);
    const std::string shortName = name.substr(std::strlen("OfxImageEffectContext"));
    if (value == name || value == shortName) {
      *out = name;
      return true;
    }
    std::string lower = value;
    for (char& c : lower) {
      if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    std::string shortLower = shortName;
    for (char& c : shortLower) {
      if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    if (lower == shortLower) {
      *out = name;
      return true;
    }
  }
  return false;
}

std::string canonicalType(const std::string& t) {
  if (t == "double") return kOfxParamTypeDouble;
  if (t == "int" || t == "integer") return kOfxParamTypeInteger;
  if (t == "string") return kOfxParamTypeString;
  if (t == "bool" || t == "boolean") return kOfxParamTypeBoolean;
  // Colour and choice parameters are declared through the same C strings; a
  // plug-in with a box colour could not get past the type check without these.
  if (t == "rgb") return kOfxParamTypeRGB;
  if (t == "rgba") return kOfxParamTypeRGBA;
  if (t == "choice") return kOfxParamTypeChoice;
  return t;
}

// True for a string canonicalType() recognises. An unrecognised spelling used to
// be passed through verbatim, so `--param modelChoice:int` for a choice
// parameter failed as `OfxParamTypeChoice (expected OfxParamTypeInteger)` - a
// message that blames the plug-in for a typo in the command line.
bool isKnownType(const std::string& type) {
  return type == kOfxParamTypeDouble || type == kOfxParamTypeInteger ||
         type == kOfxParamTypeString || type == kOfxParamTypeBoolean ||
         type == kOfxParamTypeRGB || type == kOfxParamTypeRGBA ||
         type == kOfxParamTypeChoice;
}

// A value from the plug-in, flattened for a check name. The harness reports a
// check by name, so the name is also how a script reads a label the plug-in
// wrote; quotes and newlines would break both the log and the grep.
std::string flatValue(const std::string& value) {
  std::string out;
  out.reserve(value.size());
  for (const char c : value) {
    out += (c == '\n' || c == '\r' || c == '"') ? ' ' : c;
  }
  constexpr size_t kMax = 160;
  if (out.size() > kMax) {
    out = out.substr(0, kMax) + "...";
  }
  return out;
}

bool readFloats(const std::string& path, std::vector<float>* out, size_t expected) {
  std::ifstream in(path, std::ios::binary);
  if (!in) return false;
  in.seekg(0, std::ios::end);
  const std::streamoff bytes = in.tellg();
  in.seekg(0, std::ios::beg);
  if (bytes <= 0 || (bytes % 4) != 0) return false;
  out->resize(static_cast<size_t>(bytes / 4));
  in.read(reinterpret_cast<char*>(out->data()), bytes);
  if (!in) return false;
  return expected == 0 || out->size() == expected;
}

// ------------------------------------------------------------------ references
//
// One reference per platform, and a tolerance that belongs to the reference
// instead of to the command line. The convention is OpenImageIO's, reduced to
// what this repository needs:
//
//   name.ext              the generic reference, used when nothing else matches
//   name-<platform>.ext   a reference rendered on one platform, used when the
//                         run happens on that platform
//   name.<fuzz>.fuzz      the bound that reference may be compared with, e.g.
//                         name.cpu.fuzz = 0 and name.cuda.fuzz = 1e-05
//
// Why it matters: a single `--golden-tolerance 1e-5` on the command line is one
// global decision, so every platform and every provider is compared with the
// same loosened rule. Here the strict reference keeps its exact demand, and only
// the reference that cannot be bit-exact says so - a log prints which file was
// read and where the tolerance came from, so the weaker claim is named rather
// than inferred.
const char* platformTag() {
#if defined(_WIN32)
  return "windows";
#elif defined(__APPLE__)
  return "macos";
#else
  return "linux";
#endif
}

std::string stripExtension(const std::string& path) {
  const size_t slash = path.find_last_of("/\\");
  const size_t dot = path.find_last_of('.');
  if (dot == std::string::npos || (slash != std::string::npos && dot < slash)) return path;
  return path.substr(0, dot);
}

std::string extensionOf(const std::string& path) {
  const std::string stem = stripExtension(path);
  return stem.size() == path.size() ? std::string() : path.substr(stem.size());
}

bool fileExists(const std::string& path) {
  std::ifstream in(path);
  return in.good();
}

// One render record the plug-in writes into $MCOFX_RENDER_LOG (backlog row
// 133): "CUDA 64x48 passes=1 srcCopied=0 dstCopied=0 uploaded=0 tiles=1
// overlap=0 allocs=0". The harness reads the last line and compares it with
// the render it just asked for; a number the host guessed would be evidence
// about the host, and this record is the plug-in's own count.
struct RenderRecord {
  std::string path;
  int width = 0;
  int height = 0;
  std::map<std::string, long long> fields;

  long long value(const char* key) const {
    auto it = fields.find(key);
    return it == fields.end() ? -1 : it->second;
  }

  std::string text() const {
    std::string out = path + " " + std::to_string(width) + "x" + std::to_string(height);
    for (const auto& field : fields) out += " " + field.first + "=" + std::to_string(field.second);
    return out;
  }
};

// The temp file the plug-in writes its render records into. Set before the
// module is loaded: a plug-in linked against its own static CRT takes its copy
// of the environment at load time (references/testing-layers.md §16), so a
// variable set after LoadLibraryExW can be invisible to it. A path in the temp
// directory, because a run must leave nothing in the tree.
std::string renderLogPath() {
  const char* dir = std::getenv("TMPDIR");
#ifdef _WIN32
  if (dir == nullptr || *dir == '\0') dir = std::getenv("TEMP");
  if (dir == nullptr || *dir == '\0') dir = std::getenv("TMP");
#endif
  const std::string base = (dir == nullptr || *dir == '\0') ? std::string(".") : std::string(dir);
#ifdef _WIN32
  const int pid = _getpid();
#else
  const int pid = static_cast<int>(::getpid());
#endif
  return base + "/mcofx-render-" + std::to_string(pid) + ".log";
}

void setEnvironment(const char* name, const std::string& value) {
#ifdef _WIN32
  _putenv_s(name, value.c_str());
#else
  ::setenv(name, value.c_str(), 1);
#endif
}

// The last record a run wrote, parsed. False when the file is missing or its
// last line is not a record, which is how a plug-in that declares none is told
// apart from one whose record is malformed: the second fails a check.
bool readLastRenderRecord(const std::string& path, RenderRecord* out) {
  std::ifstream in(path.c_str());
  if (!in) return false;
  std::string line;
  std::string last;
  while (std::getline(in, line)) {
    if (!line.empty()) last = line;
  }
  if (last.empty()) return false;
  char label[32] = {0};
  int width = 0;
  int height = 0;
  int consumed = 0;
  if (std::sscanf(last.c_str(), "%31s %dx%d%n", label, &width, &height, &consumed) != 3) {
    return false;
  }
  out->path = label;
  out->width = width;
  out->height = height;
  size_t at = static_cast<size_t>(consumed);
  while (at < last.size()) {
    while (at < last.size() && last[at] == ' ') ++at;
    const size_t eq = last.find('=', at);
    if (eq == std::string::npos) break;
    const size_t end = last.find(' ', eq);
    const std::string key = last.substr(at, eq - at);
    const std::string value =
        last.substr(eq + 1, end == std::string::npos ? std::string::npos : end - eq - 1);
    out->fields[key] = std::atoll(value.c_str());
    at = (end == std::string::npos) ? last.size() : end;
  }
  return !out->fields.empty();
}

// A `.fuzz` file holds one number: the largest deviation this reference may be
// compared with. Anything after a `#` is a comment, so the file can carry the
// reason it exists next to the number.
bool readFuzz(const std::string& path, double* out) {
  std::ifstream in(path);
  if (!in) return false;
  std::string line;
  while (std::getline(in, line)) {
    const size_t hash = line.find('#');
    if (hash != std::string::npos) line = line.substr(0, hash);
    if (line.find_first_not_of(" \t\r") == std::string::npos) continue;
    char* end = nullptr;
    const double value = std::strtod(line.c_str(), &end);
    if (end == line.c_str()) return false;
    *out = value;
    return true;
  }
  return false;
}

struct Reference {
  std::string path;             // the file actually read
  std::string variant;          // the platform tag, or empty for the generic file
  double tolerance = 0.0;       // from the sidecar, unless the command line overrode it
  std::string toleranceSource;  // "command line", the .fuzz file, or "exact"
  std::string error;            // a .fuzz file that was read but cannot be used
};

Reference resolveReference(const std::string& requested, const std::string& fuzzName,
                           bool toleranceFromCli, double cliTolerance) {
  Reference ref;
  const std::string stem = stripExtension(requested);
  const std::string suffix = extensionOf(requested);
  const std::string variant = stem + "-" + platformTag() + suffix;
  if (fileExists(variant)) {
    ref.path = variant;
    ref.variant = platformTag();
  } else {
    ref.path = requested;
  }

  if (toleranceFromCli) {
    ref.tolerance = cliTolerance;
    ref.toleranceSource = "command line";
    return ref;
  }
  ref.tolerance = 0.0;
  ref.toleranceSource = "exact";
  if (fuzzName.empty()) return ref;
  // The sidecar may follow the file that was read (`name-windows.cuda.fuzz`) or
  // the generic stem (`name.cuda.fuzz`); the generic one is the useful default,
  // because a provider's rounding does not depend on the platform.
  const std::string candidates[] = {stripExtension(ref.path) + "." + fuzzName + ".fuzz",
                                    stem + "." + fuzzName + ".fuzz"};
  for (const std::string& candidate : candidates) {
    if (!fileExists(candidate)) continue;
    double value = 0.0;
    if (!readFuzz(candidate, &value)) {
      // A sidecar that cannot be parsed is a failure, not a fallback to exact:
      // silently tightening or loosening a bound is exactly the drift this
      // mechanism exists to stop.
      std::fprintf(stderr, "error: %s does not hold a number\n", candidate.c_str());
      ref.error = candidate + " does not hold a number";
      return ref;
    }
    ref.tolerance = value;
    ref.toleranceSource = candidate;
    return ref;
  }
  std::fprintf(stderr, "warning: no %s.*.fuzz beside %s; comparing exactly\n", stem.c_str(),
               requested.c_str());
  return ref;
}

bool validThreadSafety(const std::string& s) {
  return s == kOfxImageEffectRenderUnsafe || s == kOfxImageEffectRenderInstanceSafe ||
         s == kOfxImageEffectRenderFullySafe;
}

// Checks that `pixels` is the source scaled by `scale`, the same gain-like
// assumption the single-instance check makes. Returns the worst deviation.
double deviationFromScaledSource(const std::vector<float>& pixels, const std::vector<float>& srcRGBA,
                                 double scale, std::string* where) {
  double worst = 0.0;
  for (size_t i = 0; i + 3 < pixels.size() && i + 3 < srcRGBA.size(); i += 4) {
    for (int c = 0; c < 3; ++c) {
      const double expected = static_cast<double>(srcRGBA[i + c]) * scale;
      const double diff = std::abs(static_cast<double>(pixels[i + c]) - expected);
      if (diff > worst) {
        worst = diff;
        *where = "pixel " + std::to_string(i / 4) + " channel " + std::to_string(c);
      }
    }
  }
  return worst;
}

// Two live instances must keep separate parameter values, and the declared
// render thread safety must hold under real threads. OFX defines the levels
// precisely: kOfxImageEffectRenderInstanceSafe allows concurrent renders of
// *different* instances, kOfxImageEffectRenderFullySafe also allows several
// threads to render the *same* instance. kOfxImageEffectRenderUnsafe promises
// nothing, and is reported as a named skip rather than silently passing.
bool runMultiInstance(const Spec& spec, testkit::FakeHost& host, const std::string& safety,
                      const std::vector<float>& srcRGBA) {
  if (spec.concurrencyThreads <= 0) {
    skip("multi-instance and thread-safety checks (--concurrency-threads 0)");
    return true;
  }
  stage("concurrency");
  const OfxRectI window = {0, 0, spec.width, spec.height};

  // A host gives every instance the same baseline configuration (model path,
  // tile size, ...); only the values a test varies per instance differ.
  auto applyBaseline = [&](int index) {
    for (const auto& set : spec.sets) {
      if (!check("baseline " + set.first + " on instance " + std::to_string(index),
                 host.setParamForInstance(index, set.first, set.second))) {
        return false;
      }
    }
    return true;
  };

  // ---- two live instances, each with its own parameter values -------------
  const int second = host.createInstanceIndexed(spec.context.c_str());
  if (!check("a second instance can be created", second >= 0)) return false;
  if (!check("two instances are live at the same time", host.instanceCount() >= 2,
             std::to_string(host.instanceCount()) + " instances")) {
    return false;
  }
  if (!applyBaseline(0) || !applyBaseline(second)) return false;

  double firstScale = 1.0;
  double secondScale = 1.0;
  if (!spec.scaleParam.empty()) {
    firstScale = 1.5;
    secondScale = 2.5;
    if (!check("instance 0 accepts its own " + spec.scaleParam,
               host.setParamForInstance(0, spec.scaleParam, "1.5"))) {
      return false;
    }
    if (!check("instance 1 accepts a different " + spec.scaleParam,
               host.setParamForInstance(second, spec.scaleParam, "2.5"))) {
      return false;
    }
  }

  host.selectInstance(0);
  if (!check("render instance 0 while instance 1 is alive",
             host.render(0.0, window) == kOfxStatOK)) {
    return false;
  }
  const std::vector<float> firstPixels = host.destination();
  host.selectInstance(second);
  if (!check("render instance 1 with its own settings",
             host.render(0.0, window) == kOfxStatOK)) {
    return false;
  }
  const std::vector<float> secondPixels = host.destination();

  if (!spec.scaleParam.empty()) {
    std::string where;
    const double worst0 = deviationFromScaledSource(firstPixels, srcRGBA, firstScale, &where);
    if (!check("instance 0 used its own value, not its neighbour's", worst0 <= 1e-6,
               "max deviation " + std::to_string(worst0) + " at " + where)) {
      return false;
    }
    const double worst1 = deviationFromScaledSource(secondPixels, srcRGBA, secondScale, &where);
    if (!check("instance 1 used its own value, not its neighbour's", worst1 <= 1e-6,
               "max deviation " + std::to_string(worst1) + " at " + where)) {
      return false;
    }
  } else if (!check("two instances with identical settings produce identical pixels",
                    !firstPixels.empty() && firstPixels == secondPixels,
                    std::to_string(firstPixels.size()) + " vs " +
                        std::to_string(secondPixels.size()) + " floats")) {
    return false;
  }

  // ---- concurrent renders, as many as the declared safety allows ---------
  const bool fullySafe = safety == kOfxImageEffectRenderFullySafe;
  const bool instanceSafe = safety == kOfxImageEffectRenderInstanceSafe || fullySafe;
  if (!instanceSafe) {
    // skip(), not ok(): the concurrency check did not run, and a check that did
    // not run is not a check that passed (the rule this file states at the top).
    // No template here declares an unsafe render today, so this line was
    // latent - the first plug-in that did would have gained a green check.
    skip("concurrent renders (declared " + safety +
         ": the plug-in promises no safe concurrent render)");
  } else {
    const int threads = std::max(2, spec.concurrencyThreads);
    std::vector<int> used;
    used.push_back(0);
    if (fullySafe) {
      used.assign(static_cast<size_t>(threads), 0); // same instance, many threads
    } else {
      used.push_back(second);
      while (static_cast<int>(used.size()) < threads) {
        const int id = host.createInstanceIndexed(spec.context.c_str());
        if (!check("instance for parallel worker " + std::to_string(used.size()), id >= 0)) {
          return false;
        }
        if (!applyBaseline(id)) return false;
        used.push_back(id);
      }
    }

    std::map<int, double> valueByInstance;
    for (size_t i = 0; i < used.size(); ++i) {
      const double value = 1.0 + 0.5 * static_cast<double>(i);
      valueByInstance[used[i]] = value;
      if (!spec.scaleParam.empty() &&
          !check("set " + spec.scaleParam + " on the instance of parallel worker " +
                     std::to_string(i),
                 host.setParamForInstance(used[i], spec.scaleParam, std::to_string(value)))) {
        return false;
      }
    }

    const std::vector<testkit::FakeHost::RenderRecord> records =
        host.renderConcurrently(used, spec.concurrencyIterations, window);
    const size_t expected = used.size() * static_cast<size_t>(spec.concurrencyIterations);
    if (!check("concurrent renders produced every record", records.size() == expected,
               std::to_string(records.size()) + " of " + std::to_string(expected))) {
      return false;
    }

    bool allOk = true;
    std::string firstBad;
    for (const auto& record : records) {
      if (record.status != kOfxStatOK) {
        allOk = false;
        if (firstBad.empty()) firstBad = statusName(record.status);
      }
    }
    if (!check("every concurrent render returned kOfxStatOK", allOk, firstBad)) return false;

    bool readable = true;
    for (const auto& record : records) readable = readable && record.pixels.size() == srcRGBA.size();
    if (!check("every concurrent render produced a readable destination", readable)) return false;

    if (!spec.scaleParam.empty()) {
      double worst = 0.0;
      std::string where;
      for (const auto& record : records) {
        const double diff =
            deviationFromScaledSource(record.pixels, srcRGBA, valueByInstance[record.instance], &where);
        if (diff > worst) worst = diff;
      }
      if (!check("concurrent instances kept their own parameter values", worst <= 1e-6,
                 "max deviation " + std::to_string(worst) + " at " + where)) {
        return false;
      }
    } else {
      bool identical = true;
      for (const auto& record : records) identical = identical && record.pixels == records.front().pixels;
      if (!check("concurrent renders with identical settings are identical", identical)) return false;
    }
  }

  // Leave exactly the first instance alive, selected, for the rest of the cycle.
  while (host.instanceCount() > 1) {
    const int last = host.instanceCount() - 1;
    if (!check("destroy instance " + std::to_string(last),
               host.destroyInstanceAt(last) == kOfxStatOK)) {
      return false;
    }
  }
  host.selectInstance(0);
  return true;
}

// Runs one whole open -> unload cycle. Returns false on the first failed check.
bool failCycle(const testkit::FakeHost& host) {
  const std::string messages = host.messageText();
  if (!messages.empty()) {
    std::printf("--- plug-in messages ---\n%s------------------------\n", messages.c_str());
  }
  return false;
}

// An error status alone does not prove the frame survived: a plug-in can write
// part of it and then throw. Every float the host owns must be what the last
// successful render left there.
bool checkDestinationUnchanged(const std::vector<float>& before,
                               const std::vector<float>& after) {
  bool unchanged = !before.empty() && before.size() == after.size();
  size_t firstDiff = 0;
  for (size_t i = 0; unchanged && i < before.size(); ++i) {
    if (before[i] != after[i]) {
      unchanged = false;
      firstDiff = i;
    }
  }
  return check("destination is unchanged after the rejected render", unchanged,
               before.size() == after.size()
                   ? "first difference at float " + std::to_string(firstDiff)
                   : std::to_string(before.size()) + " -> " +
                         std::to_string(after.size()) + " floats");
}

// What one rectangle of two densely packed RGBA destinations looks like when it
// is compared: whether it is bit-identical, the largest absolute difference, and
// the pixel where that difference sits. One measurement serves both of the
// roi-context checks, because a tolerance of 0 is the demand for bit-equality:
// a render that reads the pixels its host was told to hand over reproduces the
// whole-frame render exactly, and one that reads a border it did not get leaves
// a seam, which is precisely what a bound of 0 refuses to smooth over.
struct Deviation {
  bool identical = true;
  double worst = 0.0;
  std::string where;
};

// Equality is on the bits, not on ==: that keeps a signed zero distinct (0.0 vs
// -0.0 compares equal but is not the same render) and keeps a NaN identical to
// itself. Both destinations come from FakeHost::destination(), which snapshots
// one frame-sized allocation, so no index below can fall outside them - the
// "destination is readable" check in the caller is what pins that size down.
Deviation maxRectDifference(const std::vector<float>& a, const std::vector<float>& b,
                            int stride, const OfxRectI& rect) {
  Deviation d;
  for (int y = rect.y1; y < rect.y2; ++y) {
    for (int x = rect.x1; x < rect.x2; ++x) {
      const size_t base = (static_cast<size_t>(y) * static_cast<size_t>(stride) +
                           static_cast<size_t>(x)) * 4;
      for (int c = 0; c < 4; ++c) {
        std::uint32_t ba = 0;
        std::uint32_t bb = 0;
        std::memcpy(&ba, &a[base + c], sizeof ba);
        std::memcpy(&bb, &b[base + c], sizeof bb);
        if (ba == bb) continue;
        d.identical = false;
        double diff = std::abs(static_cast<double>(a[base + c]) -
                               static_cast<double>(b[base + c]));
        // A different NaN has no magnitude to report; treat it as unbounded so
        // the comparison below cannot call it small.
        if (!(diff == diff)) diff = std::numeric_limits<double>::infinity();
        if (diff > d.worst || d.where.empty()) {
          d.worst = diff;
          d.where = "pixel (" + std::to_string(x) + "," + std::to_string(y) + ") channel " +
                    std::to_string(c) + ": " + std::to_string(a[base + c]) + " vs " +
                    std::to_string(b[base + c]);
        }
      }
    }
  }
  return d;
}

// ------------------------------------------------------- progress and abort
//
// references/progress-and-abort.md §7. The fake host serves OfxProgressSuiteV1
// only, records every start/end/label/update and counts abort() polls. These
// helpers assert the whole contract rather than that a call happened: one bar,
// monotonic updates in range ending at 1.0, one close, clean stops on both
// Cancel and host abort, a full retry afterwards, no total parameter writes, and
// a render that still completes when progressStart fails.
struct ParamSnapshot {
  std::map<std::string, std::pair<std::string, bool>> values;
  bool operator==(const ParamSnapshot& other) const { return values == other.values; }
};

ParamSnapshot snapshotParams(const testkit::FakeHost& host) {
  ParamSnapshot snapshot;
  for (const auto& entry : host.declaredParams()) {
    snapshot.values[entry.first] = {host.paramValue(entry.first),
                                     host.paramIsSet(entry.first)};
  }
  return snapshot;
}

bool progressBarOk(testkit::FakeHost& host, const std::string& label, size_t* updateCount) {
  const int startCalls = host.progressStartCalls();
  const int starts = host.progressStarts();
  const int ends = host.progressEnds();
  const bool active = host.progressActive();
  if (!check("progress: one bar opens and closes",
             startCalls == 1 && starts == 1 && ends == 1 && !active,
             "start calls=" + std::to_string(startCalls) + " starts=" +
                 std::to_string(starts) + " ends=" + std::to_string(ends) +
                 " active=" + (active ? "yes" : "no"))) {
    return false;
  }
  const std::string got = host.progressLabel();
  if (!check("progress: label matches the expected text", got == label,
             "\"" + flatValue(got) + "\" (expected \"" + flatValue(label) + "\")")) {
    return false;
  }
  const std::vector<double> updates = host.progressUpdates();
  bool inside = !updates.empty();
  bool monotonic = !updates.empty();
  for (size_t i = 0; i < updates.size(); ++i) {
    if (!std::isfinite(updates[i]) || updates[i] < 0.0 || updates[i] > 1.0) inside = false;
    if (i > 0 && updates[i] < updates[i - 1]) monotonic = false;
  }
  const bool reachedOne = !updates.empty() && std::abs(updates.back() - 1.0) <= 1e-12;
  char last[64];
  std::snprintf(last, sizeof(last), "%.6f", updates.empty() ? 0.0 : updates.back());
  if (!check("progress: updates rise inside 0..1 and end at 1.0",
             inside && monotonic && reachedOne,
             std::to_string(updates.size()) + " update(s), last " + last)) {
    return false;
  }
  if (updateCount) *updateCount = updates.size();
  return check("progress: no suite call violates the contract",
               !host.progressProtocolViolation(),
               host.progressProtocolViolation() ? "a call arrived out of order" : "");
}

bool runProgressScenario(const Spec& spec, testkit::FakeHost& host, const OfxRectI& window,
                         const std::vector<float>& fullFrame, size_t fullUpdates) {
  // ---- host abort ------------------------------------------------------
  stage("progress abort");
  const ParamSnapshot abortParams = snapshotParams(host);
  const std::vector<std::string> abortMessages = host.messages();
  host.setAbortAfter(2);
  host.setProgressCancel(false);
  host.resetProgress();
  host.resetAbortPolls();
  const OfxStatus abortStatus = host.render(0.0, window);
  if (!check("progress: host abort stops the render with kOfxStatFailed",
             abortStatus == kOfxStatFailed, statusName(abortStatus))) {
    return false;
  }
  if (!check("progress: host abort is polled at the work boundaries",
             host.abortPolls() == 3, std::to_string(host.abortPolls()) + " poll(s)")) {
    return false;
  }
  if (!check("progress: an aborted render closes its bar once",
             host.progressStarts() == 1 && host.progressEnds() == 1 && !host.progressActive(),
             "starts=" + std::to_string(host.progressStarts()) + " ends=" +
                 std::to_string(host.progressEnds()) +
                 " active=" + (host.progressActive() ? "yes" : "no"))) {
    return false;
  }
  const std::vector<double> abortUpdates = host.progressUpdates();
  if (!check("progress: an aborted render stops before the last work unit",
             !abortUpdates.empty() && abortUpdates.size() < fullUpdates,
             std::to_string(abortUpdates.size()) + " of " +
                 std::to_string(fullUpdates) + " update(s)")) {
    return false;
  }
  if (!check("progress: a host abort sends no new message", host.messages() == abortMessages)) {
    return false;
  }
  if (!check("progress: a blocking render writes no parameter",
             snapshotParams(host) == abortParams)) {
    return false;
  }
  const Deviation abortFrame = maxRectDifference(fullFrame, host.destination(), spec.width,
                                                 window);
  if (!check("progress: an aborted render leaves the destination untouched",
             abortFrame.identical,
             abortFrame.where.empty() ? "frames differ in size" : abortFrame.where)) {
    return false;
  }
  if (!check("progress: no suite call violates the contract after an abort",
             !host.progressProtocolViolation())) {
    return false;
  }

  // ---- abort off: the same frame generates again from scratch ----------
  stage("progress retry");
  host.setAbortAfter(0);
  host.resetProgress();
  host.resetAbortPolls();
  const OfxStatus retryStatus = host.render(0.0, window);
  if (!check("progress: the retry after an abort succeeds", retryStatus == kOfxStatOK,
             statusName(retryStatus))) {
    return false;
  }
  if (!progressBarOk(host, spec.progressLabel, nullptr)) return false;
  const Deviation retryDeviation = maxRectDifference(fullFrame, host.destination(), spec.width,
                                                     window);
  if (!check("progress: the retry produces the whole frame again",
             retryDeviation.identical || retryDeviation.worst <= 1e-5,
             retryDeviation.where.empty() ? "frames differ in size" : retryDeviation.where)) {
    return false;
  }

  // ---- Cancel through progressUpdate returning kOfxStatReplyNo ---------
  stage("progress cancel");
  const ParamSnapshot cancelParams = snapshotParams(host);
  const std::vector<std::string> cancelMessages = host.messages();
  host.setProgressCancel(true);
  host.resetProgress();
  host.resetAbortPolls();
  const OfxStatus cancelStatus = host.render(0.0, window);
  if (!check("progress: Cancel stops the render with kOfxStatFailed",
             cancelStatus == kOfxStatFailed, statusName(cancelStatus))) {
    return false;
  }
  const std::vector<double> cancelUpdates = host.progressUpdates();
  if (!check("progress: Cancel stops after the update that reported it",
             cancelUpdates.size() == 1, std::to_string(cancelUpdates.size()) + " update(s)")) {
    return false;
  }
  if (!check("progress: a cancelled render closes its bar once",
             host.progressStarts() == 1 && host.progressEnds() == 1 && !host.progressActive(),
             "starts=" + std::to_string(host.progressStarts()) + " ends=" +
                 std::to_string(host.progressEnds()) +
                 " active=" + (host.progressActive() ? "yes" : "no"))) {
    return false;
  }
  if (!check("progress: a Cancel sends no new message", host.messages() == cancelMessages)) {
    return false;
  }
  if (!check("progress: a cancelled render writes no parameter",
             snapshotParams(host) == cancelParams)) {
    return false;
  }
  const Deviation cancelFrame = maxRectDifference(fullFrame, host.destination(), spec.width,
                                                  window);
  if (!check("progress: a cancelled render leaves the destination untouched",
             cancelFrame.identical,
             cancelFrame.where.empty() ? "frames differ in size" : cancelFrame.where)) {
    return false;
  }
  host.setProgressCancel(false);

  // ---- the next render after Cancel starts over and writes the frame ---
  stage("progress retry after cancel");
  host.resetProgress();
  host.resetAbortPolls();
  const OfxStatus cancelRetryStatus = host.render(0.0, window);
  if (!check("progress: the retry after Cancel succeeds", cancelRetryStatus == kOfxStatOK,
             statusName(cancelRetryStatus))) {
    return false;
  }
  if (!progressBarOk(host, spec.progressLabel, nullptr)) return false;
  const Deviation cancelRetryDeviation = maxRectDifference(
      fullFrame, host.destination(), spec.width, window);
  if (!check("progress: the retry after Cancel produces the whole frame again",
             cancelRetryDeviation.identical || cancelRetryDeviation.worst <= 1e-5,
             cancelRetryDeviation.where.empty() ? "frames differ in size"
                                                : cancelRetryDeviation.where)) {
    return false;
  }

  // ---- progressStart fails once: render anyway, no update or end -------
  stage("progress start failure");
  host.failNextProgressStart();
  host.resetProgress();
  host.resetAbortPolls();
  const OfxStatus failedStartStatus = host.render(0.0, window);
  if (!check("progress: a failed progressStart still renders",
             failedStartStatus == kOfxStatOK, statusName(failedStartStatus))) {
    return false;
  }
  return check("progress: a failed progressStart opens no bar and calls no update or end",
               host.progressStartCalls() == 1 && host.progressStarts() == 0 &&
                   host.progressEnds() == 0 && host.progressUpdates().empty() &&
                   !host.progressActive() && !host.progressProtocolViolation(),
               "start calls=" + std::to_string(host.progressStartCalls()) +
                   " starts=" + std::to_string(host.progressStarts()) +
                   " ends=" + std::to_string(host.progressEnds()) +
                   " updates=" + std::to_string(host.progressUpdates().size()));
}

// ------------------------------------------------------- the golden comparator
//
// One function, used by the render check and by the self-test below, so the
// self-test can fail exactly the code the suite trusts. The rules are the truth
// table a comparator has to satisfy, and three of them are the ones a naive
// `worst <= tolerance` gets wrong:
//
//   identical                     -> pass
//   deviation at / under the bound -> pass; one over it -> fail
//   a non-finite value            -> fail at any bound (NaN != NaN would
//                                    otherwise make the comparison say "small")
//   a reference of the wrong size -> a categorical failure, not a deviation
//   a reference corrupted by one pixel -> fail
// ------------------------------------------------------------- image metrics
//
// The comparator answers "did it change"; these answer "how much, in units that
// outlive one image". Both are computed from the two buffers compareGolden
// walks, never from a re-read of the files, so a metric cannot describe
// different bytes than the pass/fail decision did.
//
// PSNR: 10 log10(peak^2 / MSE), MSE over the RGB channels, peak = max(1, the
// largest magnitude in either image). A fixed peak of 1 would let an HDR
// fixture score without bound as its values grow; taking the larger extreme
// keeps the number comparable between fixtures, and the peak is written into
// the JSON so a reader knows which scale produced it.
//
// SSIM: the luminance form (0.299R + 0.587G + 0.114B) on an 8x8 box window
// stepped by 4 pixels (one window over the whole image when it is smaller),
// C1 = (0.01 L)^2 and C2 = (0.03 L)^2 with L the same peak. Box windows, not
// Gaussian: a fixed kernel a self-test can predict, and a 37-pixel-wide fixture
// still has enough windows. What it is not: multi-scale SSIM, and not LPIPS,
// which needs a network this tree does not carry.
struct Metrics {
  bool valid = false;
  double psnr = 0.0; // +inf for an identical frame, -inf when not comparable
  double ssim = 0.0; // 1.0 for an identical frame, -inf when not comparable
  double mse = 0.0;
  double peak = 1.0;

  std::string text() const {
    if (!valid) return "metrics: not comparable (a non-finite value)";
    std::string value = std::isinf(psnr) ? std::string("psnr inf dB")
                                         : "psnr " + std::to_string(psnr) + " dB";
    return value + ", ssim " + std::to_string(ssim);
  }
};

// One entry per golden comparison, for --json. Kept out of the cycle so a
// two-cycle run reports both attempts and a matrix runner can take the worst
// rather than the last.
struct MetricRecord {
  std::string golden;
  Metrics metrics;
};
std::vector<MetricRecord> g_metrics;

Metrics imageMetrics(const std::vector<float>& dst, const std::vector<float>& golden, int width,
                     int height) {
  Metrics m;
  const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
  if (width <= 0 || height <= 0 || dst.size() != pixels * 4 || golden.size() != pixels * 3) {
    return m;
  }
  std::vector<double> got(pixels);
  std::vector<double> want(pixels);
  double peak = 1.0;
  double squared = 0.0;
  for (size_t i = 0; i < pixels; ++i) {
    double lumaGot = 0.0;
    double lumaWant = 0.0;
    static const double weights[3] = {0.299, 0.587, 0.114};
    for (int c = 0; c < 3; ++c) {
      const double a = dst[i * 4 + static_cast<size_t>(c)];
      const double b = golden[i + static_cast<size_t>(c) * pixels];
      if (!std::isfinite(a) || !std::isfinite(b)) return m; // valid stays false
      lumaGot += weights[c] * a;
      lumaWant += weights[c] * b;
      peak = std::max(peak, std::max(std::abs(a), std::abs(b)));
      squared += (a - b) * (a - b);
    }
    got[i] = lumaGot;
    want[i] = lumaWant;
  }
  m.mse = squared / (static_cast<double>(pixels) * 3.0);
  m.peak = peak;
  m.psnr = m.mse == 0.0 ? std::numeric_limits<double>::infinity()
                        : 10.0 * std::log10(peak * peak / m.mse);
  const double c1 = (0.01 * peak) * (0.01 * peak);
  const double c2 = (0.03 * peak) * (0.03 * peak);
  const int window = std::min(8, std::min(width, height));
  const int step = std::max(1, window / 2);
  double sum = 0.0;
  int windows = 0;
  for (int y = 0; y + window <= height; y += step) {
    for (int x = 0; x + window <= width; x += step) {
      double meanGot = 0.0;
      double meanWant = 0.0;
      for (int dy = 0; dy < window; ++dy) {
        for (int dx = 0; dx < window; ++dx) {
          const size_t index = static_cast<size_t>(y + dy) * static_cast<size_t>(width) +
                               static_cast<size_t>(x + dx);
          meanGot += got[index];
          meanWant += want[index];
        }
      }
      const double n = static_cast<double>(window) * window;
      meanGot /= n;
      meanWant /= n;
      double varGot = 0.0;
      double varWant = 0.0;
      double cov = 0.0;
      for (int dy = 0; dy < window; ++dy) {
        for (int dx = 0; dx < window; ++dx) {
          const size_t index = static_cast<size_t>(y + dy) * static_cast<size_t>(width) +
                               static_cast<size_t>(x + dx);
          const double a = got[index] - meanGot;
          const double b = want[index] - meanWant;
          varGot += a * a;
          varWant += b * b;
          cov += a * b;
        }
      }
      varGot /= n;
      varWant /= n;
      cov /= n;
      sum += ((2.0 * meanGot * meanWant + c1) * (2.0 * cov + c2)) /
             ((meanGot * meanGot + meanWant * meanWant + c1) * (varGot + varWant + c2));
      ++windows;
    }
  }
  if (windows == 0) return m;
  m.ssim = sum / windows;
  m.valid = true;
  return m;
}

struct GoldenVerdict {
  bool pass = false;
  bool identical = true;
  double worst = 0.0;
  std::string where;
  std::string problem; // set when no comparison could be made
  Metrics metrics;

  std::string text() const {
    if (!problem.empty()) return problem;
    if (identical) return "identical, " + metrics.text();
    return "max deviation " + std::to_string(worst) + " at " + where + "; " + metrics.text();
  }
};

// One frame as tools/check-parity.py reads it: two header lines, then
// little-endian float32 RGBA - the format the OpenCL and Vulkan suites write
// with --parity-out. A file a human can name and check, not a private blob.
bool writeFrameFile(const std::string& path, const std::vector<float>& rgba,
                    int width, int height) {
  std::FILE* file = std::fopen(path.c_str(), "wb");
  if (file == nullptr) return false;
  const bool wrote =
      std::fprintf(file, "PFRAME 1\n%d %d 4 float32\n", width, height) > 0 &&
      std::fwrite(rgba.data(), sizeof(float), rgba.size(), file) == rgba.size();
  std::fclose(file);
  return wrote;
}

// dst is the rendered frame, RGBA-interleaved, width*height*4 floats.
// golden is the reference, planar RGB, width*height*3 floats.
GoldenVerdict compareGolden(const std::vector<float>& dst, const std::vector<float>& golden,
                            int width, int height, double tolerance) {
  GoldenVerdict verdict;
  const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
  if (dst.size() != pixels * 4) {
    verdict.problem = "the frame holds " + std::to_string(dst.size()) + " floats, expected " +
                      std::to_string(pixels * 4);
    return verdict;
  }
  if (golden.size() != pixels * 3) {
    verdict.problem = "the reference holds " + std::to_string(golden.size()) +
                      " floats, expected " + std::to_string(pixels * 3) +
                      " for " + std::to_string(width) + "x" + std::to_string(height);
    return verdict;
  }
  for (size_t i = 0; i < pixels; ++i) {
    for (int c = 0; c < 3; ++c) {
      const float got = dst[i * 4 + static_cast<size_t>(c)];
      const float want = golden[i + static_cast<size_t>(c) * pixels];
      std::uint32_t gotBits = 0;
      std::uint32_t wantBits = 0;
      std::memcpy(&gotBits, &got, sizeof gotBits);
      std::memcpy(&wantBits, &want, sizeof wantBits);
      if (gotBits == wantBits) continue;
      verdict.identical = false;
      double diff = std::abs(static_cast<double>(got) - static_cast<double>(want));
      // A non-finite value has no magnitude to report. Report it as unbounded,
      // so no finite bound can call it small.
      if (!std::isfinite(static_cast<double>(got)) || !std::isfinite(static_cast<double>(want))) {
        diff = std::numeric_limits<double>::infinity();
      }
      if (diff > verdict.worst || verdict.where.empty()) {
        verdict.worst = diff;
        verdict.where = "pixel " + std::to_string(i % static_cast<size_t>(width)) + "," +
                        std::to_string(i / static_cast<size_t>(width)) + " channel " +
                        std::to_string(c) + ": " + std::to_string(got) + " vs " +
                        std::to_string(want);
      }
    }
  }
  verdict.metrics = imageMetrics(dst, golden, width, height);
  verdict.pass = verdict.identical || verdict.worst <= tolerance;
  return verdict;
}

// ---------------------------------------------------------- the JSON report
//
// One object per run: the check counters and every golden comparison's metrics.
// A value that is not finite is written as `null`, and an identical frame also
// carries `"psnr_infinite": true`, so a reader cannot mistake it for a
// measurement that is missing.
std::string jsonEscape(const std::string& text) {
  std::string out;
  for (char c : text) {
    if (c == '\\' || c == '"') {
      out.push_back('\\');
      out.push_back(c);
    } else if (c == '\n') {
      out += "\\n";
    } else {
      out.push_back(c);
    }
  }
  return out;
}

std::string metricNumber(double value) {
  char buffer[64];
  std::snprintf(buffer, sizeof buffer, "%g", value);
  return buffer;
}

std::string jsonNumber(double value, int decimals) {
  if (!std::isfinite(value)) return "null";
  char buffer[64];
  std::snprintf(buffer, sizeof buffer, "%.*f", decimals, value);
  return buffer;
}

void writeJsonReport(const std::string& path) {
  std::ofstream out(path);
  if (!out) return;
  out << "{\n  \"checks\": " << g_checks << ",\n  \"skipped\": " << g_skips
      << ",\n  \"failed\": " << g_failed << ",\n  \"metrics\": [";
  for (size_t i = 0; i < g_metrics.size(); ++i) {
    const MetricRecord& record = g_metrics[i];
    out << (i == 0 ? "\n" : ",\n") << "    {\"golden\": \"" << jsonEscape(record.golden)
        << "\", \"psnr_db\": " << jsonNumber(record.metrics.psnr, 6)
        << ", \"psnr_infinite\": "
        << (std::isinf(record.metrics.psnr) && record.metrics.psnr > 0 ? "true" : "false")
        << ", \"ssim\": " << jsonNumber(record.metrics.ssim, 9)
        << ", \"mse\": " << jsonNumber(record.metrics.mse, 12)
        << ", \"peak\": " << jsonNumber(record.metrics.peak, 6)
        << ", \"valid\": " << (record.metrics.valid ? "true" : "false") << "}";
  }
  out << (g_metrics.empty() ? "]" : "\n  ]") << "\n}\n";
}

// A comparator is not trusted until it has been seen failing on the defects it
// exists to catch (plumbline's rule, and the reason FFmpeg's refcmp had to learn
// to fail on empty input). This runs the truth table against compareGolden and
// against the reference lookup; every case states the verdict it expects, so the
// self-test fails when the comparator stops failing.
int runCompareSelftest(const std::string& directory) {
  const int width = 4;
  const int height = 3;
  const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
  const auto goldenOf = [&](float value) { return std::vector<float>(pixels * 3, value); };
  const auto frameOf = [&](float value) {
    std::vector<float> frame(pixels * 4, value);
    for (size_t i = 0; i < pixels; ++i) frame[i * 4 + 3] = 1.0f;
    return frame;
  };
  const float base = 0.25f;
  int failures = 0;
  const auto expect = [&](const std::string& what, bool condition, const std::string& detail) {
    if (!check("self-test: " + what, condition, detail)) ++failures;
  };

  {
    const GoldenVerdict v = compareGolden(frameOf(base), goldenOf(base), width, height, 0.0);
    expect("identical frames pass, and are reported identical", v.pass && v.identical, v.text());
  }
  {
    std::vector<float> frame = frameOf(base);
    frame[5] += 1e-6f; // one channel, a fraction of an 8-bit LSB
    const GoldenVerdict exact = compareGolden(frame, goldenOf(base), width, height, 0.0);
    const GoldenVerdict bound = compareGolden(frame, goldenOf(base), width, height, 1e-5);
    expect("one sub-LSB pixel fails an exact comparison", !exact.pass, exact.text());
    expect("the same pixel passes a 1e-5 bound", bound.pass, bound.text());
  }
  {
    std::vector<float> frame = frameOf(base);
    frame[6] += 0.25f; // a real fault, in a compared channel (6 = pixel 1, channel 2)
    const GoldenVerdict v = compareGolden(frame, goldenOf(base), width, height, 1e-3);
    expect("a large deviation fails even a loose bound", !v.pass, v.text());
  }
  {
    std::vector<float> below = frameOf(base);
    std::vector<float> above = frameOf(base);
    for (size_t i = 0; i < pixels * 4; ++i) below[i] += 9e-6f;
    for (size_t i = 0; i < pixels * 4; ++i) above[i] += 1.1e-5f;
    const GoldenVerdict under = compareGolden(below, goldenOf(base), width, height, 1e-5);
    const GoldenVerdict over = compareGolden(above, goldenOf(base), width, height, 1e-5);
    expect("every pixel just under the bound passes", under.pass, under.text());
    expect("every pixel just over the bound fails", !over.pass, over.text());
  }
  {
    std::vector<float> shortGolden = goldenOf(base);
    shortGolden.pop_back();
    const GoldenVerdict v = compareGolden(frameOf(base), shortGolden, width, height, 1e-3);
    expect("a reference of the wrong size is a categorical failure, not a small deviation",
           !v.pass && v.problem.find("reference holds") != std::string::npos, v.text());
  }
  {
    std::vector<float> nanGolden = goldenOf(base);
    nanGolden[4] = std::numeric_limits<float>::quiet_NaN();
    const GoldenVerdict v = compareGolden(frameOf(base), nanGolden, width, height, 1.0);
    expect("NaN in the reference fails at any bound", !v.pass, v.text());
  }
  {
    std::vector<float> infFrame = frameOf(base);
    infFrame[2] = std::numeric_limits<float>::infinity();
    const GoldenVerdict v = compareGolden(infFrame, goldenOf(base), width, height, 1.0);
    expect("a non-finite render fails at any bound", !v.pass, v.text());
  }
  {
    std::vector<float> corrupted = goldenOf(base);
    corrupted[10] += 0.01f; // the reference itself is wrong by one pixel
    const GoldenVerdict v = compareGolden(frameOf(base), corrupted, width, height, 1e-5);
    expect("a reference corrupted at one pixel must fail", !v.pass, v.text());
  }

  {
    // A metric is only worth a threshold once it has been seen moving with the
    // damage. A gradient and its inverse differ in every pixel yet share the
    // same mean; a half-pixel shift keeps every value. SSIM has to separate
    // those from an identical frame, and PSNR has to fall as the error grows.
    std::vector<float> frame(pixels * 4);
    std::vector<float> inverse(pixels * 3);
    for (size_t i = 0; i < pixels; ++i) {
      const float v = static_cast<float>(static_cast<double>(i) /
                                         static_cast<double>(pixels - 1));
      for (int c = 0; c < 3; ++c) {
        frame[i * 4 + static_cast<size_t>(c)] = v;
        inverse[i + static_cast<size_t>(c) * pixels] = 1.0f - v;
      }
      frame[i * 4 + 3] = 1.0f;
    }
    const GoldenVerdict flipped = compareGolden(frame, inverse, width, height, 0.0);
    expect("an inverted frame scores a negative ssim, not a near-perfect one",
           flipped.metrics.valid && flipped.metrics.ssim < 0.0, flipped.metrics.text());
    expect("the same inverted frame still has a finite psnr",
           flipped.metrics.valid && std::isfinite(flipped.metrics.psnr),
           flipped.metrics.text());
    // The same gradient, shifted by one pixel: the values and their mean are
    // the same, only their positions differ.
    std::vector<float> shifted(pixels * 3);
    for (int y = 0; y < height; ++y) {
      for (int x = 0; x < width; ++x) {
        const int sourceX = (x + 1) % width;
        const size_t here =
            static_cast<size_t>(y) * static_cast<size_t>(width) + static_cast<size_t>(x);
        const size_t there =
            static_cast<size_t>(y) * static_cast<size_t>(width) + static_cast<size_t>(sourceX);
        for (int c = 0; c < 3; ++c) {
          shifted[here + static_cast<size_t>(c) * pixels] =
              frame[there * 4 + static_cast<size_t>(c)];
        }
      }
    }
    const GoldenVerdict moved = compareGolden(frame, shifted, width, height, 0.0);
    expect("a one-pixel shift loses ssim without losing the mean",
           moved.metrics.valid && moved.metrics.ssim < 1.0 && moved.metrics.ssim > 0.0,
           moved.metrics.text());
  }
  {
    std::vector<float> smaller = frameOf(base);
    std::vector<float> larger = frameOf(base);
    for (size_t i = 0; i < pixels * 4; ++i) smaller[i] += 0.25f;
    for (size_t i = 0; i < pixels * 4; ++i) larger[i] += 0.5f;
    const GoldenVerdict a = compareGolden(smaller, goldenOf(base), width, height, 1.0);
    const GoldenVerdict b = compareGolden(larger, goldenOf(base), width, height, 1.0);
    expect("a larger error scores a lower psnr",
           a.metrics.valid && b.metrics.valid && b.metrics.psnr < a.metrics.psnr,
           a.metrics.text() + " vs " + b.metrics.text());
  }

  if (!directory.empty()) {
    // The lookup order, written to disk: a platform variant beside the generic
    // file has to win on that platform, and the sidecar has to supply the bound.
    const std::string generic = directory + "/ref.bin";
    const std::string variant = stripExtension(generic) + "-" + platformTag() + ".bin";
    const std::string fuzz = stripExtension(generic) + ".cuda.fuzz";
    const std::string plain = directory + "/plain.bin";
    const std::string plainFuzz = stripExtension(plain) + ".cuda.fuzz";
    for (const std::string& path : {generic, variant, plain}) {
      std::ofstream out(path, std::ios::binary);
      out.put('x');
    }
    {
      std::ofstream out(fuzz);
      out << "1e-05  # a CUDA render rounds differently in the last bits\n";
    }
    {
      std::ofstream out(plainFuzz);
      out << "# only comments: not a number\n";
    }
    const Reference chosen = resolveReference(generic, "cuda", false, 0.0);
    expect("the platform variant wins over the generic reference on this platform",
           chosen.path == variant && chosen.variant == platformTag(),
           "read " + chosen.path);
    expect("the sidecar supplies the bound, and the log can name it",
           chosen.tolerance > 0.0 && chosen.tolerance < 1e-4 &&
               chosen.toleranceSource.find(".cuda.fuzz") != std::string::npos,
           std::to_string(chosen.tolerance) + " from " + chosen.toleranceSource);
    const Reference overridden = resolveReference(generic, "cuda", true, 0.5);
    expect("the command line still overrides the sidecar", overridden.tolerance == 0.5,
           overridden.toleranceSource);
    const Reference malformed = resolveReference(plain, "cuda", false, 0.0);
    expect("a malformed sidecar is named as an error, not silently exact",
           !malformed.error.empty(), malformed.error);
  }

  std::printf("self-test: %d case(s) failed\n", failures);
  return failures == 0 ? 0 : 1;
}

bool sameRect(const OfxRectD& a, const OfxRectD& b) {
  return a.x1 == b.x1 && a.y1 == b.y1 && a.x2 == b.x2 && a.y2 == b.y2;
}

std::string rectText(const OfxRectD& r) {
  char buffer[160];
  std::snprintf(buffer, sizeof(buffer), "[%g %g %g %g]", r.x1, r.y1, r.x2, r.y2);
  return buffer;
}

// One condition a render record has to satisfy, with the sentence that names
// it. Data rather than a chain of checks, because the self-test
// (--selftest-render-log) has to ask exactly the same questions without a host
// and must not restate them in its own words.
struct RecordCheck {
  std::string what;
  bool ok;
  std::string detail;
};

// The conditions checkRenderDiagnostics asserts, as data. cudaPath is the path
// this run asked for (spec.cuda), window the frame it asked for, and
// analysisPass is set to whether the record says the analysis copy ran.
std::vector<RecordCheck> inspectRenderRecord(const RenderRecord& r, bool cudaPath,
                                             const OfxRectI& window, bool* analysisPass) {
  const bool cudaRecord = r.path == "CUDA";
  *analysisPass = r.value("srcCopied") > 0;
  // The analysis copy reads the source window and nothing else, so it is at
  // least the window's own pixels when the pass ran, and exactly zero when it
  // did not: a copy smaller than the window would have read rows the kernel's
  // pixels do not cover.
  const long long windowBytes =
      static_cast<long long>(window.x2 - window.x1) * (window.y2 - window.y1) * 16;
  std::vector<RecordCheck> checks;
  checks.push_back({"render diagnostics: the record names the path this run took",
                    r.path == (cudaPath ? "CUDA" : "CPU"), r.text()});
  checks.push_back({"render diagnostics: the record covers the window the host asked for",
                    r.width == window.x2 - window.x1 && r.height == window.y2 - window.y1,
                    r.text()});
  checks.push_back({"render diagnostics: one kernel launch per CUDA render, none on the CPU",
                    r.value("passes") == (cudaRecord ? 1 : 0), r.text()});
  checks.push_back({"render diagnostics: the plug-in stages no copy and no upload",
                    r.value("dstCopied") == 0 && r.value("uploaded") == 0, r.text()});
  checks.push_back({"render diagnostics: one tile, and no pixel rendered twice",
                    r.value("tiles") == 1 && r.value("overlap") == 0, r.text()});
  checks.push_back({"render diagnostics: the source copy is the window or nothing",
                    *analysisPass ? r.value("srcCopied") >= windowBytes
                                  : r.value("srcCopied") == 0,
                    r.text()});
  // A render that allocated nothing is consistent on its own, and a render of
  // the analysis pass has to have allocated its pinned buffer, side stream and
  // ordering event on the first frame of a thread.
  checks.push_back({"render diagnostics: only the analysis pass allocates on a render",
                    *analysisPass ? r.value("allocs") > 0 : r.value("allocs") == 0,
                    r.text()});
  return checks;
}

// references/performance-model.md §7: what the render wrote into $MCOFX_RENDER_LOG has to
// describe the frame the host asked for, and its counters have to be the ones
// the path implies. A plug-in that declares no record is a skip by name, not a
// pass: the other templates write no record, and an assertion about a record
// that does not exist is a check that can never fail. Reports whether the
// render copied the source for the analysis pass, which the reuse check below
// needs: only a render that allocated has a second render that can prove a
// reuse.
bool checkRenderDiagnostics(const Spec& spec, const OfxRectI& window, bool* analysisPass) {
  RenderRecord record;
  if (!readLastRenderRecord(renderLogPath(), &record)) {
    skip("render diagnostics: the plug-in declared no record ($MCOFX_RENDER_LOG)");
    return true;
  }
  for (const RecordCheck& c : inspectRenderRecord(record, spec.cuda, window, analysisPass)) {
    if (!check(c.what, c.ok, c.detail)) return false;
  }
  return true;
}

// The truth table of the record assertion (references/performance-model.md §7 and
// references/cuda-streams-and-memory.md §4). The writer
// is recordDiagnostics in the CUDA template and the reader is
// readLastRenderRecord above, in another binary, so the first case here is a
// round trip in the exact format the writer produces; the rest change one field
// at a time and each has to be refused, or a check would pass on a record that
// describes another render. Run with no plug-in and no host, like
// --selftest-compare.
int runRenderLogSelftest() {
  const OfxRectI window = {0, 0, 64, 48};
  // 64x48 RGBA32F is 49152 bytes, the smallest analysis copy of that window.
  const std::string goodCuda =
      "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=3";
  const std::string goodCpu =
      "CPU 64x48 passes=0 srcCopied=0 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=0";
  const std::string path = renderLogPath() + ".selftest";
  int failures = 0;
  const auto expect = [&](const std::string& what, bool condition, const std::string& detail) {
    if (!check("self-test: " + what, condition, detail)) ++failures;
  };
  const auto write = [&](const std::string& line) {
    std::ofstream out(path.c_str(), std::ios::trunc);
    out << line << '\n';
  };
  const auto inspect = [&](const std::string& line, bool cuda, bool* analysis,
                           int* failed) {
    write(line);
    RenderRecord record;
    if (!readLastRenderRecord(path, &record)) return false;
    const std::vector<RecordCheck> checks = inspectRenderRecord(record, cuda, window, analysis);
    *failed = 0;
    for (const RecordCheck& c : checks) {
      if (!c.ok) ++*failed;
    }
    return true;
  };

  {
    bool analysis = false;
    int failed = 0;
    expect("a record in the writer's format is read back",
           inspect(goodCuda, true, &analysis, &failed), "the parser refused it");
    expect("a CUDA record with the analysis pass on passes every condition",
           failed == 0 && analysis, std::to_string(failed) + " condition(s) failed");
  }
  {
    bool analysis = true;
    int failed = 0;
    expect("a CPU record passes every condition",
           inspect(goodCpu, false, &analysis, &failed) && failed == 0 && !analysis,
           std::to_string(failed) + " condition(s) failed");
  }
  const std::pair<std::string, std::string> mutations[] = {
      {"a record for another path is refused", "CPU 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=3"},
      {"a record for another window is refused", "CUDA 63x48 passes=1 srcCopied=48384 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=3"},
      {"a second kernel launch on a CUDA record is refused", "CUDA 64x48 passes=2 srcCopied=49152 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=3"},
      {"a staged destination copy is refused", "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=49152 uploaded=0 tiles=1 overlap=0 allocs=3"},
      {"an upload is refused", "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=49152 tiles=1 overlap=0 allocs=3"},
      {"a second tile is refused", "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=0 tiles=2 overlap=0 allocs=3"},
      {"an overlapping tile is refused", "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=0 tiles=1 overlap=16 allocs=3"},
      {"a copy smaller than the window is refused", "CUDA 64x48 passes=1 srcCopied=16384 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=3"},
      {"a first render that allocated nothing is refused", "CUDA 64x48 passes=1 srcCopied=49152 dstCopied=0 uploaded=0 tiles=1 overlap=0 allocs=0"},
      {"a record missing a field is refused", "CUDA 64x48 passes=1 srcCopied=49152 tiles"},
  };
  for (const auto& mutation : mutations) {
    bool analysis = false;
    int failed = 0;
    const bool parsed = inspect(mutation.second, true, &analysis, &failed);
    expect(mutation.first, !parsed || failed > 0,
           parsed ? "every condition passed a wrong record" : "the record was refused as unreadable");
  }
  std::remove(path.c_str());
  expect("the self-test wrote nothing into the tree", !fileExists(path), path);
  std::printf("render-log self-test: %d case(s) failed\n", failures);
  return failures == 0 ? 0 : 1;
}

// references/cuda-streams-and-memory.md §4: the analysis pass's pinned buffer, side stream and ordering
// event are created once per render thread (src/Kernel.cu, BeginAnalysisFetch),
// so a second render of the same window in the same process must create none
// of them. The count is deterministic; two renders timed would only say the
// allocation was small.
bool checkBufferReuse(testkit::FakeHost& host, const OfxRectI& window) {
  const std::vector<float> first = host.destination();
  const OfxStatus status = host.render(0.0, window);
  if (!check("buffer reuse: the second render succeeds", status == kOfxStatOK,
             statusName(status))) {
    return false;
  }
  RenderRecord second;
  if (!readLastRenderRecord(renderLogPath(), &second)) {
    return check("buffer reuse: the second render wrote a record", false,
                 "no record was written");
  }
  if (!check("buffer reuse: the second render made no new allocation",
             second.value("allocs") == 0, second.text())) {
    return false;
  }
  if (!check("buffer reuse: the second render still launched the kernel",
             second.value("passes") == (second.path == "CUDA" ? 1 : 0), second.text())) {
    return false;
  }
  const std::vector<float> again = host.destination();
  const bool sameSize = first.size() == again.size();
  return check("buffer reuse: the second render produced the same frame",
               sameSize && std::equal(first.begin(), first.end(), again.begin()),
               sameSize ? "the frame changed between two renders of one instance"
                        : "the destination changed size");
}

bool runCycle(const Spec& spec, const std::string& firstIdentifier) {
  // The plug-in's render records (references/performance-model.md §7 and
  // references/cuda-streams-and-memory.md §4) go to a file in the
  // temp directory, named by the environment before the module is loaded, and
  // truncated once per cycle so a check reads this cycle's record. A second
  // cycle reuses the path: the file is a channel, not evidence, and the
  // evidence is the run's log in evidence/.
  const std::string renderLog = renderLogPath();
  setEnvironment("MCOFX_RENDER_LOG", renderLog);
  {
    std::ofstream truncate(renderLog.c_str(), std::ios::trunc);
  }
  testkit::FakeHost host;
  host.setHostProfile(spec.profile);
  if (spec.cuda) {
    if (!host.setCuda(true)) {
      check("--cuda: a CUDA device answers", false,
            "no device, or a contract binary built without CUDA");
      return failCycle(host);
    }
    if (spec.cudaStream && !host.setCudaStream(true)) {
      check("--cuda-stream: a stream can be created", false, "cudaStreamCreate failed");
      return failCycle(host);
    }
    std::printf("host: device pointers%s (%s)\n",
                spec.cudaStream ? " on a stream the host created" : "",
                host.cudaDeviceName());
  }
  for (const std::string& rejected : spec.rejectedProperties) {
    std::printf("host refuses a write of %s\n", rejected.c_str());
    host.rejectProperty(rejected.c_str());
  }
  Module module;
  // Declared after the module so it is destroyed *before* it: a run that fails a
  // check returns without unloading, and the module's own destructor is what
  // unmaps the DLL. Device memory freed after that is an access violation in the
  // host - measured on a negative-control run of the CUDA stage, which exited 139
  // where the same run without a device exits 1.
  struct ReleasesDeviceMemory {
    testkit::FakeHost& host;
    ~ReleasesDeviceMemory() { host.releaseDeviceMemory(); }
  } releasesDeviceMemory{host};
  std::string error;
  if (!check("dlopen(" + spec.path + ")", module.open(spec.path, &error), error)) return failCycle(host);

  if (!check("OfxGetNumberOfPlugins is exported", module.numberOfPlugins != nullptr)) return failCycle(host);
  if (!check("OfxGetPlugin is exported", module.plugin != nullptr)) return failCycle(host);

  const int count = module.numberOfPlugins();
  if (!check("OfxGetNumberOfPlugins() >= 1", count >= 1,
             "returned " + std::to_string(count))) {
    return failCycle(host);
  }

  // OFX requires NULL for any index this binary does not have (ofxCore.h:558-566),
  // and a host scanning plug-ins walks one past the count. Support's own body
  // indexes `OFX::ofxPlugs[nth]` unchecked and answered with whatever pointer sat
  // there - non-null for both `count` and -1 on a one-plugin binary - which is why
  // each template compiles the guard this repository's configure generates
  // (references/cmake-and-linking.md section 3.6).
  if (!check("OfxGetPlugin(count) is NULL - one past the last plug-in",
             module.plugin(count) == nullptr, "the module answered with a pointer")) {
    return failCycle(host);
  }
  if (!check("OfxGetPlugin(-1) is NULL", module.plugin(-1) == nullptr,
             "the module answered with a pointer")) {
    return failCycle(host);
  }

  // What a host sees, not what the export table holds: the number of plug-ins
  // and their identifiers are named before the index is used, so a module that
  // registers two is reported as two rather than looking like one.
  std::string registered;
  for (int index = 0; index < count; ++index) {
    const OfxPlugin* each = module.plugin(index);
    if (!each || !each->pluginIdentifier) continue;
    registered += (registered.empty() ? "" : ", ") + std::string(each->pluginIdentifier);
  }
  std::printf("module registers %d plug-in(s): %s\n", count, registered.c_str());
  OfxPlugin* p = module.plugin(spec.pluginIndex);
  if (!check("OfxGetPlugin(" + std::to_string(spec.pluginIndex) + ") returns a plug-in",
             p != nullptr)) {
    return failCycle(host);
  }

  const char* api = p->pluginApi ? p->pluginApi : "";
  const char* id = p->pluginIdentifier ? p->pluginIdentifier : "";
  const std::string idString(id);

  if (!check("pluginApi", std::string(api) == spec.api,
             std::string("\"") + api + "\" (expected \"" + spec.api + "\")")) {
    return failCycle(host);
  }
  if (!check("apiVersion", p->apiVersion == spec.apiVersion,
             std::to_string(p->apiVersion) + " (expected " + std::to_string(spec.apiVersion) + ")")) {
    return failCycle(host);
  }
  if (!check("pluginIdentifier is non-empty", !idString.empty())) return failCycle(host);
  if (!check("pluginIdentifier", idString == spec.id,
             "\"" + idString + "\" (expected \"" + spec.id + "\")")) {
    return failCycle(host);
  }
  if (!check("pluginIdentifier stable across loads",
             firstIdentifier.empty() || idString == firstIdentifier,
             "\"" + idString + "\" (first load \"" + firstIdentifier + "\")")) {
    return failCycle(host);
  }
  if (!check("pluginVersion", p->pluginVersionMajor == static_cast<unsigned>(spec.versionMajor) &&
                                  p->pluginVersionMinor == static_cast<unsigned>(spec.versionMinor),
             std::to_string(p->pluginVersionMajor) + "." + std::to_string(p->pluginVersionMinor) +
                 " (expected " + std::to_string(spec.versionMajor) + "." +
                 std::to_string(spec.versionMinor) + ")")) {
    return failCycle(host);
  }
  if (!check("setHost is non-null", p->setHost != nullptr)) return failCycle(host);
  if (!check("mainEntry is non-null", p->mainEntry != nullptr)) return failCycle(host);

  // ---- the fake host ------------------------------------------------------
  // Before any image is built: the temporal run needs a source that moves with
  // time, and every frame of it carries the base frame's layout.
  if (spec.temporalNeighbours || spec.temporalFallback) {
    host.setSourceTimeScale(1.0);
  }
  if (spec.refuseOtherTimes || spec.temporalFallback) host.setRefuseOtherTimes(true);
  if (spec.hasSourceFrameRange) {
    host.setClipFrameRange(kOfxImageEffectSimpleSourceClipName, spec.sourceRangeFirst,
                           spec.sourceRangeLast);
  }
  if (spec.hasProjectSize) {
    const double projectW = spec.projectSizeFromImage ? spec.width : spec.projectWidth;
    const double projectH = spec.projectSizeFromImage ? spec.height : spec.projectHeight;
    host.setProjectSize(projectW, projectH, spec.projectPar);
  } else if (spec.projectParSet) {
    host.setProjectSize(spec.width, spec.height, spec.projectPar);
  }
  host.setImageSize(spec.width, spec.height);
  host.setPaddedRows(true);
  host.setNegativePitch(spec.negativePitch);
  host.setImageOrigin(spec.topOrigin ? testkit::ImageOrigin::Top
                                     : testkit::ImageOrigin::Bottom);
  // Before attach(): the mask clip is created during describeInContext, and its
  // connected flag is read then.
  if (!spec.maskSpec.empty()) {
    host.setMaskConnected(true);
    host.setMaskComponents(spec.maskSpec == "rgba"
                               ? testkit::MaskComponents::Rgba
                               : spec.maskSpec == "rgb"
                                     ? testkit::MaskComponents::Rgb
                                     : testkit::MaskComponents::Alpha);
    host.setMaskBoundsInset(spec.maskInset);
  }

  std::vector<float> srcRGBA(static_cast<size_t>(spec.width) * spec.height * 4, 0.0f);
  if (!spec.srcFile.empty()) {
    std::vector<float> planar;
    const size_t expected = static_cast<size_t>(spec.width) * spec.height * 3;
    if (!check("read source fixture " + spec.srcFile, readFloats(spec.srcFile, &planar, expected),
               "expected " + std::to_string(expected) + " floats")) {
      return failCycle(host);
    }
    for (int i = 0; i < spec.width * spec.height; ++i) {
      srcRGBA[static_cast<size_t>(i) * 4 + 0] = planar[static_cast<size_t>(i)];
      srcRGBA[static_cast<size_t>(i) * 4 + 1] = planar[static_cast<size_t>(i) + expected / 3];
      srcRGBA[static_cast<size_t>(i) * 4 + 2] = planar[static_cast<size_t>(i) + 2 * (expected / 3)];
      srcRGBA[static_cast<size_t>(i) * 4 + 3] = 1.0f;
    }
    host.setSourcePlanar(planar.data(), spec.width, spec.height);
  } else {
    for (int i = 0; i < spec.width * spec.height; ++i) {
      srcRGBA[static_cast<size_t>(i) * 4 + 0] = 0.25f;
      srcRGBA[static_cast<size_t>(i) * 4 + 1] = 0.50f;
      srcRGBA[static_cast<size_t>(i) * 4 + 2] = 0.75f;
      srcRGBA[static_cast<size_t>(i) * 4 + 3] = 1.00f;
    }
    host.setSourceConstant(0.25f, 0.50f, 0.75f, 1.00f);
  }

  host.attach(p);
  // The profile is an input to the whole cycle: a host that reports a shape the
  // run did not ask for would turn every later failure into a plug-in
  // accusation, so it stops the run here instead of being counted.
  // Every property a profile sets is asserted, not only the two that used to
  // differ: a shape that reaches the property set by accident (a stale build, a
  // half-applied table) would otherwise present a host the run never asked for,
  // and every later failure would be a plug-in accusation.
  {
    const testkit::HostShape& want = testkit::hostShape(spec.profile);
    const int hostTiles = host.hostInteger(kOfxImageEffectPropSupportsTiles);
    const int hostMultiRes = host.hostInteger(kOfxImageEffectPropSupportsMultiResolution);
    const int hostTemporal = host.hostInteger(kOfxImageEffectPropTemporalClipAccess);
    const int hostBackground = host.hostInteger(kOfxImageEffectHostPropIsBackground);
    // The API version is a shape field since the dumps disagreed (1.2 for Nuke,
    // 1.4 for Resolve): a plug-in that branches on it was covered by no profile
    // at all while every profile reported 1.5.
    const int hostApiMajor = host.hostInteger(kOfxPropAPIVersion, 0);
    const int hostApiMinor = host.hostInteger(kOfxPropAPIVersion, 1);
    const int wantTiles = want.tiles ? 1 : 0;
    const int wantMultiRes = want.multiResolution ? 1 : 0;
    const int wantTemporal = want.temporalAccess ? 1 : 0;
    const int wantBackground = want.background ? 1 : 0;
    if (hostTiles != wantTiles || hostMultiRes != wantMultiRes ||
        hostTemporal != wantTemporal || hostBackground != wantBackground ||
        hostApiMajor != want.apiMajor || hostApiMinor != want.apiMinor) {
      // A recorded failure, not just a message: the summary line has to say that
      // something failed, or a log would read "0 failed" for a run that stopped.
      if (!check(std::string("host profile '") + want.key + "' reaches the property set", false,
                 "reports supportsTiles=" + std::to_string(hostTiles) +
                     " supportsMultiResolution=" + std::to_string(hostMultiRes) +
                     " temporalClipAccess=" + std::to_string(hostTemporal) +
                     " isBackground=" + std::to_string(hostBackground) +
                     " apiVersion=" + std::to_string(hostApiMajor) + "." +
                     std::to_string(hostApiMinor) + ", the run asked for " +
                     std::to_string(wantTiles) + "/" + std::to_string(wantMultiRes) + "/" +
                     std::to_string(wantTemporal) + "/" + std::to_string(wantBackground) +
                     " api " + std::to_string(want.apiMajor) + "." +
                     std::to_string(want.apiMinor))) {
        return failCycle(host);
      }
    }
  }
  const OfxStatus loadStatus = host.load();
  if (!check("kOfxActionLoad", loadStatus == kOfxStatOK, statusName(loadStatus))) return failCycle(host);
  const OfxStatus describeStatus = host.describe();
  if (!check("kOfxActionDescribe", describeStatus == kOfxStatOK, statusName(describeStatus))) {
    return failCycle(host);
  }

  const OfxStatus contextStatus = host.describeInContext(spec.context.c_str());
  if (!check("kOfxImageEffectActionDescribeInContext(" + spec.context + ")",
             contextStatus == kOfxStatOK, statusName(contextStatus))) {
    return failCycle(host);
  }

  const std::string context0 = host.descriptorString(kOfxImageEffectPropSupportedContexts, 0);
  const std::string context1 = host.descriptorString(kOfxImageEffectPropSupportedContexts, 1);
  if (!check("descriptor lists the requested context", context0 == spec.context || context1 == spec.context,
             "\"" + context0 + "\", \"" + context1 + "\" (expected \"" + spec.context + "\")")) {
    return failCycle(host);
  }
  const std::string safety = host.descriptorString(kOfxImageEffectPluginRenderThreadSafety);
  if (!check("descriptor sets a legal render thread safety", validThreadSafety(safety),
             "\"" + safety + "\"")) {
    return failCycle(host);
  }

  const std::map<std::string, std::string> params = host.declaredParams();
  for (const auto& entry : spec.params) {
    const std::string want = canonicalType(entry.second);
    auto it = params.find(entry.first);
    if (!check("param '" + entry.first + "' declared", it != params.end(),
               "describeInContext declared " + std::to_string(params.size()) + " parameters")) {
      return failCycle(host);
    }
    if (!check("param '" + entry.first + "' type", it->second == want,
               it->second + " (expected " + want + ")")) {
      return failCycle(host);
    }
  }

  const std::vector<std::string> clips = host.declaredClips();
  for (const std::string& name : spec.clips) {
    bool found = false;
    for (const std::string& c : clips) found = found || (c == name);
    if (!check("clip '" + name + "' declared", found,
               "describeInContext declared " + std::to_string(clips.size()) + " clips")) {
      return failCycle(host);
    }
  }

  if (spec.hasSourceFrameRange) {
    double first = 0.0;
    double last = 0.0;
    const bool haveRange = host.clipFrameRange(kOfxImageEffectSimpleSourceClipName, &first, &last);
    if (!check("source clip publishes the requested frame range",
               haveRange && std::fabs(first - spec.sourceRangeFirst) <= 1e-9 &&
                   std::fabs(last - spec.sourceRangeLast) <= 1e-9,
               haveRange ? std::to_string(first) + ".." + std::to_string(last)
                         : "the source clip has no frame range")) {
      return failCycle(host);
    }
  }

  const OfxStatus createStatus = host.createInstance(spec.context.c_str());
  if (!check("kOfxActionCreateInstance", createStatus == kOfxStatOK, statusName(createStatus))) {
    return failCycle(host);
  }

  if (spec.hasProjectSize || spec.projectParSet) {
    const double wantW = spec.hasProjectSize
        ? (spec.projectSizeFromImage ? spec.width : spec.projectWidth) : spec.width;
    const double wantH = spec.hasProjectSize
        ? (spec.projectSizeFromImage ? spec.height : spec.projectHeight) : spec.height;
    const bool hasProject = host.instanceHas(kOfxImageEffectPropProjectExtent) &&
                            host.instanceHas(kOfxImageEffectPropProjectSize) &&
                            host.instanceHas(kOfxImageEffectPropProjectOffset) &&
                            host.instanceHas(kOfxImageEffectPropProjectPixelAspectRatio);
    if (!check("instance reports project extent, size, offset and pixel aspect",
               hasProject, hasProject ? "present" : "one project property is missing")) {
      return failCycle(host);
    }
    const double gotSizeW = host.instanceDouble(kOfxImageEffectPropProjectSize, 0);
    const double gotSizeH = host.instanceDouble(kOfxImageEffectPropProjectSize, 1);
    const double gotExtentW = host.instanceDouble(kOfxImageEffectPropProjectExtent, 0);
    const double gotExtentH = host.instanceDouble(kOfxImageEffectPropProjectExtent, 1);
    const double gotOffsetX = host.instanceDouble(kOfxImageEffectPropProjectOffset, 0);
    const double gotOffsetY = host.instanceDouble(kOfxImageEffectPropProjectOffset, 1);
    const double gotPar = host.instanceDouble(kOfxImageEffectPropProjectPixelAspectRatio);
    if (!check("project size and extent match the requested project",
               std::fabs(gotSizeW - wantW) <= 1e-9 &&
                   std::fabs(gotSizeH - wantH) <= 1e-9 &&
                   std::fabs(gotExtentW - wantW) <= 1e-9 &&
                   std::fabs(gotExtentH - wantH) <= 1e-9 &&
                   std::fabs(gotOffsetX) <= 1e-9 && std::fabs(gotOffsetY) <= 1e-9,
               std::to_string(gotSizeW) + "x" + std::to_string(gotSizeH) +
                   " extent " + std::to_string(gotExtentW) + "x" +
                   std::to_string(gotExtentH) + " (expected " +
                   std::to_string(wantW) + "x" + std::to_string(wantH) + ")")) {
      return failCycle(host);
    }
    if (!check("project pixel aspect matches the requested project",
               std::fabs(gotPar - spec.projectPar) <= 1e-9,
               std::to_string(gotPar) + " (expected " + std::to_string(spec.projectPar) + ")")) {
      return failCycle(host);
    }
  }

  {
    // Properties the spec says the host owns and that this harness did not
    // publish, so a plug-in that probes one met a missing property here and a
    // working value in a real host (`references/testing-layers.md` §5). Read back through the
    // property suite, from the handle the plug-in was given.
    const bool handle = host.instancePointer(kOfxImageEffectPropPluginHandle) != nullptr;
    const double duration = host.instanceDouble(kOfxImageEffectInstancePropEffectDuration);
    const int columns = host.hostInteger(kOfxParamHostPropPageRowColumnCount, 0);
    const int rows = host.hostInteger(kOfxParamHostPropPageRowColumnCount, 1);
    const int strChoice = host.hostInteger(kOfxParamHostPropSupportsStrChoiceAnimation);
    if (!check("host publishes the properties a probing plug-in reads",
               handle && duration > 0.0 && columns > 0 && rows > 0 && strChoice == 1,
               std::string("pluginHandle=") + (handle ? "set" : "missing") +
                   " effectDuration=" + std::to_string(duration) + " pageColumns=" +
                   std::to_string(columns) + " pageRows=" + std::to_string(rows) +
                   " strChoiceAnimation=" + std::to_string(strChoice))) {
      return failCycle(host);
    }
  }

  const OfxRectI window = {0, 0, spec.width, spec.height};

  if (spec.expectNonIdentity) {
    std::string identityClip;
    const OfxStatus st = host.isIdentity(0.0, window, &identityClip);
    if (!check("isIdentity is false (the plug-in has work to do)",
               st == kOfxStatReplyDefault, statusName(st))) {
      return failCycle(host);
    }
  }

  if (spec.expectIdentity) {
    std::string identityClip;
    const OfxStatus st = host.isIdentity(0.0, window, &identityClip);
    if (!check("kOfxImageEffectActionIsIdentity at neutral settings", st == kOfxStatOK,
               statusName(st))) {
      return failCycle(host);
    }
    if (!check("identity clip is the source clip", identityClip == kOfxImageEffectSimpleSourceClipName,
               "\"" + identityClip + "\"")) {
      return failCycle(host);
    }
  }

  for (const auto& set : spec.sets) {
    if (!check("set param '" + set.first + "'", host.setParam(set.first, set.second))) return failCycle(host);
  }

  if (spec.expectNotIdentityAfterSet) {
    std::string identityClip;
    const OfxStatus st = host.isIdentity(0.0, window, &identityClip);
    if (!check("isIdentity is false once a setting changes the output",
               st == kOfxStatReplyDefault, statusName(st))) {
      return failCycle(host);
    }
  }

  for (const auto& clipProp : spec.clipProps) {
    const bool set = host.setClipProperty(kOfxImageEffectSimpleSourceClipName,
                                          clipProp.first, clipProp.second);
    if (!check("clip property '" + clipProp.first + "' = \"" + flatValue(clipProp.second) + "\"",
               set && host.clipProperty(kOfxImageEffectSimpleSourceClipName,
                                        clipProp.first) == clipProp.second,
               "the source clip does not carry it")) {
      return failCycle(host);
    }
  }

  // Every mask run also renders the frame with the clip disconnected: the colour
  // rule (all four channels scaled by the mask) is then a comparison with a frame
  // this plug-in wrote, not with an assumption about the baseline, and the refusal
  // case can say "no output in that state" as a measurement.
  std::vector<float> beforeRefusedMask;
  if (!spec.maskSpec.empty()) {
    stage("render without the mask");
    host.setMaskConnected(false);
    const OfxStatus baseline = host.render(0.0, window);
    if (!check("mask: baseline render without the mask", baseline == kOfxStatOK,
               statusName(baseline))) {
      return failCycle(host);
    }
    beforeRefusedMask = host.destination();
    host.setMaskConnected(true);
  }

  // A hung harness is unreadable: the last stage line before silence says which
  // phase it never finished. A progress run starts its bar count at the main
  // render: earlier setup renders are not the one this check describes.
  if (!spec.progressLabel.empty()) {
    host.setAbortAfter(0);
    host.setProgressCancel(false);
    host.resetProgress();
    host.resetAbortPolls();
  }
  stage("render");
  const OfxStatus renderStatus = host.render(0.0, window);
  if (spec.renderStatusGiven) {
    // A render whose first device allocation failed has no frame, so the status
    // is the whole answer and the checks behind it have nothing to compare. The
    // cycle ends here on purpose: destroyInstance and unload are the checks of a
    // cycle that rendered, and a control for a failed render would otherwise
    // count them as passed.
    if (!check("render status", renderStatus == spec.renderStatus,
               statusName(renderStatus) + " (expected " + statusName(spec.renderStatus) + ")")) {
      return failCycle(host);
    }
    return true;
  }
  if (spec.maskSpec == "rgb") {
    // references/generators.md §2: a mask in a component set the plug-in does not
    // support is a frame it refuses, and nothing is composed.
    if (!check("mask: a render with an unsupported (RGB) mask is refused with "
               "kOfxStatErrUnsupported",
               renderStatus == kOfxStatErrUnsupported, statusName(renderStatus))) {
      return failCycle(host);
    }
    if (!checkDestinationUnchanged(beforeRefusedMask, host.destination())) {
      return failCycle(host);
    }
    ok("mask: no output was composed with the unsupported mask");
    return true;
  }

  if (!check("kOfxImageEffectActionRender", renderStatus == kOfxStatOK, statusName(renderStatus))) {
    return failCycle(host);
  }

  std::vector<float> progressFrame;
  size_t progressUpdates = 0;
  if (!spec.progressLabel.empty()) {
    stage("progress");
    progressFrame = host.destination();
    if (!progressBarOk(host, spec.progressLabel, &progressUpdates)) return failCycle(host);
  }

  // references/testing-layers.md §6: the frame this render produced, written down for a check
  // that is not this binary's own comparison (tools/check-parity.py). Written
  // here, before any second render, so the file is the frame the checks above
  // compared - a copy of the same bundle without its provider gives the CPU
  // frame the tool compares it with.
  if (!spec.frameOut.empty()) {
    stage("write frame");
    const std::vector<float> frame = host.destination();
    const bool fullFrame = frame.size() == static_cast<size_t>(spec.width) * spec.height * 4;
    if (!check("write the frame for tools/check-parity.py",
               fullFrame && writeFrameFile(spec.frameOut, frame, spec.width, spec.height),
               spec.frameOut)) {
      return failCycle(host);
    }
  }

  // references/performance-model.md §7 and references/cuda-streams-and-memory.md §4:
  // the record the render wrote, compared with the
  // frame this host asked for, and a second render that must not allocate again
  // when the first one did.
  bool analysisPass = false;
  {
    if (!checkRenderDiagnostics(spec, window, &analysisPass)) return failCycle(host);
    if (analysisPass) {
      stage("buffer reuse");
      if (!checkBufferReuse(host, window)) return failCycle(host);
    }
  }

  // references/cuda-streams-and-memory.md §2, the half the pixels cannot show: with a stream supplied,
  // the plug-in must return without waiting on it. The probe queues 8 GiB on that
  // stream before this render, so work completed inside it means the plug-in
  // waited - a stream, a device or an event synchronisation.
  //
  // The probe render is the second render on the instance, not the first: the
  // first launch initialises the context and loads the module, measured here as
  // 428 ms, which would be compared against the queued work by coincidence.
  //
  // Not on a hybrid run: its analysis copy is ordered after the host's queued
  // work through an event, so the plug-in waits on that work by design and the
  // probe would call the design a violation. That wait is the analysis pass's,
  // not a synchronisation of the plug-in's own output.
  if (spec.cudaStream && !analysisPass) {
    if (!host.armStreamSyncProbe()) {
      skip("host stream: the sync probe queued (NOT ARMED: no device memory for its work)");
    } else {
      stage("host stream");
      const OfxStatus probeStatus = host.render(0.0, window);
      if (!check("host stream: the probe render succeeds", probeStatus == kOfxStatOK,
                 statusName(probeStatus))) {
        return failCycle(host);
      }
      if (!check("host stream: the render returned without waiting on it",
                 !host.hostStreamSynchronised(),
                 "the render synchronised the host's stream after " +
                     std::to_string(host.hostStreamSyncProbeQueued()) +
                     " queued write(s), query status " +
                     std::to_string(host.hostStreamSyncProbeQuery()) + " after " +
                     std::to_string(host.hostStreamSyncProbeMs()) + " ms")) {
        return failCycle(host);
      }
    }
  } else if (spec.cudaStream) {
    skip("host stream: the probe (NOT RUN: the analysis pass orders its copy after the host's queued work)");
  }

  // OFX 1.5.1 put two capability properties in the descriptor and two hints in
  // the render arguments, and a host branches on all four before it decides how
  // to render. Asserting them here is what keeps the declaration honest: the "I
  // can do this" strings have to be there, and the render a host flags as a
  // thumbnail with no spatial awareness has to produce the same frame - there is
  // no spatial parameter to disable, so any difference is the plug-in's.
  {
    // A host that refuses a capability write (`--reject-property`) cannot see the
    // declaration, so the check for it is "the property is absent and describe
    // still succeeded" instead. Without that, the strict-host pass would fail a
    // plug-in for the host's answer rather than for the plug-in's behaviour.
    // Both spellings of a property name are compared: the headers say
    // `kOfxImageEffectPropCPURenderSupported`, the property suite sees
    // `OfxImageEffectPropCPURenderSupported`, and a list that matched neither
    // would be a strict-host pass that refuses nothing.
    const auto bare = [](const std::string& name) {
      const bool prefixed = name.size() > 4 && name[0] == 'k' && name.compare(1, 3, "Ofx") == 0;
      return prefixed ? name.substr(1) : name;
    };
    const auto refused = [&spec, &bare](const char* name) {
      for (const std::string& rejected : spec.rejectedProperties) {
        if (bare(rejected) == bare(name)) return true;
      }
      return false;
    };
    const bool cpuRefused = refused(kOfxImageEffectPropCPURenderSupported);
    const std::string cpuSupported = host.descriptorString(kOfxImageEffectPropCPURenderSupported);
    if (!check(cpuRefused ? "descriptor: CPURenderSupported refused by this host, the plug-in still described"
                          : "descriptor declares CPURenderSupported",
               cpuRefused ? cpuSupported != "false" : cpuSupported == "true",
               "\"" + cpuSupported + "\"")) {
      return failCycle(host);
    }
    const bool noSpatialRefused = refused(kOfxImageEffectPropNoSpatialAwareness);
    const std::string noSpatial = host.descriptorString(kOfxImageEffectPropNoSpatialAwareness);
    // A spatial effect leaves the property unset, or answers "false"
    // (references/roi-tiling-and-render-hints.md section 2).
    const bool declaresNoSpatial = spec.spatialAware ? noSpatial != "true" : noSpatial == "true";
    if (!check(noSpatialRefused ? "descriptor: NoSpatialAwareness refused by this host, the plug-in still described"
                                : "descriptor declares NoSpatialAwareness",
               noSpatialRefused ? noSpatial != "false" : declaresNoSpatial,
               "\"" + noSpatial + "\"")) {
      return failCycle(host);
    }
    const std::vector<float> plainPixels = host.destination();
    stage("thumbnail render");
    const OfxStatus thumbnailStatus = host.renderThumbnail(0.0, window);
    if (!check("kOfxImageEffectActionRender with the 1.5.1 thumbnail hints",
               thumbnailStatus == kOfxStatOK, statusName(thumbnailStatus))) {
      return failCycle(host);
    }
    const std::vector<float> thumbnailPixels = host.destination();
    const bool sameSize = thumbnailPixels.size() == plainPixels.size();
    // The hint asks a spatial effect to leave its neighbourhood out, so a
    // different frame is the answer, not a defect.
    if (spec.spatialAware) {
      skip("thumbnail render produces the same frame as a full render (NOT RUN: --spatial-aware)");
    } else if (!check("thumbnail render produces the same frame as a full render",
                      sameSize && std::equal(plainPixels.begin(), plainPixels.end(), thumbnailPixels.begin()),
                      sameSize ? "the destination changed when the host asked for a thumbnail"
                               : "the destination changed size")) {
      return failCycle(host);
    }
  }

  if (!spec.sequenceParam.empty()) {
    stage("sequence");
    // The same instance, three times: a host renders different frames of one
    // animation, so the parameter is keyed here and the render loop steps the
    // time. The comparison assumes a gain-like parameter, exactly as the --set
    // check above does, and is only reached when a run asks for --sequence.
    const std::string temporal = host.descriptorString(kOfxImageEffectPropTemporalClipAccess);
    if (!check("sequence: descriptor declares no temporal access", temporal != "true",
               "\"" + temporal + "\"")) {
      return failCycle(host);
    }
    const std::vector<double> times{0.0, 1.0, 2.0};
    const std::vector<double> values{1.0, 2.0, 3.0};
    // The value the animation starts from, set the way a host sets it, so the
    // comparison below has a defined answer whether or not the time is read:
    // every frame is the source times 1 for a host that drops it.
    if (!check("sequence: '" + spec.sequenceParam + "' starts at 1",
               host.setParam(spec.sequenceParam, "1"))) {
      return failCycle(host);
    }
    if (!check("sequence: the host keys '" + spec.sequenceParam + "' at 0, 1 and 2",
               host.setParamKeyframes(spec.sequenceParam, times, values))) {
      return failCycle(host);
    }
    std::vector<float> previous;
    for (size_t frame = 0; frame < times.size(); ++frame) {
      const std::string at = " at time " + std::to_string(times[frame]);
      const testkit::FakeHost::FramesNeeded requested =
          host.getFramesNeeded(times[frame], kOfxImageEffectSimpleSourceClipName);
      if (!check("sequence: getFramesNeeded" + at + " answered",
                 requested.status == kOfxStatOK ||
                     requested.status == kOfxStatReplyDefault,
                 statusName(requested.status))) {
        return failCycle(host);
      }
      const bool onlyCurrent = requested.ranges.size() == 1 &&
                               requested.ranges[0].start == times[frame] &&
                               requested.ranges[0].end == times[frame];
      std::string requestedText;
      for (size_t i = 0; i < requested.ranges.size(); ++i) {
        if (i != 0) requestedText += ", ";
        requestedText += std::to_string(requested.ranges[i].start) + ".." +
                          std::to_string(requested.ranges[i].end);
      }
      if (!check("sequence: the temporal-off plug-in asks only for the current frame" + at,
                 onlyCurrent,
                 requestedText.empty() ? "no range" : requestedText)) {
        return failCycle(host);
      }
      const OfxStatus status = host.render(times[frame], window);
      if (!check("sequence: render" + at, status == kOfxStatOK, statusName(status))) {
        return failCycle(host);
      }
      const std::vector<float> pixels = host.destination();
      if (frame > 0) {
        // The check the row is named for: the second frame is not the first.
        const bool same = pixels.size() == previous.size() &&
                          std::equal(pixels.begin(), pixels.end(), previous.begin());
        if (!check("sequence: the frame" + at + " differs from the frame at time " +
                       std::to_string(times[frame - 1]),
                   !same,
                   same ? "the two frames are bit-identical, so the time was not read"
                        : std::string())) {
          return failCycle(host);
        }
      }
      std::string where;
      const double worst =
          pixels.size() == srcRGBA.size()
              ? deviationFromScaledSource(pixels, srcRGBA, values[frame], &where)
              : std::numeric_limits<double>::infinity();
      if (!check("sequence: the frame" + at + " is the source times the gain read at "
                 "that time",
                 worst == 0.0,
                 "max deviation " + std::to_string(worst) +
                     (where.empty() ? std::string() : " at " + where))) {
        return failCycle(host);
      }
      previous = pixels;
    }
    // One read through the parameter suite, before the half-step render: a key
    // at 0.5 must be the interpolation, 1.5, and not a step to the next key.
    double midway = 0.0;
    if (!check("sequence: '" + spec.sequenceParam + "' reads 1.5 at time 0.5",
               host.paramValueAtTime(spec.sequenceParam, 0.5, &midway) && midway == 1.5,
               "read " + std::to_string(midway))) {
      return failCycle(host);
    }
    // Between two keys, so the host is interpolating rather than snapping to the
    // nearest one: at 0.5 the gain is 1.5, and a frame that is the source times
    // 1 would pass a "the frames differ" check and fail this one.
    const OfxStatus halfStatus = host.render(0.5, window);
    if (!check("sequence: render at time 0.5", halfStatus == kOfxStatOK,
               statusName(halfStatus))) {
      return failCycle(host);
    }
    const std::vector<float> between = host.destination();
    std::string betweenWhere;
    const double betweenWorst = between.size() == srcRGBA.size()
                                    ? deviationFromScaledSource(between, srcRGBA, 1.5, &betweenWhere)
                                    : std::numeric_limits<double>::infinity();
    if (!check("sequence: the frame at time 0.5 is the source times 1.5",
               betweenWorst == 0.0,
               "max deviation " + std::to_string(betweenWorst) +
                   (betweenWhere.empty() ? std::string() : " at " + betweenWhere))) {
      return failCycle(host);
    }
  }

  if (spec.temporalNeighbours || spec.temporalFallback) {
    stage("temporal neighbours");
    // A plug-in that reads another frame has to declare it, or the host may
    // legally hand it the frame being rendered and nothing else.
    const std::string access = host.descriptorString(kOfxImageEffectPropTemporalClipAccess);
    if (!check("temporal: descriptor declares temporal clip access", access == "true",
               "\"" + access + "\"")) {
      return failCycle(host);
    }
    // The picture, not the parameter read: the neighbour frame at t-1 and the one
    // at t, so the answer is the source times (1 + t - 0.5). A host that dropped
    // the time made both fetches the same frame, and this is the check that would
    // have passed on a still.
    const std::vector<double> times{1.0, 2.0};
    for (const double time : times) {
      const std::string at = " at time " + std::to_string(time);
      const testkit::FakeHost::FramesNeeded requested =
          host.getFramesNeeded(time, kOfxImageEffectSimpleSourceClipName);
      std::string ranges;
      for (size_t i = 0; i < requested.ranges.size(); ++i) {
        if (i != 0) ranges += ", ";
        ranges += std::to_string(requested.ranges[i].start) + ".." +
                  std::to_string(requested.ranges[i].end);
      }
      // Exact range, including the current render frame (the host fetches it
      // for the active frame): one range, t-1 through t, with no wider span and
      // no extra range.
      const bool asksNeighbour =
          requested.ranges.size() == 1 &&
          std::fabs(requested.ranges[0].start - (time - 1.0)) <= 1e-9 &&
          std::fabs(requested.ranges[0].end - time) <= 1e-9;
      if (!check("temporal: the plug-in asks for exactly frames " +
                     std::to_string(time - 1.0) + " to " + std::to_string(time) + at,
                 asksNeighbour, ranges.empty() ? "no range" : ranges)) {
        return failCycle(host);
      }
      host.clearFetchLog();
      const OfxStatus status = host.render(time, window);
      if (!check("temporal: render" + at, status == kOfxStatOK, statusName(status))) {
        return failCycle(host);
      }
      const std::vector<float> pixels = host.destination();
      std::string where;
      // Fallback: the neighbour fetch was refused, so the picture is the current
      // source frame times (1 + time). Neighbours: the mean of frames t-1 and t.
      const double expected = spec.temporalFallback ? 1.0 + time : 1.0 + time - 0.5;
      const double worst = pixels.size() == srcRGBA.size()
                               ? deviationFromScaledSource(pixels, srcRGBA, expected, &where)
                               : std::numeric_limits<double>::infinity();
      const std::string expectedName = spec.temporalFallback
          ? "the source frame " + std::to_string(time) + " after the refused neighbour"
          : "the mean of source frames " + std::to_string(time - 1.0) +
                " and " + std::to_string(time);
      if (!check("temporal: the frame" + at + " is " + expectedName +
                     " (within 1e-6)",
                 worst <= 1e-6,
                 "max deviation " + std::to_string(worst) +
                     (where.empty() ? std::string() : " at " + where))) {
        return failCycle(host);
      }
      const std::vector<testkit::FakeHost::FetchRecord> fetches = host.fetchLog();
      int refusedNeighbour = 0;
      int acceptedNeighbour = 0;
      int acceptedCurrent = 0;
      for (const testkit::FakeHost::FetchRecord& fetch : fetches) {
        if (fetch.clip != kOfxImageEffectSimpleSourceClipName) continue;
        if (std::fabs(fetch.time - (time - 1.0)) <= 1e-9) {
          if (fetch.refused) ++refusedNeighbour; else ++acceptedNeighbour;
        }
        if (std::fabs(fetch.time - time) <= 1e-9 && !fetch.refused) ++acceptedCurrent;
      }
      if (spec.temporalFallback) {
        if (!check("temporal fallback: the host refused the fetch at " +
                       std::to_string(time - 1.0) + " and served the current frame" + at,
                   refusedNeighbour > 0 && acceptedNeighbour == 0 &&
                       acceptedCurrent > 0,
                   std::to_string(refusedNeighbour) + " refused, " +
                       std::to_string(acceptedNeighbour) + " neighbour accepted, " +
                       std::to_string(acceptedCurrent) + " current accepted")) {
          return failCycle(host);
        }
      } else if (!check("temporal: the source fetches at " + std::to_string(time - 1.0) +
                            " and " + std::to_string(time) + " were served" + at,
                        acceptedNeighbour > 0 && acceptedCurrent > 0 &&
                            refusedNeighbour == 0,
                        std::to_string(acceptedNeighbour) + " neighbour, " +
                            std::to_string(acceptedCurrent) + " current, " +
                            std::to_string(refusedNeighbour) + " refused")) {
        return failCycle(host);
      }
    }
  }

  if (!spec.labelParam.empty()) {
    // Read it after the render: the value is written when the plug-in creates
    // its session, which is the first render. The name carries it verbatim so
    // the suite can assert which provider was chosen without a second channel.
    const std::string value = host.paramValue(spec.labelParam);
    const bool written = host.paramIsSet(spec.labelParam);
    const bool matches = spec.labelExpected.empty() || value == spec.labelExpected;
    if (!check("label parameter '" + spec.labelParam + "' = \"" + flatValue(value) + "\"",
               written && !value.empty() && matches,
               !written ? "the plug-in never wrote it; what is shown is the declared "
                          "default, which is not evidence that anything ran"
                        : value.empty() ? "written, but empty"
                                        : "expected \"" + flatValue(spec.labelExpected) + "\"")) {
      return failCycle(host);
    }
    // Substrings come after the value is known to exist: a run that asks for
    // both gets two named checks instead of one that covers the other.
    for (const auto& want : spec.labelContains) {
      if (!check("label parameter '" + spec.labelParam + "' contains \"" +
                     flatValue(want.second) + "\"",
                 value.find(want.second) != std::string::npos,
                 "the label reads \"" + flatValue(value) + "\"")) {
        return failCycle(host);
      }
    }
  }

  if (spec.hasClipPropChange) {
    // The same clip handle, a different string: how a host says the clip now
    // carries other media. What the plug-in read is visible through the label it
    // writes, so the second render has to be followed by reading it again.
    stage("clip property change");
    const std::string& name = spec.clipPropChangeName;
    const bool set = host.setClipProperty(kOfxImageEffectSimpleSourceClipName, name,
                                          spec.clipPropChangeValue);
    if (!check("clip property '" + name + "' = \"" + flatValue(spec.clipPropChangeValue) + "\"",
               set && host.clipProperty(kOfxImageEffectSimpleSourceClipName, name) ==
                          spec.clipPropChangeValue,
               "the source clip does not carry it")) {
      return failCycle(host);
    }
    const OfxStatus again = host.render(0.0, window);
    if (!check("kOfxImageEffectActionRender after the clip property changed",
               again == kOfxStatOK, statusName(again))) {
      return failCycle(host);
    }
    const std::string seen = host.paramValue(spec.labelParam);
    if (!check("label parameter '" + spec.labelParam + "' follows the clip property",
               seen == spec.clipPropChangeValue,
               "= \"" + flatValue(seen) + "\" (expected \"" +
                   flatValue(spec.clipPropChangeValue) + "\")")) {
      return failCycle(host);
    }
  }

  if (spec.hasMark) {
    stage("mark");
    // Frame coordinates, not buffer coordinates. destination() is the host's
    // own read-back: it always walks frame rows upward from bounds.y1, whatever
    // the pointer handed to the plug-in and the stride sign do. So this check
    // needs no knowledge of the layout - which is the point: a plug-in that
    // addresses only through the pointer puts the mark at the mirrored row when
    // the host says the buffer starts at the frame's top, and a pass-through
    // copy cannot show that because it writes and reads through the same
    // pointer.
    if (!check("mark position inside the frame",
               spec.markX >= 0 && spec.markX < spec.width && spec.markY >= 0 &&
                   spec.markY < spec.height,
               "(" + std::to_string(spec.markX) + "," + std::to_string(spec.markY) +
                   ") is outside " + std::to_string(spec.width) + "x" +
                   std::to_string(spec.height))) {
      return failCycle(host);
    }
    // The row mapping below counts from the frame's origin. An inset destination
    // publishes bounds that no longer start there, so this would read the wrong
    // pixel rather than say so.
    if (!check("mark check needs full-frame destination bounds", spec.dstBoundsInset == 0,
               "--dst-bounds-inset " + std::to_string(spec.dstBoundsInset) +
                   " moves bounds.y1; run the mark check on a full frame")) {
      return failCycle(host);
    }
    // A mark on the mirror line is its own mirror, so neither row decides it.
    if (!check("mark is off the mirror line", 2 * spec.markY != spec.height - 1,
               "row " + std::to_string(spec.markY) + " is its own mirror in a " +
                   std::to_string(spec.height) + "-row frame")) {
      return failCycle(host);
    }
    const std::vector<float> dst = host.destination();
    const size_t pixels = static_cast<size_t>(spec.width) * spec.height;
    if (!check("destination is readable", dst.size() == pixels * 4,
               std::to_string(dst.size()) + " floats")) {
      return failCycle(host);
    }
    auto isMark = [&](int frameY) {
      const float* px = &dst[(static_cast<size_t>(frameY) * spec.width + spec.markX) * 4];
      // Not `near`: <windows.h> pulls minwindef.h, where `near` is a macro that
      // expands to nothing, and MSVC then reads `auto = [...]` (C2513). `far` is
      // the other identifier the SDK defines away.
      auto nearPx = [](float a, float b) { return std::abs(a - b) < 1e-6f; };
      return nearPx(px[0], 0.9375f) && nearPx(px[1], 0.0625f) && nearPx(px[2], 0.5f) &&
             nearPx(px[3], 1.0f);
    };
    const bool atFrame = isMark(spec.markY);
    const bool atMirror = isMark(spec.height - 1 - spec.markY);
    if (!check("overlay mark at (" + std::to_string(spec.markX) + "," +
                   std::to_string(spec.markY) + ")",
               atFrame && !atMirror,
               atMirror ? "the mark is at the mirrored row: the rasteriser assumed the "
                          "pointer's first row is the frame's top"
                        : "no mark above the noise at that position or its mirror")) {
      return failCycle(host);
    }
  }

  if (!spec.goldenFile.empty()) {
    stage("compare golden");
    const size_t pixels = static_cast<size_t>(spec.width) * spec.height;
    // Which reference, and with which bound: both are decisions the run makes
    // for the log, not a global setting it inherits.
    const Reference reference = resolveReference(spec.goldenFile, spec.fuzzName,
                                                 spec.goldenToleranceSet, spec.goldenTolerance);
    if (!check("read tolerance sidecar for " + reference.path, reference.error.empty(),
               reference.error)) {
      return failCycle(host);
    }
    if (reference.path == spec.goldenFile) {
      std::printf("  reference: %s (generic: no %s-%s%s beside it)\n", reference.path.c_str(),
                  stripExtension(spec.goldenFile).c_str(), platformTag(),
                  extensionOf(spec.goldenFile).c_str());
    } else {
      std::printf("  reference: %s (the %s variant, preferred over %s)\n", reference.path.c_str(),
                  reference.variant.c_str(), spec.goldenFile.c_str());
    }
    if (reference.tolerance == 0.0) {
      std::printf("  tolerance: 0 (exact)\n");
    } else {
      std::printf("  tolerance: %g (from %s)\n", reference.tolerance,
                  reference.toleranceSource.c_str());
    }
    std::vector<float> golden;
    if (!check("read golden " + reference.path, readFloats(reference.path, &golden, 0),
               "expected " + std::to_string(pixels * 3) + " floats")) {
      return failCycle(host);
    }
    const std::vector<float> dst = host.destination();
    if (!check("destination is readable", dst.size() == pixels * 4,
               std::to_string(dst.size()) + " floats")) {
      return failCycle(host);
    }
    const GoldenVerdict verdict =
        compareGolden(dst, golden, spec.width, spec.height, reference.tolerance);
    g_metrics.push_back({reference.path, verdict.metrics});
    if (!spec.metricsOnly) {
      const std::string what =
          reference.tolerance == 0.0
              ? std::string("render matches the golden")
              : "render matches the golden within " + std::to_string(reference.tolerance);
      if (!check(what, verdict.pass, verdict.text())) {
        return failCycle(host);
      }
    }
    // The metric bounds: a written threshold per fixture, checked on the same
    // bytes the pixel bound just compared. An invalid measurement fails rather
    // than passing by silence.
    if (spec.psnrMinSet) {
      const bool ok = verdict.metrics.valid && verdict.metrics.psnr >= spec.psnrMin;
      if (!check("golden psnr " + metricNumber(verdict.metrics.psnr) + " >= " +
                     metricNumber(spec.psnrMin) + " dB",
                 ok, verdict.metrics.text())) {
        return failCycle(host);
      }
    }
    if (spec.ssimMinSet) {
      const bool ok = verdict.metrics.valid && verdict.metrics.ssim >= spec.ssimMin;
      if (!check("golden ssim " + metricNumber(verdict.metrics.ssim) + " >= " +
                     metricNumber(spec.ssimMin),
                 ok, verdict.metrics.text())) {
        return failCycle(host);
      }
    }
  }

  if (!spec.maskSpec.empty()) {
    stage("mask");
    // references/generators.md §2. The clip is the plug-in's own third clip, the
    // image is the host's, and the frame has to follow the mask: inside its
    // bounds the alpha is the mask value read through the mask's own pitch and
    // alpha channel, outside them it is 0.
    const bool rgba = spec.maskSpec == "rgba";
    const OfxRectI mb = host.maskBounds();
    if (!check("mask: the host handed over a mask image",
               host.hasMaskImage() && mb.x2 > mb.x1 && mb.y2 > mb.y1,
               "no mask image on the mask clip")) {
      return failCycle(host);
    }
    if (!check("mask: the image declares " + spec.maskSpec + " components",
               host.maskComponents() ==
                   (rgba ? kOfxImageComponentRGBA : kOfxImageComponentAlpha),
               "\"" + host.maskComponents() + "\"")) {
      return failCycle(host);
    }
    // The rule the document states: never step a mask with the output's pitch.
    // The stub pads every image, so the two strides differ; if that ever stops
    // being true the case proves nothing and says so here.
    if (!check("mask: the mask's row pitch is not the output's",
               host.maskRowBytes() != host.destinationRowBytes(),
               std::to_string(host.maskRowBytes()) + " bytes a row against the output's " +
                   std::to_string(host.destinationRowBytes()))) {
      return failCycle(host);
    }
    const std::vector<float> dst = host.destination();
    const size_t pixels = static_cast<size_t>(spec.width) * spec.height;
    if (!check("mask: destination is readable", dst.size() == pixels * 4,
               std::to_string(dst.size()) + " floats")) {
      return failCycle(host);
    }
    double insideWorst = 0.0, outsideWorst = 0.0;
    double insideColourWorst = 0.0, outsideColourWorst = 0.0;
    std::string insideWhere, outsideWhere, insideColourWhere, outsideColourWhere;
    long long insideCount = 0, outsideCount = 0, markerHits = 0;
    const bool haveBaseline = beforeRefusedMask.size() == pixels * 4;
    // The composition rule is alpha_dst = alpha_src * mask, so the comparison
    // needs the unmasked frame's own alpha and not the assumption that it is 1.
    // That assumption is asserted as its own check below, and it names the
    // baseline: a plug-in that legitimately writes a different alpha used to
    // fail a check whose message pointed at the mask.
    double baselineAlphaWorst = 0.0;
    size_t baselineAlphaPixel = 0;
    for (int y = 0; y < spec.height; ++y) {
      for (int x = 0; x < spec.width; ++x) {
        const size_t base = (static_cast<size_t>(y) * spec.width + x) * 4;
        const float got = dst[base + 3];
        const float want = host.maskValueAt(x, y);
        const bool outside = want < 0.0f;
        const double factor = outside ? 0.0 : static_cast<double>(want);
        if (haveBaseline) {
          const double off =
              std::abs(static_cast<double>(beforeRefusedMask[base + 3]) - 1.0);
          if (off > baselineAlphaWorst) {
            baselineAlphaWorst = off;
            baselineAlphaPixel = base / 4;
          }
        }
        const double expectedAlpha =
            haveBaseline ? static_cast<double>(beforeRefusedMask[base + 3]) * factor : factor;
        if (outside) {
          ++outsideCount;
        } else {
          ++insideCount;
        }
        const double diff = std::abs(static_cast<double>(got) - expectedAlpha);
        if (diff > (outside ? outsideWorst : insideWorst)) {
          const std::string at = "pixel (" + std::to_string(x) + "," + std::to_string(y) + ")";
          if (outside) {
            outsideWorst = diff;
            outsideWhere = at;
          } else {
            insideWorst = diff;
            insideWhere = at;
          }
        }
        // references/generators.md §2: the frame is premultiplied, so the colour
        // follows the mask and not only the alpha. A plug-in that scales alpha
        // alone passes the alpha check and fails here.
        if (haveBaseline) {
          double colour = 0.0;
          for (int c = 0; c < 3; ++c) {
            colour = std::max(colour,
                              std::abs(static_cast<double>(dst[base + c]) -
                                       static_cast<double>(beforeRefusedMask[base + c]) * factor));
          }
          if (colour > (outside ? outsideColourWorst : insideColourWorst)) {
            const std::string at =
                "pixel (" + std::to_string(x) + "," + std::to_string(y) + ")";
            if (outside) {
              outsideColourWorst = colour;
              outsideColourWhere = at;
            } else {
              insideColourWorst = colour;
              insideColourWhere = at;
            }
          }
        }
        // A plug-in that reads an RGBA mask's first channel instead of its alpha
        // composes the 0.125 marker wherever the mask is not 0.125 itself.
        if (rgba && std::abs(want - 0.125f) > 1e-6f && std::abs(got - 0.125f) < 1e-6f) {
          ++markerHits;
        }
      }
    }
    if (haveBaseline &&
        !check("mask: the unmasked frame's alpha is 1, which this stage assumes",
               baselineAlphaWorst <= 1e-6,
               "the baseline wrote an alpha away from 1: worst deviation " +
                   std::to_string(baselineAlphaWorst) + " at pixel " +
                   std::to_string(baselineAlphaPixel))) {
      return failCycle(host);
    }
    if (!check("mask: the composed alpha inside the mask's bounds is the unmasked "
               "frame's alpha times the mask",
               insideCount > 0 && insideWorst <= 1e-6,
               std::to_string(insideCount) + " pixels, max deviation " +
                   std::to_string(insideWorst) + (insideWhere.empty() ? "" : " at " + insideWhere))) {
      return failCycle(host);
    }
    if (!haveBaseline) {
      if (!check("mask: a frame without the mask was rendered for the colour comparison",
                 false, "no baseline: the colour rule cannot be checked here")) {
        return failCycle(host);
      }
    } else if (!check("mask: the colour inside the mask's bounds is the unmasked frame "
                       "scaled by it",
                       insideCount > 0 && insideColourWorst <= 1e-6,
                       std::to_string(insideCount) + " pixels, max deviation " +
                           std::to_string(insideColourWorst) +
                           (insideColourWhere.empty() ? "" : " at " + insideColourWhere))) {
      return failCycle(host);
    }
    if (spec.maskInset > 0) {
      if (haveBaseline &&
          !check("mask: outside its bounds the colour is 0 too",
                 outsideCount > 0 && outsideColourWorst == 0.0,
                 std::to_string(outsideCount) + " pixels, worst " +
                     std::to_string(outsideColourWorst) +
                     (outsideColourWhere.empty() ? "" : " at " + outsideColourWhere))) {
        return failCycle(host);
      }
      if (!check("mask: outside its bounds the mask reads 0",
                 outsideCount > 0 && outsideWorst == 0.0,
                 std::to_string(outsideCount) + " pixels, worst " +
                     std::to_string(outsideWorst) +
                     (outsideWhere.empty() ? "" : " at " + outsideWhere))) {
        return failCycle(host);
      }
    } else {
      skip("mask: outside its bounds (--mask-inset 0: every frame pixel is a mask pixel)");
    }
    if (rgba) {
      if (!check("mask: the alpha channel was read, not the first colour channel",
                 markerHits == 0,
                 std::to_string(markerHits) + " pixels carry the 0.125 marker as their alpha")) {
        return failCycle(host);
      }
    } else {
      skip("mask: channel selection (an Alpha mask has one channel)");
    }
  }

  if (!spec.sets.empty() && spec.goldenFile.empty() && !spec.setStatusOnly) {
    stage("compare parameter");
    // The parameter change must have had an effect: exactly one gain-like scale
    // is assumed by calling this test with a single numeric override. For any
    // other parameter pass --set-status-only, which asserts the status and the
    // accepted write but skips this comparison.
    const std::vector<float> dst = host.destination();
    if (!check("destination is readable", dst.size() == srcRGBA.size(),
               std::to_string(dst.size()) + " floats")) {
      return failCycle(host);
    }
    const double scale = std::atof(spec.sets.front().second.c_str());
    double worst = 0.0;
    std::string where;
    bool alphaPreserved = true;
    for (size_t i = 0; i < dst.size(); i += 4) {
      for (int c = 0; c < 3; ++c) {
        const double diff = std::abs(static_cast<double>(dst[i + c]) -
                                     static_cast<double>(srcRGBA[i + c]) * scale);
        if (diff > worst) {
          worst = diff;
          where = "pixel " + std::to_string(i / 4) + " channel " + std::to_string(c);
        }
      }
      if (dst[i + 3] != srcRGBA[i + 3]) alphaPreserved = false;
    }
    // The assumption is part of the failure: without it, this reads as "the
    // plug-in ignored the parameter" and sends the reader into the plug-in.
    if (!check("render applied the parameter value", worst == 0.0,
               "max deviation " + std::to_string(worst) + " at " + where +
                   " (--set is read as a gain, dst == src * atof(value); pass "
                   "--set-status-only to check only that the write was accepted)")) {
      return failCycle(host);
    }
    // The assumption is stated in the failure too, because it is a decision and
    // not a detail: a gain is a colour operation, so it scales RGB and copies
    // alpha (references/colour-and-alpha.md section 2). A plug-in with its own
    // alpha parameter is the one that may change coverage, and it declares that
    // parameter rather than folding it into the gain.
    if (!check("alpha is unchanged", alphaPreserved,
               "--set gain=... is read as an RGB-only scale; a plug-in whose gain "
               "also multiplies alpha (templates/minimal-ofx does) is expected "
               "to fail here - run it with --set-status-only")) {
      return failCycle(host);
    }
  }

  if (!runMultiInstance(spec, host, safety, srcRGBA)) return failCycle(host);

  if (spec.byteDstRejected) {
    stage("byte destination");
    host.setDestinationByteImage(true);
    const OfxStatus st = host.render(0.0, window);
    host.setDestinationByteImage(false);
    if (!check("render rejects a byte image", st == kOfxStatErrUnsupported, statusName(st))) {
      return failCycle(host);
    }
  }

  for (const testkit::ImageDepth depth : spec.depths) {
    const std::string name = testkit::imageDepthName(depth);
    const std::string label = depth == testkit::ImageDepth::Half     ? "RGBA16F"
                              : depth == testkit::ImageDepth::Byte ? "RGBA8"
                                                                   : "RGBA32F";
    stage(("render at " + name).c_str());
    const std::string depthProp = depth == testkit::ImageDepth::Half     ? kOfxBitDepthHalf
                                 : depth == testkit::ImageDepth::Byte ? kOfxBitDepthByte
                                                                     : kOfxBitDepthFloat;
    bool declaredDepth = false;
    std::string declaredList;
    for (int i = 0; i < 8; ++i) {
      const std::string value = host.descriptorString(kOfxImageEffectPropSupportedPixelDepths, i);
      if (value.empty()) break;
      declaredList += (declaredList.empty() ? "" : ", ") + value;
      declaredDepth = declaredDepth || value == depthProp;
    }
    if (!check("descriptor declares " + label, declaredDepth,
               "declared: " + (declaredList.empty() ? "<none>" : declaredList))) {
      return failCycle(host);
    }
    host.setImageDepth(depth);
    // Code values across the whole range, so a quantisation or a clamp error is
    // a mismatch rather than one lonely pixel.
    std::vector<float> seeded(static_cast<size_t>(spec.width) * spec.height * 4, 0.0f);
    for (int y = 0; y < spec.height; ++y) {
      for (int x = 0; x < spec.width; ++x) {
        // A half image can carry fractions and this one does, so a conversion bug
        // in the plug-in shows up as a mismatch rather than as an exact integer
        // that every bit pattern would survive. A byte image carries code values,
        // so the same frame would quantise to 0..3 and prove nothing; it gets
        // integers across the whole range instead.
        const int span = depth == testkit::ImageDepth::Half ? 4096 : 256;
        const float unit = depth == testkit::ImageDepth::Half ? 1.0f / 64.0f : 1.0f;
        float* px = &seeded[(static_cast<size_t>(y) * spec.width + x) * 4];
        px[0] = static_cast<float>((x * 37 + y * 11) % span) * unit;
        px[1] = static_cast<float>((x * 11 + y * 53) % span) * unit;
        px[2] = static_cast<float>((x * 71 + y * 17) % span) * unit;
        px[3] = depth == testkit::ImageDepth::Half ? 1.0f : 255.0f;
      }
    }
    host.setSourcePixels(seeded, spec.width, spec.height);
    // Re-apply the run's settings: an earlier stage (the concurrency one, which
    // gives each instance its own value) may have left another number on this
    // instance, and this check compares against the settings the run declared.
    for (const auto& set : spec.sets) {
      if (!check("set " + set.first + " for the " + name + " pass",
                 host.setParam(set.first, set.second))) {
        return failCycle(host);
      }
    }
    // What the host actually handed over: the frame after the depth conversion.
    const std::vector<float> handed = host.sourcePixels();
    const OfxStatus depthStatus = host.render(0.0, window);
    const std::vector<float> produced = host.destination();
    host.setImageDepth(testkit::ImageDepth::Float);
    if (!check("render accepts an " + label + " image", depthStatus == kOfxStatOK,
               statusName(depthStatus))) {
      return failCycle(host);
    }
    double gainRGB = 1.0;
    double gainAlpha = 1.0;
    for (const auto& set : spec.sets) {
      if (set.first == "gain") {
        gainRGB = std::atof(set.second.c_str());
      } else if (set.first == "gainAlpha") {
        gainAlpha = std::atof(set.second.c_str());
      }
    }
    if (!check("destination is readable at " + name,
               produced.size() == seeded.size() && handed.size() == seeded.size(),
               std::to_string(produced.size()) + " floats")) {
      return failCycle(host);
    }
    double worst = 0.0;
    int wrong = 0;
    std::string where;
    for (size_t i = 0; i + 3 < produced.size(); i += 4) {
      for (int c = 0; c < 4; ++c) {
        const double expected = testkit::quantiseToDepth(
            handed[i + c] * static_cast<float>(c == 3 ? gainAlpha : gainRGB), depth);
        const double diff = std::abs(static_cast<double>(produced[i + c]) - expected);
        if (diff != 0.0) ++wrong;
        if (diff > worst) {
          worst = diff;
          where = "pixel (" + std::to_string((i / 4) % spec.width) + "," +
                  std::to_string((i / 4) / spec.width) + ") channel " + std::to_string(c) +
                  " (" + std::to_string(produced[i + c]) + " vs " +
                  std::to_string(expected) + ")";
        }
      }
    }
    if (wrong != 0) {
      where += ", " + std::to_string(wrong) + " components differ";
    }
    if (!check("the " + label + " frame is the source times the gain at that depth",
               worst == 0.0,
               "max deviation " + std::to_string(worst) + " at " + where)) {
      return failCycle(host);
    }
  }

  if (spec.roiExpand >= 0) {
    stage("roi region");
    // A plug-in that reports a source region smaller than it reads loses the
    // pixels its edge tiles needed, and the host cannot notice: the frame still
    // renders, only its border is computed from padding. Ask with a region
    // inside the frame, where the growth is visible, and then at the frame
    // border, where the answer has to be clamped.
    const OfxRectD frame{0.0, 0.0, static_cast<double>(host.imageWidth()),
                         static_cast<double>(host.imageHeight())};
    const double margin = 8.0;
    const OfxRectD inside{window.x1 + margin, window.y1 + margin, window.x2 - margin,
                          window.y2 - margin};
    OfxRectD answered{};
    OfxStatus roiStatus = host.getRegionsOfInterest(0.0, inside, &answered);
    if (!check("getRegionsOfInterest answers for the source clip",
               roiStatus == kOfxStatOK, statusName(roiStatus))) {
      return failCycle(host);
    }
    const OfxRectD expected{std::max(inside.x1 - spec.roiExpand, frame.x1),
                            std::max(inside.y1 - spec.roiExpand, frame.y1),
                            std::min(inside.x2 + spec.roiExpand, frame.x2),
                            std::min(inside.y2 + spec.roiExpand, frame.y2)};
    if (!check("source RoI is the requested region grown by its halo",
               sameRect(answered, expected),
               rectText(answered) + " expected " + rectText(expected))) {
      return failCycle(host);
    }
    roiStatus = host.getRegionsOfInterest(0.0, frame, &answered);
    if (!check("getRegionsOfInterest answers at the source bounds",
               roiStatus == kOfxStatOK, statusName(roiStatus))) {
      return failCycle(host);
    }
    if (!check("source RoI is clamped to the source bounds", sameRect(answered, frame),
               rectText(answered) + " expected " + rectText(frame))) {
      return failCycle(host);
    }
  }

  if (spec.roiContext) {
    stage("roi context");
    // GetRegionsOfInterest is a promise about pixels, not about a rectangle. Ask
    // for a window inset inside the frame and compare it with the whole-frame
    // render: the pixels there must agree, because the plug-in said which
    // neighbours it reads and the host handed them over. Then repeat the render
    // against a host that ignores the declaration and supplies only the window -
    // the same pixels must now disagree, or the declared region was never used
    // and the checks would pass for the wrong reason. "Agree" is bit-equality by
    // default and a bound when --roi-context-tolerance is given, for a render
    // that feathers overlapping tiles and so reaches the same neighbourhood
    // through a different rounding.
    //
    // A tolerance of 0 *is* the exact check, so both modes are one measurement
    // with two names: sameEnough() is the only place the bound is interpreted,
    // and a bound of 0 asks for bit-equality.
    const int margin = 3;
    const OfxRectI inner{window.x1 + margin, window.y1 + margin, window.x2 - margin,
                        window.y2 - margin};
    const double tolerance = spec.roiContextTolerance;
    const bool exact = tolerance == 0.0;
    const auto sameEnough = [exact, tolerance](const Deviation& d) {
      return exact ? d.identical : d.worst <= tolerance;
    };
    const auto deviationText = [exact, tolerance](const Deviation& d) {
      if (d.identical) return std::string("no difference inside the window");
      return "max deviation " + std::to_string(d.worst) + " at " + d.where +
             (exact ? std::string(", which the exact check does not allow")
                    : " (tolerance " + std::to_string(tolerance) + ")");
    };
    OfxStatus st = host.render(0.0, window);
    if (!check("roi context: whole-frame render", st == kOfxStatOK, statusName(st))) {
      return failCycle(host);
    }
    const std::vector<float> whole = host.destination();
    if (!check("roi context: destination is readable",
               whole.size() == static_cast<size_t>(spec.width) * spec.height * 4,
               std::to_string(whole.size()) + " floats")) {
      return failCycle(host);
    }
    st = host.render(0.0, inner);
    if (!check("roi context: render of an inset window", st == kOfxStatOK, statusName(st))) {
      return failCycle(host);
    }
    const std::vector<float> withContext = host.destination();
    const Deviation within = maxRectDifference(whole, withContext, spec.width, inner);
    if (!check(exact ? "roi context: the inset window matches the whole frame bit for bit"
                     : "roi context: the inset window stays within the tolerance of the whole frame",
               sameEnough(within), deviationText(within))) {
      return failCycle(host);
    }
    // The second half is a property of a local effect: it asks whether the
    // plug-in read anything outside the window. An effect that declares no
    // context - it answers GetRegionsOfInterest with the region it was asked
    // about - legitimately produces the same picture twice, and failing it would
    // report "nothing outside it was read" about a plug-in that never claimed to
    // read outside. Skip that half when the plug-in says exactly that. A plug-in
    // that leaves the action at ReplyDefault is still checked: "no answer" is not
    // "no context".
    const OfxRectD requested{static_cast<double>(inner.x1), static_cast<double>(inner.y1),
                             static_cast<double>(inner.x2), static_cast<double>(inner.y2)};
    OfxRectD declared{};
    const bool declaresNoContext =
        host.getRegionsOfInterest(0.0, requested, &declared) == kOfxStatOK &&
        declared.x1 == requested.x1 && declared.y1 == requested.y1 &&
        declared.x2 == requested.x2 && declared.y2 == requested.y2;
    if (declaresNoContext) {
      skip("roi context: second half skipped - the plug-in declares no context region "
           "(it answers with the region it was asked about)");
    } else {
      host.setSourceCroppedToWindow(true);
      st = host.render(0.0, inner);
      // Reset before reading back: the cropped image is freed with the mode.
      const std::vector<float> withoutContext = host.destination();
      host.setSourceCroppedToWindow(false);
      if (!check("roi context: render of the same window without a context region",
                 st == kOfxStatOK, statusName(st))) {
        return failCycle(host);
      }
      const Deviation outside = maxRectDifference(whole, withoutContext, spec.width, inner);
      if (!check(exact
                     ? "roi context: without a context region the same window differs"
                     : "roi context: without a context region the same window leaves the tolerance",
                 !sameEnough(outside),
                 outside.identical
                     ? std::string("the window is bit-identical to the whole frame, so nothing "
                                   "outside it was read")
                     : "max deviation " + std::to_string(outside.worst) + " at " +
                           outside.where + ", inside the tolerance " +
                           std::to_string(tolerance) + ", so nothing outside the window was read")) {
        return failCycle(host);
      }
    }
  }

  if (spec.srcBoundsInset > 0) {
    // A host may hand a render window the source RoD does not cover (a crop, a
    // transition, wrong bounds). Image::getPixelAddress() returns nullptr for
    // those coordinates, so the plug-in has to refuse the window once instead of
    // dereferencing a null row per pixel.
    // A baseline frame through the valid window. The byte-destination option
    // above drops the destination image, so an older render cannot be relied on
    // to have left pixels behind; setSourceBoundsInset() leaves this one in
    // place, which makes it the reference for "nothing was written".
    const OfxStatus baseline = host.render(0.0, window);
    if (!check("baseline render before the rejected window", baseline == kOfxStatOK,
               statusName(baseline))) {
      return failCycle(host);
    }
    const std::vector<float> before = host.destination();
    host.setSourceBoundsInset(spec.srcBoundsInset);
    const OfxStatus st = host.render(0.0, window);
    host.setSourceBoundsInset(0);
    if (!check("render rejects a window outside the source bounds",
               st == kOfxStatErrValue, statusName(st))) {
      return failCycle(host);
    }
    const std::vector<float> after = host.destination();
    if (!checkDestinationUnchanged(before, after)) return failCycle(host);
  }

  if (spec.dstBoundsInset > 0) {
    // The write-side mirror of the check above. A host may publish a
    // destination whose region of definition is smaller than the window it asks
    // for (a proxy, a crop, wrong bounds); addressing the destination through
    // data + (window - bounds) then writes outside the pixels the host handed
    // over, and nothing in the host reports that afterwards.
    host.setDestinationBoundsInset(spec.dstBoundsInset);
    // A valid render inside the inset bounds first: it leaves a filled frame in
    // the destination, so "unchanged" compares against real pixels and not
    // against the zero-initialised buffer.
    const int n = spec.dstBoundsInset;
    const OfxRectI inner{window.x1 + n, window.y1 + n, window.x2 - n, window.y2 - n};
    const OfxStatus baseline = host.render(0.0, inner);
    if (!check("baseline render inside the destination bounds", baseline == kOfxStatOK,
               statusName(baseline))) {
      return failCycle(host);
    }
    const std::vector<float> before = host.destinationBuffer();
    const OfxStatus st = host.render(0.0, window);
    // Read back before resetting the inset: the reset frees the image.
    const std::vector<float> after = host.destinationBuffer();
    host.setDestinationBoundsInset(0);
    if (!check("render rejects a window outside the destination bounds",
               st == kOfxStatErrValue, statusName(st))) {
      return failCycle(host);
    }
    if (!checkDestinationUnchanged(before, after)) return failCycle(host);
  }

  if (!spec.progressLabel.empty()) {
    if (!runProgressScenario(spec, host, window, progressFrame, progressUpdates)) {
      return failCycle(host);
    }
  }

  const OfxStatus destroyStatus = host.destroyInstance();
  if (!check("kOfxActionDestroyInstance", destroyStatus == kOfxStatOK, statusName(destroyStatus))) {
    return failCycle(host);
  }
  // The unload is where a runtime-owned static bites: a destructor that calls
  // into a half-unmapped module hangs here with the last check already green.
  stage("unload");
  const OfxStatus unloadStatus = host.unload();
  if (!check("kOfxActionUnload", unloadStatus == kOfxStatOK, statusName(unloadStatus))) {
    return failCycle(host);
  }
  ok("unload cycle completed");
  return true;
}

std::string skipHint() {
  return "skips are named above; --concurrency-threads 0 and no "
         "$MCOFX_RENDER_LOG record are the usual reasons";
}

void printSummary() {
  std::printf("contract_test: %d checks, %d skipped, %d failed", g_checks, g_skips,
              g_failed);
  if (g_skips > 0) std::printf(" (%s)", skipHint().c_str());
  std::printf("\n");
}

int runContextSelftest() {
  int failures = 0;
  const auto expect = [&](const std::string& what, bool condition,
                          const std::string& detail) {
    if (!check("self-test: " + what, condition, detail)) ++failures;
  };
  std::string out;
  expect("short 'filter' maps to the OFX context",
         normalizeContext("filter", &out) && out == kOfxImageEffectContextFilter, out);
  expect("short 'generator' maps to the OFX context",
         normalizeContext("generator", &out) && out == kOfxImageEffectContextGenerator, out);
  expect("case-insensitive short 'General' maps to the OFX context",
         normalizeContext("General", &out) && out == kOfxImageEffectContextGeneral, out);
  expect("the full OFX context name is accepted unchanged",
         normalizeContext(kOfxImageEffectContextRetimer, &out) &&
             out == kOfxImageEffectContextRetimer, out);
  expect("an unknown context is refused before loading a plug-in",
         !normalizeContext("nonsense", &out), out);
  const std::string hint = skipHint();
  expect("the skip hint names --concurrency-threads 0 and the missing render record",
         hint.find("--concurrency-threads 0") != std::string::npos &&
             hint.find("$MCOFX_RENDER_LOG") != std::string::npos,
         hint);
  std::printf("contract_test: %d checks, %d skipped, %d failed\n", g_checks, g_skips, g_failed);
  return failures == 0 ? 0 : 1;
}

} // namespace

int main(int argc, char** argv) {
  // Unbuffered, because a run that dies inside a plug-in's GPU path takes its
  // buffered stdout with it and leaves a log ending at the last stage line - the
  // checks it printed are gone, which is exactly the run worth reading. Measured
  // on the CUDA handover work below: the crash produced two lines of output.
  std::setvbuf(stdout, nullptr, _IONBF, 0);
  Spec spec;
  // The comparator's self-test needs no plug-in and no host: it is a mode of its
  // own, so a broken comparator can be shown failing without a render in the way.
  for (int i = 1; i < argc; ++i) {
    if (std::string(argv[i]) == "--selftest-compare") {
      const std::string directory = (i + 1 < argc) ? argv[i + 1] : std::string();
      return runCompareSelftest(directory);
    }
    // The truth table of the render record's assertion (references/performance-model.md §7 and
    // references/cuda-streams-and-memory.md §4): a parser and a set of conditions have to refuse a record that
    // describes another render, not only accept the one a run produced.
    if (std::string(argv[i]) == "--selftest-render-log") {
      return runRenderLogSelftest();
    }
    if (std::string(argv[i]) == "--selftest-context") {
      return runContextSelftest();
    }
  }
  if (argc < 2) {
    std::fprintf(stderr,
                 "usage: contract_test <plugin.ofx> --id <identifier> [--param name:type]...\n"
                 "       [--clip name]... [--set name=value]...\n"
                 "       [--context filter|generator|general|transition|paint|retimer|\n"
                 "                  OfxImageEffectContext<Name>]\n"
                 "       [--identity] [--non-identity] [--not-identity-after-set]\n"
                 "       [--byte-dst-rejected] [--plugin-index N]\n"
                 "       [--render-status ok|GPUOutOfMemory|GPURenderFailed|ErrUnsupported|\n"
                 "                      ErrUnknown|ReplyDefault]\n"
                 "       [--depth float|half|byte]...\n"
                 "       [--negative-pitch] [--image-origin top|bottom] [--mark X,Y] [--set-status-only]\n"
                 "       [--progress LABEL] (one bar per slow render, host abort,\n"
                 "        Cancel, retry and a failed progressStart through the fake host)\n"
                 "       [--src file --golden file --size WxH] [--src-bounds-inset N]\n"
                 "       [--mask alpha|rgba|rgb] [--mask-inset N] (a mask clip: its\n"
                 "        own components, its own pitch, its bounds inset by N pixels;\n"
                 "        rgb is an unsupported mask the plug-in must refuse)\n"
                 "       [--dst-bounds-inset N] [--roi-expand N] [--roi-context]\n"
                 "       [--roi-context-tolerance T] (tiled render: bound, not bit-equality)\n"
                 "       [--golden-tolerance T] (a bound instead of bit-equality, for a\n"
                 "        golden rendered by another provider; overrides --fuzz)\n"
                 "       [--metrics-only] [--psnr-min D] [--ssim-min D] (a written\n"
                 "        metric bound per fixture, on the same bytes the pixel bound\n"
                 "        compares) [--json FILE] (the machine-readable result)\n"
                 "       [--frame-out FILE] (write the rendered frame as a .frame\n"
                 "        file, little-endian float32 RGBA, for check-parity.py)\n"
                 "       [--fuzz NAME] (the bound comes from <name>.<NAME>.fuzz beside\n"
                 "        the reference; the reference itself resolves to\n"
                 "        <name>-<platform>.<ext> first, then <name>.<ext>)\n"
                 "       [--selftest-compare [DIR]] (run the comparator's truth table\n"
                 "        instead of a plug-in; DIR is where the lookup cases are\n"
                 "        written)\n"
                 "       [--selftest-render-log] (run the render record's truth table,\n"
                 "        no plug-in or host needed)\n"
                 "       [--selftest-context] (run the context-name and skip-hint\n"
                 "        truth table, no plug-in or host needed)\n"

                 "       [--label-param NAME[=VALUE]] (a string the plug-in sets itself)\n"
                 "       [--cuda] [--cuda-stream] (device pointers from this host)\n"
                 "       [--label-contains NAME=TEXT] (repeatable: that parameter has to\n"
                 "        contain TEXT, for a label whose text is evidence)\n"
                 "       [--clip-prop NAME=VALUE] [--clip-prop-change NAME=VALUE]\n"
                 "       [--sequence NAME] (key a gain-like parameter at 0/1/2 and render each time)\n"
                 "       [--temporal-neighbours] (the source is a sequence: frame t is the\n"
                 "        base frame times 1+t, and each render must be the mean of\n"
                 "        frames t-1 and t; fetch times are checked in the fetch log)\n"
                 "       [--temporal-fallback] (the host refuses fetchImage for times\n"
                 "        other than the current frame; the render must use the\n"
                 "        current frame and the fetch log must show the refusal)\n"
                 "       [--refuse-other-times] (refuse fetchImage for non-current\n"
                 "        times without a temporal plan)\n"
                 "       [--source-frame-range FIRST:LAST] (publish the source clip's\n"
                 "        frame range for a clip-start or fractional-range test)\n"
                 "       [--project-size WxH|source|timeline] [--project-par D]\n"
                 "        (project resolution reported before createInstance; the\n"
                 "        default/source uses the image size, WxH is a timeline size)\n"
                 "         (string properties on the source clip; the change is written\n"
                 "          after the first render and rendered again, so a plug-in\n"
                 "          that caches on the clip handle has to re-read)\n"
                 "       [--concurrency-param name] [--concurrency-threads N]\n"
                 "       [--host-profile nuke|resolve|natron] (tiles + multi-resolution;\n"
                 "        neither; or tiles as a background renderer)\n"
                 "       [--spatial-aware] (a neighbourhood effect: NoSpatialAwareness\n"
                 "        unset or \"false\")\n"
                 "       [--reject-property NAME]... (this host answers a write of that\n"
                 "        property with kOfxStatErrUnknown, the way Resolve 21.2.0.5\n"
                 "        answers kOfxImageEffectPropCPURenderSupported; both the kOfx\n"
                 "        and the Ofx spelling are accepted)\n"
                 "       [--concurrency-iterations N] (threads=0 skips the checks)\n"
                 "\n"
                 "--set without --set-status-only assumes the parameter scales RGB by\n"
                 "atof(value) and leaves alpha alone; use --set-status-only for any\n"
                 "other parameter.\n");
    return 2;
  }
  spec.path = argv[1];
  // Say which properties this host will refuse: a strict-host run whose list
  // was typo'd would otherwise be a normal run that proves nothing.
  for (int i = 2; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&](const char* what) -> std::string {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "error: %s needs a value\n", what);
        std::exit(2);
      }
      return argv[++i];
    };
    if (a == "--id") {
      spec.id = next("--id");
    } else if (a == "--api") {
      spec.api = next("--api");
    } else if (a == "--api-version") {
      spec.apiVersion = std::atoi(next("--api-version").c_str());
    } else if (a == "--version") {
      const std::string v = next("--version");
      const size_t dot = v.find('.');
      spec.versionMajor = std::atoi(v.substr(0, dot).c_str());
      spec.versionMinor = dot == std::string::npos ? 0 : std::atoi(v.substr(dot + 1).c_str());
    } else if (a == "--context") {
      const std::string v = next("--context");
      if (!normalizeContext(v, &spec.context)) {
        std::fprintf(stderr,
                     "error: --context '%s' is not a context; use a short name "
                     "(filter, generator, general, transition, paint, retimer) or "
                     "OfxImageEffectContext<Name>\n", v.c_str());
        return 2;
      }
    } else if (a == "--reject-property") {
      spec.rejectedProperties.push_back(next("--reject-property"));
    } else if (a == "--spatial-aware") {
      spec.spatialAware = true;
    } else if (a == "--host-profile") {
      const std::string v = next("--host-profile");
      if (v == "nuke" || v == "tiles") {
        spec.profile = testkit::HostProfile::Nuke;
      } else if (v == "resolve" || v == "no-tiles") {
        spec.profile = testkit::HostProfile::Resolve;
      } else if (v == "natron" || v == "background") {
        spec.profile = testkit::HostProfile::Natron;
      } else {
        std::fprintf(stderr, "error: --host-profile wants nuke (tiles + multi-resolution), "
                             "resolve (neither) or natron (tiles, background renderer)\n");
        return 2;
      }
    } else if (a == "--param") {
      const std::string v = next("--param");
      const size_t colon = v.find(':');
      if (colon == std::string::npos) {
        std::fprintf(stderr, "error: --param wants name:type\n");
        return 2;
      }
      const std::string type = canonicalType(v.substr(colon + 1));
      if (!isKnownType(type)) {
        std::fprintf(stderr,
                     "error: --param type '%s' is not one of: int (integer), double, "
                     "bool (boolean), string, rgb, rgba, choice\n",
                     v.substr(colon + 1).c_str());
        return 2;
      }
      spec.params.emplace_back(v.substr(0, colon), type);
    } else if (a == "--clip") {
      spec.clips.push_back(next("--clip"));
    } else if (a == "--set") {
      const std::string v = next("--set");
      const size_t eq = v.find('=');
      if (eq == std::string::npos) {
        std::fprintf(stderr, "error: --set wants name=value\n");
        return 2;
      }
      spec.sets.emplace_back(v.substr(0, eq), v.substr(eq + 1));
    } else if (a == "--src") {
      spec.srcFile = next("--src");
    } else if (a == "--golden") {
      spec.goldenFile = next("--golden");
    } else if (a == "--golden-tolerance") {
      spec.goldenTolerance = std::atof(next("--golden-tolerance").c_str());
      spec.goldenToleranceSet = true;
    } else if (a == "--metrics-only") {
      spec.metricsOnly = true;
    } else if (a == "--psnr-min") {
      spec.psnrMin = std::atof(next("--psnr-min").c_str());
      spec.psnrMinSet = true;
    } else if (a == "--ssim-min") {
      spec.ssimMin = std::atof(next("--ssim-min").c_str());
      spec.ssimMinSet = true;
    } else if (a == "--json") {
      spec.jsonFile = next("--json");
    } else if (a == "--frame-out") {
      spec.frameOut = next("--frame-out");
    } else if (a == "--fuzz") {
      spec.fuzzName = next("--fuzz");
    } else if (a == "--size") {
      const std::string v = next("--size");
      const size_t x = v.find('x');
      if (x == std::string::npos) {
        std::fprintf(stderr, "error: --size wants WxH\n");
        return 2;
      }
      spec.width = std::atoi(v.substr(0, x).c_str());
      spec.height = std::atoi(v.substr(x + 1).c_str());
    } else if (a == "--identity") {
      spec.expectIdentity = true;
    } else if (a == "--non-identity") {
      spec.expectNonIdentity = true;
    } else if (a == "--not-identity-after-set") {
      spec.expectNotIdentityAfterSet = true;
    } else if (a == "--depth") {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "error: --depth needs float, half or byte\n");
        return 2;
      }
      testkit::ImageDepth depth = testkit::ImageDepth::Float;
      if (!testkit::parseImageDepth(argv[++i], &depth)) {
        std::fprintf(stderr, "error: --depth %s is not float, half or byte\n", argv[i]);
        return 2;
      }
      spec.depths.push_back(depth);
    } else if (a == "--byte-dst-rejected") {
      spec.byteDstRejected = true;
    } else if (a == "--plugin-index") {
      spec.pluginIndex = std::atoi(next("--plugin-index").c_str());
      if (spec.pluginIndex < 0) {
        std::fprintf(stderr, "error: --plugin-index wants 0 or more\n");
        return 2;
      }
    } else if (a == "--render-status") {
      const std::string name = next("--render-status");
      spec.renderStatusGiven = true;
      if (name == "ok") spec.renderStatus = kOfxStatOK;
      else if (name == "GPUOutOfMemory") spec.renderStatus = kOfxStatGPUOutOfMemory;
      else if (name == "GPURenderFailed") spec.renderStatus = kOfxStatGPURenderFailed;
      else if (name == "ErrUnsupported") spec.renderStatus = kOfxStatErrUnsupported;
      else if (name == "ErrUnknown") spec.renderStatus = kOfxStatErrUnknown;
      else if (name == "ReplyDefault") spec.renderStatus = kOfxStatReplyDefault;
      else {
        std::fprintf(stderr, "error: --render-status %s is not one of ok, GPUOutOfMemory, "
                             "GPURenderFailed, ErrUnsupported, ErrUnknown, ReplyDefault\n",
                     name.c_str());
        return 2;
      }
    } else if (a == "--src-bounds-inset") {
      spec.srcBoundsInset = std::atoi(next("--src-bounds-inset").c_str());
    } else if (a == "--mask") {
      const std::string v = next("--mask");
      if (v != "alpha" && v != "rgba" && v != "rgb") {
        std::fprintf(stderr, "error: --mask wants alpha (one channel), rgba (four, the "
                             "mask value in alpha) or rgb (three, an unsupported mask "
                             "the plug-in must refuse)\n");
        return 2;
      }
      spec.maskSpec = v;
    } else if (a == "--mask-inset") {
      spec.maskInset = std::atoi(next("--mask-inset").c_str());
      if (spec.maskInset < 0) {
        std::fprintf(stderr, "error: --mask-inset wants 0 or more pixels\n");
        return 2;
      }
    } else if (a == "--dst-bounds-inset") {
      spec.dstBoundsInset = std::atoi(next("--dst-bounds-inset").c_str());
    } else if (a == "--roi-expand") {
      spec.roiExpand = std::atoi(next("--roi-expand").c_str());
    } else if (a == "--roi-context") {
      spec.roiContext = true;
    } else if (a == "--roi-context-tolerance") {
      spec.roiContextTolerance = std::atof(next("--roi-context-tolerance").c_str());
      spec.roiContext = true;
    } else if (a == "--set-status-only") {
      spec.setStatusOnly = true;
    } else if (a == "--progress") {
      spec.progressLabel = next("--progress");
      if (spec.progressLabel.empty()) {
        std::fprintf(stderr, "error: --progress wants the label the plug-in sets\n");
        return 2;
      }
    } else if (a == "--label-param") {
      const std::string v = next("--label-param");
      const size_t eq = v.find('=');
      spec.labelParam = v.substr(0, eq);
      if (eq != std::string::npos) spec.labelExpected = v.substr(eq + 1);
    } else if (a == "--cuda") {
    spec.cuda = true;
  } else if (a == "--cuda-stream") {
    spec.cuda = true;
    spec.cudaStream = true;
  } else if (a == "--label-contains") {
      const std::string v = next("--label-contains");
      const size_t eq = v.find('=');
      if (eq == std::string::npos || eq == 0 || eq + 1 >= v.size()) {
        std::fprintf(stderr, "error: --label-contains wants NAME=TEXT\n");
        return 2;
      }
      spec.labelContains.emplace_back(v.substr(0, eq), v.substr(eq + 1));
    } else if (a == "--clip-prop" || a == "--clip-prop-change") {
      const std::string v = next(a.c_str());
      const size_t eq = v.find('=');
      if (eq == std::string::npos || eq == 0) {
        std::fprintf(stderr, "error: %s wants NAME=VALUE\n", a.c_str());
        return 2;
      }
      if (a == "--clip-prop") {
        spec.clipProps.emplace_back(v.substr(0, eq), v.substr(eq + 1));
      } else {
        spec.hasClipPropChange = true;
        spec.clipPropChangeName = v.substr(0, eq);
        spec.clipPropChangeValue = v.substr(eq + 1);
      }
    } else if (a == "--mark") {
      const std::string where = next("--mark");
      const size_t comma = where.find(',');
      if (comma == std::string::npos) {
        std::fprintf(stderr, "error: --mark wants X,Y\n");
        return 2;
      }
      spec.markX = std::atoi(where.substr(0, comma).c_str());
      spec.markY = std::atoi(where.substr(comma + 1).c_str());
      spec.hasMark = true;
    } else if (a == "--negative-pitch") {
      spec.negativePitch = true;
    } else if (a == "--image-origin") {
      const std::string origin = next("--image-origin");
      if (origin != "top" && origin != "bottom") {
        std::fprintf(stderr, "error: --image-origin wants top or bottom\n");
        return 2;
      }
      spec.topOrigin = origin == "top";
    } else if (a == "--concurrency-threads") {
      spec.concurrencyThreads = std::atoi(next("--concurrency-threads").c_str());
    } else if (a == "--concurrency-iterations") {
      spec.concurrencyIterations = std::atoi(next("--concurrency-iterations").c_str());
    } else if (a == "--concurrency-param") {
      spec.scaleParam = next("--concurrency-param");
    } else if (a == "--temporal-neighbours") {
      spec.temporalNeighbours = true;
    } else if (a == "--temporal-fallback") {
      spec.temporalFallback = true;
    } else if (a == "--refuse-other-times") {
      spec.refuseOtherTimes = true;
    } else if (a == "--source-frame-range") {
      const std::string v = next("--source-frame-range");
      const size_t colon = v.find(':');
      bool firstOk = false;
      bool lastOk = false;
      double first = 0.0;
      double last = 0.0;
      if (colon != std::string::npos) {
        const std::string firstText = v.substr(0, colon);
        const std::string lastText = v.substr(colon + 1);
        char* endFirst = nullptr;
        char* endLast = nullptr;
        first = std::strtod(firstText.c_str(), &endFirst);
        last = std::strtod(lastText.c_str(), &endLast);
        firstOk = endFirst != firstText.c_str() && *endFirst == '\0';
        lastOk = endLast != lastText.c_str() && *endLast == '\0';
      }
      if (colon == std::string::npos || !firstOk || !lastOk ||
          !std::isfinite(first) || !std::isfinite(last) || last < first) {
        std::fprintf(stderr, "error: --source-frame-range wants FIRST:LAST with last >= first\n");
        return 2;
      }
      spec.hasSourceFrameRange = true;
      spec.sourceRangeFirst = first;
      spec.sourceRangeLast = last;
    } else if (a == "--project-size") {
      const std::string v = next("--project-size");
      if (v == "source" || v == "timeline") {
        spec.hasProjectSize = true;
        spec.projectSizeFromImage = true;
      } else {
        const size_t x = v.find('x');
        bool widthOk = false;
        bool heightOk = false;
        double width = 0.0;
        double height = 0.0;
        if (x != std::string::npos) {
          const std::string widthText = v.substr(0, x);
          const std::string heightText = v.substr(x + 1);
          char* endW = nullptr;
          char* endH = nullptr;
          width = std::strtod(widthText.c_str(), &endW);
          height = std::strtod(heightText.c_str(), &endH);
          widthOk = endW != widthText.c_str() && *endW == '\0';
          heightOk = endH != heightText.c_str() && *endH == '\0';
        }
        if (x == std::string::npos || !widthOk || !heightOk ||
            !std::isfinite(width) || !std::isfinite(height) ||
            width <= 0.0 || height <= 0.0) {
          std::fprintf(stderr,
                       "error: --project-size wants WxH, source (the image size) "
                       "or timeline (same, for an explicit choice)\n");
          return 2;
        }
        spec.hasProjectSize = true;
        spec.projectSizeFromImage = false;
        spec.projectWidth = width;
        spec.projectHeight = height;
      }
    } else if (a == "--project-par") {
      const std::string v = next("--project-par");
      char* end = nullptr;
      const double par = std::strtod(v.c_str(), &end);
      if (end == v.c_str() || *end != '\0' || !std::isfinite(par) || par <= 0.0) {
        std::fprintf(stderr, "error: --project-par wants a positive number\n");
        return 2;
      }
      spec.projectPar = par;
      spec.projectParSet = true;
    } else if (a == "--sequence") {
      spec.sequenceParam = next("--sequence");
    } else {
      std::fprintf(stderr, "error: unknown argument '%s'\n", a.c_str());
      return 2;
    }
  }
  if (spec.id.empty()) {
    std::fprintf(stderr, "error: --id is required\n");
    return 2;
  }
  if (spec.hasClipPropChange && spec.labelParam.empty()) {
    std::fprintf(stderr, "error: --clip-prop-change needs --label-param to read what the "
                         "plug-in saw\n");
    return 2;
  }
  if (spec.maskInset > 0 && spec.maskSpec.empty()) {
    std::fprintf(stderr, "error: --mask-inset only means something with --mask; a run "
                         "with no mask clip checks nothing about its bounds\n");
    return 2;
  }
  if (!spec.labelContains.empty() && spec.labelParam.empty()) {
    std::fprintf(stderr, "error: --label-contains reads a label parameter, so it needs "
                         "--label-param NAME as well\n");
    return 2;
  }
  for (const auto& want : spec.labelContains) {
    if (want.first != spec.labelParam) {
      std::fprintf(stderr,
                   "error: --label-contains names '%s' but --label-param reads '%s'; "
                   "one run reads one label\n",
                   want.first.c_str(), spec.labelParam.c_str());
      return 2;
    }
  }

  std::printf("- host profile: %s (%s)\n", testkit::hostProfileName(spec.profile),
              testkit::hostShape(spec.profile).key);
  if (!runCycle(spec, std::string())) {
    printSummary();
    if (!spec.jsonFile.empty()) writeJsonReport(spec.jsonFile);
    return 1;
  }

  // Second full cycle in the same process: setHost + load + describe ... +
  // unload must be repeatable, because a host that re-scans its plug-in folder
  // does exactly this. It must include describe(): the 1.5.1 Support library's
  // unloadAction dereferences gEffectDescriptors.find(id) without checking for
  // end(), so an unload for a plug-in that was never described crashes inside
  // the library, not in the plug-in.
  if (!runCycle(spec, spec.id)) {
    printSummary();
    if (!spec.jsonFile.empty()) writeJsonReport(spec.jsonFile);
    return 1;
  }

  printSummary();
  if (!spec.jsonFile.empty()) writeJsonReport(spec.jsonFile);
  return g_failed == 0 ? 0 : 1;
}
