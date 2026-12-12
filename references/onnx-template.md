# The ONNX inference template, end to end

## 1. The template: `templates/onnx-inference-ofx`


A complete, building OFX plug-in that runs an ONNX model, with the parts that
are usually untested under test. The session this template creates is a CPU
session, because no GPU provider was available when it was written; for a plug-in
that ships, the CUDA provider is the first path ("The provider belongs in the
same bundle" below) — that is a change to this template, not a second one.

| Piece | File | What it is |
|---|---|---|
| Session wrapper | `src/ModelRunner.{h,cpp}` | one ORT session behind a pimpl, intra-op threads explicit, errors as exceptions, `Run()` documented thread-safe |
| Tensor plumbing | `src/AiCore.{h,cpp}` | `PackRGB`/`UnpackRGB` through a signed stride, tile planning, disjoint per-tile cores in one full-frame plane per channel, whole and tiled inference |
| OFX glue | `src/Plugin.{h,cpp}` | window/origin addressing, alpha pass-through, lazy session load under a mutex, `InstanceSafe`, no CUDA advertised |
| Fixtures | `models/` | a 611-byte 3×3 conv plus a Python-generated golden tensor (36 KB + 36 KB), committed so tests need no Python |
| Generator | `tools/make-testmodels.py` | rebuilds model and golden (`onnx` + `onnxruntime`) |
| Tests | `test/run-tests.sh`, `test/ai_pipeline_test.cpp` (the one-input path, the tiled path, the halo negative controls and the two-input mask path) | 6 stages, exit-code gated, `SANITIZE=` support; a bundle that ships the CUDA provider runs the pipeline again from inside its own directory, where it can report a device session (`test/test.bat`) |

The version in that path is the version `linux.yml` installs: it is a single
`default:` in [`.github/actions/onnx-runtime/action.yml`](../.github/actions/onnx-runtime/action.yml),
and bumping it there is the whole change. `tools/check-docs.py` keeps the
documents honest about a bump - it reads that default, fails when any release
path in the documentation names a different version, and counts the plain
mentions it leaves alone: those are measurements, and they keep the number they
were measured on.

```bash
export ONNXRUNTIME_ROOT=/path/to/onnxruntime-linux-x64-1.32.0
./build.sh                      # configures, builds, asserts exports and bundle
./test/run-tests.sh             # packing, golden, tiling, negative control, bundle
SANITIZE=address,undefined ./test/run-tests.sh
```

What this template proves, on this machine: see §2's measurements, plus the
bundle exports exactly two symbols, records `NEEDED libonnxruntime.so.1` and
`RUNPATH $ORIGIN` on Linux (`@loader_path` on macOS, where the runtime keeps its
versioned `.dylib` name), ships one copy of the runtime, `dlopen` enumerates one
plugin (`com.ofxplugindeveloper.onnxinference` v1.0), and the session asks for
the CUDA provider before it is created as a CPU session
(`ModelRunner::AppendCudaProvider`). The outcome is visible: the plug-in writes
it into the `provider` label parameter, and the suite asserts the value, which
reads

```
CPU (1 thread) - fallback: Failed to load library
libonnxruntime_providers_shared.so with error: libonnxruntime_providers_shared.so:
cannot open shared object file ...
```

here — the request was made, it failed, the frame still rendered, and the label
says why (**V**).

What it does **not** prove: no host has rendered through it, no CUDA session has
ever been created, and no timing is claimed. The provider *request* is compiled
and its failure path is tested; the success path is not. No provider binary ships
in this repository, so on a GPU machine the remaining work is to
confirm the label flips to `CUDA (device 0, 1 thread, …)` and names the stack, measure the run with
`tools/bench_ep.py` (one row per provider, plus the providers the session really
ended up with, so a silent fallback is visible next to the number), and repeat
the bundle check with the provider DLLs in place — the recipe below is documented from the ORT API, and every number in it
is external (**B**).

### Adapting it to a real model

1. Export with one input and one output, `NCHW` float32, dynamic H/W, batch 1 -
   or with a second one-channel mask input, item 7.
2. Set the halo to the model's receptive-field radius. For a stack of `n` 3×3
   convolutions with stride 1 that is `n` pixels; for a U-Net it is larger than
   you think — compute it, do not guess.
3. Match the value range and channel order the training code used, and write
   both down next to the model file. **Measure the output range, do not assume
   it**: an export that returns 0..255 instead of 0..1 clamps every generated
   pixel to white, and every structural check still passes - the frame is finite,
   in range, changed inside the mask and untouched outside it. A warm-up run on a
   mid-grey frame with the mean of the output printed is a one-line check that
   catches it (observed in a production LaMa export with its weights from a
   different project **[B]**).
4. If the model is not translation-invariant (normalisation over the whole
   frame, attention across the image), tiling changes the result — run the whole
   frame, or accept that tiles are an approximation and say so in the UI.
5. A model that changes resolution needs code, not just a different file.
   `ModelRunner::Run` requires `output shape == input shape` and copies the
   result into a buffer of the input's size; an upscaler (the usual reason to
   reach for a model here) therefore throws on the first frame, by design.
   Supporting one means returning the output shape from `Run()`, mapping it into
   the output RoD in `AiCore`, and scaling the source RoD in
   `getRegionOfDefinition` — see `roi-tiling-and-render-hints.md` §1 for the
   RoD rules and §2 of this document for the packing side.
