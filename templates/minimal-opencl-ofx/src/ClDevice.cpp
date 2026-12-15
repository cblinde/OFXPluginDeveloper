// SPDX-License-Identifier: BSD-3-Clause
#include "ClDevice.h"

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

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

#include "Environment.h"

// glibc 2.34 moved dlopen/dlsym/dlerror into libc and versioned them
// GLIBC_2.34; the old GLIBC_2.2.5 compatibility symbols are still in libc. The
// glibc floor this repository gates on is 2.17, so the old version is asked for
// explicitly - ClRuntime.cpp carries the measurement of what the 2.34 default
// did to the bundle.
#if defined(__GLIBC__) && !defined(__UCLIBC__)
__asm__(".symver dlopen,dlopen@GLIBC_2.2.5");
__asm__(".symver dlsym,dlsym@GLIBC_2.2.5");
__asm__(".symver dlerror,dlerror@GLIBC_2.2.5");
// dlclose is the one this file needs that ClRuntime.cpp does not, and it is the
// one that was missed: without the directive the bundle asked for GLIBC_2.34 on
// a 2.34 build host and the gate's 2.17 floor failed it (CI run 47535148823).
__asm__(".symver dlclose,dlclose@GLIBC_2.2.5");
#endif

namespace oclgain {
namespace {

// ---------------------------------------------------------------------------
// The OpenCL 1.2 ABI, as much of it as opening a device needs
// ---------------------------------------------------------------------------

typedef int cl_int;
typedef unsigned int cl_uint;
typedef unsigned long long cl_bitfield;
typedef unsigned long long cl_device_type;
typedef unsigned long long cl_mem_flags;
typedef unsigned long long cl_command_queue_properties;
typedef unsigned int cl_bool;

typedef struct _cl_platform_id* cl_platform_id;
typedef struct _cl_device_id* cl_device_id;
typedef struct _cl_context* cl_context;
typedef struct _cl_command_queue* cl_command_queue;
typedef struct _cl_mem* cl_mem;
typedef struct _cl_event* cl_event;

constexpr cl_int CL_SUCCESS = 0;
constexpr cl_uint CL_PLATFORM_NAME = 0x0902;
constexpr cl_uint CL_DEVICE_NAME = 0x102B;
constexpr cl_uint CL_DEVICE_VERSION = 0x102F;
constexpr cl_device_type CL_DEVICE_TYPE_CPU = 1ull << 1;
constexpr cl_device_type CL_DEVICE_TYPE_GPU = 1ull << 2;
constexpr cl_device_type CL_DEVICE_TYPE_ALL = 0xFFFFFFFFull;
constexpr cl_mem_flags CL_MEM_READ_WRITE = 1ull << 0;
constexpr cl_bool CL_TRUE = 1;

struct Api {
    void* handle = nullptr;

