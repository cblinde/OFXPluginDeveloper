# The OpenCL backend a plug-in owns

`templates/minimal-opencl-ofx` has two places its kernels can run: the host's
queue, when the host enables OpenCL, and a context and queue the plug-in opens
itself, when it does not. The first is Resolve's OpenCL mode and every host that
hands a `cl_command_queue`; the second is every other host, including a CUDA-mode
Resolve that sets `opencl=0` and a null queue - which is what this repository
measured on 2026-11-27 and again on 2026-12-02
([`resolve-host-return.log`](../evidence/2026-12-02-windows/resolve-host-return.log)).

The device half is `src/ClDevice.cpp` (`oclgain::Device`), the queue half is
`src/ClRuntime.cpp` (`ocl::Runtime`), and the decision between them is
`src/PathDecision.h`, a pure function of facts that a machine with no device can
test. This document is the OpenCL counterpart to
[`vulkan-compute.md`](vulkan-compute.md): both describe a backend the plug-in
owns, and both keep the host's handover as a separate, faster path.

## 1. Which queue a render uses

`DecidePath(requested, facts)` returns a `<Path, refused, reason>` triple, in this
order:

| # | Fact | Path | Reason written into the `Device` label |
|---|---|---|---|
| 1 | `OFXPLUGIN_OPENCL_MODE=cpu` | CPU | `OFXPLUGIN_OPENCL_MODE=cpu was set` |
| 2 | the host enabled OpenCL and handed a queue | OpenCL, host queue | `the host's OpenCL queue` (or `OFXPLUGIN_OPENCL_MODE=opencl was set`) |
| 2a | the host enabled OpenCL and handed **no** queue | OpenCL, host queue | `the host enabled OpenCL but handed no command queue` |
| 3 | the plug-in opened a device of its own | OpenCL, own device | `the plug-in's own OpenCL device` |
| 4 | `OFXPLUGIN_OPENCL_MODE=opencl` and no device at all | OpenCL, **refused** | `OFXPLUGIN_OPENCL_MODE=opencl was set, but this machine has no OpenCL device` |
| 5 | none of the above | CPU | `the host did not enable OpenCL and this machine has no OpenCL device` |

Row 2a is not a fallback: a host that enabled OpenCL handed a `cl_mem`, and there
is no CPU copy of those pixels, so `CheckHandover` turns the missing queue into
`kOfxStatErrValue` rather than reading a buffer handle as a `float*`. Row 4 is an
error for the same family of reasons - the operator asked for the device on a
machine that has none, and silently rendering on the CPU is how a "GPU path was
tested" claim gets made about a run that never left the loop.

`CheckHandover` is separate from `DecidePath` on purpose: it reports *faults*
(images on one image and not the other, a null buffer, a negative pitch, pitch
not a multiple of 4, different bounds origins), because a demotion is wrong where
the pixels are on the device.

## 2. The device the plug-in opens (`ClDevice.cpp`)

`LoadLibraryA("OpenCL.dll")` on Windows and `dlopen("libOpenCL.so.1")` elsewhere,
`GetProcAddress`/`dlsym` for every entry point - no SDK and no link-time
dependency, the same rule the CUDA template follows with `libcuda`. The loader is
searched in this order: `GPU` devices on any platform, then `CPU` devices, then
`CL_DEVICE_TYPE_ALL`; the first device that yields a context and an in-order queue
wins, and the name it reports is the one in the label
(`NVIDIA CUDA / NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)` on this machine).

One context, one in-order queue, created once per instance and released last: the
members are declared `oclgain::Device _ownDevice;` before `ocl::Runtime _opencl;`
so the programs die before the context they were built in. The write is blocking
on the in-order queue, the read back is blocking too, so the copy, the kernel and
the wait are one sequence with no event bookkeeping - the frame is finished when
`render()` returns.

`ownDeviceBufferUsable()` decides whether the own path can take a frame at all,
and it can only demote, because with `opencl=0` the pixels are host memory:

- a row pitch of 0 or less (a bottom-up image) - `a negative row pitch`;
- a pitch that is not a multiple of `sizeof(float)` - `a row pitch that is not a
  multiple of 4 bytes`;
- a source and destination pitch that differ - `the source and destination row
  pitches differ` (the buffer kernel takes one pitch for both images, the rule
  `PathDecision.h` already applies to the host-queue handover);
- bounds that start at different pixels - `the source and destination bounds
  start at different pixels` (the kernel addresses both buffers from one origin);
- an image with no rows - `an image with no rows`;
- no `kOfxImagePropData` - `no host pixel buffer`.

The label then reads `CPU - the plug-in's own device cannot take this buffer:
<why>` instead of `CPU - the plug-in's own OpenCL device`, so the reason a frame
stayed on the CPU is in the report and not in a guess.