6. A model whose output is not an image — detection (`[1, 4+N, anchors]`),
   classification (`[1, classes]`), segmentation masks, embeddings — does not fit
   this template's plumbing at all. `ModelRunner` requires
   `output shape == input shape`, and `AiCore` unpacks RGB into a frame. Keep the
   template for its session lifetime, thread budget, bundling and packing, and
   write the head decoder yourself; nothing in the runner or the unpacker
   applies.

7. A model with **two inputs** - LaMa's `[1,3,H,W]` image plus its `[1,1,H,W]`
   mask is the canonical case - runs, since 2026-12-01, without touching the
   runner: `ModelRunner` accepts an image plus a one-channel mask, `Run()` takes
   one plane per input in the model's order, and `Plugin.cpp` turns the source's
   alpha into that mask as `1 - alpha` (opaque = "replace nothing", transparent
   = "replace all of it"). The conventions are fixed rather than guessed: the
   second input must be 4-D with one channel, the output must still be the
   image's shape, and both ways of getting the count wrong - one plane into a
   two-input model, two planes into a one-input model - throw instead of picking
   an interpretation. `templates/onnx-inference-ofx/models/mask_2in_3ch.onnx` (`tools/make-testmodels.py`,
   kind `mask`, `out = image * (1 - mask)`) exercises both the whole-frame and
   the tiled path, and `evidence/2026-12-01-windows/two-input-model.log` records
   the fixture's two inputs, the guard this replaced and the checks that pass.
   What is still not supported: a third input, a second input with more than one
   channel (a second *frame*, which this plug-in has no pixels for), an output
   that is not the image's shape (item 5), and a mask the plug-in has to invent
   rather than derive from alpha - a model that wants "inpaint this hole" from a
   host-side roto has to reach the plug-in as alpha, and a model whose mask is
   `alpha` rather than `1 - alpha` needs a switch the UI does not have yet. The
   halo is the model's receptive field regardless of the mask plane: the mask is
   a per-pixel input and adds no radius of its own, but a real LaMa's radius is
   far past what `halo` should be, so it is a whole-frame model in practice
   (item 4).
8. One session per plug-in **instance** was wrong for a large model on a timeline
   that holds three copies of the node: a 201 MB session allocated three times,
   while `desc.setSingleInstance(false)` invites exactly that. Since 2026-11-30
   `aiofx::AcquireSharedRunner` keeps one session per (model path, **provider**,
   **precision**, thread count) in a process-wide map of `weak_ptr` under a mutex,
   `Plugin.cpp` asks it instead of constructing one, and the session is freed when
   the last instance goes. Provider and precision are part of the key because a
   session is not interchangeable across them: a CPU session handed to a caller
   that asked for the device is 25x the clock on a correct picture, and a tf32
   session is different numbers rather than a slower frame. `SessionRequest` also
   lets a caller decline the device (`provider = "cpu"`), which is what makes that
   axis testable on a machine whose card would otherwise always win.
   The cost is stated with the pattern: while one instance lives, nothing returns
   the session's memory at the end of a render. Measured 2026-11-30 at the 611-byte
   shipped model, a second *separate* session moved the working set by **0 and 8 KiB**
   in the two runs - below the granularity that decides anything - and a second
   holder of the shared one by **0 KiB** in both; the figure that matters is the
   arena, 327 MB per instance at 640x480 with
   `kSameAsRequested` against 881 MB with the default (§5). The console harness
   proves the sharing, the three key axes and the release, and prints those three
   memory lines (**[V]**, [`onnx-shared-session.log`](../evidence/2026-11-30-windows/onnx-shared-session.log));
   that two copies of the node in a real host share it is **[U]**, because no host
   here has been given two.

9. **Graph optimisation is paid per session creation, and the documented remedy
   did not pay here - so the remedy is gone.** ORT parses the model and runs the
   optimiser before the first frame runs; `session.save_model_format=ORT` writes
   the optimised graph beside the model and a session created from that file skips
   the optimiser. The template carried that as an opt-in switch
   (`OFX_ONNX_GRAPH_CACHE=1`) until 2026-12-01, off by default, and the numbers
   are the reason it is now deleted rather than defaulted off. Measured on
   2026-11-30 with one binary at three sizes, loading the cached graph was slower
   than optimising the model every time: 1.2 against 0.8 ms at 4 KiB of graph,
   7.3 against 1.9 ms at 303 KiB, 13.0 against 10.4 ms at 3.4 MB (medians of
   three runs each, `plain` measured last so that both files sat in the OS
   cache). The optimiser is cheap at these sizes and the `.ort` load is not free
   (**[V]**, [`graph-cache.log`](../evidence/2026-11-30-windows/graph-cache.log)).
   A graph whose optimisation dominates - hundreds of MB, many fusions - is the
   case the switch was for, and it is **[U]**.

   What the deletion also removes is four holes the switch had, each of which a
   reader had to take on trust: a write failure (a full disk) threw out of the
   model-runner constructor, which with the switch on was a `kOfxStatErrUnsupported`
   render; the cache file name carried no runtime version, so an ORT upgrade was
   one refused load and one rebuild per model; the writability probe created and
   deleted `<model>.onnx.ort.probe` beside the model on every construction; and
   freshness compared mtimes only, so a model replaced in place with an older
   timestamp kept the old graph. Anyone who brings the switch back has to answer
   all four: catch the write failure and run without the cache, put the runtime
   version in the file name, do not write anything beside the model, and make
   staleness impossible rather than unlikely (a hash of the model's size and
   mtime in the name does all three of the last ones at once).

