# The performance model

What costs time on the host and in the kernel, the measured numbers, and how to prove what you built.

<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 132-401 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 423-478 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 1-26 -->
## Best Practices and Performance

A review of this repository and of the reference projects that already ship
GPU-accelerated OFX plugins, reduced to rules you can act on. Every claim
carries an evidence grade, because the difference between "the spec says" and
"someone's blog says" is the difference between a bug you can fix and a bug you
cannot reproduce.

| Grade | Meaning |
| --- | --- |
| **[S]** | Verified by reading `OFX_Release_1.5.1` source (`include/`, `Support/`) while writing this |
| **[M]** | Measured here with the real toolchain (nvcc 12.9.41 / 13.0.48, GCC 13.3, CMake 3.31.6 / 4.4.4) — static and PTX level, and since 2026-11-24 also on an RTX 3060 through `templates/minimal-cuda-ofx/test/gpu-kernel-test.cu` |
| **[D]** | Stated by official documentation (OpenFX reference, NVIDIA CUDA C++ Best Practices Guide) |
| **[R]** | Stated by a reference project's own README/source |
| **[A]** | Arithmetic derived from a formula in this document |
| **[U]** | Not verified here — treat as a hypothesis and measure it yourself |

Only the gain kernel is benchmarked, and only on one RTX 3060 (2026-11-24): its
throughput, the CPU loop it replaces and the cost of a frame copy are tabulated in
[`../README.md`](../README.md) §"What has actually been verified", with the raw run in
[`t6-throughput.log`](../evidence/2026-11-24-windows/t6-throughput.log). Every other performance statement here — about a
model, a tiled inference, another GPU, a host's scheduling — is reasoning, and the
**[U]** grade marks it as such.

---

## 1. The cost model: what actually costs time

**The GPU path is the first path, not the fallback.** For anything
compute-bound — a convolution, a model run per frame, an iterative solver —
write the GPU path first and keep the CPU path as its comparison and as what
runs when the host gives no device. The table below decides whether the GPU path
pays on your frame; it does not decide whether to have one. The model case, with
the provider and its packaging, is `ai-architectures-and-runtimes.md` §4 and §6.

Before optimising, know the shape of the budget. One render action, 1920×1080
RGBA32F, one thread per pixel:

| Cost | Scale | Notes |
| --- | --- | --- |
| Host overhead before your code (fetch image, params, suite calls) | µs–ms | Dominated by the host, not you. Unfixable from inside. |
| Your per-render CPU work (allocation, attribute queries, launch) | µs | Everything here is per *frame*, so it is multiplied by frames×threads. |
| Kernel execution | 10s–100s of µs for elementwise work | Memory-bound: bytes touched ÷ achievable bandwidth. |
| Synchronisation (only when the host gave no stream) | µs–ms | Blocks the calling thread until the GPU is idle. |
| A stray `cudaMemcpy` device→host→device | ms | The single most common accidental cost. |

**[A]** The elementwise floor: RGBA32F reads 16 B and writes 16 B per pixel, so
1920×1080 (2.07 Mpix) moves ≈66 MB. At 1 TB/s that is ≈66 µs; at 400 GB/s,
≈166 µs. If your measured kernel time is far above that, you are not
bandwidth-limited, you are doing something else wrong. If it is far *below*,
you are probably not writing the pixels you think you are.

**[A]** Launch overhead is fixed per launch, so the number of launches per frame
is the thing to control. One launch for a 1080p frame is nothing; one launch per
row is 1080× the overhead. For elementwise work, the whole frame in one grid is
almost always right.

### What CI times, and what it compares

`tools/bench-frames.py` is the one measurement that runs without a device, and since `testing-layers.md` §9 a workflow job holds it to a committed baseline. The matrix is
small on purpose: `minimal-ofx`, three sizes (`1920x1080`, `3840x2160`, `96x54`),
30 frames after 5 warm-up frames, through `testkit/bench_main.cpp` - one
`render()` call is the measured unit, as everywhere else in that tool.

The committed file is `tests/bench/cpu-baseline.json`, and it holds **ratios to
1920x1080**, not milliseconds. A millisecond figure is a fact about the machine
that produced it; the ratio between two sizes in the same run is the part a
change can be blamed for. On the machine that wrote it: 1080p is the reference,
4K is `3.7897` times its median, the 96x54 thumbnail `0.0087` times it
([`baseline-run.log`](../evidence/2026-12-03-bench-matrix/baseline-run.log)).
The tolerance is `2.0`, written inside the file: a row whose ratio more than
doubles is called a regression and names itself, which is the scale of a lost
cache, a per-frame allocation or a dropped thread. It is deliberately not a 10%
alarm - on a shared runner that would fire on noise and be relaxed until it
proved nothing.

The comparison's own behaviour is tested without a bundle: eleven cases in
`--selftest`, including a row exactly at the tolerance (passes), one step over
it (fails, named), a baseline row this run did not measure (a note) and a
tolerance of `1.0` (refused, because it cannot call anything slower). A run
against a baseline whose 4K ratio was edited down to `1.5` fails with
`ReferenceGain (CPU) 3840x2160: 4.28x its 1920x1080, baseline 1.50x` and exit 1
([`compare-regression.log`](../evidence/2026-12-03-bench-matrix/compare-regression.log)),
while the unedited baseline passes ([`compare-pass.log`](../evidence/2026-12-03-bench-matrix/compare-pass.log)).
Before the mode existed the same test was a usage error, exit 2,
`unrecognized arguments: --selftest`
([`before.log`](../evidence/2026-12-03-bench-matrix/before.log)).

**What it does not prove.** Not the absolute frame rate of any machine, not a
10% drift, and nothing about the GPU paths: a runner has no device, so the CUDA,
OpenCL and Vulkan rows are absent from the job and stay hand-measured. A
regression in a *small* row is also invisible while its ratio stays under the
tolerance - the matrix bounds the shape, not every constant.

