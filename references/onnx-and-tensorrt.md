# ONNX Runtime and TensorRT inside a plug-in

The exact ORT API names, tensor plumbing bugs, device-pointer handoff, and the inference template walkthrough.

<!-- AI_MODEL_INTEGRATION.md lines 160-328 -->
<!-- ARCHITECTURE_AND_CUDA_PIPELINE.md lines 496-560 -->
<!-- AI_MODEL_INTEGRATION.md lines 401-853 -->
## 1. ONNX Runtime: the facts that matter, with exact names

Verified against the 1.32.0 headers (`ORT_API_VERSION 32`) and the ORT
documentation (**A** unless marked).

**Session lifetime.** Create one session and keep it. Session creation parses
the graph, resolves providers and allocates arenas. Nothing in the docs promises
it is cheap; every project that ships inference keeps sessions alive across
frames (**B**).

**Thread budget — the trap that bites every OFX plug-in.** `intra_op_num_threads`
defaults to `0`, which means "one thread per physical core" **per session**, with
affinity; setting an explicit value disables that affinity. `inter_op_num_threads`
only matters with `ORT_PARALLEL` execution mode (default is `ORT_SEQUENTIAL`)
(**A**, ORT threading docs). Hosts call `render()` on several threads; the ORT
default therefore multiplies. The template sets intra-op to 1 and says why. If
you are sure you render single-threaded, raise it and measure.

**Concurrency.** "Multiple threads can invoke the `Run()` method on the same
inference session object … kernels are stateless" (**A**, ORT high-level design).
Exceptions exist: DirectML documents one-thread-at-a-time, and ORT serialises
internally when an EP reports no concurrent support (**A**). Nothing documents
CUDA EP behaviour when a shared `user_compute_stream` is set — treat that as
unverified.

**Zero-copy device tensors.** `Ort::IoBinding` + `Ort::Value::CreateTensor` on
memory described by `Ort::MemoryInfo("Cuda", OrtArenaAllocator, device_id,
OrtMemTypeDefault)` wraps an existing device buffer without copying;
`BindOutputToDevice` / `BindOutput(name, memoryInfo)` lets ORT allocate the
output on device instead of downloading it (**A**). Without a binding, ORT copies
inputs to device and outputs back to host inside `Run()`.

**The host's stream.** The provider option key is exactly `"user_compute_stream"`,
set through `UpdateCUDAProviderOptionsWithValue` (string values go through
`UpdateCUDAProviderOptions`); it "implicitly sets the `has_user_compute_stream`
option", cannot be combined with an external allocator, and implicitly enables
`use_ep_level_unified_stream` (**A**). Because ORT otherwise synchronises the EP
at the end of `Run()`, the non-blocking recipe is:

```cpp
Ort::RunOptions run;
run.AddConfigEntry("disable_synchronize_execution_providers", "1");
session.Run(run, io_binding);   // caller now owns ordering on the host stream
```

`kOrtRunOptionsConfigDisableSynchronizeExecutionProviders` is the named constant;
the docs warn it "should only be used with device local memory or an ORT Value
allocated in pinned memory, otherwise the issued download will be blocking"
(**A**). This is the same asymmetry as `kOfxImageEffectPropCudaStream`: with a
host stream you return immediately, without one you must finish your own work.

**Packaging.** The pip wheel ships `libonnxruntime.so.1.x.y` and
`libonnxruntime_providers_shared.so` but **no headers** (measured here: ORT
1.32.0 wheel, headers absent). Headers come from the release tarball, or from
the same tag's `include/onnxruntime/core/session/` tree. The tarball's CMake
package references `lib64` while the tarball ships `lib`, so
`find_package(onnxruntime)` fails on the official layout — link
`-I<root>/include -L<root>/lib -lonnxruntime` yourself, which is what the
template does. CPU and GPU are separate tarballs
(`onnxruntime-linux-x64-gpu_cuda12-*.tgz`); a GPU build pins a cuDNN major
(mixing 8 and 9 is not supported) (**A**). If the release tarball is
unreachable, `pip download` + unzip supplies the shared library and the headers
come from the same tag's `include/` tree — the two halves have to be the same
version.