#### What the host hands you is not float RGBA

The template accepts `eBitDepthFloat` only and passes three channels straight
through. A plug-in a colourist actually uses takes what the host gives it.

- **Depth.** `eBitDepthUByte` and `eBitDepthUShort` arrive as integer
  components: normalise by the depth's own maximum (255 / 65535, **A**) before
  the model and quantise back with rounding rather than truncation, or every pass
  drifts the frame darker by up to one code value.
- **Premultiplication.** A model trained on straight colour must not be fed
  premultiplied pixels: `RGB·A` darkens every soft edge and the network treats
  the matte as image content, so a denoiser learns to preserve the fringe it was
  supposed to remove. Read `kOfxImageEffectPropPreMultiplication`, divide by
  alpha before packing and multiply back after unpacking, and leave pixels with
  `A == 0` at zero. `colour-and-alpha.md` §1 states the rule per
  operation; this is the inference instance of it.
- **Keep the conversion OFX-free.** Depth and alpha conversion belongs beside
  `Pack*`/`Unpack*`, on plain buffers addressed through the host's signed row
  bytes (the pitch trap in §2), which is what lets a test round-trip every depth,
  padded rows and a negative stride without a host.

#### Models that only accept certain sizes

Graphs that reshape to `H/8`, `H/16` or `H/32` (SwinIR, DAT, OmniSR and most
transformer exports) throw `The input tensor cannot be reshaped to the requested
shape` at any size that is not a multiple — measured elsewhere, four of eight
candidate models failed that way, and one ran at 64×64 only (**B**). Decide it
at load, not per frame:

- **Find the alignment by probing.** One inference each at 63/72/80/96 tells you
  the factor: 63 runs → 1, 72 → 8, 80 → 16, 96 → 32. Four runs at load, not in
  the render path, and the difference between a dropdown entry and a trap.
  `tools/model_probe.py` runs exactly that ladder and prints the factor it
  implies, next to the shapes, the channel count, whether H/W are dynamic at all,
  and the output/input size ratio — so an upscaler is recognised before anyone
  writes a runner for it.
- **Pad right and bottom** to that multiple with edge replication, run, and crop
  the result back to the real size. Zero padding is content to a convolution, so
  a black border bleeds inward; replication does not.
- **A fixed input size** means scaling every tile to the export resolution and
  back. That costs quality — say so in the UI instead of letting the user find
  out from a soft frame.

`tools/make-testmodels.py` writes fixtures for exactly the paths a real model
hides: a 1/3/4-channel identity and a 2× upscaler, as small real graphs. Use them
to test channel packing, alpha pass-through and factor handling before a
downloaded model enters the loop; they say nothing about quality.

#### The halo is measured, not guessed

Item 2 above gives the principle. For a real model nobody prints the receptive
radius, so measure it — five minutes, no host. `tools/measure-halo.sh` is that
measurement as a command: it walks the ladder through the plug-in's own tiling
code (`AiCore::RunTiled`, not a reimplementation), drops a border band at the
frame edge, refuses to report a number when the frame has no interior tile edge
to test, and writes `<model>.halo.json` beside the model — byte count, SHA-256,
frame, tile, border, threshold and the deviation of every rung. `--check` then
fails when the model no longer matches that file, so a replaced model cannot
inherit a stale halo. The five rules it implements:

1. Render the whole frame and the tiled frame through the **same** function; a
   benchmark that reimplements the tiling proves nothing about the plug-in.
2. Walk a ladder (32/48/64/96/128) and take the first overlap whose maximum
   deviation from the whole frame stays under ~0.02.
3. Require at least one real tile edge in the comparison, and **exclude the frame
   border**: a tile clipped at the image edge sees content no interior tile ever
   sees, and the largest deviation lands there — reported from a shipping project
   as 0.38 on the right border of a model that is pixel-identical at interior
   edges, which would have bought an overlap three times too large (**B**).
4. Keep `2·overlap < frame height` in the ladder, otherwise the largest
   candidate overlaps the whole frame and passes trivially.
5. Overlap is a property of the model, not of the resolution: reported values
   held unchanged from a small frame to 1080p (**B**), so measure once per model
   and store the number (a file beside the model, keyed by name **and** file
   size, is enough; a replaced file must not inherit a stale value).

Recorded, not remembered: the repository's own fixture carries its measurement
in `templates/onnx-inference-ofx/models/test_conv.onnx.halo.json`. Nothing in the
template *reads* that file at run time — `halo` is a parameter the user sets, and
the JSON is what tells you which value to pass and what `--check` compares a
re-measurement against. A plug-in that loaded it during `render` would be reading
a build artefact per frame; keep the reader in the build, not in the effect. On a 256×192
frame with 128-pixel tiles, `halo=0` deviates by 0.1745 at the interior tile
boundary (128,127) and `halo=1` is exact — the same story as the `halo=0`
control in §2, from a second witness, and the reason the ladder may include 0:
a measurement that cannot produce the failure cannot be trusted to recognise
success.

The price, so "more context is safer" is not free: a tile of `T` with overlap
`H` makes the model see `(T + 2H)²` pixels instead of `T²`. At `T = 512`,
`H = 64` is +56 % and `H = 32` is +27 % — halving the overlap saves 19 % of
model time (**A**: arithmetic from the formula).

