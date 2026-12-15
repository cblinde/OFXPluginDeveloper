// SPDX-License-Identifier: BSD-3-Clause
#include "ClRuntime.h"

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
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#if defined(_WIN32)
#include <direct.h>
#else
#include <sys/stat.h>
#endif

#include "ClKernel.h"
#include "Environment.h"

// glibc 2.34 moved dlopen/dlsym/dlerror into libc and versioned them
// GLIBC_2.34; the old GLIBC_2.2.5 compatibility symbols are still in libc. On a
// 2.34 build host, linking -ldl therefore records a 2.34 requirement in the
// module - measured: the OpenCL bundle asked for GLIBC_2.34 while the other two
// bundles built here ask for 2.14, and the gate's 2.17 floor failed it. Asking
// for the old version explicitly keeps the floor, and still resolves on 2.34
// because libc carries both.
#if defined(__GLIBC__) && !defined(__UCLIBC__)
__asm__(".symver dlopen,dlopen@GLIBC_2.2.5");
__asm__(".symver dlsym,dlsym@GLIBC_2.2.5");
__asm__(".symver dlerror,dlerror@GLIBC_2.2.5");
__asm__(".symver dlclose,dlclose@GLIBC_2.2.5");
#endif

namespace ocl {
namespace {

/// The test-only fault switch behind the `[7c/9]` injection of references/opencl-backend.md §5.
/// prepare/enqueue so a control can set it in the same process; a value the
/// plug-in does not recognise means no injection, exactly like an unset variable.
bool failureInjected(const char* stage)
{
#if defined(_WIN32)
    // Win32's process environment, not the CRT's copy: the suite sets it with
    // SetEnvironmentVariableA after loading this DLL, and a static CRT here
    // would leave _dupenv_s reading the copy it started with.
    char value[32] = {};
    const DWORD length = ::GetEnvironmentVariableA("OFXPLUGIN_OPENCL_FAIL", value,
                                                  static_cast<DWORD>(sizeof(value)));
    return length > 0 && length < sizeof(value) && std::string(value) == stage;
#else
    return oclgain::env::Value("OFXPLUGIN_OPENCL_FAIL") == stage;
#endif
}

// ---------------------------------------------------------------------------
// The OpenCL 1.2 ABI, as much of it as this plug-in touches
// ---------------------------------------------------------------------------

typedef int cl_int;
typedef unsigned int cl_uint;
typedef unsigned long long cl_bitfield;
typedef unsigned int cl_bool;

typedef struct _cl_context* cl_context;
typedef struct _cl_device_id* cl_device_id;
typedef struct _cl_command_queue* cl_command_queue;
typedef struct _cl_mem* cl_mem;
typedef struct _cl_program* cl_program;
typedef struct _cl_kernel* cl_kernel;
typedef struct _cl_event* cl_event;

struct cl_float4 {
    float x, y, z, w;
};

constexpr cl_int CL_SUCCESS = 0;
constexpr cl_uint CL_QUEUE_CONTEXT = 0x1090;
constexpr cl_uint CL_QUEUE_DEVICE = 0x1091;
constexpr cl_uint CL_PROGRAM_BUILD_LOG = 0x1183;
// The binary build: the array of binaries a program was built from, and the
// device name that is part of the cache key - a binary compiled for one device
// is not portable to another.
// The OpenCL 1.2 program-info block, in order: 0x1162 NUM_DEVICES, 0x1163
// DEVICES, 0x1165 BINARY_SIZES, 0x1166 BINARIES. Asking 0x1163 for sizes - the
// first version of this line did - reads a device pointer as a byte count and
// the allocation that follows is kOfxStatErrMemory, measured 2026-12-05.
constexpr cl_uint CL_PROGRAM_NUM_DEVICES = 0x1162;
constexpr cl_uint CL_PROGRAM_DEVICES = 0x1163;
constexpr cl_uint CL_PROGRAM_BINARY_SIZES = 0x1165;
constexpr cl_uint CL_PROGRAM_BINARIES = 0x1166;
constexpr cl_uint CL_DEVICE_NAME = 0x102B;
constexpr cl_bool CL_TRUE = 1;

struct Api {
    void* handle = nullptr;

