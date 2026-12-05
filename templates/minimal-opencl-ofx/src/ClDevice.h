// SPDX-License-Identifier: BSD-3-Clause
//
// An OpenCL device the plug-in opens for itself.
//
// Until this file existed the template had no platform, device, context or
// queue of its own: every render went through the host's queue, and a host in
// CUDA mode (Resolve) hands over none, so the OpenCL path there could never
// run (references/improvement-backlog.md, row 82). This is the backend half:
// the plug-in enumerates the loader's platforms, picks a device, and creates
// one context and one in-order queue, which the kernel build in ClRuntime.cpp
// then uses exactly as it used the host's queue.
//
// The entry points are resolved here rather than linked, for the reason
// ClRuntime.cpp states: neither this machine nor a render node is guaranteed to
// have CL headers or an import library, and the loader is the one the host
// process already uses (OpenCL.dll, or OPENCL_LOADER_LIB).
//
// One Device per effect instance, opened on the first render that needs it and
// kept for the session: opening a context per frame is how a plug-in spends its
// render budget in the driver's context setup. A machine with no loader, no
// platform, no device or no context is a *reported* failure, not a crash - the
// caller decides between the CPU path and an error.

#pragma once

#include <cstddef>
#include <string>

namespace oclgain {

class Device {
public:
    Device();
    ~Device();
    Device(const Device&) = delete;
    Device& operator=(const Device&) = delete;

    /// Opens the loader, picks a platform and a device, then creates one
    /// context and one command queue. False with `why` set when any step
    /// fails, and `why` names the call and the loader's or driver's answer.
    bool open(std::string* why);

    bool isOpen() const;

    /// "<platform> / <device> (<device version>)", for the Device label: the
    /// operator's answer to "which device rendered this frame".
    const std::string& name() const;

    /// The queue `open` created. Not owned by the caller: it lives until this
    /// object is destroyed, because ClRuntime.cpp keys its cached programs on
    /// the queue's identity.
    void* queue() const;

    /// A device buffer of `bytes`, with no host pointer attached.
    bool createBuffer(std::size_t bytes, void** buffer, std::string* why);
    /// Blocking write of `bytes` from host memory into `buffer`.
    bool writeBuffer(void* buffer, std::size_t bytes, const void* host, std::string* why);
    /// Blocking read of `bytes` from `buffer`, starting `offset` bytes in, into
    /// host memory. The own-device path reads one render-window row at a time
    /// with this: a blocking read of the whole allocation would replace every
    /// pixel outside the window with whatever the device buffer held.
    bool readBufferRange(void* buffer, std::size_t offset, std::size_t bytes, void* host,
                         std::string* why);
    /// Blocking read of `bytes` from the start of `buffer` into host memory.
    bool readBuffer(void* buffer, std::size_t bytes, void* host, std::string* why);
    void releaseBuffer(void* buffer);

private:
    struct Impl;
    Impl* impl_;
};

} // namespace oclgain