#### The provider belongs in the same bundle, and it is the first path

`ai-architectures-and-runtimes.md` §4 answers *how much* CUDA is worth. For a per-frame inference plug-in the order
is fixed — request the CUDA provider first, keep a CPU session as the fallback,
make the choice visible — and the consequence is packaging, not a second build:

- **One bundle, request the provider, fall back silently.** Append the provider
  inside a `try`; every failure — no device, no driver, missing cuDNN DLL, not
  enough VRAM — ends on a CPU session instead of an exception the host turns into
  a red frame. This template does exactly that, through the key/value API rather
  than the struct, because two of the six options it needs do not exist as
  struct fields (§5): `ModelRunner::AppendCudaProvider()` states `device_id`,
  `use_tf32=0`, `cudnn_conv_algo_search=HEURISTIC`,
  `cudnn_conv_use_max_workspace=0`, `do_copy_in_default_stream=1` and
  `arena_extend_strategy=kSameAsRequested`, catches the
  failure and rebuilds the options for the CPU session, and `Plugin.cpp` writes
  provider plus reason into the `provider` label parameter. Two lazily built sessions are simpler than a
  retry ladder.
- **Make it visible and assert it.** Nothing else tells anyone the provider
  stopped loading: the picture stays correct and only the time changes —
  measured elsewhere at 28× on a 4x model and 11× on a denoiser (**B**). Write
  provider plus reason into a label parameter (`CUDA (RTX 3060)` versus
  `CPU (provider load failed)`) and add a test stage that fails when the expected
  provider is missing. Write that parameter **outside** the mutex that guards the
  session: a host may call back into the instance from `setValueAtTime`, so a
  label written while the render lock is held deadlocks the first render (**B**,
  `std::system_error: resource deadlock would occur`). Compose the text under the
  lock, release it, then write.
- **A read-only field is a `StringParam`, not a push button or a log line.**
  `kOfxParamTypeString` with `eStringTypeLabel` and `setEvaluateOnChange(false)`:
  hosts draw it as text, the value is derivative (never saved, never evaluated),
  and rewriting it does not invalidate a render. It is also the only form the
  test harness can read back, which is what makes "which provider ran" a check
  rather than a log nobody sees (**B** for the host rendering; the testkit side is
  **[V]**, `--label-param`).
- **Do not preload the provider DLL.** `LoadLibrary` on
  `onnxruntime_providers_cuda.dll` fails with error **1114** because its
  `DllMain` needs the mailbox that only the ORT core sets; ORT finds the provider
  beside the core by itself. Preload only what the provider imports — cuDNN,
  cuBLAS/cuBLASLt, cuFFT, cudart — or the load fails with **126** (**B**).
  **Which package to ship is a decision, not a version number** (2026-11-27): the
  1.20.1 package is the one that pairs with Resolve 21.2, since its provider imports
  cuBLAS 12 and ships no CUDA 13 DLL; the 1.32.0 package is a test case whose
  provider needs `cublas64_13.dll` from the process. The full bundle is kept for
  hosts that carry no CUDA stack of their own; `packaging-standards.md` section 1
  records the reasoning and the condition to revisit it.
  `cufftw*` is **not** in that list, even though it shares the cuFFT prefix: the
  provider never imports cuFFTW, and it is the file whose 127 cost a whole GPU
  path (below).