The read back is one render-window row at a time (`Device::readBufferRange`, at
`(offsetY + row) * dstPitch + offsetX * 16`), because the destination buffer is
never seeded with the host image: a blocking read of the whole allocation would
replace every pixel outside the window with uninitialised device memory, and the
other two paths (the CPU loop and the host's queue) leave those pixels alone.
That is the first defect the 2026-12-05 review found; the second is the pitch and origin above.
The suite's `[5b/9]` and `[5c/9]` cases render exactly those two handovers.

A failure inside the device path (a refused context, a driver error, a read back
that does not complete) is thrown as `kOfxStatErrUnsupported` with the driver's
words in the log *and* in the label (`OpenCL - failed: <why>`): a host that
swallows the log still shows the reason in its parameter report.

## 3. The host's queue stays the fast path

With `opencl=1` the plug-in does what it always did: it takes the `cl_mem` from
`kOfxImagePropData` (Buffers) or the `image2d_t` from
`kOfxImageEffectPropOpenCLImage` (Images), enqueues on the host's queue, and
returns without `clFinish` - the host owns the wait. Nothing is copied, which is
why this path is kept rather than replaced by the own device: the measured cost
of the own path's two copies is a transport number
([`opencl-handover-timing.log`](../evidence/2026-11-28-windows/opencl-handover-timing.log)),
and a host that hands a queue has already paid for the buffers.

The own-device path reuses the same kernel and the same addressing arithmetic in
`ClRuntime.cpp`; the difference is only where the buffers live (device memory
allocated here, filled from host memory, read back).

## 4. The program cache

The first frame in a session used to compile the kernel. Now the built binary is
kept and loaded on the next session:

- path: `%TEMP%\ofxplugin-opencl-cache\<hash>.bin`, or
  `OFXPLUGIN_OPENCL_CACHE_DIR` when that is set; the directory is created on
  first write;
- key: FNV-1a over the kernel source, mixed with the device name, so a driver
  change or a kernel edit is a different file;
- header: magic `0x4F434C4341434831` (`OCLCACH1`) and the device name, checked on
  read - a header that does not match is a miss, never an error;
- load: `clCreateProgramWithBinary` + `clBuildProgram`; any failure in either
  falls back to `clCreateProgramWithSource`, so a stale or foreign binary costs
  time, not a frame;
- save: `CL_PROGRAM_NUM_DEVICES`, then `CL_PROGRAM_BINARY_SIZES`, then
  `CL_PROGRAM_BINARIES` into caller-owned buffers - the array recipe from the
  Khronos samples. Two other shapes were measured wrong on 2026-12-05: passing a
  plain buffer saved a zero-filled binary the next session ran as garbage, and
  passing one null pointer had the driver write to it (the access violation the
  suite took at `[3/9]`). Reading `CL_PROGRAM_DEVICES` (`0x1163`) where
  `CL_PROGRAM_BINARY_SIZES` (`0x1165`) belongs returned a device pointer as a
  byte count, and the allocation that followed came back as `kOfxStatErrMemory`.

## 5. What proves it

`templates/minimal-opencl-ofx/test/run-tests.bat`, run on Windows on 2026-12-05
with MSVC 14.50 and the driver's own loader, on platform `NVIDIA CUDA` and device
`NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`:

- `opencl_suite`: **54 checks, 0 failed** after the window read-back fix. Case `[3/9]`,
  "the plug-in's own device, with the host offering no queue", renders with
  `opencl=0` and no `pOpenCLCmdQ`, answers `kOfxStatOK`, and the frame is the
  source times two bit for bit while the `cl_mem` the host had ready stays
  untouched; the label reads `OpenCL - the plug-in's own OpenCL device (NVIDIA
  CUDA / NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA))`. `[5b/9]` renders a window
  (`9,6..37,33`) through the own device and requires the previous frame outside
  it; `[5c/9]` insets the source by 2 pixels, so its pitch and bounds origin
  differ from the destination's, requires the CPU demotion (`cannot take this
  buffer`, the pitch reason) and the correct frame. On the old code the same
  suite reported **54 checks, 4 failed** (29, 35, 36, 37): the outside-window
  pixels, both inset checks and the label. Logs:
  [`suite-before.log`](../evidence/2026-12-05-review/opencl/suite-before.log) and
  [`after.log`](../evidence/2026-12-05-review/opencl/after.log).
- exit status: no OpenCL device is **77**, not 2, in both runners and in the
  suite; a missing toolchain, or `RUN_VALGRIND=1` with valgrind absent, is 1.
  `run-tests.sh`, `windows.yml` and `linux.yml` map only 77 to a named hole,
  and the Windows step compares `%ERRORLEVEL%` exactly (`if errorlevel 2` is also
  true for 3). The runner really returned 77 with a loader path that does not
  exist ([`bat-no-device.log`](../evidence/2026-12-05-review/opencl/bat-no-device.log)),
  and the suite alone returns 77 with `OPENCL_LOADER_LIB` pointing nowhere.
- `opencl_path_test`: **31 checks, 0 failed**, with no device, no loader and no
  SDK - every row of the table in §1, including the refusal.
- the contract harness: **124 x 3, 0 failed** and **100** on the forced-CPU
  profile.
- the cache: the first run wrote two binaries into the cache directory (2025 and
  2969 bytes); a second run of the same suite rendered the same checks with
  the exact frame and left both files' bytes and timestamps unchanged, so it
  loaded them instead of compiling
  ([`opencl-program-cache.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-program-cache.log)).

