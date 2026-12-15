// SPDX-License-Identifier: BSD-3-Clause
//
// Host check for the inference plug-in's preset buttons and hidden precision
// control. Loads the built module through testkit/fake_host.cpp, sets values,
// presses Save preset, changes them (including hiding precision under CPU),
// presses Load preset, and reads the parameter values back through the host.

#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>

#include "fake_host.h"

#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#include <unistd.h>
#endif

namespace {

int g_failures = 0;

void Check(bool ok, const char* what, const std::string& detail = std::string())
{
    std::printf("  %-62s %s", what, ok ? "ok" : "FAIL");
    if (!ok && !detail.empty()) {
        std::printf("  (%s)", detail.c_str());
    }
    std::printf("\n");
    if (!ok) {
        ++g_failures;
    }
}

struct Module {
    void* handle = nullptr;
    int (*numberOfPlugins)() = nullptr;
    OfxPlugin* (*plugin)(int) = nullptr;

    static std::string loaderError()
    {
#if defined(_WIN32)
        const DWORD code = ::GetLastError();
        char* text = nullptr;
        const DWORD n = ::FormatMessageA(
            FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM |
                FORMAT_MESSAGE_IGNORE_INSERTS,
            nullptr, code, 0, reinterpret_cast<char*>(&text), 0, nullptr);
        std::string message =
            (n != 0 && text != nullptr) ? std::string(text, n) : std::string("LoadLibraryEx failed");
        if (text != nullptr) ::LocalFree(text);
        return message + " (Win32 error " + std::to_string(code) + ")";
#else
        const char* e = ::dlerror();
        return e ? std::string(e) : std::string("dlopen failed");
#endif
    }

    bool open(const std::string& path, std::string* error)
    {
#if defined(_WIN32)
        const int wide = ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
        std::wstring wpath(static_cast<size_t>(wide > 0 ? wide - 1 : 0), L'\0');
        if (wide > 1) {
            ::MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, &wpath[0], wide);
        }
        HMODULE h = ::LoadLibraryExW(wpath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
        handle = h;
        if (!h) {
            *error = loaderError();
            return false;
        }
        numberOfPlugins =
            reinterpret_cast<int (*)()>(::GetProcAddress(h, "OfxGetNumberOfPlugins"));
        plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::GetProcAddress(h, "OfxGetPlugin"));
#else
        handle = ::dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!handle) {
            *error = loaderError();
            return false;
        }
        numberOfPlugins = reinterpret_cast<int (*)()>(::dlsym(handle, "OfxGetNumberOfPlugins"));
        plugin = reinterpret_cast<OfxPlugin* (*)(int)>(::dlsym(handle, "OfxGetPlugin"));
#endif
        return numberOfPlugins != nullptr && plugin != nullptr;
    }

    void close()
    {
#if defined(_WIN32)
        if (handle) ::FreeLibrary(static_cast<HMODULE>(handle));
#else
        if (handle) ::dlclose(handle);
#endif
        handle = nullptr;
    }

    ~Module() { close(); }
};

bool WroteFile(const std::string& path, const std::string& text)
{
    std::ofstream out(path.c_str(), std::ios::binary | std::ios::trunc);
    out << text;
    return out.good();
}

std::string ReadText(const std::string& path)
{
    std::ifstream in(path.c_str(), std::ios::binary);
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

} // namespace