**Per action, not only per frame.** A frame time hides what `describe`,
`describeInContext`, `createInstance` or an instance change cost, and on a small
frame those are a large fraction of the run. `openfx-runner`'s
`EnableTimers`/`FinishTimers` accumulates one duration per action name and prints
the table; on the 2026-12-08 run one 64x64 frame through the reference filter
cost `OfxImageEffectActionRender` 100.4 µs, `OfxActionLoad` 66.4 µs,
`OfxImageEffectActionDescribeInContext` 49.1 µs, `OfxActionDescribe` 25.9 µs,
`OfxActionCreateInstance` 14.1 µs, `OfxImageEffectActionGetRegionOfDefinition`
12.2 µs, `OfxActionUnload` 10.9 µs and `OfxActionDestroyInstance` 8.9 µs
([`report.json`](../evidence/2026-12-08-openfx-runner/report.json)) - the one-off
actions together cost more than the render, which is exactly the part a frame
timer cannot see. These are one host's clock around a plug-in that does one
multiply: an attribution, not a benchmark, and no Resolve or Natron per-action
timing exists here.

---

## 2. Host-side practices

### 2.1 Never allocate per frame if the size did not change

`cudaMalloc`/`cudaFree` are synchronising, globally serialising operations **[D]**.
Calling them inside a render action makes your plugin a pipeline barrier: the
host cannot overlap anything with you, and every other GPU node in the graph
stalls behind your allocation.

The template avoids this entirely by never allocating — it renders in place
into the host's buffer. The moment you need scratch memory (blur, LUT, FFT),
follow the pattern:

- keep a per-instance cache keyed on `(bytes, device)`,
- grow-only, never free inside `render()`,
- free in the destructor and in `purgeCaches()` (`kOfxActionPurgeCaches`, which
  exists precisely for this **[S]**).

`ImageProcessor::preProcess()` is the natural place for per-render setup and
`postProcess()` for teardown; both are called once per render, around the
dispatch, in `ofxsProcessing.h` **[S]** — they are *not* per thread.

### 2.2 Your GPU path is called once per render — do not thread it yourself

`ImageProcessor::process()` dispatches exactly once:

```cpp
if (_isEnabledOpenCLRender)      processImagesOpenCL();
else if (_isEnabledCudaRender)   processImagesCuda();
else if (_isEnabledMetalRender)  processImagesMetal();
else                             multiThread(nCPUs);   // CPU only
```

**[S]** (`Support/include/ofxsProcessing.h`). The GPU branches do **not** call
`multiThread`. So `processImagesCuda()` must launch one grid covering the whole
render window — if you launch per band, or spawn your own threads around it, you
multiply launches by the CPU count for no gain. The GPU is already parallel.

What this rules out is multiplying the *pixel* path. Work that is not pixel work
- a LUT, a histogram, tracking data - may run on the CPU while the kernel does,
and `cuda-streams-and-memory.md` §4 states the gates and the preconditions that
make that safe.

### 2.3 `supportsTiles` decides how big a window you get

With `setSupportsTiles(false)` **[S]** in the template, the host should hand you
a whole-image render window. With tiles *on*, the same effect is called many
times with small windows, and your per-launch overhead becomes the dominant cost.

Which setting is right is a property of the *effect*, not of the GPU:

- a **local** effect (blur, upscale, denoise) is computable for one window plus
  a halo, and the halo is what tiling costs. That is the trade; declare the halo
  the render actually reads (the templates' `halo` parameter plus the
  `--roi-expand` check are that pair) and budget for the launch count.