- **cuDNN 9 on Windows is not one file, and the preload has to be a guard as
  well as a loop.** The provider imports the dispatcher (`cudnn64_9.dll`); the
  dispatcher loads its components (`cudnn_graph64_9.dll`, `cudnn_ops64_9.dll`,
  `cudnn_heuristic64_9.dll`, …) by base name at run time, and a plug-in directory
  is not on the default search path. A bundle that copied only the dispatcher did
  not fall back to the CPU: the process **exited 127** inside the provider
  (**B**). The template copies `cudnn*64_*.dll` and, on Windows, preloads by
  absolute path what the provider imports — but only where the host does not
  already own that base name:
  * **cuFFTW is skipped.** The provider never imports it, and it imports the exact
    cuFFT build it shipped with: next to a host's newer `cufft64_11.dll` the load
    fails 127 (a broken *import*, not a missing file — that is 126). An
    all-or-nothing preload turned that unused file into `cannot load
    cufftw64_11.dll (Windows error 127)` on the provider label while the whole GPU
    path stayed down (**B**).
  * **A group the host has loaded is left alone** — cuDNN, cuBLAS/cuBLASLt,
    cuFFT, cudart — and the provider label says `host CUDA stack` instead of
    `bundled CUDA`. The test has to compare the loaded module's *path*: an
    explicit load by absolute path succeeds and leaves a **second** module of the
    same base name, and an *import* is resolved by base name against whichever
    copy is loaded under it. Measured in Resolve 21.2: two `cudnn64_9.dll`
    (host 9.8.0.87, bundle 9.1.0.70) in one process, and the 9.1 components
    failing 127 against the 9.8 dispatcher (**B**). "A module with that name
    exists" is the wrong test — after your own preload it is true for your copy.
    The two words are also a statement about *timing*, not about origin: the
    preload only sees modules that are already loaded when it runs, and Windows
    then resolves the provider's imports through the process search order, which
    starts at the host's executable. Resolve 21.2 keeps `cudnn64_9.dll`,
    `cublas64_12.dll` and `cudart64_12.dll` beside `Resolve.exe`, so a
    provider-only bundle with **no** CUDA DLL in it also labels
    `bundled CUDA` - and a self-contained 16-file bundle with the toolkit off
    `PATH` labels `host CUDA stack`, while both run `all nodes on CUDA`
    (**[V]**, [`../evidence/2026-11-27-windows/row19-host-cuda-bundle.log`](../evidence/2026-11-27-windows/row19-host-cuda-bundle.log)).
    Read the label as "which stack the preload saw", never as "my bundle's
    copies are the ones in use".
  * **Order: components first, dispatcher last.** A dispatcher loaded before its
    components resolves them lazily, through a plain `LoadLibrary` whose search
    does not include the plug-in's directory - the component load is what fails,
    one frame later, with no line in any log. Preload the components, then the
    dispatcher. Preload `onnxruntime_providers_shared.dll` too: it sits beside the
    CUDA provider, it is safe to load on its own, and without it the provider's
    import fails before any CUDA file is looked for (**B**).
  * **One unneeded file must not end the GPU attempt.** Keep loading the rest, let
    the session decide, and name the file that failed in the label if the provider
    then fails. The template records skipped and failed names and appends them to
    the fallback reason.

  This class of bug is invisible to a fake host: it has nothing loaded, so the
  bundle's own DLLs are used and every check is green. The reproduction is
  `tools/host_cuda_probe.cpp` — one MSVC file, no dependencies, written and run
  against Resolve 21.2 by the reporter and **not compiled in this repository**
  (**[B]** for its output, **[I]** here): it loads the host's folder, then the
  bundle's by absolute path, then prints which file the process resolves for each
  base name. `FAILED (error 127)` on a component means the bundle cannot be
  preloaded next to that host and the guard is mandatory. The preload in the
  template is **[V]** since 2026-11-25: on a Windows 11 machine it found no host
  copies and the label reads `bundled CUDA`
  ([`../evidence/2026-11-25-windows/onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log)).
- **Budget the size.** The provider imports `cufft64_*` even for a model with no
  FFT in it, and the CUDA generation behind the bundle sets the number, not the
  plug-in: 16 files with ONNX Runtime 1.20.1 and cuDNN 9 + cuBLAS 12 + cuFFT
  measured 2686 MB, and the same 16 files against 1.32.0 and CUDA 13 measure
  1540 MB (**[V]**, both pairs side by side in
  [`packaging-standards.md`](packaging-standards.md) §1). The 2.4–2.7 GB
  budget this paragraph used to quote is the older pair, whose provider alone is
  642.5 MiB — 597 MiB of that `.nv_fatbin`, 155 kernels each for `sm_60` through
  `sm_80`, so the weight is NVIDIA's fat binary and not the plug-in
  (**[V]**, [`packaging-standards.md`](packaging-standards.md) §1). That is a
  product decision — one download for everyone, no
  separate GPU build.
- **The copy is a switch, not a script.** `templates/onnx-inference-ofx` ships
  `-DOFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` (off by default) plus
  `-DOFXPLUGIN_CUDA_RUNTIME_DIRS=<dir>`: it copies the provider, the shared
  provider library and cuDNN/cuBLAS/cuBLASLt/cuFFT/cudart beside the `.ofx`,
  names every missing file as a `CMake Warning` with the load error it causes
  (126), prints the total size at configure time, and never fails a configure
  for a machine without a CUDA runtime. `-DOFXPLUGIN_CUDA_FROM_HOST=ON` is the
  other packaging: only the provider and `onnxruntime_providers_shared` travel,
  so its imports resolve to the host's cuDNN 9 / cuBLAS 12 / cuFFT 11 / cudart 12
  and a second copy of a base name cannot exist. Measured on the reference
  machine: 15 → 3 DLLs in `Contents/Win64`, 2.8 GB → 1.1 GB, and the same contract
  result (78 checks, 0 failed) with the host's folder prepended to `PATH` (**B**).
  It needs a CUDA host, so it is a deployment choice rather than a better
  default; the guard above is what makes one full bundle correct on both kinds of
  host. The option works on Windows too, and what
  decides whether it can is the provider's **import table**, not the platform:
  the Windows bundle ships the core as `onnxruntime-ofx.dll`, because that private
  name is what keeps a host's own runtime (Resolve 21: 1.13) from capturing the
  import (§1), so a provider that imports `onnxruntime.dll` by base name would
  bind to nothing (or to the host's runtime). For ORT **1.20.1** the CUDA provider
  does not: `dumpbin /dependents onnxruntime_providers_cuda.dll` lists cublas,
  cublasLt, cufft, cudart, cuDNN and `onnxruntime_providers_shared` only, and a
  bundle with all 30 files (2.8 GB) ran on a RTX 3060 and passed the contract test
  (**B**). **1.32.0** passes the same check and needs fewer files: its provider
  imports `cublas64_13`, `cublasLt64_13`, `dxgi` and
  `onnxruntime_providers_shared`, and loads cuDNN, cuFFT and cudart at run time
  instead of at load time, so 16 files (1.54 GB) carry it. That provider is also
  built as an EP plugin - it exports `CreateEpFactories` - yet a provider request
  still reaches it through the provider bridge: the legacy struct call did, and
  so does the V2 key/value call the template uses now that it states its options
  explicitly (§5). Both were run here. That is a property of one binary, not a documented contract, so the
  check belongs in the build notes of a Windows GPU bundle: run `dumpbin
  /dependents` on the provider you ship and look for `onnxruntime.dll`. If a later
  version imports it, the copy is a bundle that fails at load and the working
  shape is a sidecar process that owns ORT and the provider (§2, §3). macOS gets no copy for a simpler reason — CUDA does not
  exist there — so the bundle ships the core and the CPU path, and a Mac user who
  needs the GPU has two routes this template does not implement: ONNX Runtime's
  CoreML EP, with the partition-fragmentation caveat in §1, or a sidecar running
  MLX/Metal as `CorridorKey-Runtime` does (§1); either way the `provider` label
  must name which one ran.
  Verified on Linux with a directory of stand-in files: seven files copied into
  `Contents/<ARCH>/`, `CUDA provider bundle: 7 file(s), 7 MB` at configure time
  (**V**); the same configure without them warns seven times and still succeeds
  (**V**). No provider has ever been loaded.
- **`cudnn_conv_algo_search = heuristic`.** The ORT default benchmarks
  convolution algorithms at session creation and was reported to cost minutes at
  1080p before the first tile (**B**).
- **Tile size is VRAM-bound, not model-bound.** The same 4x transformer held
  7.25 GB at a 384² tile and crossed 11.8 GB at 640², at which point the driver
  fell into its slower path: halving the tile beats enlarging it (**B**).
  `tools/sweep-vram.sh` is that measurement as a command: it ramps the core tile
  until ONNX Runtime reports an allocation failure, grows every tile by the halo
  it reads from `ONNXLoader.profiles`, and stops at the first failure with that
  failure's first line — a size that fails for another reason is named as such,
  so a reshape limit is never mistaken for a memory ceiling. It needs the GPU;
  without one it exits 3 instead of printing an empty table. On Windows the
  ceiling frequently cannot be provoked at all: one handover ramped to 39 GB of
  process RSS without an allocation failure, because WDDM pages video memory into
  system memory instead of refusing (**B**). That is not universal: a
  17,230,311,936-byte allocation was refused on Windows on 2026-12-05 (the next
  subsection), so a Windows ceiling is measured, not assumed either way. A window
  that never fails is "no ceiling found", not "fits", and the number that
  matters on such a machine is measured frame time at the sizes you ship.

#### A model whose weights fill the card

The models §5 measured are 195 to 611 bytes, and a VRAM ceiling is the one thing
they cannot produce: until 2026-12-05 `tools/sweep-vram.sh` against them printed
`no OOM up to core 128`. `tools/make-vram-model.py` writes the model that can:
two 1x1 convolutions carry `--mib` of float32 weights (9,437,307,204 bytes at
`--mib 9000`, 393,216,000 heavy channels), a 3x3 ramp at 1024 channels grows the
tile memory with the frame, and every node is Conv, GlobalAveragePool or Add - all
of them on the CUDA EP, so a failure is memory rather than an unsupported op
(**[V]**, [`../evidence/2026-12-05-windows/onnx-vram/vram-model.log`](../evidence/2026-12-05-windows/onnx-vram/vram-model.log)).
Measured on this section's RTX 3060, 11,418 MiB free before the run:

| Measurement | Result |
|---|---| weights | 9,437,307,204 B = 9,000 MiB of the card's 12,288 MiB ([`vram-model.json`](../evidence/2026-12-05-windows/onnx-vram/vram-model.json), the card and runtime in [`machine.txt`](../evidence/2026-12-05-windows/onnx-vram/machine.txt)) |
| `bench_ep.py`, CUDA, 256x256 | median **235.3 ms**, p90 237.8 ms, 4.25 fps ([`bench-ep.json`](../evidence/2026-12-05-windows/onnx-vram/bench-ep.json)) |
| `sweep-vram.sh --halo 0`, core 256 | 444.1 ms |
| core 1792 | 16,570.4 ms |
| core 2048 | **OOM**: `bfc_arena.cc:359 ... Failed to allocate memory for requested buffer of size 17230311936` |

The refused 17,230,311,936 bytes are the ramp's activation (1024 channels x
2048 x 2048 x 4 bytes), so the ceiling is the card's memory: 9.0 GiB of weights
plus the ramp exhausted 12,288 MiB, and `no OOM up to core 128` is no longer what
this machine prints. Two defects the measurement exposed were fixed and re-run:

- **The sweep cut the failure at 200 characters.** `bfc_arena.cc:359` puts
  "Failed to allocate memory" after the node name, so a real OOM was reported as
  "stopped for a reason that is not memory" - a memory ceiling misread as an
  arithmetic failure. It classifies the whole first line now, and knows the
  arena's own sentence (`bfc_arena`, `available memory of`).
- **The harness could not reach the provider.** `ModelRunner` preloads the
  provider beside the executable, not from `PATH`, and `ai_pipeline_test` copied
  only `onnxruntime.dll`: a GPU root fell back with `LoadLibrary failed with
  error 126 ... onnxruntime_providers_cuda.dll` and the label read
  `CPU (1 thread)` - the silent 25x slowdown §6 is about, caught by the label.
  The test target now copies the root's provider DLLs beside the executable.

**The template's own harness runs the same model end to end**, since 2026-12-05
through `ai_pipeline_test --model model.onnx --size 64x64 --profile`:

| Run | Load | Checksum | Median frame |
|---|---|---|---|
| 1, the 9,000 MiB model | 38.4 s | `6e062a3310cdabc7` | 30,602 ms |
| 2, a separate process | 33.4 s | `6e062a3310cdabc7` | 29,784 ms |
| the 1,792 MiB model, two runs | 7.1 s | `9eed32514d9fb08a` in both | 4,020 ms |

Both runs print `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena
kSameAsRequested, all nodes on CUDA)` and pass the seven checks (channel count,
the arena strategy, fp32 arithmetic, one profiled event per node, and no node on
a provider the label does not name). One checksum in two separate processes is the
CUDA EP's repeatability across runs on a real graph, which no earlier model in
this repository could show. The frame time is this shape's - the 1,792 MiB model took 4.0 s at the
same 64x64 frame - and no other model inherits it.

#### One thread budget per node, and a label that proves it

ONNX Runtime's default is one intra-op thread **per physical core, per session**.
An inference plug-in is not one session: a detector plus a text tower for the
promptable models, and a host holds as many instances as the timeline has nodes.
Each of those taking a full core count with affinity is how a plug-in that
benchmarks well makes a timeline stutter. Five rules keep it one budget:

- **One helper builds every session.** The template's `MakeSessionOptions(threads)`
  sets the intra-op count, `inter_op = 1`, `ORT_SEQUENTIAL` and `ORT_ENABLE_ALL`,
  and the CPU fallback gets the same helper. A second session built with its own
  copy of those options is how two sessions drift apart.
- **That drift is not hypothetical.** In a reference plug-in the detector took the
  `intraThreads` parameter while the text tower kept a hard-coded `min(CPU/2, 4)`:
  a node at 8 ran its tower on 4 and gave no sign of it. Passing the value is half
  the fix; the other half is remembering the count each session was created with,
  or the cache that avoids rebuilding the tower per frame keeps the old number.
- **Make it a parameter whose default is what the plug-in already did**, so a
  saved project renders exactly as before, and treat a change as "re-create the
  session once", not once per frame. The template takes `intraThreads` in its
  constructor and defaults to 1, because a host already calls `render()` on
  several threads.
- **Print the count in the status label, in both modes** — `CPU (8 threads)`,
  `CUDA (device 0: …, 6 threads)`; the template writes `CPU (1 thread)` and
  `CUDA (device 0, 1 thread, host CUDA stack, tf32 off, arena kSameAsRequested,
  all nodes on CUDA)` (**[V]**,
  [`../evidence/2026-11-26-windows/onnx-arena-strategy.log`](../evidence/2026-11-26-windows/onnx-arena-strategy.log)).
  That line is what makes a value
  like `--set intraThreads=3` checkable from the contract harness
  (`--label-param`): without it the parameter can be wired to nothing and no test
  notices.
- **Do not present it as a GPU speed-up.** Measured on one RTX 3060, medians of
  12 steady-state samples, 4/6/8 threads: YOLO26m at 640×480 gave 38/34/38 ms and
  YOLO26n at 1920×1080 gave 23/25/24 ms, with 22–54 ms spread inside a single
  setting — no effect, i.e. smaller than the noise. The CPU path is where it
  matters: 297/269/233 ms and 42/42/39 ms (9 samples) (**B**). A control that
  changes only one path belongs in that path's group, not beside "Use CUDA".

Honest limit: those numbers are single-instance. The multi-instance argument is
why a cap exists at all, and it is not something the reporter measured (**B**).

The request itself is compiled and its failure path is verified here: against the
CPU package of ONNX Runtime the provider request throws `Failed to load library
libonnxruntime_providers_shared.so`, and the `provider` label carries that reason
(**V**). The success branch has run since
2026-11-25: the GPU build created the session with the provider and printed
`CUDA (device 0, 1 thread, bundled CUDA)` (**[V]**,
[`../evidence/2026-11-25-windows/onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log)).
That log predates the fallback probe, so it proves the provider was created and
nothing more; the same line now reads `CUDA (device 0, 1 thread, bundled CUDA,
tf32 off, arena kSameAsRequested, all nodes on CUDA)` - arithmetic, arena policy
and node coverage stated (§5, §6),
tf32 off, all nodes on CUDA)` - arithmetic and node coverage stated (§5, §6),
which are stronger claims than that log could make. The figures above stay external evidence from one RTX 3060
(**[B]**); the success path is now both documented from the ORT API and observed
once.

#### Detection heads: the four facts that cost a day

- **Letterbox, and keep the mapping.** YOLO-style models are trained on a square
  input: scale by `min(size/w, size/h)`, pad to the square with 114/255 (or 255,
  per the export), and store `scale` and `(padX, padY)`. Every box comes back in
  that letterboxed space; inverse-map it before drawing.
- **Read the output layout from its shape, not from a blog post.** Ultralytics
  exports `[1, 4 + classes, anchors]`; some exports are transposed to
  `[1, anchors, 4 + classes]`. Compare the two non-batch dimensions, take the
  smaller as the attribute axis, and sanity-check that the objectness/class
  column lies in `[0, 1]` — the wrong choice yields plausible numbers, so a range
  check is cheaper than a wrong overlay.
- **Decode, threshold, then NMS per class.** `cx, cy, w, h` are in input pixels;
  convert to `x1, y1, x2, y2`, drop boxes below the score threshold, run IoU NMS
  per class rather than across classes, and only then inverse-map and draw.
- **"End-to-end" export is a different contract.** When NMS lives inside the
  graph the output is a small `[1, N, 6]` table with no anchors; check the
  model's metadata before writing a decoder for a shape it does not produce.
- **Read the class names from the model, not from a table in your source.** An
  Ultralytics export writes `custom_metadata_map["names"]` as a Python dict
  literal (`{0: 'person', 1: 'bus'}`); read it when the session is created and
  keep a side-car file only as the override. A hardcoded COCO list mislabels
  every custom model past the prefix it shares with COCO — measured elsewhere: a
  35-word YOLO-World export answered class 29 with COCO's 30th name **[B]**. Be
  as tolerant as the writer is sloppy (single or double quotes, quoted or bare
  numeric keys, a plain list) and reject sparse or negative indices instead of
  attaching a name to the wrong row.
- **A promptable export can bake the class count at trace time.** In Ultralytics'
  `YOLOEDetect.forward_head` the score tensor is built with
  `int(x[-1].shape[1])`, a constant once traced, so a graph exported with three
  classes only runs with three: `Non concat axis dimensions must match: Axis 2
  has mismatched dimensions of 25200 and 8400`. Patch the reshape to use
  `nc = x[-1].shape[1]` and call `forward_head(...)` + `Detect._inference(...)`
  directly, because the `super()`-based forwards let the segmentation subclass
  in the MRO append its 32 mask coefficients **[B]**. This is invisible until a
  second prompt with a different class count is typed.
- **CLIP's `</w>` marker is part of the token.** It is appended to a word's last
  symbol *before* the BPE merges, so the vocabulary holds both `person</w>`
  (2533) and `person` (3510). A reimplementation that skips it produces valid
  ids that are one token off for every single-word prompt, and nothing reports an
  error; an embedding comparison will not catch it either (the int8 text tower
  stays near 0.96 cosine). Compare ids against reference tokenizer output
  instead — the harness in the reporting tree does exactly that for twelve
  prompts **[B]**.

#### Drawing into the frame: the overlay after the model

What the model finds is drawn on top of the frame that was just rendered, and
the pass-through copy that makes a filter correct is orientation-agnostic while
the drawing is not: an overlay ships mirrored or on the wrong side of its box and
every copy check stays green (**B** — labels beside their boxes and mirrored text
in a host). The four rules that matter:

- **Write through the destination's pitch, never `width * 16`.** The output image
  has its own base pointer, its own signed `kOfxImagePropRowBytes` and its own
  bounds (**A**: `ofxImageEffect.h:1340-1353`), and its pitch need not equal the
  source's. One row is `dstBase + (y - window.y1) * dstPitch`.
- **Offset by the window, once.** A box computed in image coordinates becomes
  `x - window.x1`, `y - window.y1`; `kOfxImagePropBounds` is what you clip
  against, not what you index with. A tile or proxy window is where an overlay
  that "works on the full frame" draws into its neighbour's image.
- **An opaque plate on a premultiplied image is `colour * a`.** The clip's
  `kOfxImageEffectPropPreMultiplication` is normally `kOfxImagePreMultiplied`
  (**A**: `ofxImageEffect.h:978-992`), so storing the straight colour makes every
  soft edge glow - the opposite of the filter's own rule, which is to copy alpha
  through untouched.
- **Rasterise from one stated origin.** Glyph quads and plate rows are computed in
  a top-down canvas; if `kOfxImagePropData` addresses `bounds.y1` (the bottom), a
  rasteriser that assumes top-down draws the whole page upside down and still
  changes pixels. Rebase once (base at `(h - 1) * rowBytes`, negated stride; §2's
  row) and keep every overlay coordinate in that one space.

Test it as a bound, not as a pixel value: "ink stays inside the plate", "nothing
past the right edge", "the box outline is in the top half of the tile". A centred
probe hides a mirror, and "bytes changed" hides everything else
([`testing-layers.md`](testing-layers.md) §5, L3). The checking side is in
[`testkit/README.md`](../testkit/README.md): `--image-origin top|bottom` and
`--negative-pitch` set the two axes independently, the two top-down layouts are
negative controls, and a pass-through copy satisfies all four while a mark drawn
at a chosen position does not. `testkit/run-negative-controls.sh` runs that as a
control: its `-DDRAW_MARK` stub writes one 8×8 mark through the destination's
bounds and pitch, `--mark 24,8` reads it back in frame order, and the build
passes in both bottom-up layouts and fails `the mark is at the mirrored row` in
both top-down ones (**V**). A 94-check `tile_window_test` that draws per layout
also exists in the reporting tree, not in this repository **[B]**.

Cited back from where the question arises: [`../SKILL.md`](../SKILL.md) §2 (writing
back is the same pitch arithmetic against the destination) and
[`../SKILL.md`](../SKILL.md) (a tiled plug-in that draws has a seam bug and a
placement bug, and they are different), and
[`reference-projects.md`](reference-projects.md) §3.3 and §3.6, which
teach the addressing rules and the tile protocol this section extends. The full rules — clipping to window and
bounds, premultiplied compositing, and `stb_easy_font` for glyphs without a GUI —
are [`ofx-lifecycle-and-threads.md`](ofx-lifecycle-and-threads.md) §4.

---
