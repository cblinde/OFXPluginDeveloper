# OneGrade review: beyond the pipeline shape

Read-only review of [`MattGrdinic/OneGrade`](https://github.com/MattGrdinic/OneGrade) at commit
`50eadbc2fc60aa87e5c15461ac63f1288936c4e7`, cloned with `--depth 1` into
`.validation/repos/OneGrade`. All paths below are relative to that checkout. No code was copied
into this repository.

## Repository and licence

- Source is **GPL-3.0-or-later** (`LICENSE:1-3`, `THIRD-PARTY-NOTICES.md:3-5`). This is a
  read-only engineering review; the licence is why nothing is vendored or copied.
- The CMake build itself is **BSD-3-Clause** (`CMakeLists.txt:1-2`).
- Bundled OpenFX is BSD-3-Clause (`THIRD-PARTY-NOTICES.md:14-19`), ncnn is BSD-3-Clause
  (`THIRD-PARTY-NOTICES.md:23-31`), and the PP-MobileSeg-Base model is Apache-2.0
  (`THIRD-PARTY-NOTICES.md:35-42`).

## What the existing note already covers

`references/reference-projects.md:712` records the high-level shape correctly: vendored OFX 1.4
Support, a grouped parameter UI, and `OneGradePipeline.h` as the single source of truth mirrored
by Metal, OpenCL and CUDA kernels with a CPU fallback. It does not cover host stream ownership,
per-render allocation, row-pitch assumptions, OpenCL object lifetime, the CI device-code check, the
Windows installer's missing cache invalidation, or the test gap described below.

The plugin's own layout agrees with that note: `OneGradePipeline.h` is named the single source of
truth and the three kernels are named as mirrors (`README.md:328-334`), and the CPU/GPU split is
stated at `README.md:320-322`.

## Host/GPU ownership

The render entry accepts only float RGBA and throws on anything else (`src/OneGrade.cpp:3206-3216`).
The processor does not create a CUDA stream, Metal queue or OpenCL queue: it receives the host's
handles through `OFX::ImageProcessor` (`third_party/openfx/Support/include/ofxsProcessing.h:36-38`,
`:67-75`; the Support library reads them from the render arguments at
`third_party/openfx/Support/Library/ofxsImageEffect.cpp:2108-2110` and `:2174-2176`).

Each backend then casts the borrowed handle without owning it:

- CUDA: `cudaStream_t stream = static_cast<cudaStream_t>(p_Stream)` (`src/CudaKernel.cu:182`).
- Metal: `id<MTLCommandQueue> queue = static_cast<id<MTLCommandQueue>>(p_CmdQ)`
  (`src/MetalKernel.mm:223`).
- OpenCL: `cl_command_queue cmdQ = static_cast<cl_command_queue>(p_CmdQ)`
  (`src/OpenCLKernel.cpp:208`).

**The CUDA path breaks the host-stream contract.** It calls `cudaStreamSynchronize(stream)` on the
host's stream (`src/CudaKernel.cu:197`), which serialises the render and defeats the host's
pipelining. It also allocates two device buffers per render with `cudaMalloc`
(`src/CudaKernel.cu:187-194`), frees them synchronously (`:198-199`), and never checks the return
of `cudaMalloc`, `cudaMemcpyAsync` or the launch (`:187-197`). This is the clearest performance
and robustness anti-pattern in the repository.

**The OpenCL path retains host-queue state without cleanup.** It keeps static maps from
`cl_command_queue` to device id and kernel (`src/OpenCLKernel.cpp:210-211`), creates a program and
kernel on the first render for a queue (`:232-247`), and never erases the maps or releases the
program/kernel. The only release in the file is the per-render LUT buffer
(`src/OpenCLKernel.cpp:299`); there is no `clReleaseKernel` or `clReleaseProgram`. A host that
recreates its queue accumulates stale entries and leaked driver objects.

`CheckError` only prints and returns (`src/OpenCLKernel.cpp:160-163`), so a failed buffer creation
or argument setup continues into the enqueue rather than stopping the render.

**The Metal path is the better ownership example.** It caches the pipeline state per host queue
(`src/MetalKernel.mm:228-256`), creates the LUT buffer with
`newBufferWithBytes:...options:MTLResourceStorageModeShared` (`src/MetalKernel.mm:268-274`), and
releases that buffer from the command buffer's completion handler
(`src/MetalKernel.mm:298`), then commits without waiting (`:299`). The lifetime of the per-render
buffer is tied to the GPU work rather than to `render()`'s return.

**The fallback is host-selected, not a recovery path.** The descriptor advertises OpenCL only when
`OFX_SUPPORTS_OPENCLRENDER` is defined and CUDA only when `OFX_SUPPORTS_CUDARENDER` is defined
(`src/OneGrade.cpp:3725-3736`), and `processImagesCuda()` compiles to an empty body otherwise
(`src/OneGrade.cpp:328-338`). If a GPU kernel fails at render time, nothing here detects it and
re-runs the CPU path; the CPU fallback only happens when the host does not choose a GPU path.

## Frame addressing

The CPU path is pitch-safe: it uses `getPixelAddress(x, y)` for both source and destination
(`src/OneGrade.cpp:384-388`). All three GPU paths are not: they take the whole image with
`getPixelData()` and pass only `width` and `height` (`src/OneGrade.cpp:330-336`, `:344-352`,
`:358-366`), and the CUDA kernel indexes `((y*W)+x)*4` (`src/CudaKernel.cu:136-140`). Metal and
OpenCL follow the same packed-row indexing. A host that pads rows or hands a render window smaller
than the buffer would be addressed as tightly packed, so the GPU output would shear or write outside
the window even though the CPU path is correct.

This repository's GPU template already has the safer shape: it addresses through the row stride and
window offset. OneGrade is a counter-example for that rule, not a pattern to copy.

## Parameters and UI

There is one page, `definePageParam("Controls")` (`src/OneGrade.cpp:3793`), with groups
`gPreset` (`:3847`), `gMagic` (`:3897`), `gAuto` (`:3900`), `gInput` (`:4239`),
`gBalance` (`:4276`) and `gExposure` (`:4310`). This is **grouping, not paging**: the groups are
attached to the same page (`:3847`, `:3897`, `:4239`, `:4276`, `:4310`) and there is no second
page. The grouping is useful; a very large node would eventually benefit from real paging.

The strongest UI pattern is that **the role is enforced at render time, not only in the panel**:

- `nodeRole` is read at render time and forces the downstream parameters neutral
  (`src/OneGrade.cpp:3236-3244`, `:3347-3363`).
- Per-stage bypass is read at render time and forces that stage neutral
  (`src/OneGrade.cpp:3256-3272`, `:3365-3372`), so a bypassed stage is exactly a neutral stage
  and there is no second code path to keep in sync (`src/OneGrade.cpp:3740-3753`).
- `changedParam` only stamps the values a role implies on `eChangeUserEdit`
  (`src/OneGrade.cpp:3066-3078`, `:3197-3203`), so loading an older project does not overwrite
  values the user has since edited.

That is a pattern this repository should adopt wherever a mode or bypass parameter could otherwise
grow a parallel render path: grey the control for convenience, but force the render-time values from
one authoritative place.

## Backends and dispatch

Dispatch is host-chosen through `OFX::ImageProcessor`; the plugin declares the three render paths
at `src/OneGrade.cpp:299-302`. It advertises only what was compiled (`:3725-3736`), and the comment
at `:3718-3729` names the exact failure it avoids: advertising OpenCL while
`processImagesOpenCL()` was compiled to an empty function produced an unwritten destination buffer,
a black frame, not a slow one. That is the correct guard.

The CPU path and the three kernels share the same pipeline header (`README.md:330-334`), but the
CUDA, Metal and OpenCL kernels still repeat the addressing and LUT sampling; the header is the
source of truth for the maths, not for the frame layout. The dispatch has no runtime parity check
between the backends (see Tests).

## Tests

`test/pipeline_test.cpp` is a CPU-only mathematical suite: `main()` starts at
`test/pipeline_test.cpp:70`, and the file contains 45 `check()` calls covering transfer-function
round trips, LUT identity, gain/lift, roll-off, Jacobians, descriptors, Creative and Magic Grade,
region stats and the range latch. That is substantially deeper than a pixel smoke test and is the
best test idea to borrow.

The gap is that every one of those checks runs the CPU path. The only backend-related token in the
file is the word "upstream" in a comment (`test/pipeline_test.cpp:1434`); there is no CUDA, Metal or
OpenCL test, no row-pitch case, and no host-stream or queue-lifetime case. CTest registers only
`pipeline` (`CMakeLists.txt:145-148`), and CI runs `ctest` on macOS and Windows
(`.github/workflows/ci.yml:72-76`). The Windows job then checks only that the bundle contains
`sm_120` device code (`.github/workflows/ci.yml:78-90`); it never compares a GPU frame with the CPU
frame.

So "CI green" here means "the CPU maths passed and the Windows bundle contains device code", not
"the three GPU backends produce the CPU picture".

## Build/package

- **CI covers only macOS and Windows** (`.github/workflows/ci.yml:33-39`), although the README
  advertises Windows/Linux CUDA+OpenCL (`README.md:12-13`). A Linux build is supported by CMake but
  has no CI job.
- **CMake defaults CUDA off** (`CMakeLists.txt:12`). The Windows CI job explicitly turns it on
  (`-DBUILD_CUDA=ON`, `.github/workflows/ci.yml:68-70`), so a local default build compiles
  `CudaKernel.cu` out (`CMakeLists.txt:56-58`) while the README still says CUDA is available.
- **CI's device-code assertion is the strongest packaging check here.** It runs
  `cuobjdump --list-elf` over the built bundle and fails unless `sm_120` is present
  (`.github/workflows/ci.yml:78-90`), because a CUDA-less bundle still loads and renders on the
  CPU without any other test failing. That is the check this repository's CUDA packaging should
  keep, and it is worth adopting in shape.
- **The bundle carries its licences.** CMake copies the LUTs and model
  (`CMakeLists.txt:105-125`) and copies `THIRD-PARTY-NOTICES.md`, the Apache licence and the ncnn
  licence into `Contents/Resources` (`:126-143`). That is a good packaging pattern: the notices
  travel with the binary, not only with the source checkout.
- **The installers are not equivalent.** The Windows installer copies the bundle and removes the old
  `PowerGrade` bundle (`install/install-windows.bat:19-24`) but does not clear Resolve's
  `OFXPluginCacheV2.xml`. The macOS installer explicitly deletes that cache
  (`install/install-macos.command:60-72`) because a failed load writes `status="2" mtime="0" size="0"`
  and Resolve then never retries. The Windows path has the same poisoning risk with no mitigation.
- **The Makefile install target is macOS-only.** It always installs to `/Library/OFX/Plugins`
  (`Makefile:110-113`) even on Linux, while the README advertises Linux. The CMake route is the only
  correct cross-platform packaging route.

## What to adopt

1. **Render-time role/bypass enforcement.** Force the modes and bypassed stages neutral in one
   authoritative place (`src/OneGrade.cpp:3236-3244`, `:3347-3372`) and do not add a parallel
   render path per UI state (`:3740-3753`).
2. **Advertise only compiled backends.** The compile-time guards and the comment naming the black
   frame (`src/OneGrade.cpp:3718-3736`) are the pattern; a capability a build cannot honour is worse
   than no capability.
3. **Assert device code in CI.** `cuobjdump --list-elf` plus an architecture check
   (`.github/workflows/ci.yml:78-90`) catches a CUDA-less bundle that loads and renders on the CPU.
4. **Ship third-party licences inside the bundle.** `CMakeLists.txt:126-143` is the shape; a release
   archive that omits the ncnn/model notices is a licence failure, not a packaging detail.
5. **Release a per-render buffer on GPU completion.** The Metal path's completion-handler release
   (`src/MetalKernel.mm:298`) is the correct lifetime for a buffer whose data is only read by the
   command buffer.
6. **Keep a deep CPU maths suite.** The 45 checks in `test/pipeline_test.cpp` are worth borrowing as
   invariants; they catch colour errors that a pixel smoke test misses.
7. **Group parameters by pipeline stage.** One page with named groups (`src/OneGrade.cpp:3793`,
   `:3847`, `:3897`, `:4239`, `:4276`, `:4310`) is clear; the card should not become a flat list.

## What to reject

1. **Do not synchronise the host's CUDA stream.** `cudaStreamSynchronize` on the supplied stream
   (`src/CudaKernel.cu:197`) serialises the host; this repository's CUDA template should keep the
   no-sync contract.
2. **Do not allocate and free device buffers per render.** `cudaMalloc`/`cudaFree` around every frame
   (`src/CudaKernel.cu:187-199`) adds allocator churn and ignores every return code. A cached buffer
   or a checked allocation is the better pattern.
3. **Do not assume packed rows on the GPU paths.** Passing only width/height and indexing `y*W+x`
   (`src/OneGrade.cpp:330-336`, `src/CudaKernel.cu:136-140`) breaks on a padded host row; the CPU
   path's `getPixelAddress` (`src/OneGrade.cpp:384-388`) is the safe shape.
4. **Do not keep host-queue state in static maps without cleanup.** The OpenCL maps
   (`src/OpenCLKernel.cpp:210-211`) are never erased and the program/kernel are never released;
   the only release is the LUT buffer (`:299`).
5. **Do not let an OpenCL error only print.** `CheckError` returns after `fprintf`
   (`src/OpenCLKernel.cpp:160-163`); a failed allocation or argument set must fail the render.
6. **Do not copy the Windows installer's missing cache invalidation.** The macOS installer deletes
   `OFXPluginCacheV2.xml` (`install/install-macos.command:60-72`); the Windows installer does not
   (`install/install-windows.bat:19-28`).
7. **Do not claim Linux support from a macOS-only Makefile install.** `make install` writes to
   `/Library/OFX/Plugins` unconditionally (`Makefile:110-113`), and CI has no Linux job
   (`.github/workflows/ci.yml:33-39`).
8. **Do not treat a CPU-only test pass as backend correctness.** The suite is CPU-only
   (`test/pipeline_test.cpp:70`), and the CI device check proves only that `sm_120` is present
   (`.github/workflows/ci.yml:78-90`).

## Concrete follow-ups

- Add a backlog row for a **CPU/GPU parity test** on one frame, with a measured per-byte tolerance,
  instead of relying on the `sm_120` presence check alone.
- Add a **host-stream negative control** that fails if a CUDA render calls
  `cudaStreamSynchronize`, and a **row-pitch case** that renders padded rows through the GPU path.
- Add a **bundle device-code check** in the shape of `cuobjdump --list-elf` plus an architecture
  assertion, if the CUDA bundle does not already have one.
- Add a **Windows installer/cache invalidation** follow-up only if this tree ships an installer; the
  macOS script's cache deletion is the reference, not a Resolve-wide claim.
- Add a **Linux CI job** before claiming Linux support, and make any install path OS-specific rather
  than copying `/Library/OFX/Plugins`.
- Borrow OneGrade's 45 CPU maths checks as invariants for this tree's colour pipeline, while keeping
  the existing GPU contract tests.
- Close backlog row 127 with this note; the strongest patterns are role/bypass enforcement at render
  time, advertise-only-compiled backends, the CI device-code assertion, and licence-bearing bundles.
