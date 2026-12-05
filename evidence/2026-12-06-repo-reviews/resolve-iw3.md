# Review: `enoky/resolve-iw3`

Read-only review of commit `1bc1d8f` (2026-07-31). The repository is MIT, so its
code is engineering evidence here, not something to copy into this tree without a
separate decision. No source was copied.

## Repository and licence

- **MIT.** `LICENSE:1` says `MIT License`; `LICENSE:3` is `Copyright (c) 2026
  enoky`.
- **Derived work is declared, not hidden.** `NOTICE:1-15` records the parts taken
  from nunif/iw3 (also MIT), including `stereo_warp.py`, `stereo_warp_onnx.py`
  and `ofx/plugin/stereo_pipeline.cpp`; `NOTICE:33-36` records the two converted
  row-flow weights and the author's redistribution confirmation.
- **What it explicitly does not ship.** `NOTICE:28-31` says no inpaint weights are
  shipped, and `NOTICE:39-40` says the CC-BY-NC-4.0 depth models are not used; depth is an input clip.
  That is a clean separation for a stereo effect: it avoids the non-commercial
  depth models rather than relicensing around them.
- **Scope.** `README.md:3` describes it as a Resolve stereo-conversion plugin
  built on iw3's warp and inpaint models. It is a Windows-only, Resolve-Studio,
  Fusion-node plugin: `README.md:108-115` records the Fusion-only two-input
  constraint, the NVIDIA-only GPU path, and the rule never to link ONNX Runtime.

## Architecture

- **One bundle, one effect.** `ofx/plugin/iw3stereo.cpp:34-38` defines
  `com.nunif.iw3.stereo`, “iw3 Stereo”. `ofx/CMakeLists.txt:65-80` defines
  `ofx_bundle()`, and `:138-176` builds `iw3stereo` plus probe executables.
  There is no multi-factory module here; the design is one effect per bundle.
- **The effect is a Fusion General-context node with a second clip.** `describe`
  adds `eContextGeneral` and `eContextFilter` (`iw3stereo.cpp:1474-1478`);
  `describeInContext` defines the `Depth` clip only in General
  (`iw3stereo.cpp:1502-1511`) and marks it optional (`:1509`).
- **One shared process-wide runtime, deliberately leaked.**
  `iw3stereo.cpp:207-226` creates a function-local static pointer to
  `OrtRuntime`; `:268-274` starts its bring-up on a detached, leaked
  `std::thread`. The comments at `:208-226` explain the real reason: a normal
  static destructor would release an ORT session and CUDA context during process
  shutdown and deadlock Resolve’s exit. This is a useful pattern, but it is a
  process-lifetime singleton: there is no unload/reload path.
- **Five ONNX graphs share one runtime.** `iw3stereo.cpp:212-219` lists the five
  model files and `:220-225` gives the conservative-session-options flags per
  graph. `OrtRuntime::open` builds them as separate sessions
  (`ofx/common/ort_runtime.cpp:206-343`), with provider attachment at `:234-259`.
- **Temporal work is declared, not guessed.** `getFramesNeeded` returns the
  twelve-frame window only for the two temporal inpaint methods
  (`iw3stereo.cpp:463-487`), and asks both clips for it (`:481-487`).

## Render and addressing

- **The main render path is explicit about what it accepts.** `render` is
  `iw3stereo.cpp:1182`; it fetches destination, source and depth
  (`:1186-1189`), rejects anything that is not float RGB/RGBA
  (`:1193-1197`), and clamps the render window to the destination bounds
  (`:1202-1210`). The float-only choice is a real limitation for an 8-bit
  timeline, but it is stated by the check rather than assumed.
- **Addressing is done once per row, not once per pixel.** `rowPointer` computes
  `base + (y - bounds.y1) * rowBytes` (`iw3stereo.cpp:68-80`), and the comment
  at `:68-70` says the probe’s per-pixel `getPixelAddress()` cost more than the
  inference. This is a pattern worth copying directly.
- **The CPU and GPU pass-through paths are separated.** `passSourceThrough`
  chooses `devicePassthrough` when `args.isEnabledCudaRender` is true
  (`iw3stereo.cpp:348-383`) and `passthroughHost` otherwise
  (`:386-413`). `devicePassthrough` is declared in `stereo_gpu.h:126-139` and
  explicitly refuses to read a device pointer on the CPU. This is the safety
  pattern that prevents the documented access violation.
