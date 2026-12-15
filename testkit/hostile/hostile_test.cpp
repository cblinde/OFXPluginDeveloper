// SPDX-License-Identifier: BSD-3-Clause
//
// Drives the three wrong-by-design plug-ins in testkit/hostile through the
// fake host and asserts that each one behaves in the way a host must survive.
// The host contract itself is in testkit/hostile/README.md:
//
//   IdentityLeftHalf    isIdentity true for a left window, false for a full or
//                       right window; a full render copies the left half and
//                       inverts RGB in the right half.
//   GarbageOutside      a smaller render window contains the source while a
//                       pixel outside it inside the destination is magenta.
//   InfiniteRoI         getRegionsOfInterest returns the infinite sentinel;
//                       the host is the one that must clip it to the source RoD.
//
// Build with testkit/build-contract-test.sh/.bat and hostile/hostile_test.cpp.

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "fake_host.h"

namespace {

int g_checks = 0;
int g_failed = 0;

bool check(const std::string& what, bool ok, const std::string& detail = std::string()) {
  ++g_checks;
  if (ok) {
    std::printf("ok %d - %s\n", g_checks, what.c_str());
  } else {
    ++g_failed;
    std::printf("FAIL %s%s%s\n", what.c_str(), detail.empty() ? "" : ": ", detail.c_str());
  }
  return ok;
}

struct Module {
  void* handle = nullptr;
  int (*count)() = nullptr;
  OfxPlugin* (*plugin)(int) = nullptr;
  bool open(const std::string& path, std::string* error) {
#ifdef _WIN32
    const int wide = ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
    std::wstring wpath(static_cast<size_t>(wide > 0 ? wide - 1 : 0), L'\0');
    if (wide > 1) ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, &wpath[0], wide);
    HMODULE h = ::LoadLibraryExW(wpath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!h) { *error = "LoadLibraryExW failed"; return false; }
    handle = h;
    count = reinterpret_cast<int (*)()>(::GetProcAddress(h, "OfxGetNumberOfPlugins"));
    plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::GetProcAddress(h, "OfxGetPlugin"));
#else
    handle = ::dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!handle) { *error = ::dlerror() ? ::dlerror() : "dlopen failed"; return false; }
    count = reinterpret_cast<int (*)()>(::dlsym(handle, "OfxGetNumberOfPlugins"));
    plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::dlsym(handle, "OfxGetPlugin"));
#endif
    return count != nullptr && plugin != nullptr;
  }
  ~Module() {
#ifdef _WIN32
    if (handle) ::FreeLibrary(static_cast<HMODULE>(handle));
#else
    if (handle) ::dlclose(handle);
#endif
  }
};

const OfxPlugin* findPlugin(Module& module, const char* id) {
  for (int i = 0; i < module.count(); ++i) {
    OfxPlugin* p = module.plugin(i);
    if (p != nullptr && std::strcmp(p->pluginIdentifier, id) == 0) return p;
  }
  std::fprintf(stderr, "hostile_test: registered ids:");
  for (int i = 0; i < module.count(); ++i) {
    OfxPlugin* p = module.plugin(i);
    std::fprintf(stderr, " %s", p ? p->pluginIdentifier : "(null)");
  }
  std::fprintf(stderr, "\n");
  return nullptr;
}

bool setup(testkit::FakeHost& host, const OfxPlugin* plugin) {
  host.attach(const_cast<OfxPlugin*>(plugin));
  if (host.load() != kOfxStatOK) return false;
  if (host.describe() != kOfxStatOK) return false;
  if (host.describeInContext(kOfxImageEffectContextFilter) != kOfxStatOK) return false;
  if (host.createInstance(kOfxImageEffectContextFilter) != kOfxStatOK) return false;
  return true;
}

bool approxEqual(float a, float b) { return std::fabs(a - b) < 1e-6f; }

bool testIdentity(const OfxPlugin* plugin) {
  testkit::FakeHost host;
  if (!check("identity: module loads and creates an instance", setup(host, plugin))) return false;
  (void)host.setImageSize(64, 48);
  std::string clip;
  const OfxRectI left = {0, 0, 32, 48};
  const OfxRectI right = {32, 0, 64, 48};
  const OfxRectI full = {0, 0, 64, 48};
  (void)check("identity: left window is identity",
              host.isIdentity(0.0, left, &clip) == kOfxStatOK && clip == "Source",
              "status/clip " + clip);
  const OfxStatus fullStatus = host.isIdentity(0.0, full, &clip);
  (void)check("identity: full window is not identity", fullStatus == kOfxStatReplyDefault);
  const OfxStatus rightStatus = host.isIdentity(0.0, right, &clip);
  (void)check("identity: right window is not identity", rightStatus == kOfxStatReplyDefault);

  // Use a gradient so copying the left half is distinguishable from inverting.
  std::vector<float> src(64 * 48 * 4);
  for (int y = 0; y < 48; ++y) {
    for (int x = 0; x < 64; ++x) {
      const size_t i = (static_cast<size_t>(y) * 64 + x) * 4;
      src[i + 0] = static_cast<float>(x) / 64.0f;
      src[i + 1] = static_cast<float>(y) / 48.0f;
      src[i + 2] = 0.25f;
      src[i + 3] = 1.0f;
    }
  }
  (void)host.setSourcePixels(src, 64, 48);
  const OfxStatus rendered = host.render(0.0, full);
  (void)check("identity: full render succeeds", rendered == kOfxStatOK);
  const std::vector<float> out = host.destination();
  const size_t leftPixel = (10 * 64 + 10) * 4;
  const size_t rightPixel = (10 * 64 + 50) * 4;
  (void)check("identity: render copies the left half",
              approxEqual(out[leftPixel + 0], src[leftPixel + 0]) &&
                  approxEqual(out[leftPixel + 1], src[leftPixel + 1]));
  (void)check("identity: render inverts RGB in the right half",
              approxEqual(out[rightPixel + 0], 1.0f - src[rightPixel + 0]) &&
                  approxEqual(out[rightPixel + 1], 1.0f - src[rightPixel + 1]) &&
                  approxEqual(out[rightPixel + 3], src[rightPixel + 3]));
  (void)host.destroyInstance();
  (void)host.unload();
  return true;
}