    cl_int (*GetCommandQueueInfo)(cl_command_queue, cl_uint, std::size_t, void*, std::size_t*);
    cl_program (*CreateProgramWithSource)(cl_context, cl_uint, const char**, const std::size_t*,
                                          cl_int*);
    cl_int (*BuildProgram)(cl_program, cl_uint, const cl_device_id*, const char*,
                           void (*)(cl_program, void*), void*);
    cl_int (*GetProgramBuildInfo)(cl_program, cl_device_id, cl_uint, std::size_t, void*, std::size_t*);
    // Optional (see load()): present together on every loader this repository
    // has measured, and null together on one that has no binary support.
    cl_int (*GetProgramInfo)(cl_program, cl_uint, std::size_t, void*, std::size_t*) = nullptr;
    cl_program (*CreateProgramWithBinary)(cl_context, cl_uint, const cl_device_id*,
                                          const std::size_t*, const unsigned char**, cl_int*,
                                          cl_int*) = nullptr;
    cl_int (*GetDeviceInfo)(cl_device_id, cl_uint, std::size_t, void*, std::size_t*) = nullptr;
    cl_kernel (*CreateKernel)(cl_program, const char*, cl_int*);
    cl_int (*SetKernelArg)(cl_kernel, cl_uint, std::size_t, const void*);
    cl_int (*EnqueueNDRangeKernel)(cl_command_queue, cl_kernel, cl_uint, const std::size_t*,
                                   const std::size_t*, const std::size_t*, cl_uint, const cl_event*,
                                   cl_event*);
    cl_int (*ReleaseKernel)(cl_kernel);
    cl_int (*ReleaseProgram)(cl_program);
};

template <typename T>
bool symbol(void* handle, const char* name, T& out)
{
#if defined(_WIN32)
    // GetProcAddress answers a FARPROC, which is not a void* on a 32-bit build;
    // going through a pointer-sized integer keeps reinterpret_cast legal on both.
    const void* const found = reinterpret_cast<const void*>(
        reinterpret_cast<std::uintptr_t>(::GetProcAddress(static_cast<HMODULE>(handle), name)));
    if (found == nullptr) return false;
#else
    const void* const found = dlsym(handle, name);
    if (found == nullptr) return false;
#endif
    std::memcpy(&out, &found, sizeof(out));
    return true;
}

bool load(Api* api, std::string* why)
{
    const std::string fromEnv = oclgain::env::Value("OPENCL_LOADER_LIB");
#if defined(_WIN32)
    // The loader is OpenCL.dll in the system directory - the one every other
    // OpenCL user in the host's process came through - so the base name alone
    // reproduces the host's own resolution order instead of pinning a path.
    const char* path = fromEnv.empty() ? "OpenCL.dll" : fromEnv.c_str();
    api->handle = ::LoadLibraryA(path);
    if (api->handle == nullptr) {
        char code[48];
        std::snprintf(code, sizeof(code), " (error %lu)", ::GetLastError());
        *why = std::string("LoadLibrary(") + path + "): " + code;
        return false;
    }
#else
    const char* path = fromEnv.empty() ? "libOpenCL.so.1" : fromEnv.c_str();
    api->handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (api->handle == nullptr) {
        *why = std::string("dlopen(") + path + "): " + dlerror();
        return false;
    }
#endif
    void* h = api->handle;
    const bool resolved =
        symbol(h, "clGetCommandQueueInfo", api->GetCommandQueueInfo) &&
        symbol(h, "clCreateProgramWithSource", api->CreateProgramWithSource) &&
        symbol(h, "clBuildProgram", api->BuildProgram) &&
        symbol(h, "clGetProgramBuildInfo", api->GetProgramBuildInfo) &&
        symbol(h, "clCreateKernel", api->CreateKernel) &&
        symbol(h, "clSetKernelArg", api->SetKernelArg) &&
        symbol(h, "clEnqueueNDRangeKernel", api->EnqueueNDRangeKernel) &&
        symbol(h, "clReleaseKernel", api->ReleaseKernel) &&
        symbol(h, "clReleaseProgram", api->ReleaseProgram);
    if (!resolved) {
#if defined(_WIN32)
        char code[48];
        std::snprintf(code, sizeof(code), " (error %lu)", ::GetLastError());
        *why = std::string("the loader has no OpenCL 1.2 entry point") + code;
        ::FreeLibrary(static_cast<HMODULE>(api->handle));
#else
        *why = std::string("the loader has no OpenCL 1.2 entry point: ") + dlerror();
        dlclose(api->handle);
#endif
        api->handle = nullptr;
        return false;
    }
    // The program cache is optional: a loader without these three still renders,
    // it just compiles from source every session. A missing symbol leaves its
    // pointer null, and every use below checks for that before reading the cache.
    symbol(h, "clGetProgramInfo", api->GetProgramInfo);
    symbol(h, "clCreateProgramWithBinary", api->CreateProgramWithBinary);
    symbol(h, "clGetDeviceInfo", api->GetDeviceInfo);
    return true;
}

std::size_t roundUp(std::size_t value, std::size_t multiple)
{
    return (value + multiple - 1) / multiple * multiple;
}

// ---------------------------------------------------------------------------
// The program cache: one binary per (kernel source, device), on disk
// ---------------------------------------------------------------------------
//
// A program is built once per context (see Runtime::prepare), so no *frame*
// pays for the compiler twice in a session. Across sessions it does, and a host
// that restarts per job pays it every time. So the built program is read back
// as a binary and written to a file the next session can load with
// clCreateProgramWithBinary; a driver that refuses the binary or a cache file
// that does not match is a miss, not a failure - the source is compiled then.
//
// The file is keyed on a hash of the kernel source *and* the device name, and
// carries both in its header, because a binary is not portable between devices
// and a plug-in update must not load the previous kernel.

constexpr std::uint64_t kCacheMagic = 0x4F434C4341434831ull; // "OCLCACH1"

std::uint64_t fnv1a(const char* text)
{
    std::uint64_t hash = 0xCBF29CE484222325ull;
    for (const unsigned char* p = reinterpret_cast<const unsigned char*>(text); *p != 0; ++p) {
        hash ^= *p;
        hash *= 0x100000001B3ull;
    }
    return hash;
}

/// fopen through the safe variant on MSVC: the strict build treats C4996 as an
/// error, and Environment.h's note is why the answer is not
/// _CRT_SECURE_NO_WARNINGS.
std::FILE* openFile(const std::string& path, const char* mode)
{
#if defined(_MSC_VER)
    std::FILE* file = nullptr;
    return ::fopen_s(&file, path.c_str(), mode) == 0 ? file : nullptr;
#else
    return std::fopen(path.c_str(), mode);
#endif
}

std::string cacheDirectory()
{
    // The environment is read through Environment.h for the same reason
    // Plugin.cpp does: std::getenv's pointer is not the caller's to keep, and
    // MSVC flags it under /W4.
    const std::string fromEnv = oclgain::env::Value("OFXPLUGIN_OPENCL_CACHE_DIR");
    if (!fromEnv.empty()) return fromEnv;
    std::string base = oclgain::env::Value("TEMP");
    if (base.empty()) base = oclgain::env::Value("TMPDIR");
    if (base.empty()) base = "/tmp";
#if defined(_WIN32)
    const std::string path = base + "\\ofxplugin-opencl-cache";
    _mkdir(path.c_str());
#else
    const std::string path = base + "/ofxplugin-opencl-cache";
    ::mkdir(path.c_str(), 0700);
#endif
    return path;
}

std::string cachePath(const char* source, const char* deviceName)
{
    std::uint64_t hash = fnv1a(source);
    for (const unsigned char* p = reinterpret_cast<const unsigned char*>(deviceName); *p != 0; ++p) {
        hash ^= *p;
        hash *= 0x100000001B3ull;
    }
    char name[32];
    std::snprintf(name, sizeof(name), "%016llx.bin", static_cast<unsigned long long>(hash));
    return cacheDirectory() + "/" + name;
}

} // namespace

// ---------------------------------------------------------------------------
// Impl: the loader table plus the two programs a render may need
// ---------------------------------------------------------------------------

struct Runtime::Impl {
    struct Program {
        cl_program program = nullptr;
        cl_kernel kernel = nullptr;
        bool built = false;