- a **global** effect (object detection, NMS, a letterbox scale taken from the
  window's aspect, a frame-wide statistic) has no finite halo that makes a
  window self-sufficient. Turning tiles on does not merely make it slower, it
  makes it inconsistent: the scale changes between windows, an object on a tile
  border is seen twice, half each time, and any per-window state multiplies.
  `setSupportsTiles(false)` — and `setSupportsMultiResolution(false)` with it,
  because a proxy render is a different scale — is then the only setting under
  which the output is defined.

Also note: `templates/onnx-inference-ofx` refuses a window that is not inside the
source **or** the destination bounds — `render()` throws `kOfxStatErrValue` for
either, so the host's error channel carries it instead of a frame that merely
looks rendered. An older form of this template returned quietly, and the
distinction is the point: a silent return turns "the host handed me a window I
cannot write" into a frame that is not drawn while the status says success. If you
keep a quiet return anywhere, log it once before assuming the GPU failed.

### 2.4 Do not add threads to the CPU path

The Support library already slices the render window into contiguous row bands
and runs them on `nCPUs` threads, where
`nCPUs = clamp((min(width,4096) × height) / 4096, 1, getNumCPUs())` **[S]**.
`multiThreadProcessImages` is therefore called concurrently, once per band, with
the full width and a slice of rows. Adding a thread pool inside it nests
oversubscription.

What *is* worth optimising there: the inner loop. `OFX::Image::getPixelAddress(x,y)`
is declared in the header and **defined out of line** **[S]**, so calling it per
pixel is a real function call per pixel through the Support library. Hoist the
row pointer:

```cpp
for (int y = window.y1; y < window.y2; ++y) {
    const float* srcRow = _src ? static_cast<const float*>(_src->getPixelAddress(window.x1, y)) : nullptr;
    float* dstRow = static_cast<float*>(_dstImg->getPixelAddress(window.x1, y));
    for (int x = 0; x < window.x2 - window.x1; ++x, srcRow += 4, dstRow += 4) { … }
}
```

The template now does exactly this: `multiThreadProcessImages` calls
`getPixelAddress` once per row and walks `srcRow`/`dstRow` through the pixel loop
**[S]**. The pixel arithmetic is untouched (same four multiplies, same order), and
a host comparison of the old per-pixel form against the hoisted form over 1,464 **[M]**
pixel components produced bit-identical output. The speedup is still
**[U]**: it depends on whether the host's build inlines `getPixelAddress`, which
LTO changes.

### 2.5 Abort checks belong per row, not per pixel

`_effect.abort()` is a suite call, and the host sets it when the user cancels.
Checking it per pixel costs a host call per pixel; checking per row or per
band of rows responds within a few milliseconds at 4K. `debugging-and-symptoms.md` §1 has the
long-form rules on which actions may touch it.

### 2.6 One device, restored

A multi-GPU host can call you on a thread whose current device is 0 while the
frame lives on GPU 1. `cudaPointerGetAttributes` tells you which device owns the
pointer; the template's `DeviceGuard` restores the previous device on every exit
path **[S]**. Skipping the restore leaks your device choice into the host's
threads, and the symptom appears in *another* plugin's render.

### 2.7 The Support library logs once per render

`process()` calls `OFX::Log::print("processing via CUDA")` (or `... CPU`) on
every render **[S]**. `print` appends to `ofxPluginLog.txt`
(`OFX_PLUGIN_LOGFILE`), and only when the code was compiled with `DEBUG`, which
neither CMake's `Debug` configuration nor the templates define — so the call
always costs nothing and never grows the file unless you opt in. It does not
reach the host's UI; see `debugging-and-symptoms.md` §1 for the channel that does.

### 2.8 Never rebuild the same product twice: cache what the frame composes

§2.1 rules out allocating per frame. The sibling mistake is rebuilding per
frame: a generator composes a layout, a mask, a glyph atlas or a font's metrics
on every render, because the code that builds it is the code the render path
calls. Scrubbing pauses on one frame and re-renders it, a viewer asks for the
same frame twice, and the plug-in pays the full cost each time — on a scrub that
is the difference between a responsive control and a stall, and none of it shows
up in a single-frame benchmark.

The rule is a cache with a key, and the key is the whole design:

- **The key holds exactly the inputs the product depends on, and nothing else.**
  Every parameter the product reads, the frame size (or the canvas size the
  product was laid out for), and the identity of any asset it was built from —
  the path plus its modification time or a content hash, not the path alone,
  because a font or a model file can be replaced under a running host. Add the
  time only when the product is genuinely time-dependent; a static layout keyed
  on the frame time rebuilds on every frame for no reason, and a time-dependent
  product with no time in its key shows the first frame's layout for ever.
- **A key change rebuilds; an unchanged key must not.** Both halves are
  testable, and only the second one is usually remembered: a cache that never
  hits is a slow build, and one that never misses is a wrong image.
- **One entry per instance, and say what it costs.** A cache on the instance is
  the only correct scope for something derived from that instance's parameters;
  a static cache shared by every instance of the plug-in is a correctness bug
  waiting for a second instance. State the memory in the document and in the
  code: a full-frame float buffer per instance is `w * h * 16` bytes, which is
  fine for one instance and is not fine for the twenty a compositing script
  creates.
- **Count builds in the test, do not time the render.** Add a counter to the
  cache and have the harness assert `builds() == 1` across two renders of the
  same frame, and `builds() == 2` after changing one parameter the product
  reads. A timer cannot tell a cache hit from a fast rebuild, and a check that
  only renders once cannot tell a cache from no cache at all.

The counting check has four renders, and the third one is the one that finds a
key which holds the control but rounds it: set the control so the first frame
must build (`builds=1`, hit 0), change that one control and render (`builds=2`,
a different output), render again (`builds=2`, the same bytes), and put the
control back (`builds=3`, the first bytes again). A key that stores milli-units
and a wobble of 0.0004 must not be a new product; a key that ignores the control
turns the second render into a hit and fails the second step. Assert the build
count and the bytes, never the clock.

**[I]** The rule follows from the render contract — a host may call `render`
again for the same time at any point — rather than from a measurement in this
repository; the templates rebuild their (empty) per-frame setup and none of them
composes a product worth caching.

**Cross-frame frame caches in a host.** These rules come from a temporal
plug-in's 2026-12-28 report **[B]**; read them before adding a persistent
cache:

- **Never key a host-side cache on `OfxImagePropUniqueIdentifier`.** Resolve
  changes the identifier on every render even when the source frame is
  unchanged; a cache needs an explicit content key and an explicit refresh
  action.
- **Resolve Fusion sends no `changedParam`/`changedClip` for upstream
  changes** (grade, retime, media swap). A persistent frame cache therefore
  needs a refresh push button, and the button must handle every change reason
  the host sends - checking only `OFX::eChangeUserEdit` drops host and script
  requests. Test the button through the host action (`pressParam` or
  `SetInput` in Resolve), not by calling the cache code.
- **Start without a cross-frame cache** when the host gives no reliable
  upstream change event. If one is added, keep it behind one small interface
  (source and planner only) so it can be removed without touching the
  renderers, make it switchable and off by default, and have the off path
  bypass both CPU and CUDA cache lookups immediately. One project removed its
  cache entirely after users found its state, invalidation rules and controls
  painful **[B]**.
- **Per-render duplicate reuse is not a cross-frame cache.** Frame Step 0 and
  duplicate sample times ask for the same frame repeatedly; reuse the fetched
  image, resampled CPU texture, and on the GPU a filled texture slot within one
  render, keyed by clip role and fallback state. Compare the reused path
  pixel-for-pixel with a distinct-time render in tests.
- **Make the key complete.** Include the clip frame range, every range,
  length, mode, count or quality parameter, the source bounds origin **and**
  size (a same-size crop with another origin otherwise serves stale pixels),
  and the host stream on the CUDA path. Key reused slice textures by clip role
  too, not only by time and size.
- **Invalidate safely around failures.** Clear a slot's valid flag before
  overwriting it and set it again only after a complete resample or upload;
  reset the whole cache when texture reallocation or staging fails; drop the
  CPU cache when the GPU path owns the textures; clear caches on
  `purgeCaches`, `changedClip` and mode changes.
- **Test a cache with fetch counts, not timings.** Have the fake host record
  `fetchImage` times and assert that a warm render fetches only the current
  frame, the next frame reuses every cached sample, and the refresh button, a
  clip-changed event, a range change, a geometry change or a mode switch
  refetches every sample. If a cache is kept, measure it on and off with the
  same benchmark binary; when it is removed, remove its benchmark flags and
  stale numbers too.

---

## 3. Kernel-level performance

### 3.1 One 16-byte load and one 16-byte store per pixel

The template ships two **RGBA32F** kernels with the same arithmetic: a vectorized
fast path and a scalar fallback for the buffers that cannot legally be vectorized,
plus one kernel each at 16F and 8-bit with their own launchers (§3.6, §3.7). Both
call `ScalePixel`, so they cannot drift apart. Measured with the real toolchain
on this repo's `Kernel.cu` (`nvcc -arch=sm_89 -ptx`, nvcc 12.9.41 for the two 32F
rows and nvcc 12.8.93 for the 16F and 8-bit rows, which were added later - both
releases are on the record, [`cuda-nvcc-compile.log`](../evidence/2026-11-26-linux/cuda-nvcc-compile.log)) **[M]**:

| Kernel | Per-pixel global memory instructions | Registers / spills |
| --- | --- | --- |
| `GainKernelRGBA32FVec4` (shipped fast path) | **1 `ld.global.nc.v4.f32` + 1 `st.global.v4.f32`** | 14 registers, 0 spills, 0 stack |
| `GainKernelRGBA32FScalar` (alignment fallback) | 4 `ld.global.nc.f32` + 4 `st.global.f32` | 14 registers, 0 spills, 0 stack |
| `GainKernelRGBA16FHalf4` | 2 `ld.global.nc.u32` + 2 `st.global.u32` + 4 `cvt.f32.f16` | 18 registers, 0 spills, 0 stack |
| `GainKernelRGBA8` | 4 `ld.global.nc.u8` + 4 `st.global.u8` + 4 `cvt.rni.s32.f32` | 16 registers, 0 spills, 0 stack |

Same register count, same arithmetic, four times fewer memory instructions on
the fast path. The compiler cannot prove that a `const float*` base plus `4*x` is
16-byte aligned, so it will not fuse the four loads — which is why the vector
kernel states the alignment by indexing through `float4*`.

The fast path is selected only when it is legal. `mcofx::IsVec4Addressable`
(`Kernel.cuh`) requires both bases **and** both pitches to be 16-byte
addressable, because a `float4` access from a 4-byte-aligned buffer is a runtime
fault ("misaligned address"), not a compile error — and nothing in the OFX
contract promises more than natural alignment for the pixel format. Signed modulo
handles negative `rowBytes` (flipped images) correctly **[S]**. Decision table,
produced by calling the shipped predicate:

| Buffers | vec4 legal | Kernel the launcher picks |
| --- | --- | --- |
| aligned base, aligned pitch | yes | `GainKernelRGBA32FVec4` |
| src base + 4 bytes | no | `GainKernelRGBA32FScalar` |
| dst base + 8 bytes | no | `GainKernelRGBA32FScalar` |
| pitch 256 + 8 | no | `GainKernelRGBA32FScalar` |
| negative pitch, multiple of 16 | yes | `GainKernelRGBA32FVec4` |
| negative pitch, not a multiple of 16 | no | `GainKernelRGBA32FScalar` |
| pitch 0 (single row) | yes | `GainKernelRGBA32FVec4` |

The two paths were then run against each other on the host, executing the real
kernel source (thread mapping emulated): **3,240 grid launches, 0 mismatches** **[M]**
— **1,152** through the vec4 path and **2,304** through the scalar fallback, with
widths 0–63 spanning all four `width % 4` classes, heights 1/2/3/5, odd origins,
padded pitches and 4-byte-misaligned bases. The harness also verified that no
byte outside the render window is written **[M]**.

**The runtime delta, measured on hardware** (2026-11-22 field test, RTX 3060
sm_86, 1920×1080 RGBA32F, 100 iterations, `cudaEvent`, CUDA 13.0) **[B]**,
archived in [`field-evidence.md`](field-evidence.md) §4:

| Kernel | ms/frame | Effective bandwidth |
|---|---|---|
| `GainKernelRGBA32FVec4` | **0.212** | ~312 GB/s |
| `GainKernelRGBA32FScalar` | **0.222** | ~300 GB/s |

Four times fewer memory instructions bought about **4%** on a ~360 GB/s card:
both paths are bandwidth-bound, so the PTX count is a correctness property, not
a speed claim.

**Shape and pitch, measured here** (2026-11-26, same harness, RTX 3060 sm_86,
100 iterations, four sizes added: an odd width with and without a 64-byte pad, and
1×1 and 63×1) **[V]**,
[`../evidence/2026-11-26-windows/kernel-shapes.log`](../evidence/2026-11-26-windows/kernel-shapes.log):

| Frame | Pitch | ms/frame | Effective bandwidth |
|---|---|---|---|
| 1920×1080 | 30720 | 0.206 | 321 GB/s |
| 1919×1081 (odd width) | 30704 | 0.206 | 322 GB/s |
| 1919×1081, 64-byte pad | 30768 | 0.208 | 320 GB/s |
| 63×1 | 1008 | 0.009 | — |
| 1×1 | 16 | 0.009 | — |

