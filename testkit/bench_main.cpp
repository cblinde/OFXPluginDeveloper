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
// --cuda makes the fake host hand the plug-in device pointers, and --cuda-stream
// adds kOfxImageEffectPropCudaStream; without them every row measures the CPU path
// of whatever bundle it is given, which is what the tables in
// references/runtime-comparison.md §3 still describe. Between them they let one
// protocol time all three execution modes of the CUDA template on the same frame:
// CPU_ONLY, CUDA_ONLY, and (with --param analyse=1) CPU_CUDA_HYBRID.
//
// What it does not measure: VRAM held by the plug-in, which needs a device-side
// query the harness does not have (provided instead by tools/bench-frames.py,
// which samples nvidia-smi around this process).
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
  if (options.digest) {
    std::printf("  digest    0x%016llx over %zu component(s)\n", digestValue, digestComponents);
  }

  if (options.json) {
    std::printf(
        "bench-json: {\"bundle\":\"%s\",\"width\":%d,\"height\":%d,\"frames\":%d,"
        "\"warmup\":%d,\"path\":\"%s\",\"setup_ms\":%.3f,\"first_ms\":%.3f,"
        "\"min_ms\":%.3f,\"median_ms\":%.3f,\"p90_ms\":%.3f,\"p99_ms\":%.3f,"
        "\"max_ms\":%.3f,\"fps\":%.2f,\"gbps\":%.3f}\n",
        jsonEscape(options.bundle).c_str(), options.width, options.height, options.frames,
        options.warmup, jsonEscape(path).c_str(), setupMs, firstFrameMs, minMs, medianMs, p90Ms,
        p99Ms, maxMs,
        framesPerSecond, gigabytesPerSecond);
  }
  return 0;
}