        void drop()
        {
            if (kernel) api->ReleaseKernel(kernel);
            if (program) api->ReleaseProgram(program);
            kernel = nullptr;
            program = nullptr;
            built = false;
        }

        const Api* api = nullptr;
    };

    Api api;
    bool loaded = false;
    bool loadOk = false;
    std::string loadError;

    void* queue = nullptr; // identity only, never dereferenced
    cl_context context = nullptr;
    cl_device_id device = nullptr;
    Program buffers;
    Program images;

    Impl() { buffers.api = &api; images.api = &api; }

    ~Impl()
    {
        buffers.drop();
        images.drop();
        // The context, device and queue belong to the host; this plug-in never
        // retained them and never releases them. The loader handle is ours and
        // must be closed: one handle per runtime would leak on every instance.
        if (api.handle != nullptr) {
#if defined(_WIN32)
            ::FreeLibrary(static_cast<HMODULE>(api.handle));
#else
            dlclose(api.handle);
#endif
            api.handle = nullptr;
        }
    }

    void dropAll()
    {
        buffers.drop();
        images.drop();
        context = nullptr;
        device = nullptr;
        queue = nullptr;
    }

    bool build(Program& target, const char* source, const char* name, std::string* why)
    {
        // A cached binary first: a hit is the whole point of the cache, and a
        // miss (no file, another device, a driver that refuses it) falls through
        // to the source below without an error.
        if (loadBinary(target, source, name)) return true;
        cl_int err = CL_SUCCESS;
        cl_program program = api.CreateProgramWithSource(context, 1, &source, nullptr, &err);
        if (program == nullptr || err != CL_SUCCESS) {
            *why = std::string("clCreateProgramWithSource failed (") + name + ", err " +
                   std::to_string(err) + ")";
            return false;
        }
        if (api.BuildProgram(program, 1, &device, "", nullptr, nullptr) != CL_SUCCESS) {
            std::size_t size = 0;
            api.GetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, 0, nullptr, &size);
            std::vector<char> log(size + 1, '\0');
            if (size > 0) {
                api.GetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, size, log.data(),
                                        nullptr);
            }
            *why = std::string("clBuildProgram failed (") + name + "):\n" + log.data();
            api.ReleaseProgram(program);
            return false;
        }
        cl_kernel kernel = api.CreateKernel(program, name, &err);
        if (kernel == nullptr || err != CL_SUCCESS) {
            *why = std::string("clCreateKernel failed (") + name + ", err " +
                   std::to_string(err) + ")";
            api.ReleaseProgram(program);
            return false;
        }
        target.program = program;
        target.kernel = kernel;
        target.built = true;
        saveBinary(program, source);
        return true;
    }

    /// The device's own name, for the cache key. Empty when the loader cannot
    /// answer, which turns every cache lookup into a miss.
    std::string deviceName()
    {
        if (api.GetDeviceInfo == nullptr || device == nullptr) return std::string();
        std::size_t size = 0;
        if (api.GetDeviceInfo(device, CL_DEVICE_NAME, 0, nullptr, &size) != CL_SUCCESS ||
            size == 0) {
            return std::string();
        }
        std::string value(size, '\0');
        if (api.GetDeviceInfo(device, CL_DEVICE_NAME, size, value.data(), nullptr) != CL_SUCCESS) {
            return std::string();
        }
        while (!value.empty() && value.back() == '\0') value.pop_back();
        return value;
    }

    bool loadBinary(Program& target, const char* source, const char* name)
    {
        if (api.GetProgramInfo == nullptr || api.CreateProgramWithBinary == nullptr ||
            context == nullptr || device == nullptr) {
            return false;
        }
        const std::string cacheDevice = deviceName();
        if (cacheDevice.empty()) return false;
        std::vector<unsigned char> bytes;
        if (!readCache(cachePath(source, cacheDevice.c_str()), source, cacheDevice, &bytes)) {
            return false;
        }
        const std::size_t size = bytes.size();
        const unsigned char* pointer = bytes.data();
        cl_int status = CL_SUCCESS;
        cl_int err = CL_SUCCESS;
        cl_program program = api.CreateProgramWithBinary(context, 1, &device, &size, &pointer,
                                                         &status, &err);
        if (program == nullptr) {
            return false;
        }
        if (status != CL_SUCCESS || err != CL_SUCCESS) {
            api.ReleaseProgram(program);
            return false;
        }
        // A binary the driver loads but will not link is still a miss: the call
        // that decides is clBuildProgram, and its failure is why the source is
        // compiled instead.
        if (api.BuildProgram(program, 1, &device, "", nullptr, nullptr) != CL_SUCCESS) {
            api.ReleaseProgram(program);
            return false;
        }
        cl_kernel kernel = api.CreateKernel(program, name, &err);
        if (kernel == nullptr || err != CL_SUCCESS) {
            api.ReleaseProgram(program);
            return false;
        }
        target.program = program;
        target.kernel = kernel;
        target.built = true;
        return true;
    }

    void saveBinary(cl_program program, const char* source)
    {
        if (api.GetProgramInfo == nullptr) return;
        const std::string cacheDevice = deviceName();
        if (cacheDevice.empty()) return;
        // CL_PROGRAM_BINARY_SIZES + CL_PROGRAM_BINARIES, the array recipe the
        // Khronos samples use: one size per device, one caller-owned buffer per
        // device, and an array of pointers to those buffers that the driver
        // copies the binaries into. This plug-in builds for exactly one device.
        //
        // Both earlier shapes were measured wrong on 2026-12-05: passing a
        // plain buffer (whatever its size) saved a zero-filled binary the next
        // session ran as garbage, and passing one null pointer had the driver
        // write to it, which is the access violation opencl_suite took at
        // [3/9].
        cl_uint devices = 1;
        if (api.GetProgramInfo(program, CL_PROGRAM_NUM_DEVICES, sizeof(devices), &devices,
                               nullptr) != CL_SUCCESS ||
            devices == 0) {
            devices = 1;
        }
        std::vector<cl_device_id> deviceIds(devices, nullptr);
        if (api.GetProgramInfo(program, CL_PROGRAM_DEVICES,
                               devices * sizeof(cl_device_id), deviceIds.data(), nullptr) !=
            CL_SUCCESS) {
            std::fill(deviceIds.begin(), deviceIds.end(), static_cast<cl_device_id>(nullptr));
        }
        std::vector<std::size_t> sizes(devices, 0);
        if (api.GetProgramInfo(program, CL_PROGRAM_BINARY_SIZES,
                               devices * sizeof(std::size_t), sizes.data(), nullptr) !=
            CL_SUCCESS) {
            return;
        }
        std::vector<std::vector<unsigned char>> binaries(devices);
        std::vector<unsigned char*> pointers(devices, nullptr);
        for (cl_uint i = 0; i < devices; ++i) {
            if (sizes[i] > 0) {
                binaries[i].resize(sizes[i]);
                pointers[i] = binaries[i].data();
            }
        }
        if (api.GetProgramInfo(program, CL_PROGRAM_BINARIES,
                               devices * sizeof(unsigned char*), pointers.data(), nullptr) !=
            CL_SUCCESS) {
            return;
        }
        cl_uint chosen = 0;
        for (cl_uint i = 0; i < devices; ++i) {
            if (deviceIds[i] == device) {
                chosen = i;
                break;
            }
        }
        if (binaries[chosen].empty()) return;
        writeCache(cachePath(source, cacheDevice.c_str()), source, cacheDevice,
                   binaries[chosen]);
    }

    static bool readCache(const std::string& path, const char* source,
                          const std::string& cacheDevice, std::vector<unsigned char>* bytes)
    {
        std::FILE* const file = openFile(path, "rb");
        if (file == nullptr) return false;
        std::uint64_t magic = 0;
        std::uint64_t hash = 0;
        std::uint32_t nameLength = 0;
        const bool header = std::fread(&magic, sizeof(magic), 1, file) == 1 &&
                            std::fread(&hash, sizeof(hash), 1, file) == 1 &&
                            std::fread(&nameLength, sizeof(nameLength), 1, file) == 1;
        // Check the fixed header before trusting a length from the file: a
        // hostile or corrupt cache must not make render() allocate gigabytes.
        if (!header || magic != kCacheMagic || hash != fnv1a(source) ||
            nameLength > 4096) {
            std::fclose(file);
            return false;
        }
        std::string name(nameLength, '\0');
        const bool nameOk = nameLength == 0 ||
                            std::fread(name.data(), 1, nameLength, file) == nameLength;
        std::vector<unsigned char> data;
        constexpr std::size_t kMaxCacheBytes = 64u * 1024u * 1024u;
        if (nameOk) {
            unsigned char chunk[65536];
            std::size_t got = 0;
            while ((got = std::fread(chunk, 1, sizeof(chunk), file)) > 0) {
                if (data.size() + got > kMaxCacheBytes) {
                    data.clear();
                    break;
                }
                data.insert(data.end(), chunk, chunk + got);
            }
        }
        std::fclose(file);
        if (!nameOk || name != cacheDevice || data.empty()) {
            return false;
        }
        *bytes = std::move(data);
        return true;
    }

    static void writeCache(const std::string& path, const char* source,
                           const std::string& cacheDevice,
                           const std::vector<unsigned char>& binary)
    {
        std::FILE* const file = openFile(path, "wb");
        if (file == nullptr) return;
        const std::uint64_t magic = kCacheMagic;
        const std::uint64_t hash = fnv1a(source);
        const std::uint32_t nameLength = static_cast<std::uint32_t>(cacheDevice.size());
        bool ok = std::fwrite(&magic, sizeof(magic), 1, file) == 1 &&
                  std::fwrite(&hash, sizeof(hash), 1, file) == 1 &&
                  std::fwrite(&nameLength, sizeof(nameLength), 1, file) == 1 &&
                  std::fwrite(cacheDevice.data(), 1, nameLength, file) == nameLength &&
                  std::fwrite(binary.data(), 1, binary.size(), file) == binary.size();
        if (std::fclose(file) != 0) ok = false;
        (void)ok;   // a cache that cannot be written is a miss next session
    }
};