Both logs are one pass:
[`opencl-own-device.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.log)
and its machine-readable summary
[`opencl-own-device.json`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.json),
and the repository's own gate ran the same runner in the same pass: `./run-tests.sh`
exits 0 with its own `opencl_suite` line inside
[`run-tests-full.log`](../evidence/2026-12-05-windows/opencl-own-device/run-tests-full.log),
so the checks above are the checks `./run-tests.sh` and CI make.

What this does **not** prove: that a host hands this plug-in a queue (none here
has: Resolve Studio 21.2.1.7 rendered the template on 2026-12-05 with `opencl=0`
and a null `pOpenCLCmdQ`, `verification-status.md` section 6), that the own path is faster
or slower than the host's (the two copies are unmeasured against a host queue),
or that a driver other than NVIDIA's accepts the cached binary. The host run
itself waits for a repeatable framework (`resolve-automation.md` §14), and the
two transports stay where they were: the queue is now the plug-in's to choose,
which is what they needed.

### 2026-12-06: the padded-row host shape

This is a new run on the same Windows machine, not a correction to the
2026-12-05 result above: platform `NVIDIA CUDA`, device
`NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`. `opencl_suite` reports
**60 checks, 0 failed**. The new `[7b/9]` profile first renders padded
`rowBytes` through the host's `cl_mem` and compares against the host's pitched
read-back (`max delta 0`), then hands the plug-in padded rows with a negative
pitch and a common nonzero bounds origin and requires a refusal with no device
write (checks 57-58). The earlier 2026-12-05 run with 54 checks, and every
earlier dated result, remains as recorded. Log:
[`opencl-suite.log`](../evidence/2026-12-06-opencl-host-shape/opencl-suite.log).

### 2026-12-06: failed build and enqueue

A new run on the same Windows machine, extending the 60-check record above
rather than correcting it: platform `NVIDIA CUDA`, device
`NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`. `opencl_suite` reports
**77 checks, 0 failed**. The new `[7c/9]` profile renders a baseline, then
injects a `clBuildProgram` failure and separately a
`clEnqueueNDRangeKernel` failure. Each render must return an error status,
name the injected call in the `Device` label (`OpenCL - failed: injected …`),
leave the baseline pixels untouched (`max delta 0`) and publish no black
frame; the same instance then renders normally after the fault is cleared.
The earlier 2026-12-06 60-check profile and every earlier dated result remain
as recorded. Log:
[`opencl-suite.log`](../evidence/2026-12-06-opencl-failure/opencl-suite.log).

### 2026-12-06: one maths source for the generated kernels

A further run on the same machine, not a correction to either 2026-12-06
record above: platform `NVIDIA CUDA`, device
`NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`. `opencl_suite` reports
**80 checks, 0 failed**. `GainMaths.h` is now the single definition of the
operation, and `GainKernelGenerator.cpp` lowers it into both the buffer and
`image2d_t` kernel strings; the CPU loop and the suite's expected frame use the
same definition. The new `[4b/9]` profile checks the generated RGB multiply
and carried alpha, then compares the generated-kernel frame with the CPU maths
(`max delta 0`). This is a prototype in this template, not a widened generator.
The 77-check `[7c/9]` and 60-check `[7b/9]` records remain as recorded. Log:
[`opencl-suite.log`](../evidence/2026-12-06-opencl-maths/opencl-suite.log).

## 6. Environment variables

| Variable | Values | Effect |
|---|---|---|
| `OFXPLUGIN_OPENCL_MODE` | `auto` (default), `cpu`, `opencl` / `gpu` | forces a path; `cpu` also drops the OpenCL capabilities from `describe()`, `opencl` on a machine with no device is refused with the reason in the label |
| `OFXPLUGIN_OPENCL_CACHE_DIR` | a directory | where the program cache lives; default `%TEMP%\ofxplugin-opencl-cache` |