An odd width costs **nothing measurable** - 0.206 ms against 0.206 ms, 322 against
321 GB/s - because the kernel is written over a pitch and a grid padded to 16×16
blocks, so 1919 is as wide as 1920 to it. The padding is the same story: 64 extra
bytes per row are 0.2 % more bytes and land 1 % away, inside run-to-run noise. The
degenerate sizes are the interesting ones: a 1×1 frame still costs **9 µs**, which
is launch and event overhead and nothing else, so a tiled host that hands over
small windows pays a fixed price per launch rather than a per-pixel one. Shape is
therefore not a performance variable in this kernel - **format** would be, and the
template's 16F and 8-bit kernels have no device numbers either: they exist, they are
launched, and nobody has measured them on hardware. The vector path still earns its place (no extra cost, fewer
instructions), but a plug-in should not be architected around it as the
performance lever — reduce traffic (region of interest, half precision,
fewer passes) before widening loads. This repository has not measured any of
those alternatives on hardware.

### 3.2 Block and grid

- Threads per block: a multiple of 32, 128–256 as the initial range **[D]**. The
  template uses 16×16 = 256, inside that range, and gives 2D locality for
  separable effects.
- Add `__launch_bounds__(256)` to every kernel. NVIDIA's guidance is explicit:
  it keeps at least one block resident on future hardware and prevents the
  "too many resources requested for launch" class of failure **[D]**. The
  template does not have it yet (**[S]**: absent from `Kernel.cu`).
- Round the grid up and boundary-check (the template does **[S]**). The cost is
  one predicate; the alternative is writing past the last row.
- Prefer computing `x`/`y` from `blockIdx`/`threadIdx` over a 1D division by
  `width`: integer division per thread is measurable at 4K. The template's 2D
  grid already avoids it.

### 3.3 Registers, spills, occupancy