Runtime::Runtime()
    : impl_(new Impl())
{
}

Runtime::~Runtime()
{
    delete impl_;
}

bool Runtime::prepare(void* queue, bool images, std::string* why)
{
    if (queue == nullptr) {
        *why = "the host did not hand over a command queue";
        return false;
    }
    // Before the cache and the built-program checks: a test needs to fail a
    // prepare that would otherwise reload a valid program.
    if (failureInjected("build")) {
        *why = "injected clBuildProgram failure";
        return false;
    }
    if (!impl_->loaded) {
        impl_->loaded = true;
        impl_->loadOk = load(&impl_->api, &impl_->loadError);
    }
    if (!impl_->loadOk) {
        // The loader ran once and failed; every later frame gets the same answer
        // instead of reaching for function pointers that were never filled in.
        *why = impl_->loadError;
        return false;
    }
    Impl* impl = impl_;
    // Ask the queue for its context and device every time: the host may destroy
    // and recreate a queue at the same address, so pointer equality alone would
    // keep a program built for the old context.
    cl_context context = nullptr;
    if (impl->api.GetCommandQueueInfo(reinterpret_cast<cl_command_queue>(queue),
                                      CL_QUEUE_CONTEXT, sizeof(context), &context,
                                      nullptr) != CL_SUCCESS ||
        context == nullptr) {
        *why = "clGetCommandQueueInfo(CL_QUEUE_CONTEXT) failed";
        return false;
    }
    cl_device_id device = nullptr;
    if (impl->api.GetCommandQueueInfo(reinterpret_cast<cl_command_queue>(queue),
                                      CL_QUEUE_DEVICE, sizeof(device), &device,
                                      nullptr) != CL_SUCCESS ||
        device == nullptr) {
        *why = "clGetCommandQueueInfo(CL_QUEUE_DEVICE) failed";
        return false;
    }
    if (impl->queue != queue || impl->context != context || impl->device != device) {
        impl->dropAll();
        impl->queue = queue;
        impl->context = context;
        impl->device = device;
    }
    if ((images ? impl->images.built : impl->buffers.built)) return true;

    const std::string& source = images ? gainImageKernelSource() : gainKernelSource();
    return images ? impl->build(impl->images, source.c_str(), kGainImageKernelName, why)
                  : impl->build(impl->buffers, source.c_str(), kGainKernelName, why);
}