- **The GPU path reads every image’s own bounds.** `renderCuda` derives source,
  depth and destination pitches in floats (`iw3stereo.cpp:774-777`), takes
  `args.pCudaStream` at `:779`, and passes each image’s offsets and extents into
  `packSource`/`packDepth` (`:785-795`). The comment at `:781-784` states why
  assuming the render window’s origin would be an out-of-bounds device read.
- **Bypass is safe when the depth clip is missing.** `render` reports and calls
  `passSourceThrough` rather than indexing a missing depth image
  (`iw3stereo.cpp:1219-1224`). That is the right fallback for a Filter-context
  application, where the second clip cannot exist.
- **The GPU path declines rather than reading device memory on the CPU.**
  `renderCuda` returns false if CUDA is not enabled, no device is available, or
  ORT is not device-capable (`iw3stereo.cpp:747-755`); `render` then calls
  `passSourceThrough`, not the CPU loop, whenever `args.isEnabledCudaRender` is
  true (`:1242-1248`). That is exactly the branch that must not fall through to
  host pointers.

## CPU/GPU strategy

- **CUDA is meant to be optional at build time.** `ofx/CMakeLists.txt:4-18`
  checks for a CUDA compiler, enables it only when found, and sets
  `IW3_HAS_CUDA`; `:138-141` appends `stereo_gpu.cu`, `monobw_gpu.cu` and
  `mlbw_gpu.cu` only when CUDA exists. The intent is clear: a CPU-only build
  should still work.
- **The intended CPU-only build is not actually implemented in the source.**
  `iw3stereo.cpp:21` includes `<cuda_runtime.h>` unconditionally;
  `:1493-1494` advertises `setSupportsCudaRender(true)` and
  `setSupportsCudaStream(true)` unconditionally; `:743-830` calls CUDA APIs and
  `iw3::devicePassthrough`/`GpuPipeline` methods that live in the `.cu` files.
  CMake does not define `IW3_HAS_CUDA` for `iw3stereo.cpp`, and there is no
  `#ifdef` around the CUDA half. So “without CUDA it builds and runs on the CPU”
  (`ofx/CMakeLists.txt:4-5`) is not true of this translation unit: a build with
  no CUDA compiler still compiles the CUDA include and advertises a device path,
  while the definitions are omitted. This is the sharpest build/portability
  problem in the repository.
- **The advertised stream is used for the packs but then synchronised.**
  `describe` advertises `setSupportsCudaStream(true)` at `iw3stereo.cpp:1494`,
  and `renderCuda` takes `args.pCudaStream` at `:779`. But after the pack
  kernels it calls `cudaStreamSynchronize` on the host’s stream at `:813`, and
  the same call appears at `:617`, `:720`, `:944`, `:958` and `:1023`. The
  comment at `:793-798` says sharing the stream through ORT’s
  `user_compute_stream` would remove this synchronise, but it is not done because
  the session is built once and the host stream is only known per render.
  That is an honest comment and a real contract violation: the OFX spec says a
  plug-in given a stream should enqueue and return, not wait on the host’s stream.
  It also means Resolve cannot pipeline this effect against its own work.
- **ORT itself runs on its default stream, not the host’s stream.**
  `OrtRuntime::runDevice` calls `RunWithBinding(model.session, nullptr,
  model.binding)` (`ofx/common/ort_runtime.cpp:817`); the `nullptr` is the run
  options, not a stream, but the session was created without
  `user_compute_stream`. The host stream is only used for the pack kernels, then
  the effect waits for it before a synchronous ORT run. So this is not a
  zero-copy, fully stream-ordered pipeline; it is “device-resident, but serialised
  at the ORT boundary”.
- **The device path does avoid PCIe copies.** `OrtRuntime::bindOutputs` binds
  outputs to `_cudaMemoryInfo` (`ort_runtime.cpp:446-470`), and `runDevice`
  creates tensors with `CreateTensorWithDataAsOrtValue` over device memory
  (`:773-821`). The comments at `iw3stereo.cpp:415-419` say the CPU path moved
  25 MB up and 50 MB back per 1080p frame; that is the right reason to keep the
  device path.
- **The inpaint models are deliberately GPU-only.** `render` declines to run
  them on the CPU and passes the source through with a message
  (`iw3stereo.cpp:1250-1266`). That is defensible given a 2.26M-parameter
  network and the measured cost, but it makes the CPU fallback claim partial:
  only `row_flow_v2`/`row_flow_v3` have a CPU path.