Compile with `-Xptxas -v` to see registers and spills per kernel **[D]**. The
template's kernel is 14 registers, 0 spills, 0 stack **[M]** — there is nothing
to fix, and that is the number to protect when you add maths. `-Xptxas=-warn-spills`
(already in the template's CUDA flags **[S]**) turns silent local-memory traffic
into a warning at build time.

Do not chase 100% occupancy. NVIDIA's own guide says higher occupancy does not
always mean faster, and that beyond roughly two-thirds it rarely helps **[D]**.

### 3.4 One definition of the maths

The moment you have both `multiThreadProcessImages` and a kernel, you have two
implementations of the same formula. Every reference project that survives does
one of two things:

- puts the maths in a shared header of `__host__ __device__` inline functions
  used by both (OneGrade's `OneGradePipeline.h` approach **[R]**), or
- keeps them separate and enforces equality with tests (§5.3).

Pick one before the second effect. Adding the second backend is cheap; reconciling
four divergent copies of a grade is not.

### 3.5 Precision and fast maths

- `-use_fast_math` (or `--use_fast_math`) turns on `-ftz=true`, approximate
  division and `__sinf`-class intrinsics **[D]**. For a gain node it is
  irrelevant; for a grade or a keyer it changes output bits. If you use it, say
  so in the plugin description, because a colourist will eventually diff two
  renders and blame you.
- Denormals flush to zero with `-ftz=true` **[D]**. HDR plates contain
  denormals; a "difference only in the blacks" report is often this.
- Never use `double` in a device kernel for image maths you could do in `float`.
  On consumer GPUs FP64 runs at a small fraction of FP32 **[D]**.

### 3.6 Half precision: a kernel, an addressing question, and no timings

`GainKernelRGBA16FHalf4` exists in `Kernel.cu`: four `__half` per pixel, 8 bytes,
two `__half2` loads and two stores, arithmetic through `float` with one
round-to-nearest-even conversion per channel. That arithmetic is exact rather
than approximate - both operands are halves, so their product fits a `float`
without rounding, and the single conversion back is the same rounding `__hmul2`
applies - which is why the harness compares against a bit-identical reference
instead of a tolerance.

**`LaunchGainRGBA16F` calls it and the template advertises RGBA16F**, so a host
that hands over a half clip reaches this kernel instead of a refusal. The promise
that comes with that - device pointers into a half image, 4-byte rows - is what
`IsHalf2Addressable` guards: a buffer that is not 4-byte addressable is refused
with a launch error rather than faulted. The launcher itself is not compiled on
this machine (no nvcc, see the bottom of this file); what is verified is the kernel
and the predicate, and the plug-in's half CPU path through the contract harness.

What the kernel is good for is the addressing question, which this machine can
answer without a device: a 16F pixel is 8 bytes, so the kernel needs 4-byte rows
where the float4 path needed 16, and `IsHalf2Addressable` encodes exactly that.
The harness drives the shipped kernel - compiled through `test/shim`, thread
mapping emulated - over the frame shapes an earlier hardware run measured, at the
pitch a 16F frame has **[V]**:

| Frame | Fixture pitch | Pixels | Result |
| --- | --- | --- | --- |
| 1920x1080 | 15376 | 2,073,600 | ok |
| 1919x1081, odd width | 15368 | 2,074,439 | ok |
| 1919x1081, 64-byte pad | 15432 | 2,074,439 | ok |
| 63x1 | 520 | 63 | ok |
| 1x1 | 24 | 1 | ok |
| 17x5, negative pitch | -152 | 85 | ok |

162 shapes in all - the six above plus widths 1-33 around the 16x16 block
boundary, heights 1/2/3/5 and three pad values - **0 halves wrong**, and no byte
written outside the render window. The fixture pitch is the allocation pitch
(bounds plus two columns, plus the pad), not the frame's row stride.

### 3.7 The 8-bit path: one byte per channel, and no alignment to argue about

`GainKernelRGBA8` is the same gain at 4 bytes per pixel. There is no
`IsByteAddressable` predicate because there is nothing to prove: every pointer
and every pitch a host can hand out is byte-addressable, so an odd pitch and an
odd pixel offset are legal - the opposite of the 16-byte float4 case, and the
reason a byte buffer cannot be told apart from a 32F one by its address. The
depth has to come from `kOfxImageEffectPropPixelDepth`, never from the pointer.

The harness drives it over the same measured frames at a byte pitch, plus widths
1-33, heights 1/2/3/5 and pitches that are deliberately not a multiple of 4
**[V]**:

| Frame | Fixture pitch | Pixels | Result |
| --- | --- | --- | --- |
| 1920x1080 | 7688 | 2,073,600 | ok |
| 1919x1081, odd width | 7684 | 2,074,439 | ok |
| 1919x1081, odd pitch | 7687 | 2,074,439 | ok |
| 63x1 | 260 | 63 | ok |
| 1x1 | 12 | 1 | ok |
| 17x5, negative pitch | -76 | 85 | ok |

164 cases in all - 162 shapes plus the identity ramp and the saturation case -
**0 bytes wrong**, with nothing written into the row padding. Two properties are
checked as properties, not as shapes: gain 1.0 returns the 0..255 ramp unchanged,
and 200/128/1/255 at gain 8 becomes 255/255/8/255, so overflow saturates rather
than wrapping.

The one thing that did not survive first contact: the negative-pitch case's
reference used `lround` while the kernel rounds ties to even. At gain 0.5 on odd
bytes every product is an exact .5 tie, and the two rules differ by one LSB on
half the pixels - 35 of 340 bytes were "wrong" with both sides correct under
their own rule. The kernel's rule is `__float2int_rn` and the reference now uses
`nearbyint`; the difference is recorded because a host comparing a byte render
against a float one will meet it.

**Throughput is [U].** Nothing here ran this kernel on a device. Half precision
on a GPU is a bandwidth question - 8 bytes per pixel against 16 for RGBA32F, so
half the traffic for the same frame **[A]** - and the only honest statement about
it is that it has not been measured. The 32F numbers in §3.1 are not this
kernel's.

### 3.8 The two OpenCL handovers, measured

A host that renders with OpenCL can hand a plug-in its pixels two ways, and
`ofxGPURender.h` defines both: a `cl_mem` buffer addressed with
`kOfxImagePropRowBytes`, and an `image2d_t` addressed by coordinates. Whether the
second is a fast path or a hidden copy is a driver question, and until 2026-11-28
nothing here measured it. The template's suite now ends with a timed section
(`opencl_suite <bundle> --frames N`, default 120) that renders the same 1080p
frame through both and prints milliseconds per frame **[V]**
([evidence](../evidence/2026-11-28-windows/opencl-handover-timing.log)):

| Handover, 1080p | ms/frame, 300 frames (min / median / max of 10 runs) | GB/s |
|---|---|---|
| Buffers, `cl_mem` + `rowBytes` | **12.17 / 12.50 / 14.12** | 4.7 - 5.5 |
| Images, `image2d_t` | **13.25 / 13.61 / 15.75** | 4.2 - 5.0 |

Images was slower in every one of the sixteen paired runs kept in the log, at 120
frames as well (+8.0%) as at 300 (+8.9%). That answers the row both ways: there is
no hidden full-frame copy behind `image2d_t` - a copy would cost a multiple, not a
tenth - and it is not the fast path either; on this driver the plain buffer is the
better transport, by a margin worth knowing and not worth architecting around.

**What the number contains, and what it is not.** `FakeHost::render()` finishes
the host's queue and reads the frame back every time, so the timed span is a full
round trip: the plug-in's enqueue, `clFinish`, and a blocking readback of 33.2 MB.
That is why these sit at 12-15 ms while the CUDA rows of
[`runtime-comparison.md`](runtime-comparison.md) §3 report 0.20-0.31 ms for a
frame of the same size - those are kernel only, with the pixels already resident -
and the two must not be subtracted from each other. Inside a round trip the
transport is a tenth of the cost, which is also the limit of this measurement: to
price the kernel alone the timing would have to come from OpenCL events around the
enqueue rather than from a wall clock around the host's readback. Nothing here
says anything about a host that keeps the frame on the device, and nothing about
another driver.

---

## 4. Prove what you built (10 seconds, catches the worst class of bug)

Compiled CUDA and silent CPU fallback look identical in a host's UI. Verify the
artifact, not the intent:

```bash
O=build/bundle/MinimalCudaGain.ofx.bundle/Contents/Linux-x86-64/MinimalCudaGain.ofx
nm -D --defined-only "$O" | grep ' T '   # exactly 2 registry symbols, no launcher leakage
nm "$O" | grep LaunchGainRGBA32F         # the launcher survived
readelf -S "$O" | grep nv_fatbin         # device code embedded
readelf -d "$O" | grep -E 'NEEDED|RUNPATH'  # libcudart.so.12 and $ORIGIN, no build path
```

On Windows, the equivalent enumeration from a CUDA toolkit install is
`cuobjdump --list-elf <bundle>.ofx`; expect `sm_*` cubins for your GPU and
nothing at all if CUDA was left out **[R]**. `does not contain device code` is
the failure message OneGrade documents **[R]**.

To test the PTX fallback path deliberately (newer GPU than your build
architectures), `CUDA_FORCE_PTX_JIT=1` forces JIT from embedded PTX **[D]**.
Module load policy is `CUDA_MODULE_LOADING=LAZY|EAGER` **[D]**; `EAGER` makes
first-frame hitches visible instead of moving them to first render.

---

## 5. Testing what you cannot see

### 5.1 Odd sizes

Render 1919×1081, 1×1, and a 2-pixel-wide window. 1920×1080 is a power of two and
hides every stride and boundary bug you have. This is the cheapest test that
exists and the one most often skipped.

### 5.2 Identity and bypass

`isIdentity()` returning the source clip is not an optimisation detail — it is
how the host knows it can skip your node. A plugin that never claims identity
forces a full render for every untouched frame. The template implements it **[S]**.

### 5.3 Cross-backend tolerance

Once you have a CPU path and a GPU path, compare them: render a synthetic
gradient, run both, assert max absolute difference below a threshold you chose
and wrote down. OneGrade reports *"worst deviation well under one 8-bit code
value"* for OpenCL against CPU **[R]**. The same test catches a wrong pitch, a
flipped row order, and a channel swap — none of which a compile can find.

**[U]** There is no such harness in this repo yet. It needs a GPU and a host.

### 5.4 Memory safety

`compute-sanitizer` (formerly `cuda-memcheck`) catches out-of-bounds device
access and leaks **[D]**. It is slow — run it on 256×256, not 4K.

---

## 6. OpenVINO against the CPU provider, measured here

A published comparison reports OpenVINO running a detection model 1.77 to 3.51
times faster than ONNX Runtime (**B**). Rule 3 says such a number is reproduced on
the machine in front of you or not written down, so here is the reproduction, and
it does not go the same way.

Method (`../evidence/2026-11-26-linux/openvino-bench.log`):
the committed `test_conv.onnx` from the inference template, a generated
1920x1080 float32 frame, the same thread count for both runtimes, three warm-up
runs discarded, ten measured, median and p90. One-off costs are reported
separately, because OpenVINO compiles the graph while ONNX Runtime builds a
session in milliseconds. The script that produced the log went with the other
cut on 2026-11-26; the log is what remains, so this can be re-read but not
re-run without rewriting it.

| Threads | ONNX Runtime 1.32.0 CPU | OpenVINO 2026.4.1 CPU | Ratio |
| --- | --- | --- | --- |
| 2 (all cores this container has) | **15.80 ms** median, p90 16.20 | **30.77 ms** median, p90 31.08 | **OpenVINO 1.95x slower** |
| 1 | **21.90 ms** median, p90 22.17 | **25.11 ms** median, p90 25.33 | **OpenVINO 1.15x slower** |

Machine: AMD Ryzen 7 3800X, Linux 7.0.0, **2 CPUs** visible to the process. The
one-off costs: ONNX Runtime session 2-3 ms, OpenVINO compile 380-465 ms.

What the table says, and what it does not:

- On this machine and this graph the ordering is the opposite of the published
  claim: ONNX Runtime is faster both with one thread and with two. The published
  number is not wrong - it is a different CPU, a different model and a different
  conversion path, and none of that is reproduced here.
- OpenVINO got **slower** when given the second core (25.1 to 30.8 ms) while
  ONNX Runtime got faster (21.9 to 15.8 ms). On two vCPUs its thread pool costs
  more than it buys; that is a property of the setting, not of the engine.
- This is the pessimistic case for OpenVINO by construction: its CPU plugin is
  tuned for Intel, and the machine is an AMD. A verdict about "OpenVINO on this
  class of hardware" would need an Intel box and a real detection network.
- Not measured: OpenVINO as an **execution provider inside ONNX Runtime**
  (`onnxruntime-openvino`), which is the shape a plug-in would actually ship,
  and which is a different question from "OpenVINO's own runtime".

## 7. Memory is three numbers, and frames come in two counts

"Memory" in a host is not one reading, and the number a tool shows first is
usually the least useful **[B]**. On one 1.4 GB GPU run the feedback measured
three readings that disagree by an order of magnitude: 2.05 GB working set,
12-13 GB private bytes (which include the device allocations on WDDM), and
11.4 GB on the GPU process counter - while `nvidia-smi` read 573 MiB and saw none
of it.

| Counter | What it answers | What it hides |
|---|---|---|
| working set | what is resident and touchable | shared pages, and anything the driver keeps on the card |
| private bytes / commit | what the process has claimed | memory reserved and never written |
| GPU process counter | what the driver charged to this process | other processes on the same card |

The rule that follows: **assert the number your code controls and print the ones
it does not.** A plug-in controls the frames it allocates and the arena it asks
the runtime for; it controls neither the host's cache nor the driver's staging.

Two frame counts a decade apart - 20 and 200, not 199 and 200 - separate a leak
from a plateau; one count cannot. A cache that grew 21 MB per frame sat behind a
green "memory stable over 200 frames" check for weeks **[B]**, because the check
asserted that a matte came out, which no allocation can prevent.

### What one render's record can assert, and what it cannot (2026-12-06)

A frame that allocates is the failure the counts above exist to catch, and the
count is the only way to catch it without a clock: a pinned 33.2 MB buffer at
1080p is one `cudaMallocHost` whether it is paid per render or once per thread,
and a frame time moves by far more than one allocation.

The CUDA template now writes one line per render into `$MCOFX_RENDER_LOG`
(`recordDiagnostics` in `templates/minimal-cuda-ofx/src/Plugin.cpp`): the path,
the window, the kernel launches (`passes`), the bytes the analysis copy read
(`srcCopied`), the bytes this plug-in staged or uploaded (`dstCopied`,
`uploaded`; both 0 - the destination is written in place), the windows covered
(`tiles`, 1) and the pixels rendered twice (`overlap`, 0), and the allocations
the render made (`allocs`). They are counters, not timings: "zero copies, zero
uploads, one tile, no new allocation" is a statement a count makes exactly.

`testkit/contract_main.cpp` sets the path **before** it loads the module (a
plug-in linked against its own static CRT takes its environment at load time,
`testing-layers.md` §16), truncates the file once per cycle, and compares the last
record with the frame it asked for; a plug-in that writes no record is a `skip`
by name. `--selftest-render-log` is the truth table of those conditions with no
plug-in and no host: 14 checks, ten of them one corrupted field each, so a record
that describes another render cannot pass (the writer and the reader are in
different binaries, which is why the round trip is a case of its own;
[`selftest.log`](../evidence/2026-12-06-cuda-diagnostics/selftest.log)). Before
the change neither the writer nor the reader existed
([`before.log`](../evidence/2026-12-06-cuda-diagnostics/before.log)), and the
three profile runs and the hybrid run of `test/run-tests.bat` exercise it:
**190 checks, 0 skipped, 0 failed** per profile, **150 checks, 2 skipped** in
the hybrid run ([`run.log`](../evidence/2026-12-06-host-stream/run.log)): the
diagnostics run that added them printed 186 and 150 before the host-stream probe
added its four checks ([`suite.log`](../evidence/2026-12-06-cuda-diagnostics/suite.log)),
with the stages named in [`stages.log`](../evidence/2026-12-06-cuda-diagnostics/stages.log).
The CPU-only gate (`test-runs-and-tools.md` §1) compiles the writer without a CUDA toolchain and its
contract run asserts the CPU path's record: **134 checks, 0 skipped, 0 failed**
([`cpu-only.log`](../evidence/2026-12-06-cuda-diagnostics/cpu-only.log),
[`cpu-only-contract.log`](../evidence/2026-12-06-cuda-diagnostics/cpu-only-contract.log)),
and the build itself is warning-free ([`build.log`](../evidence/2026-12-06-cuda-diagnostics/build.log)).

Measured here, one RTX 3060, one driver (2026-12-06):

- The first render of the analysis pass allocated - the harness asserts
  `allocs > 0`, and the three are the pinned buffer, the side stream and the
  ordering event, one each in `BeginAnalysisFetch` - and the second render of the
  same window allocated nothing (`allocs == 0`) with an identical frame. The
  reuse is a count; the same two renders timed would only say the allocation
  was small.
- Peak working set for the two-frame run: **248.5 MiB at 1080p** and
  **629.5 MiB at 4K**, with the CUDA path holding **64.0 MiB / 256.0 MiB** of
  device memory (`cuMemGetInfo` before and after). The pinned buffer is the frame
  size (1920x1080x16 = 33 177 600 bytes, 3840x2160x16 = 132 710 400), which is
  why the 4K run is not twice the 1080p one in device memory
  ([`bench-1080p.log`](../evidence/2026-12-06-cuda-diagnostics/bench-1080p.log),
  [`bench-4k.log`](../evidence/2026-12-06-cuda-diagnostics/bench-4k.log)).
- What it does not prove: the record is the plug-in's own count and the harness
  asserts only the fields it can compute from the frame it asked for (the path,
  the window, one launch, no staged copy, one tile, and whether the analysis
  pass allocated at all); the working set is this process's, not a host's; and
  no second GPU and no host render were available
  ([`suite.log`](../evidence/2026-12-06-cuda-diagnostics/suite.log)).

## 8. A performance pass a reviewer can fail

Adjectives cannot be reviewed; a table with a ceiling can. The order below is the
one that caught the feedback's most expensive wrong number: an aggregate trace
summary attributed 66 % of node time to `Transpose` and shaped a roadmap, and the
same trace with shapes and dtypes printed beside the durations showed 4 % **[B]**.

1. **State the ceiling first.** Bytes in, bytes out, and the bandwidth of the
   memory the data actually lives in. A measured time far above a small multiple
   of that is not a kernel to optimise but a copy to find.
2. **Split the phases.** Session creation, encode, inference, decode, the bridge
   to the host's buffer. One wall clock hides which of them grew; `bench_ep.py`
   already reports session and steady state separately.
3. **Cold and warm, with every cache switchable.** A run that reuses the
   provider's kernel cache and the graph-optimised model is a different
   measurement; say which one the table holds. The template tried ORT's
   optimised-graph cache and measured it on 2026-11-30 as a cost rather than a
   saving from 4 KiB to 3.4 MB of graph, so the switch is gone rather than
   defaulted off - numbers and the four things a replacement has to answer in
   `onnx-and-tensorrt.md` rule 9.
4. **Steady state over changing content.** A short clip repeats the same frame and
   a cache hit looks like a kernel win. Run long enough for the content to change.
5. **Scale the resolution** - 1080p and 4K - and report the exponent, not the two
   numbers: a per-pixel cost doubles with the pixel count, a per-dispatch cost
   does not.
6. **Measure the cache-hit path separately** from the miss.
7. **Both memory plateaus** (section 7), with the free-VRAM reading taken
   immediately before each run so a neighbouring process is not the explanation.
8. **Two instances**, because a session per instance multiplies every number
   above. Since 2026-11-30 the template shares one session per (model, provider,
   precision, thread count), so the honest row is the second *distinct* one - a
   different model, provider or precision - and the price of sharing is that the
   session outlives a render for as long as one instance holds it.

When a row of the table cannot be produced, say so in a column. A footnote is
where these claims go to be forgotten.

Measured records from `tools/bench-frames.py` and the ONNX frame logs can be
aggregated with `python3 tools/performance-report.py` into a cold-start/steady
and scaling report (`runtime-comparison.md` links the current nine-source
report). `tools/bench-frames.py --cuda --cuda-stream` now emits separate CUDA
stream `transfer_ms` and `sync_ms` stages from a pass after the steady loop;
`tools/bench_ep.py` and `tools/bench-ep-frame.cpp` emit model-load, first-frame
and standalone CUDA frame-copy stage values for ONNX rows. CPU, OpenCL and
Vulkan rows leave those stages as `n/a`, and the report never infers a missing
value from another source.

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[A]** arithmetic derived from a formula in this document
- **[B]** external evidence: a run or a report from another machine or project
- **[D]** stated by official documentation
- **[M]** measured with the real toolchain, static/PTX or on the GPU
- **[R]** stated by a reference project
- **[S]** verified by reading the OFX source
- **[U]** not verified - treat as a hypothesis and measure it yourself