bool Runtime::enqueueGain(void* queue, void* srcBuffer, void* dstBuffer, int width, int height,
                          int offsetX, int offsetY, int pitchComponents, float gain,
                          std::string* why) const
{
    if (failureInjected("enqueue")) {
        *why = "injected clEnqueueNDRangeKernel failure";
        return false;
    }
    if (width <= 0 || height <= 0) {
        *why = "empty render window";
        return false;
    }
    Impl* impl = impl_;
    if (impl->queue != queue || !impl->buffers.built) {
        *why = "enqueueGain called before prepare(queue, false) succeeded for this queue";
        return false;
    }
    cl_mem src = reinterpret_cast<cl_mem>(srcBuffer);
    cl_mem dst = reinterpret_cast<cl_mem>(dstBuffer);
    Api& api = impl->api;
    cl_kernel kernel = impl->buffers.kernel;

    const int args[4] = {width, height, offsetX, offsetY};
    if (api.SetKernelArg(kernel, 0, sizeof(cl_mem), &src) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 1, sizeof(cl_mem), &dst) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 2, sizeof(int), &args[0]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 3, sizeof(int), &args[1]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 4, sizeof(int), &args[2]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 5, sizeof(int), &args[3]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 6, sizeof(int), &pitchComponents) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 7, sizeof(float), &gain) != CL_SUCCESS) {
        *why = "clSetKernelArg failed";
        return false;
    }

    // One work item per pixel, width rounded up to a multiple of 16 so a device
    // that prefers it gets a rectangular grid; the kernel returns early outside
    // the window, so the padding work items cost a branch and write nothing.
    const std::size_t global[2] = {roundUp(static_cast<std::size_t>(width), 16),
                                   static_cast<std::size_t>(height)};
    if (api.EnqueueNDRangeKernel(reinterpret_cast<cl_command_queue>(queue), kernel, 2, nullptr,
                                 global, nullptr, 0, nullptr, nullptr) != CL_SUCCESS) {
        *why = "clEnqueueNDRangeKernel failed";
        return false;
    }
    // Deliberately no clFinish: ofxGPURender.h says the plug-in should enqueue
    // onto the host's queue and not wait for it, and the host's own readback is
    // what turns the result into pixels.
    return true;
}