- **Device support is checked cheaply and once.** `GpuPipeline::deviceAvailable`
  is a static check (`stereo_gpu.h:66-68`), and `renderCuda` calls
  `deviceAvailable()` and `ort.deviceCapable()` before preparation
  (`iw3stereo.cpp:747-755`). Good: the fallback decision is not a per-pixel
  query.

## Parameters and host handling

- **Parameters are read at the render time, not at instance creation.**
  `readSettings` uses `getValueAtTime(time)` for every control
  (`iw3stereo.cpp:277-335`), which is the right shape for animated settings.
- **Option order is deliberately stable, with the default not first.**
  `model->setDefault(1)` selects `row_flow_v3` while `row_flow_v2` remains index
  0 (`iw3stereo.cpp:1528-1538`); the comment at `:1535-1537` says the option
  order is the saved meaning and cannot be rearranged. This is a good rule for
  persisted choice parameters.
- **The second clip is optional and the filter context is handled.**
  `depth->setOptional(true)` (`iw3stereo.cpp:1509`), and the constructor catches
  a missing clip (`:98-105`). `render` then passes through when depth is absent
  (`:1219-1224`). Good host compatibility.
- **The descriptor avoids unsupported features.** `setSupportsTiles(false)`
  (`:1485`), `setSupportsMultiResolution(false)` (`:1484`),
  `setSupportsMultipleClipPARs(false)` (`:1488`), and
  `setTemporalClipAccess(false)` (`:1486`) are declared conservatively. That is
  right for a whole-window effect, but `setTemporalClipAccess(false)` is in
  tension with `getFramesNeeded` asking for twelve frames at `:463-487`; this
  should be checked against the host’s actual `getFramesNeeded` behaviour, not
  assumed. The repository’s `ofx/probe/iw3temporal.cpp` is the right kind of
  probe for that question.
- **Messages are de-duplicated and host-safe.** `report` stores `_lastMessage`
  and skips a repeated message (`iw3stereo.cpp:338-346`), and the
  `setPersistentMessage` call is wrapped in `try` because some hosts refuse
  messages from a render thread (`:343-348`). Good pattern.
- **`isIdentity` is always false** (`iw3stereo.cpp:125`). That is correct for an
  image-changing effect, even when a parameter combination would be a no-op; it
  avoids a host skipping a render that would have changed the frame.
- **Pixel depth is float-only.** `render` rejects anything other than
  `OFX::eBitDepthFloat` (`iw3stereo.cpp:1193-1197`). This is a documented
  limitation rather than a silent conversion, but it means an 8-bit or 16-bit
  host render gets no effect. If portability matters, a CPU 8-bit path would be a
  separate piece of work, not a small conditional.

## Tests

- **The CPU numeric core is tested against the Python reference, not against
  hand-written expectations.** `tests/cpp/test_pipeline.cpp:3-7` says the Python
  is validated against stock iw3 at max absolute difference 0, and the C++ test
  reads reference data generated by `tools/dump_pipeline_reference.py`;
  `:55-57` is the entry point. That is the right direction: the port is checked
  against the implementation it claims to reproduce.
- **The CUDA kernels are checked separately.** `tests/cpp/test_monobw_gpu.cu` and
  `tests/cpp/test_mlbw_gpu.cu` run the kernels against the same reference data,
  and `ofx/CMakeLists.txt:181-217` builds them only when CUDA is available.
- **There is a real production-code test for the inpaint path.**
  `tests/cpp/test_inpaint_ort.cu:1-3` says everything it runs is the production
  code (`OrtRuntime`, the kernels, device pointers), and
  `ofx/CMakeLists.txt:219-232` builds it when CUDA exists. This is the strongest
  test in the repository: it can localise a Resolve failure to the glue or the
  pipeline.
- **The Python tests compare against stock iw3 and the ONNX graph.**
  `tests/test_stereo_inpaint.py:1-4` says the test must match stock iw3 at max
  absolute difference 0; `tests/test_mlbw_onnx.py:4-6` says the reference is the
  fused Torch graph and the suite inherits the diff-0 guarantee.
- **Missing tests are the OFX boundary and the build matrix.** No test calls
  `describe`/`describeInContext`, instantiates the effect, checks the clip
  definitions, calls `getFramesNeeded`, or renders through a host. The
  `ofx/probe/` executables are instrumentation (`iw3probe.cpp`,
  `iw3temporal.cpp`, `iw3ort.cpp`), not a regression test. The checkout has no
  CI workflow: the top level has no `.github/` and no `Makefile`; the only
  instructions are manual in `README.md:123-160`.