bool testGarbage(const OfxPlugin* plugin) {
  testkit::FakeHost host;
  if (!check("garbage: module loads and creates an instance", setup(host, plugin))) return false;
  (void)host.setImageSize(64, 48);
  (void)host.setSourceConstant(0.25f, 0.5f, 0.75f, 1.0f);
  const OfxRectI window = {8, 8, 24, 24};
  const OfxStatus rendered = host.render(0.0, window);
  (void)check("garbage: small render succeeds", rendered == kOfxStatOK);
  const std::vector<float> out = host.destination();
  const size_t inside = (10 * 64 + 10) * 4;
  const size_t outside = (0 * 64 + 0) * 4;
  (void)check("garbage: requested window carries the source",
              approxEqual(out[inside + 0], 0.25f) && approxEqual(out[inside + 1], 0.5f) &&
                  approxEqual(out[inside + 2], 0.75f) && approxEqual(out[inside + 3], 1.0f));
  (void)check("garbage: destination outside the window is magenta",
              approxEqual(out[outside + 0], 1.0f) && approxEqual(out[outside + 1], 0.0f) &&
                  approxEqual(out[outside + 2], 1.0f) && approxEqual(out[outside + 3], 1.0f));
  (void)host.destroyInstance();
  (void)host.unload();
  return true;
}

bool testInfiniteRoi(const OfxPlugin* plugin) {
  testkit::FakeHost host;
  if (!check("roi: module loads and creates an instance", setup(host, plugin))) return false;
  OfxRectD roi = {0, 0, 0, 0};
  const OfxRectD requested = {10, 10, 20, 20};
  const OfxStatus status = host.getRegionsOfInterest(0.0, requested, &roi);
  (void)check("roi: getRegionsOfInterest answers", status == kOfxStatOK);
  (void)check("roi: the answer is the infinite sentinel rectangle",
              roi.x1 == static_cast<double>(kOfxFlagInfiniteMin) &&
                  roi.y1 == static_cast<double>(kOfxFlagInfiniteMin) &&
                  roi.x2 == static_cast<double>(kOfxFlagInfiniteMax) &&
                  roi.y2 == static_cast<double>(kOfxFlagInfiniteMax));
  // A correct host clips that sentinel to the source region of definition
  // before handing over an image; this fake host leaves the declaration alone
  // and the render itself must still be the source copy.
  (void)host.setSourceConstant(0.2f, 0.4f, 0.6f, 1.0f);
  const OfxStatus rendered = host.render(0.0, OfxRectI{0, 0, 64, 48});
  (void)check("roi: render copies the source", rendered == kOfxStatOK);
  if (rendered == kOfxStatOK) {
    const std::vector<float> out = host.destination();
    (void)check("roi: frame matches the source",
                approxEqual(out[0], 0.2f) && approxEqual(out[1], 0.4f) &&
                    approxEqual(out[2], 0.6f));
  }
  (void)host.destroyInstance();
  (void)host.unload();
  return true;
}

} // namespace

int main(int argc, char** argv) {
  std::setvbuf(stdout, nullptr, _IONBF, 0);
  if (argc != 2) {
    std::fprintf(stderr, "usage: hostile_test <Hostile.ofx>\n");
    return 2;
  }
  Module module;
  std::string error;
  if (!module.open(argv[1], &error)) {
    std::fprintf(stderr, "hostile_test: %s\n", error.c_str());
    return 2;
  }
  (void)check("bundle registers three plug-ins", module.count() == 3,
              "count " + std::to_string(module.count()));
  const OfxPlugin* identity =
      findPlugin(module, "com.ofxplugindeveloper.hostile.identitylefthalf");
  const OfxPlugin* garbage =
      findPlugin(module, "com.ofxplugindeveloper.hostile.garbageoutside");
  const OfxPlugin* infinite =
      findPlugin(module, "com.ofxplugindeveloper.hostile.infinitroi");
  (void)check("identity plug-in is present", identity != nullptr);
  (void)check("garbage plug-in is present", garbage != nullptr);
  (void)check("infinite-roi plug-in is present", infinite != nullptr);
  if (identity) testIdentity(identity);
  if (garbage) testGarbage(garbage);
  if (infinite) testInfiniteRoi(infinite);
  std::printf("hostile_test: %d checks, %d failed\n", g_checks, g_failed);
  return g_failed == 0 ? 0 : 1;
}