    cl_int (*GetPlatformIDs)(cl_uint, cl_platform_id*, cl_uint*);
    cl_int (*GetPlatformInfo)(cl_platform_id, cl_uint, std::size_t, void*, std::size_t*);
    cl_int (*GetDeviceIDs)(cl_platform_id, cl_device_type, cl_uint, cl_device_id*, cl_uint*);
    cl_int (*GetDeviceInfo)(cl_device_id, cl_uint, std::size_t, void*, std::size_t*);
    cl_context (*CreateContext)(const cl_bitfield*, cl_uint, const cl_device_id*,
                                void (*)(const char*, const void*, std::size_t, void*), void*,
                                cl_int*);
    cl_command_queue (*CreateCommandQueue)(cl_context, cl_device_id,
                                           cl_command_queue_properties, cl_int*);
    cl_mem (*CreateBuffer)(cl_context, cl_mem_flags, std::size_t, void*, cl_int*);
    cl_int (*EnqueueWriteBuffer)(cl_command_queue, cl_mem, cl_bool, std::size_t, std::size_t,
                                 const void*, cl_uint, const cl_event*, cl_event*);
    cl_int (*EnqueueReadBuffer)(cl_command_queue, cl_mem, cl_bool, std::size_t, std::size_t,
                                void*, cl_uint, const cl_event*, cl_event*);
    cl_int (*ReleaseMemObject)(cl_mem);
    cl_int (*ReleaseCommandQueue)(cl_command_queue);
    cl_int (*ReleaseContext)(cl_context);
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

/// One loader, opened once per Device, with the entry points this file needs.
bool load(Api* api, std::string* why)
{
    const std::string fromEnv = env::Value("OPENCL_LOADER_LIB");
#if defined(_WIN32)
    const char* path = fromEnv.empty() ? "OpenCL.dll" : fromEnv.c_str();
    api->handle = ::LoadLibraryA(path);
    if (api->handle == nullptr) {
        char code[48];
        std::snprintf(code, sizeof(code), " (error %lu)", ::GetLastError());
        *why = std::string("LoadLibrary(") + path + ")" + code;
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
    void* const h = api->handle;
    const bool resolved =
        symbol(h, "clGetPlatformIDs", api->GetPlatformIDs) &&
        symbol(h, "clGetPlatformInfo", api->GetPlatformInfo) &&
        symbol(h, "clGetDeviceIDs", api->GetDeviceIDs) &&
        symbol(h, "clGetDeviceInfo", api->GetDeviceInfo) &&
        symbol(h, "clCreateContext", api->CreateContext) &&
        symbol(h, "clCreateCommandQueue", api->CreateCommandQueue) &&
        symbol(h, "clCreateBuffer", api->CreateBuffer) &&
        symbol(h, "clEnqueueWriteBuffer", api->EnqueueWriteBuffer) &&
        symbol(h, "clEnqueueReadBuffer", api->EnqueueReadBuffer) &&
        symbol(h, "clReleaseMemObject", api->ReleaseMemObject) &&
        symbol(h, "clReleaseCommandQueue", api->ReleaseCommandQueue) &&
        symbol(h, "clReleaseContext", api->ReleaseContext);
    if (!resolved) {
        *why = "the loader has no OpenCL 1.2 entry point this plug-in needs";
        return false;
    }
    return true;
}

std::string text(const Api& api, cl_platform_id platform, cl_device_id device, cl_uint what,
                 bool platformInfo)
{
    std::size_t size = 0;
    const cl_int got = platformInfo
                           ? api.GetPlatformInfo(platform, what, 0, nullptr, &size)
                           : api.GetDeviceInfo(device, what, 0, nullptr, &size);
    if (got != CL_SUCCESS || size == 0) return "<unknown>";
    std::string value(size, '\0');
    const cl_int read = platformInfo
                            ? api.GetPlatformInfo(platform, what, size, value.data(), nullptr)
                            : api.GetDeviceInfo(device, what, size, value.data(), nullptr);
    if (read != CL_SUCCESS) return "<unknown>";
    while (!value.empty() && value.back() == '\0') value.pop_back();
    return value;
}

} // namespace

// ---------------------------------------------------------------------------
// Impl: the loader table, the chosen platform and device, the context and queue
// ---------------------------------------------------------------------------

struct Device::Impl {
    Api api;
    bool loaded = false;
    bool loadOk = false;
    std::string loadError;
    std::string name;

    cl_context context = nullptr;
    cl_command_queue queue = nullptr;