int main(int argc, char** argv)
{
    if (argc < 3) {
        std::fprintf(stderr, "usage: preset_host_test <plugin.ofx> <golden.preset>\n");
        return 2;
    }
    const std::string pluginPath = argv[1];
    const std::string goldenPath = argv[2];

    std::string error;
    Module module;
    if (!module.open(pluginPath, &error)) {
        std::printf("FAIL: cannot load '%s': %s\n", pluginPath.c_str(), error.c_str());
        return 1;
    }
    if (module.numberOfPlugins() < 1 || module.plugin(0) == nullptr) {
        std::printf("FAIL: module registers no plug-in\n");
        return 1;
    }

    testkit::FakeHost host;
    host.setHostProfile(testkit::HostProfile::Resolve);
    host.attach(module.plugin(0));
    Check(host.load() == kOfxStatOK, "kOfxActionLoad");
    Check(host.describe() == kOfxStatOK, "kOfxActionDescribe");
    Check(host.describeInContext(kOfxImageEffectContextFilter) == kOfxStatOK,
          "kOfxImageEffectActionDescribeInContext");
    Check(host.createInstance(kOfxImageEffectContextFilter) == kOfxStatOK,
          "kOfxActionCreateInstance");

    const std::filesystem::path tmp =
        std::filesystem::temp_directory_path() /
        ("onnx-preset-host-" + std::to_string(
#if defined(_WIN32)
                                 static_cast<unsigned long>(GetCurrentProcessId())
#else
                                 static_cast<unsigned long>(getpid())
#endif
                                 ));
    std::error_code ec;
    std::filesystem::create_directories(tmp, ec);
    const std::string presetPath = (tmp / "roundtrip.preset").string();

    Check(host.setParam("presetPath", presetPath), "set presetPath");
    Check(host.setParam("tileSize", "19") && host.setParam("halo", "3"),
          "set tileSize and halo");
    Check(host.setParam("deviceMode", "1") && host.setParam("precision", "1"),
          "set deviceMode and precision");
    Check(host.pressParam("savePreset"), "press savePreset");

    const std::string saved = ReadText(presetPath);
    const std::string expectedSaved =
        "# ofx-plugin-preset 1\n"
        "tileSize=int=19\n"
        "halo=int=3\n"
        "deviceMode=choice=CUDA\n"
        "precision=choice=TF32\n";
    Check(saved == expectedSaved,
          "saved preset carries every control by name and option text");

    // The committed golden preset is read by the real plug-in through the host.
    Check(WroteFile(presetPath, ReadText(goldenPath)), "copy the golden preset");
    Check(host.pressParam("loadPreset"), "press loadPreset for the golden preset");
    Check(host.paramValue("tileSize") == "128" && host.paramValue("halo") == "4" &&
              host.paramValue("deviceMode") == "0" && host.paramValue("precision") == "0",
          "golden preset restores every control through the host");
    // Put the saved settings back so the next block changes from them.
    Check(WroteFile(presetPath, expectedSaved), "write the saved preset back");
    Check(host.pressParam("loadPreset"), "press loadPreset to restore saved settings");

    // Switch to CPU: precision is hidden, and the values are changed so the load
    // has something to restore.
    Check(host.setParam("deviceMode", "2"), "set deviceMode CPU");
    Check(host.pressParam("deviceMode"), "notify deviceMode change");
    Check(host.paramSecret("precision"), "precision is hidden while deviceMode is CPU");
    Check(host.setParam("tileSize", "0") && host.setParam("halo", "0") &&
              host.setParam("precision", "0"),
          "change values before load");

    Check(host.pressParam("loadPreset"), "press loadPreset");
    Check(host.paramValue("tileSize") == "19" && host.paramValue("halo") == "3",
          "loadPreset restores tileSize and halo");
    Check(host.paramValue("deviceMode") == "1" && host.paramValue("precision") == "1",
          "loadPreset restores deviceMode and precision", host.paramValue("deviceMode") + "/" +
                                                              host.paramValue("precision"));
    Check(!host.paramSecret("precision"), "loadPreset refreshes precision back to visible");

    // A preset that selects CPU must hide precision through the same refresh.
    Check(WroteFile(presetPath,
                    "# ofx-plugin-preset 1\n"
                    "tileSize=int=64\n"
                    "halo=int=2\n"
                    "deviceMode=choice=CPU\n"
                    "precision=choice=FP32 (tf32 off)\n"),
          "write a CPU preset");
    Check(host.pressParam("loadPreset"), "press loadPreset for CPU preset");
    Check(host.paramValue("deviceMode") == "2" && host.paramValue("precision") == "0",
          "CPU preset restores values");
    Check(host.paramSecret("precision"), "CPU preset hides precision after load");

    // Out-of-range integer is skipped while the rest of the file still applies.
    Check(WroteFile(presetPath,
                    "# ofx-plugin-preset 1\n"
                    "tileSize=int=999999999999999999999\n"
                    "halo=int=7\n"
                    "deviceMode=choice=Auto (CUDA first)\n"
                    "precision=choice=FP32 (tf32 off)\n"),
          "write a preset with an out-of-range integer");
    Check(host.pressParam("loadPreset"), "press loadPreset with a skipped integer");
    Check(host.paramValue("tileSize") == "64" && host.paramValue("halo") == "7",
          "out-of-range integer is skipped, later values still load");
    Check(!host.paramSecret("precision"), "Auto preset shows precision after load");

    host.destroyInstance();
    host.unload();
    module.close();
    std::filesystem::remove_all(tmp, ec);

    if (g_failures == 0) {
        std::printf("\nPASS: preset buttons and visibility round-trip through the host\n");
        return 0;
    }
    std::printf("\nFAIL: %d check(s) failed\n", g_failures);
    return 1;
}