bool Runtime::enqueueGainImages(void* queue, void* srcImage, void* dstImage, int width, int height,
                                int offsetX, int offsetY, const float gain[4],
                                std::string* why) const
{
    if (failureInjected("enqueue")) {
        *why = "injected clEnqueueNDRangeKernel failure";
        return false;
    }
    if (width <= 0 || height <= 0) {
        *why = "empty render window";
        return false;
    }
    Impl* impl = impl_;
    if (impl->queue != queue || !impl->images.built) {
        *why = "enqueueGainImages called before prepare(queue, true) succeeded for this queue";
        return false;
    }
    cl_mem src = reinterpret_cast<cl_mem>(srcImage);
    cl_mem dst = reinterpret_cast<cl_mem>(dstImage);
    Api& api = impl->api;
    cl_kernel kernel = impl->images.kernel;

    const int args[4] = {width, height, offsetX, offsetY};
    if (api.SetKernelArg(kernel, 0, sizeof(cl_mem), &src) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 1, sizeof(cl_mem), &dst) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 2, sizeof(int), &args[0]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 3, sizeof(int), &args[1]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 4, sizeof(int), &args[2]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 5, sizeof(int), &args[3]) != CL_SUCCESS ||
        api.SetKernelArg(kernel, 6, sizeof(cl_float4), gain) != CL_SUCCESS) {
        *why = "clSetKernelArg failed (image kernel)";
        return false;
    }

    const std::size_t global[2] = {roundUp(static_cast<std::size_t>(width), 16),
                                   static_cast<std::size_t>(height)};
    if (api.EnqueueNDRangeKernel(reinterpret_cast<cl_command_queue>(queue), kernel, 2, nullptr,
                                 global, nullptr, 0, nullptr, nullptr) != CL_SUCCESS) {
        *why = "clEnqueueNDRangeKernel failed (image kernel)";
        return false;
    }
    return true;
}

} // namespace ocl