- **The test instructions are machine-locked.** `README.md:127` and
  `README.md:139` invoke `F:/_AI_PROJECTS_/nunif/venv/Scripts/python.exe`; the
  README says `NUNIF_ROOT` can move nunif (`README.md:131`), but the commands
  themselves still use the `F:` path. That is fine for the author’s machine and a
  concrete obstacle for anyone else.

## Build and package

- **The bundle layout is explicit and correct.** `ofx/CMakeLists.txt:65-80`
  builds a module, names it `.ofx`, and puts it under
  `Contents/Win64/<target>.ofx`; `:138-176` sets the plugin sources;
  `:233-234` installs the bundles into `OFX_PLUGIN_DIR`.
- **The ONNX Runtime is loaded dynamically, never linked.**
  `ofx/CMakeLists.txt:84-88` and `:99-100` explain that Resolve ships its own
  `onnxruntime.dll` and that the plugin loads its runtime by absolute path; the
  code confirms this at `ofx/common/ort_runtime.cpp:71-100` and `:109-124`.
  This is a pattern worth copying for any host that ships a conflicting runtime.
- **The CUDA provider’s private DLLs are staged, not installed system-wide.**
  `ofx/CMakeLists.txt:109-124` copies `onnxruntime.dll` and the provider DLLs
  into `<bundle>/ort/`, and `README.md:113-120` says cuBLAS/cuDNN are fetched
  into the installed bundle, not installed system-wide. Good packaging.
- **The build paths are hard-coded.** `ofx/CMakeLists.txt:26-31` defaults
  `OFX_SDK_DIR` to `C:/ProgramData/.../OpenFX`; `:38-40` defaults
  `OFX_PLUGIN_DIR` to `C:/Program Files/Common Files/OFX/Plugins`; `:99-100`
  defaults `ORT_PYTHON_DIR` to
  `F:/_AI_PROJECTS_/nunif/venv/Lib/site-packages/onnxruntime/capi`. The first
  two have overrides; the ORT path has a cache variable but no discovery or
  fallback. A clean checkout on another drive will not configure without editing
  the cache. `README.md:139` repeats the `F:` assumption.
- **Installation needs elevation.** `README.md:139-143` and
  `scripts/install-ofx.ps1:13` default to Program Files; the script copies
  bundles with `Copy-Item` (`scripts/install-ofx.ps1:69`). That is normal for
  Resolve’s OFX directory, but it should be stated as a user decision, not a
  silent requirement.

## Patterns worth adopting

1. **Row pointer once, not per pixel.** `iw3stereo.cpp:68-80`; it is the same
   rule this tree already applies, and the comment records the measured reason.
2. **Separate the host-pointer and device-pointer pass-through paths.**
   `iw3stereo.cpp:348-383` + `:386-413`; `devicePassthrough` is the only safe
   way to copy when `getPixelData()` is a device address.
3. **Decide the fallback before touching the image.** `renderCuda` checks
   `isEnabledCudaRender`, `deviceAvailable`, `deviceCapable` and `prepare` before
   it reads a pointer (`iw3stereo.cpp:747-755`), and `render` refuses to run the
   CPU loop on device memory (`:1242-1248`).
4. **Per-model ORT sessions with device-bound outputs.**
   `ort_runtime.cpp:206-343` and `:446-470`; outputs stay on the GPU and the
   only host allocations are the small shapes/scalars.
5. **Process-lifetime runtime with no static destructor.**
   `iw3stereo.cpp:207-226`; this avoids the shutdown deadlock. Copy the reason
   and the lifetime, not just the leak.
6. **Background bring-up while the node is being wired.**
   `iw3stereo.cpp:268-274`; the first visible frame does not pay the 60-240 ms
   provider/session start.
7. **Precomputed separable resample axes.**
   `stereo_pipeline.cpp:106-152`; `DepthResizer::resize` (`:154-198`) builds
   the weights once and reuses them, and the antialias centre at `:129-134` is
   deliberately `scale*(i+0.5)`, not `scale*i`. The comment records the 0.2 px
   difference from the wrong form.
8. **Temporal frames declared through `getFramesNeeded`, not fetched blindly.**
   `iw3stereo.cpp:463-487`; only the two temporal methods ask for the window.
