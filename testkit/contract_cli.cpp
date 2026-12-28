// SPDX-License-Identifier: BSD-3-Clause
#include "contract_cli.h"

#include "ofxGPURender.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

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

int parseSpec(int argc, char** argv, Spec* spec) {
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
  spec->path = argv[1];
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
      spec->id = next("--id");
    } else if (a == "--api") {
      spec->api = next("--api");
    } else if (a == "--api-version") {
      spec->apiVersion = std::atoi(next("--api-version").c_str());
    } else if (a == "--version") {
      const std::string v = next("--version");
      const size_t dot = v.find('.');
      spec->versionMajor = std::atoi(v.substr(0, dot).c_str());
      spec->versionMinor = dot == std::string::npos ? 0 : std::atoi(v.substr(dot + 1).c_str());
    } else if (a == "--context") {
      const std::string v = next("--context");
      if (!normalizeContext(v, &spec->context)) {
        std::fprintf(stderr,
                     "error: --context '%s' is not a context; use a short name "
                     "(filter, generator, general, transition, paint, retimer) or "
                     "OfxImageEffectContext<Name>\n", v.c_str());
        return 2;
      }
    } else if (a == "--reject-property") {
      spec->rejectedProperties.push_back(next("--reject-property"));
    } else if (a == "--spatial-aware") {
      spec->spatialAware = true;
    } else if (a == "--host-profile") {
      const std::string v = next("--host-profile");
      if (v == "nuke" || v == "tiles") {
        spec->profile = testkit::HostProfile::Nuke;
      } else if (v == "resolve" || v == "no-tiles") {
        spec->profile = testkit::HostProfile::Resolve;
      } else if (v == "natron" || v == "background") {
        spec->profile = testkit::HostProfile::Natron;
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
      spec->params.emplace_back(v.substr(0, colon), type);
    } else if (a == "--clip") {
      spec->clips.push_back(next("--clip"));
    } else if (a == "--set") {
      const std::string v = next("--set");
      const size_t eq = v.find('=');
      if (eq == std::string::npos) {
        std::fprintf(stderr, "error: --set wants name=value\n");
        return 2;
      }
      spec->sets.emplace_back(v.substr(0, eq), v.substr(eq + 1));
    } else if (a == "--src") {
      spec->srcFile = next("--src");
    } else if (a == "--golden") {
      spec->goldenFile = next("--golden");
    } else if (a == "--golden-tolerance") {
      spec->goldenTolerance = std::atof(next("--golden-tolerance").c_str());
      spec->goldenToleranceSet = true;
    } else if (a == "--metrics-only") {
      spec->metricsOnly = true;
    } else if (a == "--psnr-min") {
      spec->psnrMin = std::atof(next("--psnr-min").c_str());
      spec->psnrMinSet = true;
    } else if (a == "--ssim-min") {
      spec->ssimMin = std::atof(next("--ssim-min").c_str());
      spec->ssimMinSet = true;
    } else if (a == "--json") {
      spec->jsonFile = next("--json");
    } else if (a == "--frame-out") {
      spec->frameOut = next("--frame-out");
    } else if (a == "--fuzz") {
      spec->fuzzName = next("--fuzz");
    } else if (a == "--size") {
      const std::string v = next("--size");
      const size_t x = v.find('x');
      if (x == std::string::npos) {
        std::fprintf(stderr, "error: --size wants WxH\n");
        return 2;
      }
      spec->width = std::atoi(v.substr(0, x).c_str());
      spec->height = std::atoi(v.substr(x + 1).c_str());
    } else if (a == "--identity") {
      spec->expectIdentity = true;
    } else if (a == "--non-identity") {
      spec->expectNonIdentity = true;
    } else if (a == "--not-identity-after-set") {
      spec->expectNotIdentityAfterSet = true;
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
      spec->depths.push_back(depth);
    } else if (a == "--byte-dst-rejected") {
      spec->byteDstRejected = true;
    } else if (a == "--plugin-index") {
      spec->pluginIndex = std::atoi(next("--plugin-index").c_str());
      if (spec->pluginIndex < 0) {
        std::fprintf(stderr, "error: --plugin-index wants 0 or more\n");
        return 2;
      }
    } else if (a == "--render-status") {
      const std::string name = next("--render-status");
      spec->renderStatusGiven = true;
      if (name == "ok") spec->renderStatus = kOfxStatOK;
      else if (name == "GPUOutOfMemory") spec->renderStatus = kOfxStatGPUOutOfMemory;
      else if (name == "GPURenderFailed") spec->renderStatus = kOfxStatGPURenderFailed;
      else if (name == "ErrUnsupported") spec->renderStatus = kOfxStatErrUnsupported;
      else if (name == "ErrUnknown") spec->renderStatus = kOfxStatErrUnknown;
      else if (name == "ReplyDefault") spec->renderStatus = kOfxStatReplyDefault;
      else {
        std::fprintf(stderr, "error: --render-status %s is not one of ok, GPUOutOfMemory, "
                             "GPURenderFailed, ErrUnsupported, ErrUnknown, ReplyDefault\n",
                     name.c_str());
        return 2;
      }
    } else if (a == "--src-bounds-inset") {
      spec->srcBoundsInset = std::atoi(next("--src-bounds-inset").c_str());
    } else if (a == "--mask") {
      const std::string v = next("--mask");
      if (v != "alpha" && v != "rgba" && v != "rgb") {
        std::fprintf(stderr, "error: --mask wants alpha (one channel), rgba (four, the "
                             "mask value in alpha) or rgb (three, an unsupported mask "
                             "the plug-in must refuse)\n");
        return 2;
      }
      spec->maskSpec = v;
    } else if (a == "--mask-inset") {
      spec->maskInset = std::atoi(next("--mask-inset").c_str());
      if (spec->maskInset < 0) {
        std::fprintf(stderr, "error: --mask-inset wants 0 or more pixels\n");
        return 2;
      }
    } else if (a == "--dst-bounds-inset") {
      spec->dstBoundsInset = std::atoi(next("--dst-bounds-inset").c_str());
    } else if (a == "--roi-expand") {
      spec->roiExpand = std::atoi(next("--roi-expand").c_str());
    } else if (a == "--roi-context") {
      spec->roiContext = true;
    } else if (a == "--roi-context-tolerance") {
      spec->roiContextTolerance = std::atof(next("--roi-context-tolerance").c_str());
      spec->roiContext = true;
    } else if (a == "--set-status-only") {
      spec->setStatusOnly = true;
    } else if (a == "--progress") {
      spec->progressLabel = next("--progress");
      if (spec->progressLabel.empty()) {
        std::fprintf(stderr, "error: --progress wants the label the plug-in sets\n");
        return 2;
      }
    } else if (a == "--label-param") {
      const std::string v = next("--label-param");
      const size_t eq = v.find('=');
      spec->labelParam = v.substr(0, eq);
      if (eq != std::string::npos) spec->labelExpected = v.substr(eq + 1);
    } else if (a == "--cuda") {
    spec->cuda = true;
  } else if (a == "--cuda-stream") {
    spec->cuda = true;
    spec->cudaStream = true;
  } else if (a == "--label-contains") {
      const std::string v = next("--label-contains");
      const size_t eq = v.find('=');
      if (eq == std::string::npos || eq == 0 || eq + 1 >= v.size()) {
        std::fprintf(stderr, "error: --label-contains wants NAME=TEXT\n");
        return 2;
      }
      spec->labelContains.emplace_back(v.substr(0, eq), v.substr(eq + 1));
    } else if (a == "--clip-prop" || a == "--clip-prop-change") {
      const std::string v = next(a.c_str());
      const size_t eq = v.find('=');
      if (eq == std::string::npos || eq == 0) {
        std::fprintf(stderr, "error: %s wants NAME=VALUE\n", a.c_str());
        return 2;
      }
      if (a == "--clip-prop") {
        spec->clipProps.emplace_back(v.substr(0, eq), v.substr(eq + 1));
      } else {
        spec->hasClipPropChange = true;
        spec->clipPropChangeName = v.substr(0, eq);
        spec->clipPropChangeValue = v.substr(eq + 1);
      }
    } else if (a == "--mark") {
      const std::string where = next("--mark");
      const size_t comma = where.find(',');
      if (comma == std::string::npos) {
        std::fprintf(stderr, "error: --mark wants X,Y\n");
        return 2;
      }
      spec->markX = std::atoi(where.substr(0, comma).c_str());
      spec->markY = std::atoi(where.substr(comma + 1).c_str());
      spec->hasMark = true;
    } else if (a == "--negative-pitch") {
      spec->negativePitch = true;
    } else if (a == "--image-origin") {
      const std::string origin = next("--image-origin");
      if (origin != "top" && origin != "bottom") {
        std::fprintf(stderr, "error: --image-origin wants top or bottom\n");
        return 2;
      }
      spec->topOrigin = origin == "top";
    } else if (a == "--concurrency-threads") {
      spec->concurrencyThreads = std::atoi(next("--concurrency-threads").c_str());
    } else if (a == "--concurrency-iterations") {
      spec->concurrencyIterations = std::atoi(next("--concurrency-iterations").c_str());
    } else if (a == "--concurrency-param") {
      spec->scaleParam = next("--concurrency-param");
    } else if (a == "--temporal-neighbours") {
      spec->temporalNeighbours = true;
    } else if (a == "--temporal-fallback") {
      spec->temporalFallback = true;
    } else if (a == "--refuse-other-times") {
      spec->refuseOtherTimes = true;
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
      spec->hasSourceFrameRange = true;
      spec->sourceRangeFirst = first;
      spec->sourceRangeLast = last;
    } else if (a == "--project-size") {
      const std::string v = next("--project-size");
      if (v == "source" || v == "timeline") {
        spec->hasProjectSize = true;
        spec->projectSizeFromImage = true;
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
        spec->hasProjectSize = true;
        spec->projectSizeFromImage = false;
        spec->projectWidth = width;
        spec->projectHeight = height;
      }
    } else if (a == "--project-par") {
      const std::string v = next("--project-par");
      char* end = nullptr;
      const double par = std::strtod(v.c_str(), &end);
      if (end == v.c_str() || *end != '\0' || !std::isfinite(par) || par <= 0.0) {
        std::fprintf(stderr, "error: --project-par wants a positive number\n");
        return 2;
      }
      spec->projectPar = par;
      spec->projectParSet = true;
    } else if (a == "--sequence") {
      spec->sequenceParam = next("--sequence");
    } else {
      std::fprintf(stderr, "error: unknown argument '%s'\n", a.c_str());
      return 2;
    }
  }
  if (spec->id.empty()) {
    std::fprintf(stderr, "error: --id is required\n");
    return 2;
  }
  if (spec->hasClipPropChange && spec->labelParam.empty()) {
    std::fprintf(stderr, "error: --clip-prop-change needs --label-param to read what the "
                         "plug-in saw\n");
    return 2;
  }
  if (spec->maskInset > 0 && spec->maskSpec.empty()) {
    std::fprintf(stderr, "error: --mask-inset only means something with --mask; a run "
                         "with no mask clip checks nothing about its bounds\n");
    return 2;
  }
  if (!spec->labelContains.empty() && spec->labelParam.empty()) {
    std::fprintf(stderr, "error: --label-contains reads a label parameter, so it needs "
                         "--label-param NAME as well\n");
    return 2;
  }
  for (const auto& want : spec->labelContains) {
    if (want.first != spec->labelParam) {
      std::fprintf(stderr,
                   "error: --label-contains names '%s' but --label-param reads '%s'; "
                   "one run reads one label\n",
                   want.first.c_str(), spec->labelParam.c_str());
      return 2;
    }
  }
  return 0;

}