    ~Impl()
    {
        // The queue first: ClRuntime.cpp caches its programs per queue and the
        // effect instance drops the Runtime before this object is destroyed, so
        // nothing is still holding a program here.
        if (queue != nullptr) api.ReleaseCommandQueue(queue);
        if (context != nullptr) api.ReleaseContext(context);
        if (api.handle != nullptr) {
#if defined(_WIN32)
            ::FreeLibrary(static_cast<HMODULE>(api.handle));
#else
            dlclose(api.handle);
#endif
        }
    }
};

Device::Device()
    : impl_(new Impl())
{
}

Device::~Device()
{
    delete impl_;
}

bool Device::isOpen() const
{
    return impl_->queue != nullptr;
}

const std::string& Device::name() const
{
    return impl_->name;
}

void* Device::queue() const
{
    return impl_->queue;
}

bool Device::open(std::string* why)
{
    if (impl_->queue != nullptr) return true;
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
    Api& api = impl_->api;

    cl_uint platformCount = 0;
    cl_int err = api.GetPlatformIDs(0, nullptr, &platformCount);
    if (err != CL_SUCCESS || platformCount == 0) {
        *why = "clGetPlatformIDs found no platform (err " + std::to_string(err) +
               "; is an OpenCL ICD installed?)";
        return false;
    }
    std::vector<cl_platform_id> platforms(platformCount);
    if (api.GetPlatformIDs(platformCount, platforms.data(), nullptr) != CL_SUCCESS) {
        *why = "clGetPlatformIDs refused the list";
        return false;
    }

    // The selection rule, in order: the first GPU on the first platform that
    // has one, then the first CPU, then whatever a platform calls its default.
    // A GPU first is the same preference a host's "Auto" compute API makes; a
    // CPU device (PoCL, the open-source CPU runtime) is a real device and is
    // what a machine without a vendor driver offers.
    cl_platform_id platform = nullptr;
    cl_device_id device = nullptr;
    const cl_device_type kinds[3] = {CL_DEVICE_TYPE_GPU, CL_DEVICE_TYPE_CPU, CL_DEVICE_TYPE_ALL};
    for (const cl_device_type kind : kinds) {
        for (cl_uint index = 0; index < platformCount && device == nullptr; ++index) {
            cl_uint count = 0;
            if (api.GetDeviceIDs(platforms[index], kind, 0, nullptr, &count) != CL_SUCCESS ||
                count == 0) {
                continue;
            }
            std::vector<cl_device_id> devices(count);
            if (api.GetDeviceIDs(platforms[index], kind, count, devices.data(), nullptr) !=
                CL_SUCCESS) {
                continue;
            }
            platform = platforms[index];
            device = devices[0];
        }
        if (device != nullptr) break;
    }
    if (device == nullptr) {
        *why = "the loader's " + std::to_string(platformCount) +
               " platform(s) list no device";
        return false;
    }

    err = CL_SUCCESS;
    const cl_context context = api.CreateContext(nullptr, 1, &device, nullptr, nullptr, &err);
    if (context == nullptr || err != CL_SUCCESS) {
        *why = "clCreateContext failed (err " + std::to_string(err) + ")";
        return false;
    }
    err = CL_SUCCESS;
    const cl_command_queue commandQueue = api.CreateCommandQueue(context, device, 0, &err);
    if (commandQueue == nullptr || err != CL_SUCCESS) {
        api.ReleaseContext(context);
        *why = "clCreateCommandQueue failed (err " + std::to_string(err) + ")";
        return false;
    }

    impl_->context = context;
    impl_->queue = commandQueue;
    impl_->name = text(api, platform, device, CL_PLATFORM_NAME, true) + " / " +
                  text(api, platform, device, CL_DEVICE_NAME, false) + " (" +
                  text(api, platform, device, CL_DEVICE_VERSION, false) + ")";
    return true;
}

bool Device::createBuffer(std::size_t bytes, void** buffer, std::string* why)
{
    if (impl_->context == nullptr) {
        *why = "createBuffer called before open() succeeded";
        return false;
    }
    cl_int err = CL_SUCCESS;
    const cl_mem mem = impl_->api.CreateBuffer(impl_->context, CL_MEM_READ_WRITE, bytes, nullptr,
                                               &err);
    if (mem == nullptr || err != CL_SUCCESS) {
        *why = "clCreateBuffer(" + std::to_string(bytes) + " bytes) failed (err " +
               std::to_string(err) + ")";
        return false;
    }
    *buffer = mem;
    return true;
}

bool Device::writeBuffer(void* buffer, std::size_t bytes, const void* host, std::string* why)
{
    if (impl_->queue == nullptr || buffer == nullptr) {
        *why = "writeBuffer called without an open device and a buffer";
        return false;
    }
    const cl_int err = impl_->api.EnqueueWriteBuffer(
        impl_->queue, reinterpret_cast<cl_mem>(buffer), CL_TRUE, 0, bytes, host, 0, nullptr,
        nullptr);
    if (err != CL_SUCCESS) {
        *why = "clEnqueueWriteBuffer failed (err " + std::to_string(err) + ")";
        return false;
    }
    return true;
}

bool Device::readBufferRange(void* buffer, std::size_t offset, std::size_t bytes, void* host,
                             std::string* why)
{
    if (impl_->queue == nullptr || buffer == nullptr) {
        *why = "readBufferRange called without an open device and a buffer";
        return false;
    }
    // Blocking, and on the same in-order queue the kernel was enqueued on: this
    // is what waits for the gain without a clFinish of its own.
    const cl_int err = impl_->api.EnqueueReadBuffer(
        impl_->queue, reinterpret_cast<cl_mem>(buffer), CL_TRUE, offset, bytes, host, 0, nullptr,
        nullptr);
    if (err != CL_SUCCESS) {
        *why = "clEnqueueReadBuffer failed (err " + std::to_string(err) + ")";
        return false;
    }
    return true;
}

bool Device::readBuffer(void* buffer, std::size_t bytes, void* host, std::string* why)
{
    return readBufferRange(buffer, 0, bytes, host, why);
}

void Device::releaseBuffer(void* buffer)
{
    if (buffer != nullptr && impl_->context != nullptr) {
        impl_->api.ReleaseMemObject(reinterpret_cast<cl_mem>(buffer));
    }
}

} // namespace oclgain