**Windows, and the NuGet route.** The release zip (`onnxruntime-win-x64-<ver>.zip`)
has the layout the template expects: `include\` and `bin\onnxruntime.dll`. It
also carries `lib\onnxruntime.lib`, which the template does not link on Windows
(see the next paragraph). When the GitHub release assets are not reachable, the
NuGet package carries the same files under a different layout (**B**, field-tested
with `Microsoft.ML.OnnxRuntime` 1.20.1 and 1.32.0 - the layout did not change):

```text
https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime/<version>   (.nupkg = zip)
  build/native/include/*            -> <root>/include
  runtimes/win-x64/native/*.lib     -> <root>/lib
  runtimes/win-x64/native/*.dll     -> <root>/bin
```

The split matters: `lib\onnxruntime.lib` is only the import library. Renaming
it to `onnxruntime.dll` produces a bundle that looks complete and that the
loader rejects at load time, which is why the template resolves the DLL
separately and fails the configure when it is absent (**B**).

**On Windows, do not link the runtime at all, and do not ship it as
`onnxruntime.dll`.** Windows resolves an imported DLL by module *base name* and
searches the executable's directory first, so a host that carries ONNX Runtime
never opens yours: Resolve 21 ships `onnxruntime.dll` 1.13 beside `Resolve.exe`,
a plug-in built against 1.20 asks `GetApi(20)`, receives null, and the first ORT
call is an access violation in `render` with nothing naming the plug-in (**B**,
from Resolve's minidump). `%WINDIR%\System32\onnxruntime.dll` (Windows ML) wins
the same way, so "it works on my machine" proves nothing about the host.

The template therefore compiles with `ORT_API_MANUAL_INIT`, does **not** link
`onnxruntime.lib`, copies the DLL into the bundle as `onnxruntime-ofx.dll`, and
loads that private name from the module directory at first use
(`LoadLibraryExW(..., LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)`),
then `GetProcAddress("OrtGetApiBase")`, `GetApi(ORT_API_VERSION)` and
`Ort::InitApi(api)`. A missing or too-old runtime becomes an exception from
`ModelRunner` - a render error with a message - instead of a crash. The private
name is mandatory: `LoadLibrary` matches an already-loaded module by base name,
so even the full path to a file called `onnxruntime.dll` returns the host's copy.
Never `FreeLibrary` it; an `Ort::Env` created afterwards outlives the call.

**The C++ header is only half header-only, and only one half is dangerous.**
Both are *declared* in `onnxruntime_cxx_api.h`, but their bodies are in
`onnxruntime_cxx_inline.h`: `Ort::GetVersionString()` calls `OrtGetApiBase()`
directly, so calling it pulls the import-library symbol into the module —
exactly the link-time import the load-by-path design exists to avoid — and the
link *succeeds*, which is why nothing warns (**B**, and the plug-in that did it
crashed in its constructor; the two bodies are in the 1.20.1 headers **[V]**).
`Ort::GetAvailableProviders()` is the other shape: it calls
`GetApi().GetAvailableProviders(...)`, i.e. the table `Ort::InitApi()` installed,
so it is safe *after* that call. Go through the table you loaded either way —
`GetAvailableProviders` on that `OrtApi`, and `OrtGetApiBase` resolved with
`GetProcAddress` on your own handle for the version — and read the inline header
of your own ORT version rather than this paragraph: the two functions have
already differed once.
`dumpbin /dependents` on the finished `.ofx` is the check: no `onnxruntime.dll`
may appear. The names that call returns are the runtime's strings — copy them and
do **not** free them through `Ort::AllocatorWithDefaultOptions` (**B**: the first
`Free()` was an access violation), and ask once per process, because the answer
cannot change while that DLL is loaded.

Never put a runtime-owned object in a function-local static either. An
`Ort::Env env` there has its destructor run at `DLL_PROCESS_DETACH`, after the
host unloaded the plug-in and while ORT's thread pool is winding down — a
segfault *after* `kOfxActionUnload` returned `kOfxStatOK`, and a flaky one
because it depends on shutdown timing (measured elsewhere: the same binary
exited 0 once and 139 nine times **[B]**). Leak one environment per process
instead (`static Ort::Env* env = new Ort::Env(...)`); sessions and thread-pool
objects follow the same rule. A function-local static is only safe for objects
whose destructor does not call into the runtime.

**macOS.** The runtime is `libonnxruntime.<version>.dylib` and dyld records an
install name of `@rpath/libonnxruntime.<version>.dylib`, so the bundle needs an
`@loader_path` rpath entry and the file has to keep that versioned name.
Renaming it to the Linux SONAME, or recording `$ORIGIN` (an ELF-only token dyld
treats as a literal directory), produces a bundle that builds cleanly and cannot
load; `templates/onnx-inference-ofx/CMakeLists.txt` has the per-platform branch.

---

## 2. Tensor plumbing: where the silent bugs are

These are the same three failures as the CUDA template, plus three that only
appear with models.

| Failure | Symptom | Fix | Settled by |
|---|---|---|---|
| Address from `width * 4 * sizeof(float)` instead of `kOfxImagePropRowBytes` | shears on padded or bottom-up images; correct in the host you tested | pack through the byte stride, signed | `ofxImageEffect.h:1347-1351` (**A**) |
| Treat `kOfxImagePropData` as the top row | a labels-and-boxes overlay comes out mirrored while the pass-through copy still matches, so the output looks like a plate or font bug | `data` addresses `bounds.y1` (the bottom); rebase onto the top row once (`data + (h-1)*rowBytes`, negated stride). The pointer's origin is a separate axis from the stride's sign | field evidence (**B**); `ofxImageEffect.h:1353` (**A**) |
| Alpha overwritten by the model's 3 channels | matte destroyed, or opaque edges appear | pass alpha through unchanged | the model's shape contract (**A** in the template) |
| Tiles without halo | visible grid seams; each tile's padding contaminates its border | halo ≥ receptive-field radius; the cores are disjoint, so the halo is the only thing that makes the tiles agree | measured here: halo=0 deviates by **0.263** on a 3×3 conv where halo=1 is exact (**A**) |
| Wrong channel order | plausible but wrong colours (R/B swap) | know your model: ONNX is usually RGB, OpenCV-trained models are often BGR | model documentation (**B**) |
| Wrong value range | crushed or blown result: models trained on `[0,1]` fed `[0,4]`, or on `[-1,1]` fed `[0,1]` | normalise/denormalise explicitly and record it next to the model | model documentation (**B**) |
| Colour space mismatch | contrast/tint shift that looks like a grade error | convert with OCIO as the LTX plug-in does, or document the expected space | that project's approach (**B**) |
| Batch/`NCHW` vs `NHWC` | shape error, or a 100× slowdown from a transposition per frame | fix the layout at export, keep one layout end to end | ONNX tensor semantics (**A**) |

Measured in `templates/onnx-inference-ofx` on this machine (CPU, ORT 1.32.0,
3-channel 3×3 convolution, 64×48): whole-frame C++ output is **bit-identical**
to the Python ONNX Runtime golden (`max |diff| = 0`), tiled output with
`halo=1` is **bit-identical** to whole-frame for tile sizes 5/13/17/256 and for
1×1, 7×5, 64×3, 3×48 images, and the `halo=0` negative control differs by
**0.263** — which is the point: tiling without context is wrong, and a test that
only compares tiled-to-tiled would never notice.

---

## 3. AI pipelines: TensorRT and ONNX Runtime on OFX device pointers

The pattern for an AI-based OFX plugin (upscale, denoise, matte) is identical in
shape to the CUDA kernel path, with three additions: a model, a persistent
inference session, and a binding layer that must not copy.

### Where the pointers go

Both runtimes accept device pointers directly, which is what makes zero-copy
possible **[B]** — their published APIs, not a measurement here:

| Runtime | API | What you pass |
| --- | --- | --- |
| TensorRT | `IExecutionContext::setTensorAddress(name, ptr)` then `enqueueV3(stream)` | The OFX `kOfxImagePropData` pointer, cast to `void*` |
| ONNX Runtime | `Ort::IoBinding::BindInput/BindOutput` with `Ort::MemoryInfo("Cuda", OrtDeviceAllocator, 0, OrtMemTypeDefault)` | Same pointer |
| ONNX Runtime | `session.RunWithBinding(runOptions, ioBinding)` | — |
| ONNX Runtime | CUDA EP `user_compute_stream` provider option | The OFX `cudaStream_t`, so ORT enqueues on your stream |

**Do not** bind host memory and let the runtime copy. That is three transfers per
frame and it negates the reason for a GPU plugin.

### Shape and layout mismatch

Models want NCHW planar float32. OFX gives you interleaved RGBA. Something has to
convert, and it should be a kernel:

```
RGBA32F (interleaved)  --kernel-->  NCHW planar (+ optional resize/normalise)
                                     |
                                     v
                              inference (same stream)
                                     |
                                     v
NCHW planar            --kernel-->  RGBA32F (interleaved, cropped to RoD)
```

Both conversion kernels enqueue on the host stream, so the whole chain is ordered
without a single host-side synchronise.

### Lifecycle and the traps

1. **Load lazily.** `createInstance` may run before a CUDA context exists.
   Build the engine/session on the first `render()` (or in
   `beginSequenceRender`), keyed by `(device, input shape)`.
2. **Never rebuild per frame.** Engine deserialisation is tens to hundreds of
   milliseconds; per-frame it is unusable.
3. **Budget the VRAM.** A 4K RGBA32F frame is 66 MB; a planar NCHW float buffer
   for a 3-channel 4K tensor is 199 MB. Cache buffers per shape, free on shape
   change.
4. **Handle "no tensor cores" gracefully.** Query
   `cudaDeviceGetAttribute(cudaDevAttrComputeCapabilityMajor/Minor)` and select a
   precision (FP32/FP16/INT8) you actually support on that GPU.
5. **Free device resources before the host tears down.** Prefer
   `endSequenceRender()`; keep the destructor allocation-free. Destroying a
   TensorRT execution context during host shutdown is a known way to crash on
   exit, and an exit crash looks like your plugin to the user.
6. **Never let the runtime create its own stream and assume ordering.** If ORT/TensorRT
   will not accept yours, enqueue on your own stream and synchronise **that**
   stream before returning when the host gave you none. See §2.
7. **Ship the model as a bundle resource.** `NAME.ofx.bundle/Contents/Resources/`
   is the documented place for non-code assets; resolve it from the plugin's own
   path, never from an absolute path on the build machine. The template resolves
   `../Resources/model.onnx` relative to the loaded module, which is what makes a
   copied or symlinked install work - and what a test has to exercise by copying
   the bundle, not by pointing at `build/`. Since 2026-11-27 both suites do: a
   temporary copy of the bundle, the fixture written to
   `Contents/Resources/model.onnx`, `ONNX_MODEL_PATH` removed from the
   environment, the same golden compared, and `--non-identity` asserted because a
   model that loads leaves nothing to short-circuit. The control is the same run
   against a bundle with no model, which answers `kOfxStatOK` to `isIdentity` and
   fails the check (`evidence/2026-11-27-windows/onnx-shipped-model.log`).

---

## 4. Where the template walk-through lives

The template's file list, how to adapt it to a real model, the halo, the
provider that belongs in the same bundle, the thread budget, the detection
heads and the overlay are
[`onnx-template.md`](onnx-template.md) §1. This page keeps the facts the
template rests on, in §1 to §3, and what the device computes in §5 onward.

---

## 5. What the device computes: TF32, cuDNN's search, the arena

The CUDA execution provider is not precision-neutral by default, and the header
is the place to see what the template can and cannot switch off. The legacy
`OrtCUDAProviderOptions` struct carries `device_id`, `cudnn_conv_algo_search`
(default `EXHAUSTIVE`), `gpu_mem_limit` (default `SIZE_MAX`),
`arena_extend_strategy` (default `0`, `kNextPowerOfTwo`),
`do_copy_in_default_stream` (default `1`), the user-compute-stream pair, an
`OrtArenaCfg*` and the tunable-op fields - and **no TF32 field at all**, in the
1.20.1 headers and in the 1.32.0 headers alike (**[V]**: `onnxruntime_c_api.h`,
`OrtCUDAProviderOptions`). TF32 travels only as a key/value provider option
(`use_tf32`), so a plug-in that appends the provider through the struct cannot
turn it off: it runs with the documented default, which is **1** since 1.18 -
tensor cores truncate the mantissa to 10 bits for the convolutions and matmuls
they accelerate (**[B]**, the CUDA EP option table).

Four settings decide whether a frame is reproducible on the device:

| Setting | Default | What it costs | Where it lives |
|---|---|---|---|
| `use_tf32` | `1` | `4.5e-4` from the CPU session instead of `5.4e-7` on a 1080p conv - measured, §5 below | key/value option only |
| `cudnn_conv_algo_search` | `EXHAUSTIVE` | enumerates engine configurations through cuDNN's backend API before the first tile - ten finalised plans against `HEURISTIC`'s one on this machine, milliseconds either way; no on-disk plan cache was found to explain the rest | struct field or key/value - the template sets `HEURISTIC` |
| `gpu_mem_limit`, `arena_extend_strategy` | `SIZE_MAX`, `kNextPowerOfTwo` | the arena never returns memory and doubles as it grows, so an instance left open holds the peak of every shape it has seen | struct field or `OrtArenaCfg` |
| `cudnn_conv_use_max_workspace` | `1` | permission for the plan to reserve up to a second copy of the activation budget; what it actually reserves depends on the plan cuDNN picks | key/value option only |

**Before that was written down, the defaults were in force, and the GPU evidence
in this repository still shows it.** Both CUDA logs were produced by a
`ModelRunner` that filled three fields of the struct and inherited the rest. The
label line in them reads `CUDA (device 0, 1 thread, bundled CUDA)` - no
`tf32 off`, because nothing had set it
([`../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log)).
Those runs are still valid for what they claim - the provider loaded, the bundle
resolves, the numbers were close - but they cannot testify about arithmetic they
never pinned down, and a tolerance bisected on such a run measures the session's
defaults as much as the plug-in. That is why the clause is in the label: a log
without it says which run it was.

The template therefore appends the provider through the key/value API and states
six keys explicitly - `device_id`, `use_tf32=0`, `cudnn_conv_algo_search=HEURISTIC`,
`cudnn_conv_use_max_workspace=0`, `do_copy_in_default_stream=1`,
`arena_extend_strategy=kSameAsRequested` - instead of filling in a struct and
inheriting the rest (see §4).

**Why the C API and not the C++ wrapper.** `Ort::CUDAProviderOptions` - the
wrapper that takes a `std::unordered_map` and returns a serialised string - does
not exist in ONNX Runtime 1.20.1; it arrived in a later release. The first
version of this change used it and compiled cleanly against 1.32.0, then stopped
on 1.20.1 with `error C2065: "cuda": undeclared identifier` in the same function
- which is what a CPU-only run against the older runtime is for. The template now
uses `CreateCUDAProviderOptions`, `UpdateCUDAProviderOptions` and
`SessionOptionsAppendExecutionProvider_CUDA_V2`, stable since 1.11. The price is
the C API's shape: two arrays that must stay in the same order, so the key list
carries the comment that explains the value beside it. What that buys is not a
belief; each part was measured on one RTX 3060, on a 64-channel 3×3 convolution
at 1920×1080, against the same graph on the CPU session (**[V]**,
[`../evidence/2026-11-25-windows/onnx-cuda-ep-options.log`](../evidence/2026-11-25-windows/onnx-cuda-ep-options.log)):

| Provider options | max abs difference from the CPU session |
|---|---|
| `use_tf32=1` (the EP default) | **4.472e-04** |
| `use_tf32=0` | **5.364e-07** |

The two numbers are the whole argument. Three orders of magnitude, and the TF32
one sits forty times above the `1e-5` tolerance the suite retries a GPU run at -
so a session left on the default would fail this template's golden comparison
for a reason that has nothing to do with the plug-in, and would do it on some
kernels and not others: the suite's own 64×48 model never triggered TF32 - its
deviation from the CPU golden stayed at `1e-7` with the default on
([`../evidence/2026-11-25-windows/onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log)) -
which is how a label that says CUDA and numbers that are correct can coexist. The same graph at 640×480 gives `3.95e-4` and `4.2e-7`.

The provider's own option dump - `GetCUDAProviderOptionsAsString()`, printed per
row in the evidence log - is what makes this checkable rather than assumed: it
reads `use_tf32=0;cudnn_conv_use_max_workspace=0;cudnn_conv_algo_search=HEURISTIC`
for the template's settings, so the keys demonstrably reached the provider and
were not dropped on the way.

**`cudnn_conv_use_max_workspace=0` bought nothing measurable, and that is the
honest result.** On both graphs the device memory after a run was the same with
and without it - 3122 MB versus 3124 MB at 1080p, 536 MB at 640×480 - because
the flag is a *permission*, not an allocation: it says the plan may not assume a
large scratch buffer, and the plan cuDNN picks under `HEURISTIC` for these shapes
fits the small one either way. A second model with 7×7 kernels at the same shape
moved the same 4 MB - 1082 MB with the permission, 1078 MB without it - so kernel
size is not what decides it either (**[V]**,
[`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log)).
What the setting buys is a bound on the worst case, not a saving on either model.
The search for a plan that *does* want the large workspace ran on 2026-11-26 over
six families at 1920×1080 - 3×3, 7×7 and 15×15 kernels, a 128→128 7×7 pair, a
stride-2 downsample chain and a dilation-4 pair - and two of them again at
2560×1440. Every one moved the footprint by the same 4 MB: the permission costs
one extra arena block, and the plan chosen under `HEURISTIC` never asks for more
(**V**,
[`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log)). So the
setting is a bound on a worst case this GPU has not produced in eight measured
configurations, which is what the template's `=0` is for: it costs nothing here
and removes the case where a host's VRAM budget meets a plan that reserves
freely.

**`HEURISTIC` versus `EXHAUSTIVE` does not separate in wall-clock time, cold or
warm, and the reason is not a cache.** There is nothing to clear between runs on
this machine: `%LOCALAPPDATA%\NVIDIA` holds `DXCache`, `GLCache`, `OptixCache` and
`warp`, and no plan cache, before and after every run below, and no `CUDNN_*`
variable is set - so the uncached first session is what these numbers measure.
Five runs per setting, each in a fresh process, interleaved so that drift cannot
favour one:

| Shape | Setting | First session, median (spread) | First inference, median |
|---|---|---|---|
| 1920×1080 | `HEURISTIC` | **32.4 ms** (31.2-41.2) | 451 ms |
| 1920×1080 | `EXHAUSTIVE` | **32.1 ms** (31.7-33.8) | 450 ms |
| 640×480 | `HEURISTIC` | **32.9 ms** (31.3-35.2) | 199 ms |
| 640×480 | `EXHAUSTIVE` | **32.1 ms** (31.9-34.5) | 200 ms |

Steady state separates no better: three further creations in one process, without
warming the measured session, take 2.24-2.28 ms under `HEURISTIC` and 2.45-3.78 ms
under `EXHAUSTIVE` at both shapes (**[V]**,
[`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log)).
So the ~32 ms is context creation and cuDNN init, paid once per process whatever
the search setting, and the search itself is the milliseconds the next paragraph
unpicks. What cuDNN's own API log shows is a difference in *what is
finalised*, not in how long it takes: at the same log level `EXHAUSTIVE` calls
`cudnnBackendFinalize` ten times per session where `HEURISTIC` calls it once, and
neither mode calls `cudnnFindConvolutionForwardAlgorithmEx` or
`cudnnGetConvolutionForwardAlgorithm` at all - the convolution runs through
`cudnnBackendExecute`, so the option table's "benchmarks every algorithm against
the real tensors" describes an API this provider path never reaches. Ten engine
plans cost milliseconds at these shapes; the "minutes at 1080p" figure stays
external evidence (**[B]**, §7). The session a user waits for is the first one in
a process, and here it costs 32-34 ms whatever the search setting - context
creation and cuDNN init, not the search.

### Determinism: what the `1e-7` measures, and what it does not

Three defaults decide whether two runs of the same graph produce the same
numbers, and none of them is in the graph:

1. **`use_tf32` is on.** NVIDIA's option table says TF32 *"is enabled by
   default"* and that *"starting from ONNX Runtime 1.18, you can use this flag
   to disable it"* (**[B]**) - so the flag is the 1.18 addition, not the
   behaviour: 1.17 and earlier ran every accelerated convolution and matmul with
   a 10-bit mantissa and no way to say otherwise.
2. **`cudnn_conv_algo_search` defaults to `EXHAUSTIVE`**, which finalises more
   engine plans per convolution than `HEURISTIC` does (**[V]**: ten against one
   in cuDNN's own log). A plan is a measurement of this machine with this
   driver; another machine or another cuDNN build can select another one, and a
   plan is an accumulation order. The option table's wording still names
   `cudnnFindConvolutionForwardAlgorithmEx`, which this provider path does not
   call (**[V]**, the same log).
3. **`cudnn_conv_use_max_workspace` is `1`**, so the plan may assume a large
   scratch buffer - which changes which algorithms are candidates at all.

**The `5.364e-07` in the table above is what this model does with all three
pinned, and `4.472e-04` is what it does with one of them left alone.** So "the
inference template's model stays at 1e-7" is true in two measured situations and
false in a third: true with `use_tf32=0` (5.364e-07 at 1080p, 4.2e-7 at 640x480),
true for the suite's 64x48 model even with TF32 on - at that shape the provider
never reached a tensor-core path, which is how a `CUDA` label and a `1e-7`
comparison coexisted in the first GPU log - and false for the 1080p
64-channel 3x3 convolution under the default, where it is `4.472e-04`.

That is the point of a determinism section: **the 1e-7 is a property of the
shape, not of the provider.** A larger model does not inherit it. Three reasons,
in increasing strength: TF32 truncation applies wherever a tensor-core path is
chosen, so the error floor moves to `1e-4` (**[V]**, measured); a longer
reduction chain over more elements accumulates more rounding (**[I]**, arithmetic,
not a measurement here); and an `EXHAUSTIVE` search that is free to pick a
different plan on a different machine turns "same result" into "same result on
this machine" (**[I]**, from the documented behaviour of the search, with no
second-GPU run to confirm it).

Two of those gaps are closed, and both closed in the shape's favour. **The same
session run twice, and a second session of the same graph, are bit-identical:**
`max |d| = 0.000e+00` either way at 1920×1080, with `5.364e-07` against the CPU in
both (**[V]**, [`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log))
- so what a host compares is this shape's tolerance, not run-to-run noise.
**A model with twice the channels does not inherit the `1e-7` for free:** at 128
channels the deviation is `7.749e-07` with `use_tf32=0` and `6.853e-04` with the
default, against `5.364e-07` and `4.472e-04` at 64 channels, and `7.749e-07` and
`6.884e-04` at 640×480 (**[V]**, the same log). The floor stays at `1e-7` when
TF32 is off and moves to `~7e-4` when it is on, so a golden comparison for a
bigger model still budgets `1e-4` - and the budget comes from TF32, not from the
channel count. Still not measured: a second GPU, a second driver version, a
tiled host, and any model whose chosen plan wants the large workspace.

**Should the template set these explicitly? It does, and it should** - five keys
through the V2 API (§4), because a struct cannot express `use_tf32` at all.
One correction to the question as usually put: `cudnn_conv_algo_search` is set
to **`HEURISTIC`**, not to its `EXHAUSTIVE` default. The reason is the first
session, not the steady state: `EXHAUSTIVE` benchmarks every candidate against
the real tensors, and in a host the first session is what a user waits for.
Here both settings created the session in 2.2-3.8 ms and the first session in a
process cost 32 ms median whatever the setting, so the argument rests on what
`EXHAUSTIVE` enumerates (ten finalised plans against one, **[V]**) and on the
scale a production graph reaches (**[B]**), not on a stopwatch difference in this
repository. `HEURISTIC` is also the more
repeatable of the two - a function of shape and filter rather than a timing race
(**[I]**). What explicit options buy is a session whose arithmetic is stated;
what they do not buy is bit-identical frames across machines, which neither
cuDNN nor this repository has ever demonstrated.

The arena is also the host-facing half of this, and it is measured rather than
argued. Two shapes in one session, 640×480 then 1920×1080: the default arena
holds 3098 MB after both; `arena_extend_strategy=kSameAsRequested` with a 4 GB
limit holds 2360 MB, a quarter less; the same limit with `kNextPowerOfTwo` holds
3094 MB, so the strategy is what saves and the limit is not. The other order,
1920×1080 then 640×480, gives 3126 MB against 2086 MB and 3122 MB (**[V]**,
[`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log)).
A 1 GB limit does not degrade quietly: the run fails with `Available memory of
222494976 is smaller than requested bytes of 530841600`, so a stated bound is one
the user will see rather than a reservation the arena honours. §3's
device-pointer path changes where the bytes come from, not how much the arena
keeps.

**Several instances multiply that.** The template kept one session per instance
until 2026-11-30, so two timelines held two arenas; it now shares one session per
(model, provider, precision, thread count) process-wide, and the numbers below are
what the second *distinct* session still costs. Sharing is not free either: the
session lives as long as any instance does, so a host that deletes the node keeps
paying for it - and at the 611-byte shipped model the difference is 0-8 KiB of working
set per session, which is why the row that matters is the arena below. Measured on 2026-11-26 with every session kept
alive and run once: three sessions at 640×480 hold 2642 MB with the defaults and
980 MB with `kSameAsRequested` - 881 against 327 MB per instance - and two
sessions at 1920×1080 hold 7284 MB against 4170 MB, 3642 against 2085 MB per
instance (**[V]**,
[`../evidence/2026-11-26-windows/ep-session.log`](../evidence/2026-11-26-windows/ep-session.log)).
The default's per-instance figure is the single-session peak rounded up the
power-of-two curve, which is where "roughly twice" came from before it was
measured; the strategy is the one setting here that changes what a host pays for
a second instance. The template sets it since 2026-11-26
(`templates/onnx-inference-ofx/src/ModelRunner.cpp`), and its label repeats what
the provider reports rather than what the code asked for: `arena
kSameAsRequested` when the runtime accepted the key, `arena NOT applied` when
it dropped it.

## 6. "CUDA" in the label does not mean the GPU ran every node

A label that says only `CUDA (device 0, 1 thread, bundled CUDA)` is evidence that
the provider was created and the session accepted it. It is not evidence that
every node ran on the device. A node the provider does not
implement is assigned to the CPU EP without a message, the session builds, the
label stays, and the frame is still correct - slower, with the GPU idle for that
node (**[I]**: the fallback is the documented default; what it costs is a
per-model measurement nobody has made here).

The question has an exact answer, and the runtime ships the switch for it:
`session.disable_cpu_ep_fallback=1` makes **session creation fail** when the
non-CPU providers cannot cover every node, and it is invalid to combine it with an
explicitly added CPU EP (**[V]**: `onnxruntime_session_options_config_keys.h`,
`kOrtSessionOptionsDisableCPUEPFallback`). The shape that fits a plug-in is a
throwaway probe: create the session once with the flag, then create the real
session without it - a model with one unsupported node is still better off on the
device for the rest.

**Built here, and the answer is in the label.** `ModelRunner` builds that
throwaway session before the real one - same options, plus the key, plus the CUDA
EP and nothing else - and destroys it before the real session exists, so the
resident weights never double. The answer goes into the `provider` label, because
that is the line a log reader actually sees:

| Label | What it establishes |
|---|---|
| `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, all nodes on CUDA)` | the probe loaded the graph with the key, so every node is on the device, and the arithmetic is the one §5 measured |
| `CUDA (…, nodes left on CPU)` | the probe failed; the runtime's reason follows in the same label after `- fallback:` |
| `CPU (1 thread) - fallback: …` | no provider at all, as before |

**The third row stopped being a passing result.** A run whose `ONNXRUNTIME_ROOT`
ships `onnxruntime_providers_cuda.dll` but whose label says `CPU (1 thread)` is a
bundle that lost its provider - which is exactly what a wiped build directory
produces when the copy switch never reaches CMake, and every pixel check still
passes on the CPU path. Both suites now ask the question before they check the
label: if the runtime root carries a CUDA provider, `CPU (…)` is a failure that
names the load error, and `build.bat` forwards `OFXPLUGIN_BUNDLE_CUDA_PROVIDER`
from the environment so the switch cannot be dropped on the way to CMake
(**[V]**: 2026-11-25, a stub root with a provider that cannot load fails the
suite with `error 126`, the same root without one passes, and the real 1.20.1
tree bundles the provider and reports `all nodes on CUDA`).

The runners assert those phrases with the harness's own `--label-contains`
(`testkit/contract_main.cpp`), not by grepping its output: one implementation for
both platforms, and a failure that prints the label it read.

**Both halves of the second row are now produced, not just described.** Until
2026-11-27 the only fixture in the tree was a one-node Conv, which the provider
covers, so every run could only print `all nodes on CUDA` - the answer a real
model trips had never been observed here. `templates/onnx-inference-ofx/models/cpu_node.onnx` is `Hardmax`,
which the CUDA EP of ONNX Runtime 1.20.1 does not implement; both runners feed
it to the contract harness without a golden, and the label reads
`CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena kSameAsRequested,
nodes left on CPU) - fallback: This session contains graph nodes that are
assigned to …` while the frame still passes all 96 contract checks (**[V]**,
[`../evidence/2026-11-27-windows/onnx-cpu-node-label.log`](../evidence/2026-11-27-windows/onnx-cpu-node-label.log)).
Two candidate operators did not survive the experiment and are worth knowing
about: `RandomNormalLike` and `MeanVarianceNormalization` fail *session
creation* on this runtime, so they never reach the question the label answers.
Without a CUDA provider in the runtime root the step prints `NOT VERIFIED` and
why, instead of passing on a `CPU (1 thread)` label that says nothing about
node coverage.

**The label is checked against the runtime, not against itself.** Everything
above reads the label the plug-in wrote, which is a description of what the
plug-in *asked for*. Since 2026-12-01 the harness also asks the runtime: with
`SessionRequest::profile` set, ORT writes a profile trace, every node event in it
carries the provider that executed the node, and `ModelRunner::ProviderEvents()`
counts those fields. `ai_pipeline_test` then fails when a node ran on a provider
the label does not name - in either direction, including the late `CUDA EP ->
CPU EP` assignment the label's `nodes left on CPU` clause is about - and it
checks a label that claims the device actually has device events behind it. The
acceptance rule is exercised against labels that lie (`CUDA (… all nodes on
CUDA)` must not admit a `CPUExecutionProvider` event, `CPU (1 thread)` must not
admit a `CUDAExecutionProvider` one) so a rule that admits everything cannot pass
(**V**, [`../evidence/2026-12-01-windows/provider-trace.log`](../evidence/2026-12-01-windows/provider-trace.log)).
Two things this does not do: it counts node *events*, so a provider that is
appended and never runs a node is invisible to it (the per-append count the
feedback asked for needs `SessionGetEpDevices`, not the trace), and on this
machine the device half of the check is a printed `skip` because no provider DLL
ships in the repository - the direction that matters here is the one the trace
can falsify, a `CUDA` label with no CUDA event behind it.

**A session that loads is not a session that runs.** Since 2026-12-01 the
constructor performs one inference on an 8x8 frame (or on the model's own static
H/W when it declares them) before anyone can ask for pixels. Two failures become
load-time answers instead of mid-frame ones: the CUDA provider without cuDNN,
which builds a session and dies when the first convolution reaches for the
library, and a graph that shape inference accepts and execution refuses -
`templates/onnx-inference-ofx/models/gather_oob_3ch.onnx` is the second, and it
is why the check is testable without a GPU (**V**,
[`../evidence/2026-12-01-windows/warmup-and-device-mode.log`](../evidence/2026-12-01-windows/warmup-and-device-mode.log):
the two checks fail against the previous runner and pass against this one). A
device session whose warm-up throws is dropped for a CPU one, and the runtime's
message goes into the label's `fallback:` clause; a CPU session that throws is
an error, because there is nothing left to fall back to. The same commit adds the
`deviceMode` parameter - Auto, CUDA, CPU - which is what was *asked* for, next to
the label, which is what was *granted*; the plug-in never appends a provider it
cannot run, so an explicit CUDA choice keeps the fallback, while CPU makes a
CPU-versus-device comparison on one machine possible. Three holes are open and
stated rather than implied: the device branch of the warm-up has never executed
here (no `onnxruntime_providers_cuda.dll` ships in this repository, so every
choice yields a CPU session and a check on the mapping could not fail), the
`deviceMode` parameter has no contract assertion for the same reason, and the
warm-up's cost - one inference per session creation, at the model's static size
when it has one - is not measured.

**Reading a failed GPU run.** The expensive mistake is to treat a mismatch as a
numbers problem when it is a configuration one: with TF32 on, a convolution
rounds at `4.5e-4` (§5), so a golden comparison at `1e-5` fails for a reason that
has nothing to do with the plug-in; and a run can also fail for a reason that has
nothing to do with arithmetic at all, when a node or the provider is missing. The
label decides which of the four cases a log is in, before anyone edits a
tolerance:

| The label says | The run is | What to do |
|---|---|---|
| `CUDA (… bundled CUDA)` - no `tf32 off` | the EP defaults are in force: TF32 on, `EXHAUSTIVE`, max workspace | nothing about this frame is known; set the options, re-run, then read the numbers |
| `CUDA (…, nodes left on CPU)` | part of the graph ran on the CPU EP | not a device number: timing and coverage claims are void until the node is placed |
| `CUDA (…, node coverage unknown)` | the probe could not ask - no session was built | coverage is unknown, not "all" and not "none" |
| `CUDA (… tf32 off, all nodes on CUDA)` | every node on the device, full float32 | now it is arithmetic: the remaining difference is summation order (`5.4e-7` measured), the `1e-5` retry covers it, and a larger error is a plug-in bug |

Measured on this machine with the bundled 1.32.0 and CUDA 13 (**[V]**,
[`../evidence/2026-11-25-windows/onnx-fallback-probe.log`](../evidence/2026-11-25-windows/onnx-fallback-probe.log)):
the template's `test_conv.onnx` prints the first line in every host profile, so
its single convolution is on the device - which the old label could not say.

**What the probe does not say.** The 1.32.0 message is `This session contains
graph nodes that are assigned to the default CPU EP, but fallback to CPU EP has
been explicitly disabled by the user.` - it states the fact and names no node, so
the label says *that* something was left on the CPU, not *what*. Naming the node
needs the verbose log (`ORT_LOGGING_LEVEL_VERBOSE`, which prints the EP assignment
per node) or `optimized_model_filepath` and reading the assignment in the
optimised graph. A failed probe starts that search; it does not end it.

The probe is only worth its cost if the key does something, so that was checked
directly rather than assumed: same model, same runtime, **no provider appended**,
once with the key and once without (**[V]**, same log). Without the key the
session builds on the CPU EP; with it, creation fails with the message above. A
key that was silently ignored would make every probe pass, and the label would go
on claiming CUDA for a session that never used it - the control is what makes
"all nodes on CUDA" a claim instead of a decoration.

Two costs stay. The probe is a second session creation, the expensive half of
loading, so the answer is cached per model path: it belongs to the model, not to
the instance. And `HEURISTIC` search (§5) is what keeps that second creation
cheap.

---

## 7. Runtime versions: what a new one has to satisfy

A plug-in that links ONNX Runtime is a bet on an API surface that grows with
every release. Two questions decide whether the template's code can follow a new
version, and both are answerable from the files alone - no compiler, no GPU:

| Question | Where the answer lives | Why it is not obvious |
|---|---|---|
| Which API version does this header target, and are the calls we make declared? | `#define ORT_API_VERSION` and the declarations in `include/onnxruntime_c_api.h` | a symbol can be present in your *source* and absent from the header you built against; `\since Version N` says when it arrived |
| Which CUDA major does the provider need, and does the host ship it? | the import names inside the provider binary (`cublas64_13.dll`, `libcublas.so.12`) | the version number does not say it: 1.20.1's provider wants 12, 1.32.0's wants 13, and a host on 12 refuses the second with `Error 1114` and nothing in its log |
| Can the provider in this package be **registered**, or only appended through the built-in table? | the export table of `onnxruntime_providers_cuda.dll` / `.so` | `RegisterExecutionProviderLibrary` needs `CreateEpFactories`; a provider without it is not unregistrable by policy, it is unregistrable by construction |

`tools/check-runtime.py` answers both. It parses the header and the binary's
export and import tables in the standard library - PE and ELF - so it runs on a
Windows zip, a Linux tarball and a pip wheel alike, and it says "unreadable" for
anything it cannot parse instead of skipping it. Pointed at a built bundle it
still answers the provider half and says the headers are not there; only
`--require-api` turns that absence into a failure, because a bundle is a
legitimate thing to inspect.

```bash
python3 tools/check-runtime.py .validation/ort-gpu-1.32.0
python3 tools/check-runtime.py <root> --require-api 22 --require-plugin-provider
python3 tools/check-runtime.py <root-or-bundle> --require-cuda-major 12   # the host's major
```

Measured on the two runtimes this repository builds (**[V]**,
[`../evidence/2026-11-25-windows/check-runtime.log`](../evidence/2026-11-25-windows/check-runtime.log)):

| Root | `ORT_API_VERSION` | entry points this template uses | CUDA provider exports | what the provider imports |
|---|---|---|---|---|
| 1.20.1 | **20** | 5 of 10 - the five plugin-API calls are absent | **1** (`OrtGetApiBase`): built-in provider | cuDNN 9, cuBLAS/cuBLASLt 12, cuFFT 11, cudart 12 |
| 1.32.0 | **32** | all 10 | **3** (`CreateEpFactories`, `ReleaseEpFactory`, `OrtGetApiBase`): plugin EP | cuBLAS/cuBLASLt 13 only - cuDNN, cuFFT and cudart are resolved at run time, not imported |

**What that means before anyone writes a migration.** The registration API is a
1.22 addition, and its *provider* side is a packaging fact rather than a header
fact: the 1.20.1 provider exports one symbol, so a bundle built on it can never
be registered no matter how new the headers are. Code that uses
`RegisterExecutionProviderLibrary`, `GetEpDevices` and
`SessionOptionsAppendExecutionProvider_V2` therefore needs two things at once -
`#if ORT_API_VERSION >= 22` **and** a provider that exports `CreateEpFactories`.
The attempt of 2026-11-25 had the second on the runtime it was tested against and
still aborted with `0xC0000409` where the built-in append reports `all nodes on
CUDA`.

### The TensorRT provider in a runtime, measured

`tools/check-runtime.py` describes the TensorRT provider the way it describes the
CUDA one, and that description is what a session needs at run time: in 1.23.2's
Windows package `onnxruntime_providers_tensorrt.dll` is a built-in provider with
one export, importing cuBLAS 12, the CUDA 12 runtime and cuDNN 9, and **not**
`nvinfer_10` - the TensorRT libraries are loaded by name when the provider starts,
so a `PATH` without them answers `Please install TensorRT libraries as mentioned
in the GPU requirements page, make sure they're in the PATH or LD_LIBRARY_PATH,
and that your GPU is supported.` before any model is read (**[V]**,
[`../evidence/2026-12-05-windows/trt-ep/trt-ep-attempts.log`](../evidence/2026-12-05-windows/trt-ep/trt-ep-attempts.log)).
The provider's runtime is a package a user installs, not a toolkit a builder
links.

What it asks of its options, and what it writes:

| Option | What the runtime accepts | What it does |
| --- | --- | --- |
| `trt_engine_cache_enable` | `True` or `False`, not `1`/`0` - `1` is refused with `The value for the key 'trt_engine_cache_enable' should be 'True' or 'False'` | builds the engine at session creation, and deserialises it from the cache on the next session |
| `trt_engine_cache_path` | a writable directory | writes `TensorrtExecutionProvider_TRTKernel_graph_<model>_<hash>_0_0_sm<cc>.engine`, its `.profile` and, with the timing cache on, `TensorrtExecutionProvider_cache_sm<cc>.timing` |
| `trt_timing_cache_enable` | `True` or `False` | keeps the builder's timing cache across engines in that directory |
| `trt_fp16_enable`, `trt_int8_enable`, `trt_bf16_enable` | ignored with a warning from TensorRT 11.3 (strongly typed networks) | a recipe that only sets fp16 measures fp32 |

The cache directory belongs beside the shipped model, not in the user's `TEMP`:
the engine's name carries the compute capability and the model's graph hash, and
a directory shared by two models or two driver versions is where a stale engine
gets reused. `templates/onnx-inference-ofx/src/ModelRunner.cpp`'s
`$OFXPLUGIN_TRT_EP` block does exactly that - `TrtCacheDirectory` answers
`<model folder>/.trt-cache`, `$OFXPLUGIN_TRT_CACHE` overrides it - and
`tools/bench_ep.py --provider-option KEY=VALUE` spells the same options on a
command line. Measured 2026-12-05 on the RTX 3060 (**[V]**,
`verification-status.md` section 8): 1.457 s cold, 0.0252 s warm at 1080p, and a
maximum difference of `1.192e-07` against the CUDA EP on the same frame - where
the CUDA EP was the faster of the two (6.747 ms against 12.994 ms, 20 runs each).

**The API itself is not what aborted.** `tools/ep_register_probe.cpp` runs the
same five calls in a console process with nothing else loaded, against the same
1.32.0 provider, and every step succeeds: registration, `GetEpDevices` returning
two devices (`CPUExecutionProvider`/Intel and `CUDAExecutionProvider`/NVIDIA),
`SessionOptionsAppendExecutionProvider_V2` on the CUDA device, a session, a run
that returns 262144 values, and the unregister (**[V]**,
[`../evidence/2026-11-26-windows/ep-register-probe.log`](../evidence/2026-11-26-windows/ep-register-probe.log)).
The staged bisect the backlog row asked for is three invocations of the same
probe: `--stop 2` is registration alone, `--stop 3` adds the device list,
`--stop 6` adds the append. The two differences the row then named are switches,
and neither changes the outcome: `--private-core` loads a copy of the core under
the plug-in's name and resolves the api from that module (both report 1.32.0),
`--preload` loads cudart 13, cuBLAS 13, cuBLASLt 13, cuFFT 12 and cuDNN 9 before
the registration, and all four combinations run to `all steps completed`, with
each stage green on its own (**[V]**, same log). So the trigger is not the api,
not the rename and not the preload order - it is in the plug-in's own code path,
which is what the row now asks for.

**What the plug-in's own path answered.** `OFXPLUGIN_CUDA_EP_V2` makes
`AppendCudaProvider` take the same three calls with the same six options, and
prints each step to stderr with a flush *before* the call - a fast-fail takes
buffered output with it, so the last line written names the call that did not
return. Measured on 1.32.0 with the provider beside the `.ofx` (**[V]**,
[`../evidence/2026-11-26-windows/onnx-ep-v2-bisect.log`](../evidence/2026-11-26-windows/onnx-ep-v2-bisect.log)):
registration, `GetEpDevices` and the append return in every session the suite
creates, the labels read `CUDA (..., options requested (arena kSameAsRequested),
all nodes on CUDA)`, and the suite passes - 168 checks in each of the three host
profiles plus 90 in that run; the same template prints 148 plus 150 and 84
today, and `test-runs-and-tools.md` §1 has both rows. No step reaches `0xC0000409`, so the abort is not in the append
sequence either; the remaining difference between the two processes is the host
(§9).

**The host's own crash reports do not put this plug-in in the frame.** Every
`AppCrash_Resolve.exe_*` report under WER names a module inside the host's own
install directory as the faulting one - `cudnn64_9.dll` at `0x1586d` with
`0xC0000409` twice, `fusionsystem.dll` with `0xC0000005`, `ucrtbase.dll` with
`0xC0000409` - and each one's loaded-module list (405-458 entries) names other
third-party OFX bundles (`ONNXLoader`, `YoloDetector`, `ColorGenius`,
`LensNode`, `Topaz Video AI`, `SAM3Segmenter`, `RemObj`, `OFX-YOLO`,
`HostDump`) and never `OnnxInference.ofx.bundle`: zero of the reports list it
**(V)**, [`../evidence/2026-12-05-windows/row13-start-race/wer.txt`](../evidence/2026-12-05-windows/row13-start-race/wer.txt)).
A plug-in that is not in the list is not the frame that aborted, so the abort is
the host's own - and with the same `ucrtbase` signature ended this repository's
console `ai_pipeline_test.exe`, a two-file CPU bundle runs in the host and quits
cleanly.

**A start that never answers is the host's race, not the bundle's.** The same
provider bundle, installed unchanged and with nothing rebuilt, timed out on one
`-nogui` start and connected and rendered on the next: the 14:58 start ended
`TimeoutError: no Resolve after 300s` after the host's own script server logged
`RemoteApp::Connect (000000000000029C) - ioctlsocket(block) err 1`, `HostApp
destroy` and `Script Server Terminated: done: 1, err: 0`, while the 15:09 start
connected in 29 s and rendered 1920x1080 (**[V]**, [`../evidence/2026-12-05-windows/row13-start-race/host-log-e0.txt`](../evidence/2026-12-05-windows/row13-start-race/host-log-e0.txt),
[`poc-e0-timeout.json`](../evidence/2026-12-05-windows/row13-start-race/poc-e0-timeout.json) against
[`poc-e5-second-start.json`](../evidence/2026-12-05-windows/row13-start-race/poc-e5-second-start.json)).
The same handshake-and-termination lines appear in the host's log on 2026-12-04,
in sessions that were not this harness's. And the bundle's parts do not change
it either: with the runtime DLL renamed away the host connects and the effect is
absent from the 237 it lists (**[V]**,
[`poc-e2-no-runtime.json`](../evidence/2026-12-05-windows/row13-start-race/poc-e2-no-runtime.json)),
the two-file CPU bundle connects and renders
([`poc-cpu-two-files.json`](../evidence/2026-12-05-windows/row13-start-race/poc-cpu-two-files.json)),
and the bundle removed leaves the reference one connecting and rendering
([`poc-e3-control.json`](../evidence/2026-12-05-windows/row13-start-race/poc-e3-control.json)).
So a refused start is not a property of the bundle in the OFX directory, and
`tests/resolve/test_start_retry.py` pins the harness's answer: one retry, with
the first start killed with its helpers before the second.

Two more states were tried by swapping the provider DLL in the built bundle, and
the registration step survives both with a status rather than a fast-fail: with no
provider beside the `.ofx` it is `Error loading "…" which is missing. (Error 126)`,
and with the 1.20.1 provider - whose DllMain cannot initialise against a 1.32.0
core, the mismatch a host with cuBLAS 12 is in - it is `But no dependency issue
could be determined. (Error 1114: eine DLL-Initialisierungsroutine ist
fehlgeschlagen)`. The session falls back to the CPU and says so in the label; the
suite exits 1 only because its CUDA gate refuses a CPU fallback. That is why the
V2 stage line prints the whole status text: the label's shortened message stops at
the path and never reaches the reason.

**The pairing is enforced where it can still change, not remembered.** The rule
is one line - Resolve 21.2 ships cuBLAS 12, so the 1.20.1 provider (imports 12)
loads there and the 1.32.0 provider (imports 13) fails with `Error 1114` - and
there are now three places that say it and one that acts on it:

- `tools/check-runtime.py --detect-host-major <host dir>` prints the major the
  host **ships**, read from its own `cublas64_<n>.dll` (or
  `libcublas.so.<n>`), and says so on stderr with the file it read. This is the
  only honest source: a driver reports the toolkit it *supports*, so a driver that
  offers 13 in front of a host that ships 12 is exactly how a CUDA-13 provider
  lands in a CUDA-12 host.
- `build.bat` calls it before the provider gate: `RESOLVE_EXE`,
  `OFXPLUGIN_HOST_DIR`, else the DaVinci Resolve directory under `Program Files`,
  and prints `CUDA-major gate: 12, read from <dir>`. `OFXPLUGIN_HOST_CUDA_MAJOR`
  still overrides - and the build prints that the number is then the builder's
  claim, not a measurement. `build.sh` does the same on Linux.
- the provider gate itself stops the build with the whole story:
  `FAIL: onnxruntime_providers_cuda.dll imports cuBLAS/CUDA runtime 13, but the
  host ships 12: a host refuses such a provider at load (error 1114, the DLL
  initialisation routine failed). Build the bundle against an ONNX Runtime whose
  CUDA provider targets 12 (1.20.1 pairs with CUDA 12, 1.32.0 wants CUDA 13)…`
  and a non-zero exit (**[V]**, measured against `.validation/ort-gpu-1.32.0`,
  2026-11-27).
- at load time, when a host still gets the wrong pairing from somewhere else, the
  provider label's reason now carries the same sentence: `ShortMessage` keeps
  ORT's own status text and `PairingNote()` appends what it means when that text
  contains `1114`. The status stays first because it is the evidence.

**What the host's own crash reports said.** The abort of 2026-11-25 left no
stack here, but Windows kept four reports for `Resolve.exe` in
`C:\ProgramData\Microsoft\Windows\WER\ReportArchive`, and each one carries a
signature and the `LoadedModule` list of the process that died. Three of them are
`0xC0000409`: two inside the host's **own** `cudnn64_9.dll` 9.8.0.87, at the same
offset `0x1586d` a week apart, one inside `ucrtbase.dll`. Our `.ofx` files and our
bundle's provider DLLs appear in **none** of the four module lists — what was
loaded beside the host's own ONNX Runtime and cuDNN were other vendors' ONNX
plug-ins (`ColorGenius` `PFCDynamicManagerOnnx.dll` in all four, `YoloDetector`'s
cuDNN in one, an older `ONNXLoader.ofx.bundle` under a different identifier in
two). The same `ucrtbase` + `0xC0000409` signature also ended this repository's
console `ai_pipeline_test.exe` on 2026-11-25, in a process with no OFX host at
all. A host run with a CPU-only bundle — two files, no provider, no cuDNN — loads,
renders 1920×1080 on the CPU path and quits cleanly (**[V]**,
[`../evidence/2026-11-27-windows/resolve-crash-narrowing.log`](../evidence/2026-11-27-windows/resolve-crash-narrowing.log)).
So the fail-fast is in the host's own AI stack, not in this plug-in's path, and
the missing instrument is a dump: `LocalDumps` has no entry for `Resolve.exe`, so
WER archived the signature and discarded the memory.

**Two behaviour facts the run produced**, both now part of the path. A second
registration in the same environment is an *error*, not a no-op: registering per
session made the second of two identical instances fall back to the CPU, and the
contract's "identical pixels" check then compared two providers - so the device
list is resolved once per module load. And a host that unloads and reloads the
plug-in in the same process empties the module's own flag while the runtime keeps
the registration, so `already registered` is read as success. One honesty detail:
the registration API returns nothing, so a V2 session's label says *what it
requested* rather than reusing the built-in append's provider serialisation - the
"NOT applied" clause exists for exactly the case where the two differ.

**The third question is about the model, not the API.** A runtime can keep every
entry point and still change a fusion, an ordering or a rounding, and the only
way to see that is to run the graph. `tools/check-model-canary.py` loads the
shipped `test_conv.onnx` on whatever runtime is installed and compares the output
with the committed golden at tolerance 0 - the CPU execution provider reproduced
that golden bit for bit on 1.20.1 and on 1.32.0, so a difference is news. It
prints the runtime version, the model's opset and the newest opset the installed
`onnx` package knows, and exits 1 on a mismatch. `canary.yml` calls it weekly
against an unpinned install, which is what turns "a runtime was released" into
"the pin is about to matter" before a user hits it; the pinned gate in
`linux.yml` still runs the version the documents name. Measured here on
1.32.0: opset 17, IR 8, max difference 0, and a golden shifted by 0.5 exits 1
(`../evidence/2026-11-26-linux/model-canary.log`).

**What the import table already settles.** The 1.32 plugin provider imports
neither cuDNN, cuFFT nor cudart, and it does not import the core library at all -
it receives the api pointer in `CreateEpFactories`. §4's preload story - load the
four CUDA groups by absolute path so the built-in provider's imports resolve -
is therefore a property of the *built-in* provider. A plugin EP brings its own
loading order, which is one more reason the two paths must not be mixed in one
label.

**The deprecation watchlist**, so a version bump is a decision and not a
surprise:

| Change | Since | Replaces | Source |
|---|---|---|---|
| `use_tf32` can be switched off at all | 1.18 | nothing - TF32 was always on before, with no flag | CUDA EP option table (**[B]**) |
| CUDA EP registration as a plugin library | 1.22 | `SessionOptionsAppendExecutionProvider_CUDA_V2` for bundles that ship their own provider | `onnxruntime_c_api.h` (**[V]**) |
| The **NvTensorRT RTX** provider bridge | removed in 1.32; its options class stays for source compatibility | "Use the NVIDIA TensorRT RTX plugin EP via `OrtApi::RegisterExecutionProviderLibrary` instead" | `\deprecated` block above `NvTensorRtRtxProviderOptions` in the 1.32 header, quoted (**[V]**) - note this is *not* the classic TensorRT EP, which 1.32 still ships as a built-in provider (`onnxruntime_providers_tensorrt.dll`, one export, imports `nvinfer_10`) |
| cuDNN as one DLL | 9 | ten DLLs under one dispatcher (`cudnn_engines_*`, `cudnn_ops`, ...) | the bundle listing in §4 (**[V]**) |
| `ep.cuda.*` option namespace | with the plugin EP | the bare key names the built-in append takes | measured 2026-11-26: the six bare keys passed to `SessionOptionsAppendExecutionProvider_V2` reach the runtime's config as `ep.cuda.<key>` (its log names `ep.cuda.device_id`, with an `already exists` warning per append), and the session places every node on CUDA (**[V]**, `../evidence/2026-11-26-windows/onnx-ep-v2-bisect.log`) |

**Adding a version, in order.** (1) extract it under `.validation/`, beside the
version it replaces, never on top of it; (2) run `tools/check-runtime.py` with the
gates the code needs - if `--require-plugin-provider` fails, the code path that
needs it is not available, whatever the header says; (3) build the CPU
configuration first, then the CUDA one, because a header change shows up as a
compile error long before it shows up as a wrong number; (4) run
`test/test.bat` or `test/run-tests.sh` against the GPU root and read the `provider`
label - `bundled CUDA` and `all nodes on CUDA` are the two facts that make a GPU
run a GPU run; (5) add the row to the matrix above and the log to `evidence/`,
and keep the older rows: they are what tells the next reader which code paths
still have a runtime to serve.

## 8. A Windows GPU path without CUDA: what DirectML measured here

Every GPU path in this repository is CUDA, and CUDA reaches one vendor. A Windows
machine with an AMD or Intel GPU gets the CPU provider and nothing else, which is
what this section measures: ONNX Runtime ships a DirectML provider, it installs as a
wheel (`onnxruntime-directml`), and it runs on whatever the machine has.

Measured on 2026-11-26 on the RTX 3060 - the same GPU the CUDA numbers come from,
so the comparison is provider against provider rather than card against card -
`onnxruntime-directml` 1.23.0, 20 iterations after three warm-up runs, median of
wall clock, output compared with the CPU provider element-wise (**[V]**,
[`../evidence/2026-11-26-windows/directml-vs-cpu.log`](../evidence/2026-11-26-windows/directml-vs-cpu.log)):

| Model | Frame | CPU | DirectML | CPU/DML | max abs difference |
|---|---|---|---|---|---|
| `test_conv.onnx` (shipped, 3 channels, one conv) | 640×480 | 1.88 ms | 2.14 ms | **0.88×** | 7.5e-08 |
| the same | 1920×1080 | 13.83 ms | 14.17 ms | **0.98×** | 1.2e-07 |
| 128 channels, two convs | 640×480 | 149.5 ms | 31.9 ms | **4.69×** | 5.1e-07 |
| the same | 1920×1080 | 926.4 ms | 206.6 ms | **4.48×** | 7.2e-06 |

**Three things follow, and the first is the one that matters for a plug-in.**

*DirectML is not automatically faster than the CPU.* On the model this repository
actually ships - three channels, one convolution - it is at best level with the
CPU and at worst slower: the two runs behind this log gave 0.74× and 0.88× at
640×480, 0.91× and 0.98× at 1080p. A per-call dispatch cost meets a kernel the
i7-8700K's AVX2 finishes in 1.9 ms, and there is nothing left to amortise. The
128-channel stack is the case where it pays, 4.5 to 4.7 times the CPU.

*It is still far behind CUDA.* The same model at 1920×1080 runs 206.6 ms here
against **32.1 ms** in the table of §5, so a Windows machine with an AMD or Intel
GPU is not offered "the GPU path with another vendor" but one roughly six times
slower than the path Section 5 documents. That comparison crosses runtime versions -
1.23.0 for this run, 1.32.0 for Section 5 - so it is an order of magnitude, not a
ratio.

*The CPU side moved as well.* Section 5 records 450 ms for the same model and size
on the CPU provider under 1.32.0; this run measures 926 ms under 1.23.0. The CPU
provider therefore got about twice as fast between those two versions, which is the
number a DirectML decision has to be judged against: 4.5 times the CPU it was
measured with is closer to 2.2 times the CPU this repository would ship beside.

*The tolerance does not carry over.* The largest difference against the CPU is
7.2e-06 at 1080p, against 5.4e-07 the CUDA path measured on the same model (§5).
A test that compares provider output with a tolerance written for CUDA would fail
on DirectML while the model is fine; the going guess is that DirectML downcasts
some ops to 16-bit, which this run does not prove. Either way the golden and its
tolerance belong to the provider, not to the model - the same lesson §6 draws
about a label that names a provider.

**What this means for the template.** Nothing here argues for adding DirectML
today: the provider is in sustained engineering upstream while new Windows work
has moved to WinML, and this repository's guarantee is a measured path, not a list
of providers. What the numbers do support is a narrower statement, and it is the
one thing this section leaves open: a non-CUDA Windows GPU earns its place on a
model with enough work per call - a 128-channel stack, not a single 3-channel
convolution - and the model this repository ships is in the second group. Anyone
who needs the first group has these four numbers to start from, and a tolerance
that belongs to the provider rather than to the model.

## 9. Building an ONNX graph from NumPy weights, without PyTorch

A model release does not have to carry an ONNX file. A packed NumPy archive
(`.npz`) with the weights and a short description of the architecture is common,
and `onnx.helper` plus `numpy` is enough to build the graph the plug-in needs
without Torch in the build or on the developer's machine (**[B]**, one project's
conversion of two models). The API is tedious, not hard; what costs time is the
handful of mistakes below, all of which produce a graph that loads and runs.

### 9.1 Split the graph where the cache is

An autoregressive model has one pass that runs once and one step that runs N
times. Build two graphs:

- **Encode** - prompt in, the initial KV cache out. Run once per render.
- **Step** - one token plus the cache in, the logits and the new cache out. Run
  once per generated token.

Pass the cache as **explicit graph inputs and outputs**, one pair per layer, shaped
`[H, T, hd]`. Do not build the loop as `If` or `Scan`: the driver then keeps two
flat buffers per layer and swaps them per step, and the loop that a host aborts
mid-render is a `for` in C++ rather than a control-flow node ONNX Runtime owns
**[B]**. The C++ engine in §4 works this way, and a second sampling stream is a
dimension of the same buffers rather than a second graph.

### 9.2 Three mistakes that survive a successful load

| Mistake | Symptom | Fix |
|---|---|---|
| Attention value path | Plausible-looking garbage; the first tokens look right | `softmax(scores)` is `[H, T, T]` and the value matmul needs `[H, 1, T]` - transpose before `MatMul` |
| Shape metadata | A rank mismatch at run time, far from the node that is wrong | Build every initializer with `onnx.numpy_helper.from_array` from the real array, and set `dim_param` on the graph inputs, not only their names, or shape inference fuses the graph wrongly |
| Metadata | A model file and a sidecar that disagree after one edit | Token tables, merge rules, writer names and the source hash go in `ModelProto.metadata_props`, so the plug-in reads exactly one file |

The value-path mistake is the one worth a test rather than a review: the graph
passes shape inference, runs, and returns tokens. Only a comparison against the
reference implementation finds it.

**Quantised weights stay quantised.** An int8 checkpoint does not need to become
float to become ONNX: keep the int8 initialiser and add `DequantizeLinear(axis=1)`,
which is how a 540 MB text tower stayed 540 MB instead of 1.5 GB. `LayerNorm` maps
to the fused `LayerNormalization` op, and a large id remap is a `Gather`, not 256 000
`Constant` nodes (**[B]**). Both are the difference between a graph a browser can
open and one that exhausts an editor.

### 9.3 Gate the conversion before any C++ exists

Do not start the plug-in until a Python script drives the exported graphs through
the **same decoding loop** as the reference implementation and compares the full
decoded result, `atol=1e-6` - not the first few tokens. A transposed value path
produced identical token prefixes and only the tail differed (**[B]**); a check on
the prefix would have called that graph correct.

For a text tower or any transformer, compare **per-layer intermediates** as well:
the embedding, then each layer's `q`, `attn`, `mlp` and normalised output. A gate
written as `0.5*(1+tanh(...))` without the leading `x` loads, runs, and returns a
normalised vector that is simply wrong - cosine 0.83 against the reference in one
project, found only by dumping both sides layer by layer (**[B]**). A single
final-output comparison tells you the graph is wrong; the intermediate dump tells
you which node is wrong, in one pass.

The script belongs in the repository beside the exporter, and the plug-in's test
suite keeps the same numbers as a golden. `../references/testing-layers.md` §6
places that harness among the layers; the rule here is only that the conversion is
not finished when the graph loads.

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here