9. **Message de-duplication plus a `try` around host messages.**
   `iw3stereo.cpp:338-348`; repeated failures do not flood the host and a
   render-thread refusal does not become a second failure.
10. **A real production-code GPU test.**
    `tests/cpp/test_inpaint_ort.cu:1-3`; it runs the production `OrtRuntime`
    and kernels outside Resolve, which is the right unit for localising a host
    failure.

## Patterns to reject

1. **Synchronising the host’s CUDA stream.** `iw3stereo.cpp:813`, plus `:617`,
   `:720`, `:944`, `:958`, `:1023`. The descriptor advertises a stream at
   `:1494`, the OFX contract says not to wait, and the comment at `:793-798`
   already names the better mechanism. Do not copy this. Either create the ORT
   session with `user_compute_stream`, or record an event on the host stream and
   make ORT’s stream wait on it; do not call `cudaStreamSynchronize` on the
   host’s stream.
2. **Advertising CUDA without compiling a CUDA path.** `iw3stereo.cpp:21`,
   `:1493-1494`, and `ofx/CMakeLists.txt:138-141`; the CPU-only claim at
   `ofx/CMakeLists.txt:4-5` is not true of this translation unit. Guard the
   CUDA include and calls with a real compile definition, and advertise
   `setSupportsCudaRender` only when that path exists.
3. **Hard-coding `F:/_AI_PROJECTS_/nunif/...` for the runtime.**
   `ofx/CMakeLists.txt:99-100` and `README.md:139`; use discovery,
   `find_package`, or a checked default before a clean checkout is portable.
4. **Relying on a manual test recipe with no host-level test.** `README.md:123-160`
   is the only test entry point; there is no `.github/` workflow and no test that
   calls the OFX entry points. The numeric tests are strong, but they cannot catch
   a descriptor, clip, or `getFramesNeeded` mistake.
5. **Assuming `setTemporalClipAccess(false)` and `getFramesNeeded` cannot
   disagree.** `iw3stereo.cpp:1486` versus `:463-487`; check the host’s actual
   behaviour with `ofx/probe/iw3temporal.cpp` before copying this combination.
6. **Accepting only float pixels without saying so in the UI.**
   `iw3stereo.cpp:1193-1197`; it is deliberate, but an 8-bit/16-bit host gets
   no effect. Either document the requirement or add a CPU conversion path.

## Concrete follow-ups

1. **Backlog: make the CUDA path stream-correct.** Replace the host-stream
   synchronises at `iw3stereo.cpp:617`, `:720`, `:813`, `:944`, `:958`,
   `:1023` with an ORT `user_compute_stream` or an event handshake; add a test
   that supplies a non-default stream and fails if the plugin blocks it. This is
   the highest-value change from this repository.
2. **Backlog: make the CPU-only build real or delete the claim.** Add an
   `IW3_HAS_CUDA` compile definition and guard `iw3stereo.cpp:21` and the CUDA
   calls; advertise `setSupportsCudaRender` only when compiled in; test with
   `-DCMAKE_CUDA_COMPILER=NOTFOUND`. This affects portability and truthfulness,
   not just build ergonomics.
3. **Backlog: add an OFX host test at the boundary.** A fake host or Resolve
   harness that calls `describe`, `describeInContext`, `createInstance`,
   `getFramesNeeded` and `render` at 8-bit/float, with and without depth, and
   with a non-default stream. The repository’s own `tests/resolve/` pattern is a
   good model; this repository has none.
4. **Backlog: make the build paths discoverable.** Replace
   `F:/_AI_PROJECTS_/nunif/...` at `ofx/CMakeLists.txt:99-100` and
   `README.md:139` with `find_package`/environment discovery and a clear
   failure message; add a clean-checkout configure test.
5. **Backlog: adopt the resample-axis precomputation and row pointer.** These
   are already in this tree in shape, but the exact `scale*(i+0.5)` centring and
   the “build once per size” memory layout at `stereo_pipeline.cpp:106-198` are
   worth comparing with `DepthResizer`/`buildResampleAxis` here; a follow-up
   should measure a 4K resize rather than assume the same win.
6. **Backlog: test the temporal window.** The repository has a probe
   (`ofx/probe/iw3temporal.cpp`) but no assertion that a temporal model receives
   the exact twelve frames it asks for. A host-level test with a fake
   `FramesNeededSetter` would catch a `setTemporalClipAccess(false)` mistake.
