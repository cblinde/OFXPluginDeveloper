# Verification status

What is verified, by what command, and what remains unverified - the honest bottom line.

<!-- SKILL.md lines 744-819 -->
<!-- README.md lines 349-438 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 27-46 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 510-531 -->
## Verification status of this skill

**Verified on the authoring machine** **[V]** (Linux x86-64, Ubuntu 24.04,
GCC 13.3.0, CUDA 12.9.41 via `./build.sh --bootstrap-cuda`, CMake 3.31.6,
OpenFX `OFX_Release_1.5.1`):

- CUDA and `CPU_ONLY=1` builds both produce
  `Contents/Linux-x86-64/MinimalCudaGain.ofx` with no compiler warnings; the CUDA
  build links `libcudart.so.12`, and `OFXPLUGIN_CUDA_STATIC_RUNTIME=ON` drops it
  from `NEEDED`.
- The artifact exports the two entry points plus five weak `W` helpers (7 dynamic
  symbols without a version script), and contains the launcher, both kernels and a
  `.nv_fatbin` section.
- Kernel PTX (`-arch=sm_89`): one 16-byte load and one 16-byte store per pixel,
  14 registers, 0 spills, 0 stack. Both kernels ran over 3,240 **[V]** emulated
  grid launches with 0 mismatches; the hoisted CPU loop is bit-identical over
  1,464 pixel components **[V]**.
- `dlopen` returns one plug-in: `OfxImageEffectPluginAPI` v1,
  `com.ofxplugindeveloper.minimalcudagain` 1.0, `setHost` and `mainEntry` set.
- `./test/run-tests.sh`, ASan+UBSan, TSan and `RUN_VALGRIND=1` are clean;
  `test/run-analysis.sh` (cppcheck + shellcheck) is clean.
- Every `kOfx*` constant cited in `ofx-api-constants.md` exists in the pinned headers, including the
  three 1.5.1 additions and `ofxColour.h`.

**Currency check, 2026-12-05** (external evidence, re-read before relying on it):

| Fact | Source | Label |
| --- | --- | --- |
| OFX 1.5.1 (2025-11-20) is still the current release; the docs build is dated 2026-10 | `AcademySoftwareFoundation/openfx` releases, `openfx.readthedocs.io` | [B] |
| Metal texture render and key modifiers are open proposals, not in 1.5.1 | `openfx` issues #283, #292 (Oct–Nov 2026) | [B] |
| CUDA 13.5 is the current toolkit; 13.x needs driver ≥ 580 and cannot compile below `sm_75` | CUDA Toolkit Release Notes 13.5, CUDA Compatibility | [B] |
| ONNX Runtime 1.32.0 (2026-11-13); CUDA packages target CUDA 13.0 + cuDNN 9 since 1.27 | ORT release notes, CUDA EP requirements table | [B] |
| DaVinci Resolve Studio 21.2 (2026-11-05) is current; 21.0.3 fixed "GPU support in OpenFX plugins" | Blackmagic forum release posts, 21.0.3 notes | [B] |
| Resolve 21 implements the OpenFX 1.5 colour-management APIs | DaVinci Resolve 21 New Features Guide | [B] |

**Still not verified (state this plainly in any downstream report):**

- **`./run-tests.sh` executes no SASS** — by design, it has no GPU step; its
  numerics are validated by emulating the thread mapping over the real kernel
  source (`performance-model.md` §3). The hardware run is
  `templates/minimal-cuda-ofx/test/gpu-kernel-test.cu`: on 2026-11-24 it was
  28/28 bit-exact and measured throughput, the CPU loop and the copy cost
  (`../README.md` §"What has actually been verified"). Multi-GPU binding and real
  async ordering across many streams remain unverified.
- **Two hosts, one frame each, both headless.** The runs are the table above:
  one 256×256 frame in `NatronRenderer` through `testkit/verify-bundle.bat`, and
  Resolve Studio 21.2.0.5 through `tests/resolve/poc.py --build-project` at the
  default gain (identical to the source over 8,294,400 bytes), at
  `-DREFERENCE_GAIN_DEFAULT=2.0` (the source times two), with a CUDA build whose
  declaration names the CUDA path for all eight invocations, and one run in which
  the host was killed with a job in flight - that one ends `fail` with the host's
  exit code and leaves no process behind. Neither is a GUI session, and the host is
  entitled to skip `render()`. Nuke and SCRATCH have run nothing, and every
  host-specific claim in `references/host-resolve.md` remains graded B/C.
- **A GPU kernel ran inside Resolve (2026-11-26).** The CUDA template, rebuilt with
  `-DGAIN_DEFAULT=2.0`, produced a 1920×1080 PNG that is the source times two over
  8,294,400 bytes (`mae 0.0`, `max 0`), and its declaration names the CUDA path for
  all eight render invocations - so the host enabled CUDA render and the kernel,
  not the CPU fallback, made the frame (`resolve-poc-cuda-gain.log`). The host
  passes no stream information, the plug-in declares no tiling, and one frame says
  nothing about throughput; multi-GPU and multi-stream ordering stay unverified.
- **The 1.5.1 render hints are documented, not exercised.** No host here sets
  `kOfxImageEffectPropNoSpatialAwareness` or `kOfxImageEffectPropThumbnailRender`,
  and the templates do not yet read them; the rules in `roi-tiling-and-render-hints.md` follow from the header
  text **[I]**.
- **No colour-managed test.** The colour-management paragraph in `ofx-api-constants.md` is read from
  `ofxColour.h` and Blackmagic's release note; no host and no config were
  exercised **[I]** for the plug-in side.
- **A third-party host rendered it, twelve cases (2026-12-05, extended
  2026-12-08).** `openfx-runner` at pinned commit `d245541` loaded
  `ReferenceGain.ofx.bundle` built at gain 2.0, created a Filter instance, set
  the parameter, rendered and exited 0. The 2026-12-08 run covers twelve cases -
  a padded row, an origin of (-8,-8), a 16x16 render window, an input cropped to
  the RoI, frames 0..8 on one thread and on four, a per-action timer table, a
  message answered `OK` and then `Failed`, and the CUDA template through the
  host's GPU path - and every frame is `mae 0.0`, `max 0.0`, `alpha max 0.0`
  against the matching rectangle of `tests/openfx-runner/fixtures/golden.exr`,
  decoded with OpenEXR
  ([`report.json`](../evidence/2026-12-08-openfx-runner/report.json)). The GPU
  case's path log reads `CUDA 64x64 stream=none`: device memory, no host stream.
  The host is Filter-context, float RGBA/Alpha and one instance's handles per
  run - those are its limits - and the bugs that had to be patched to load a
  support-library bundle and to read a device frame back are committed in
  `tests/openfx-runner/host.patch`, not claimed as another host's behaviour.

- **One host, two cases, one command (2026-12-05).** `tests/resolve/matrix.py`
  ran `tests/resolve/cases.json` against Resolve Studio 21.2.1.7: the reference
  template at gain 2.0 (`reference-cpu`, 70.6 s) and the CUDA template at gain
  2.0 (`cuda-gpu`, 41.7 s, all eight renders declaring CUDA), both `mae 0.0`
  against the source times two and identical to each other over 8,294,400 bytes,
  with `matrix.json`, `junit.xml` and `index.html` beside the per-case reports
  ([`matrix.json`](../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/matrix.json)).
  It is one frame per case, not a sequence, and not a `.drp` a case imports.

**Executed elsewhere, not here [B]** (2026-11-22 field test: Windows 11, RTX 3060
sm_86, CUDA 13.0 toolkit on a 13.5 driver, MSVC 19.44/19.50; logs and limits in
[`field-evidence.md`](field-evidence.md)):

- `.\build.bat` configures and builds; the result is
  `Contents\Win64\<Name>.ofx` with exactly two exports (`dumpbin /exports`) and
  seven cubins (`cuobjdump -lelf`). The contract harness, ported to
  `LoadLibraryExW`, drove the whole host protocol with 0 failures.
- The real kernels executed on the GPU: 28/28 bit-exact versus the host reference,
  including padded and negative pitches, misaligned bases, window offsets,
  zero-size windows and overrun guards.
- First throughput measurement: 1920×1080 RGBA32F, vec4 0.212 ms (~312 GB/s),
  scalar 0.222 ms (~300 GB/s) — bandwidth-bound, ~4% apart, which is why the PTX
  instruction count must not be read as a speed claim.

**Still not verified there:** no OFX host, so no pixel has been rendered by
Resolve, Nuke, SCRATCH or Natron; one GPU only; no Windows sanitizer or valgrind
pass; no Nsight capture; no multi-resolution performance work.

## 1. What has actually been verified

Built and checked on Linux x86-64 with GCC 13.3.0, CUDA 12.9.41, CMake 3.31.6 and
OpenFX `OFX_Release_1.5.1`. Lines marked **[V]** are measurements or artifact
inspections from that machine; the commands and the full results are in
`test-runs-and-tools.md` §1.

### What ran in a host

One row per run, and the same rows as
[`verification-matrix.tsv`](verification-matrix.tsv) - `tools/check-docs.py` compares
the two in both directions, so a run added to the matrix has to be reported here and
a run reported here has to be in the matrix. Evidence is the report the run wrote,
not the console transcript. Each matrix row also carries the GPU, the driver and the
bundle architecture the run recorded - `NVIDIA GeForce RTX 3060` / `621.40` on the
2026-12-02 rows, because `nvidia-smi` answered it in that day's
[`backlog-blockers.log`](../evidence/2026-12-02-windows/backlog-blockers.log), and
`unrecorded` where the run left no machine line. Two frames from different machines
are comparable only when those three agree, so an empty field there is the gap and
not a default; `tools/check-docs.py` refuses a matrix row that does not carry them.

| Host | Template | Path | Date | Evidence |
|---|---|---|---|---|
| `openfx-runner 0.1 (d2455412 + tests/openfx-runner/host.patch)` | reference | CPU | 2026-12-05 | [`report.json`](../evidence/2026-12-05-windows/openfx-runner/report.json) |
| `openfx-runner 0.1 (d2455412 + tests/openfx-runner/host.patch)` | SolidGradient | CPU | 2026-12-15 | [`render-templates.json`](../evidence/2026-12-15-backlog/render-templates.json) |
| `Resolve Studio 21.2.0.5` | reference | CPU | 2026-11-25 | [`resolve-poc-report.json`](../evidence/2026-11-25-windows/resolve-poc-report.json) |
| `Resolve Studio 21.2.0.5` | reference | CPU | 2026-11-25 | [`resolve-poc-gain-report.json`](../evidence/2026-11-25-windows/resolve-poc-gain-report.json) |
| `Resolve Studio 21.2.0.5` | CUDA gain | GPU | 2026-11-26 | [`resolve-poc-cuda-gain-report.json`](../evidence/2026-11-26-windows/resolve-poc-cuda-gain-report.json) |
| `Resolve Studio 21.2.0.5` | reference | CPU | 2026-11-26 | [`resolve-tier3-auto-report.json`](../evidence/2026-11-26-windows/resolve-tier3-auto-report.json) |
| `Resolve Studio 21.2.0.5` | reference | CPU | 2026-11-26 | [`resolve-tier3-cuda-report.json`](../evidence/2026-11-26-windows/resolve-tier3-cuda-report.json) |
| `Resolve Studio 21.2.0.5` | OpenCL gain | CPU | 2026-11-27 | [`resolve-opencl-host-report.json`](../evidence/2026-11-27-windows/resolve-opencl-host-report.json) |
| `Resolve Studio 21.2.0.5` | ONNX Inference | GPU | 2026-11-27 | [`resolve-onnx-provider.log`](../evidence/2026-11-27-windows/resolve-onnx-provider.log) |
| `Resolve Studio 21.2.0.5` | ONNX Inference | GPU | 2026-11-27 | [`resolve-onnx-provider-cuda13.log`](../evidence/2026-11-27-windows/resolve-onnx-provider-cuda13.log) |
| `Resolve Studio 21.2.0.5` | ONNX Inference | CPU | 2026-11-27 | [`resolve-onnx-host-report.json`](../evidence/2026-11-27-windows/resolve-onnx-host-report.json) |
| `Resolve Studio 21.2.0.5` | ONNX Inference | GPU | 2026-11-27 | [`row19-imported-project.log`](../evidence/2026-11-27-windows/row19-imported-project.log) |
| `Resolve Studio 21.2.0.5` | CUDA gain, host stream | GPU | 2026-11-27 | [`resolve-cuda-stream.log`](../evidence/2026-11-27-windows/resolve-cuda-stream.log) |
| `Resolve Studio 21.2.0.5` | ONNX Inference | CPU | 2026-11-27 | [`resolve-crash-narrowing.log`](../evidence/2026-11-27-windows/resolve-crash-narrowing.log) |
| `Resolve Studio 21.2.0.5` | reference | kill | 2026-11-25 | [`resolve-poc-kill-report.json`](../evidence/2026-11-25-windows/resolve-poc-kill-report.json) |
| `Resolve Studio 21.2.0.5` | Reference Gain | CPU | 2026-12-02 | [`resolve-reference-report.json`](../evidence/2026-12-02-windows/resolve-reference-report.json) |
| `Resolve Studio 21.2.0.5` | OpenCL Gain | CPU | 2026-12-02 | [`resolve-opencl-probe-report.json`](../evidence/2026-12-02-windows/resolve-opencl-probe-report.json) |
| `NatronRenderer` | reference | CPU | 2026-11-24 | [`report.txt`](../evidence/2026-11-24-windows/report.txt) |
| `Resolve Studio 21.2.1.7` | Reference Gain | CPU | 2026-12-05 | [`report.json`](../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/cases/reference-cpu/report.json) |
| `Resolve Studio 21.2.1.7` | Minimal CUDA Gain | GPU | 2026-12-05 | [`report.json`](../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/cases/cuda-gpu/report.json) |
| `Resolve Studio 21.2.1.7` | Minimal OpenCL Gain | OpenCL | 2026-12-05 | [`report.json`](../evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix/cases/opencl-own-device/report.json) |
| `Resolve Studio 21.2.1.7` | Minimal CUDA Gain, upstream analysis | GPU | 2026-12-05 | [`report.json`](../evidence/2026-12-05-cuda-upstream/report.json) |
| `Resolve Studio 21.2.2.9` | Reference Gain | CPU | 2026-12-20 | [`resolve-mcp-fusion-report.json`](../evidence/2026-12-20-windows/resolve-mcp-fusion-report.json) |

- CUDA-enabled configure + build compiles `Kernel.cu` with real `nvcc` for
  `75;80;86;89;90;100;120`, links `libcudart.so.12`, and produces
  `MinimalCudaGain.ofx.bundle/Contents/Linux-x86-64/MinimalCudaGain.ofx`.
- That `.ofx` exports exactly `OfxGetNumberOfPlugins` and `OfxGetPlugin`, contains
  the launcher symbol, both kernels (`GainKernelRGBA32FVec4`,
  `GainKernelRGBA32FScalar`) and a `.nv_fatbin` section, and passes
  `dlopen` → `OfxGetNumberOfPlugins() == 1` with the expected identifier.
- `templates/minimal-ofx` builds from a tree with no OFX headers and no build
  directory with one command, and its artifact has exactly **two** defined dynamic
  symbols (a version script suppresses the five weak `std::` helpers that
  `-fvisibility=hidden` alone leaves); `dlopen` reports
  `OfxImageEffectPluginAPI` v1, `com.ofxplugindeveloper.referencegain` 1.0, with
  `setHost` and `mainEntry` set. No host was involved — see `debugging-and-symptoms.md` §5.
- The vectorized kernel emits one 16-byte load and one 16-byte store per pixel
  at PTX level (`-arch=sm_89`), with 14 registers, no spills and no stack, the
  same register count as the scalar fallback.
- Both kernels produce byte-identical output to a scalar reference across 3,240 **[V]**
  host-emulated grid launches covering widths 0–63, all four `width % 4` classes,
  odd origins, padded pitches and 4-byte-misaligned bases, and neither writes
  outside the render window.
- `./test/run-tests.sh` passes end to end (predicate table, 3,240 launches **[V]**, CPU-loop
  comparison, six concurrent kernel runs, PTX instruction counts, bundle hygiene).
  Those checks are committed, not just run once.
- The same harness is clean under AddressSanitizer + UndefinedBehaviorSanitizer,
  under ThreadSanitizer (which is given real threads by the concurrent test), and
  under valgrind memcheck (`0 errors from 0 contexts`, every heap block freed).
- `test/run-analysis.sh` reports nothing unresolved from cppcheck or shellcheck;
  the two intentional cppcheck suppressions in this template are the byte↔float
  accessors that reproduce OFX's `void*` + row-bytes image contract, and are
  documented in the checklist.
- `OFXPLUGIN_CUDA_STATIC_RUNTIME=ON` builds and links: `libcudart.so.12` disappears
  from `NEEDED` and there are zero undefined `cuda*` symbols.
- `CPU_ONLY=1`, and "CUDA requested but no compiler", both still build and pass
  the same registration check.
- The no-root bootstrap was exercised from an empty cache directory.

A 2026-11-22 field test on Windows 11 (RTX 3060, sm_86; CUDA 13.0 toolkit on a
13.5 driver; MSVC 19.44 and 19.50; CMake 4.4.4) executed what this machine could
not. Those results are **[B]** — external evidence, not reproduced in this
checkout; the measurements themselves are quoted with their logs in
[`field-evidence.md`](field-evidence.md).

- `.\build.bat` now configures and builds: generator from `vswhere`, canonical
  CUDA paths, Ninja fallback when the installed Visual Studio has no NVIDIA CUDA
  build customisations, and the cached generator reused on a second run.
- The Windows `.ofx` lands in `Contents\Win64`, exports exactly the two entry
  names (`dumpbin /exports`), and carries seven cubins, `sm_75`…`sm_120`
  (`cuobjdump -lelf`). `CPU_ONLY=1` builds through the Visual Studio generator
  without a `Release` subdirectory.
- The shared contract harness, ported to `LoadLibraryExW`, drives the Windows
  bundle through the whole host protocol with 0 failures (that run predates the
  multi-instance checks this checkout adds, so its check count is not comparable
  with the ones in `test-runs-and-tools.md` §1).
- `test/gpu-kernel-test.cu` ran the real kernels on the RTX 3060: **28/28 cases
  bit-exact** against the host reference, covering padded and negative pitches,
  4-byte-misaligned bases, render-window offsets, 0-width/0-height, overrun
  guards, 200 queued launches, eight host threads and zero-copy.
- 1920×1080 RGBA32F, 100 iterations: vec4 **0.212 ms** (~312 GB/s), scalar
  **0.222 ms** (~300 GB/s) — both bandwidth-bound, a ~4% difference.
- The same harness under `compute-sanitizer --tool memcheck`: **0 errors**, and
  28/28 still bit-exact with the tool instrumenting every access.

The harness now also measures the GPU path against the CPU loop it replaces and
against the copy a zero-copy path avoids, in one run on the same RTX 3060:

| Size | vec4 kernel | scalar kernel | CPU loop | H2D+D2H copy (pageable) |
|---|---|---|---|---|
| 1080p | 0.209 ms (317 GB/s) | 0.217 ms (306 GB/s) | 3.456 ms | 6.705 ms (9.9 GB/s) |
| 4K | 0.850 ms (312 GB/s) | 0.846 ms (314 GB/s) | 13.480 ms | 27.332 ms (9.7 GB/s) |
| 8K | 3.479 ms (305 GB/s) | 3.363 ms (316 GB/s) | 55.287 ms | 107.396 ms (9.9 GB/s) |

Re-run in this checkout on 2026-11-27 (same card class, CUDA runtime 13.5 from the
driver, nvcc 13.0 on `PATH`), the harness reported the six stages by name rather
than by a case count: `[1/6]` geometry, pitch and routing through the launcher,
`[2/6]` 200 queued launches on one non-blocking stream with one sync, `[3/6]` 8
host threads with 0 failing, `[4/6]` zero-copy on pinned mapped memory, `[5/6]`
both kernels launched directly (`333x101` exact match each), `[6/6]` throughput -
then three contract passes of **162 checks, 0 failed** and
`execution_mode_test: 34 cases, 0 failed`, and `all Windows checks passed`. The
throughput block, 1080p / 4K / 8K: vec4 **0.314 / 1.037 / 3.416 ms** (211 / 256 /
311 GB/s), scalar 0.306 / 0.830 / 3.399 ms, CPU loop 3.920 / 14.864 / 70.796 ms
(12.5x / 14.3x / 20.7x the vec4 kernel), pageable H2D+D2H copy 8.147 / 31.657 /
133.617 ms. Same conclusions as the field test and not the same numbers - a 1080p
kernel at 211 GB/s instead of 317 says what else was running on the card, which
is why both records exist (**[V]**,
[`cuda-suite.log`](../evidence/2026-11-27-windows/cuda-suite.log) and
[`cuda-suite-rebuild.log`](../evidence/2026-11-27-windows/cuda-suite-rebuild.log)).

Three things this settles that were previously argued from PTX and arithmetic:
both kernel forms are **bandwidth-bound**, so the vec4 form's 4× instruction
reduction buys no throughput on this GPU; the kernel is ~16× the CPU loop; and a
pageable copy of one frame costs **32× the 1080p kernel** — the copy, not the
maths, is what the zero-copy contract exists to avoid. Mean of 100/30/10
iterations; one GPU, one driver, one OS build.

**Not verified here:** Nuke and SCRATCH have run nothing, and no host has been
timed. The rows behind every host claim in this document are in
[`verification-matrix.tsv`](verification-matrix.tsv) - Resolve's CPU path ran on
2026-11-25 and the CUDA template's GPU path ran there on 2026-11-26 - and
`tools/check-docs.py` reads that file to catch a document that says a host with a
recorded run has never run anything. The inference template's CPU session has a
Windows run behind it
([`onnx-inference-suite.log`](../evidence/2026-11-24-windows/onnx-inference-suite.log))
and so does its CUDA session, with the provider bundled from the GPU package and
cuDNN 9/cuBLAS/cuFFT/cudart taken from wheels, label
`CUDA (device 0, 1 thread, bundled CUDA)`
([`onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log)),
and again on ONNX Runtime 1.32.0, whose GPU package is built against CUDA 13 and
ships the provider as an EP plugin
([`onnx-inference-cuda-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log));
the label now reads `…, tf32 off, all nodes on CUDA`: the CUDA EP is appended
through the key/value API with `use_tf32=0`, `cudnn_conv_algo_search=HEURISTIC`
and `cudnn_conv_use_max_workspace=0` stated rather than inherited, and a
throwaway session built with `session.disable_cpu_ep_fallback=1` loaded the graph
without leaving a node on the CPU EP - a control without any provider shows that
key failing rather than being ignored
([`onnx-fallback-probe.log`](../evidence/2026-11-25-windows/onnx-fallback-probe.log)),
while the TF32 default was measured to move a 1080p convolution by `4.5e-4`
against `5.4e-7` with it off
([`onnx-cuda-ep-options.log`](../evidence/2026-11-25-windows/onnx-cuda-ep-options.log));
no host has been given device memory by any of these runs; Linux has not been run; and no kernel runs in
`./run-tests.sh`, which has no GPU step by design. See the opening section of this document.

## 2. What this pass changed, and what it verified

The review ran a mechanical check of the repo against the official sources.

| Check | Result |
| --- | --- |
| Every `kOfx*` identifier cited in the documents, sources and tests exists in OFX 1.5.1 | Checked mechanically by extracting every `kOfx*` token and resolving it against the 1.5.1 tree. Of the 2 that did not resolve, **1 was a real error, now fixed** — `references/ofx-lifecycle-and-threads.md` cited `kOfxImageEffectActionInstanceChanged`; the real action is `kOfxActionInstanceChanged` (`ofxCore.h:447`). The other, `kOfxImageEffectPropUnmappedComponents` in `../SKILL.md`, is a deliberate negative example ("there is no such constant"), so it stays. |
| The GPU property table in `ofx-api-constants.md` §1 against the headers | 12/12 exist; three descriptions were wrong and are fixed (wrong header for `...OpenCLRenderSupported`, OpenGL declared `C string` not `string`, and the OpenCL Buffers/Images distinction now quoted from the header) |
| A committed GPU-free test suite (`templates/minimal-cuda-ofx/test/run-tests.sh`) | predicate table + 3,240-launch kernel comparison + CPU-loop comparison + 6-thread concurrency + PTX counts + memcheck, exit-code gated; clean under ASan+UBSan, TSan and valgrind **[M]** |
| Every CUDA runtime symbol the template calls (9) is declared in the toolkit headers | all present |
| The quoted stream-contract text exists verbatim in `ofxGPURender.h` | present at lines 608–617 |
| Property types and defaults used by the template | confirmed, see §3 |
| `ImageProcessor` dispatches the GPU path once per render, not per thread | confirmed, see `ofx-api-constants.md` |
| The CPU path is already threaded by the Support library | confirmed, see `ofx-api-constants.md` |
| Kernel memory instructions, after vectorizing | **1 `ld.global.nc.v4.f32` + 1 `st.global.v4.f32`** per pixel, 14 registers, 0 spills, 0 stack — measured, see `field-evidence.md` §4 |
| Vec4 path versus scalar path, executing the real kernel source on the host | **3,240 grid launches, 0 mismatches**: widths 0–63 covering every `width % 4`, heights 1/2/3/5, origins (0,0)/(5,3)/(17,9), aligned and padded and misaligned pitches — see `field-evidence.md` §4 **[M]** |
| CPU path: hoisted row pointers versus the previous per-pixel addressing | bit-identical over 1,464 pixel components — see `ofx-api-constants.md` **[M]** |

---

## 3. What is still unverified

- **One kernel measured, nothing else.** Throughput, the CPU loop it replaces and
  the copy cost are measured on one RTX 3060 (`../README.md` §"What has actually been
  verified"). The 4× instruction reduction stays PTX-level **[M]** — and measured,
  it produced no throughput difference, because both forms are bandwidth-bound. The
  instruction claim is about instructions, not speed.
- **The equivalence proof stopped at the host.** The two kernels and the two CPU
  loop forms were shown to agree byte-for-byte by executing the real kernel
  source on the CPU (`field-evidence.md` §4), which is not the same as running SASS on a GPU. The
  same checks are committed as `templates/minimal-cuda-ofx/test/run-tests.sh` so
  they can be re-run after any change.
- **Two headless hosts, one frame each.** Which host ran what, on which date,
  with which argument and which committed report is the table in §1 - deliberately
  not recounted here, because a count kept in two places is how the matrix went
  stale. What the table does not say is a limit: neither run is a GUI session,
  Resolve's `render()` had to be forced by a build default of 2.0, and Nuke and
  SCRATCH have run nothing. Every host-behaviour claim in this document is graded
  **[R]** or **[S]**, never **[M]**.
- **Resolve's scanline padding** (256-byte alignment, the 208×117 thumbnail case
  in `Kernel.cu`'s comment) is a community observation carried in the template's
  source, not something measured against Resolve here. It is safe to depend on
  the *general* rule (pitch is `rowBytes`, not `width × 16`) and unwise to depend
  on the specific number.
- **Slow-render progress, Cancel and abort are fake-host only.** The V1
  lifecycle and both stop paths are verified through
  `testkit/contract_main.cpp --progress`; the V2 call path (the fake host serves
  V1 only), `FullySafe` serialization (no template declares it), the
  background-worker design and a real host's UI or Cancel timing remain
  unverified, with the reasons in [`progress-and-abort.md`](progress-and-abort.md) §8.
- `cudaPointerGetAttributes` cost per launch is unmeasured here. It is cheap on
  UVA systems; if a profile ever shows it, cache the device per allocation.

## 4. The 2026-11-26 Linux run of the host-side suites

One container (Ubuntu 24.04.5, GCC 13.3, CMake 4.4.5 from a project `.venv`, two
vCPUs, no GPU), from a fast-forwarded `main`, with ONNX Runtime 1.32.0 taken from
its NuGet package because the pip wheel ships the shared library without headers.
Every line below came out of that run; the logs are in
[`evidence/2026-11-26-linux/`](../evidence/2026-11-26-linux/report.txt).

| What | Command | Result |
| --- | --- | --- |
| Documentation | `python3 tools/check-docs.py` | 2026-11-26: 37 documents, 0 problems; includes the ONNX Runtime pin **[V]** |
| Reference plug-in | `templates/minimal-ofx/test/run-tests.sh` | build, artifact and contract: 118 checks × 3 profiles plus 90 on the tiled pass, 0 failed **[V]** |
| CUDA template, CPU path | `CPU_ONLY=1 templates/minimal-cuda-ofx/test/run-tests.sh` | 144 checks × 3 profiles, 0 failed; memcheck skipped, no valgrind **[V]** |
| Inference template | `ONNXRUNTIME_ROOT=… ./build.sh`, then `test/run-tests.sh` | 168 checks per host profile plus 90 on the tiled pass, 0 failed **[V]** |
| ONNX Runtime pin | `python3 tools/check-docs.py` (the pin is one of its checks) | the pin is the `default:` of the `version` input in the composite action; the one release path in the documentation agrees, plain mentions are counted as measurements - and moving the default to 1.33.0 fails with the file and line ([`ort-pin.log`](../evidence/2026-11-26-linux/ort-pin.log)) **[V]** |
| Ahead-of-time compile (IREE) | `tools/aot-compile-model.sh` | ONNX → 1808 B MLIR → 13.8 KB `llvm-cpu` artifact (runs, matches golden at 5.96e-08) and 15.1 KB Vulkan artifact with SPIR-V, compiled on this Linux machine and not run there: no Vulkan device - the load half ran later on Windows (section 7) **[V]** for the compile half |
| OpenVINO against the CPU provider | [`openvino-bench.log`](../evidence/2026-11-26-linux/openvino-bench.log) - the script was cut on 2026-11-26 and the log is the record; `--size 1920x1080`, `--threads 2` and `--threads 1` | ONNX Runtime 1.32.0 15.80 / 21.90 ms median, OpenVINO 2026.4.1 30.77 / 25.11 ms, AMD Ryzen 7 3800X with 2 CPUs - OpenVINO slower, so the published 1.77-3.51x claim is not reproduced here (`performance-model.md` §6) **[V]** |
| OFX 1.5.1 capability properties | inside the contract: both descriptor strings, plus a render with the thumbnail and no-spatial-awareness hints | declared `"true"` in the reference, CUDA and inference templates and the frame is unchanged, 0 failed; the negative-control stubs declare them too, so a control still fails for its own fault ([`v151-properties.log`](../evidence/2026-11-26-linux/v151-properties.log)) **[V]** |
| Whole gate | `CPU_ONLY=1 ./run-tests.sh` | exit 0; the headline names the one hole, `NOT RUN: GPU kernels (CPU_ONLY)` **[V]** |
| Negative controls | inside the gate: `testkit/run-negative-controls.sh` | every control's fault was caught (the `1 failed` lines in the log are the controls asserting failure) **[V]** |
| ASan + UBSan | `SANITIZE=address,undefined CPU_ONLY=1 …/run-tests.sh` | 136 checks × 3, 0 failed, no sanitizer report **[V]** |
| TSan | `SANITIZE=thread`, started under `setarch -R`, the reference, CUDA and inference templates; in CI 2026-12-03 | the `linux` job's `thread-sanitizer` step, run `47155304573`: reference 124 × 4 + 96, the CUDA host suite (3240 grid launches, 162 + 164 shapes, `execution_mode_test: 38 cases`), the inference pipeline 104 × 3 + 154 × 3 + 122 checks, 0 failed; each header prints `sanitizer: thread`, the log prints `TSAN_OPTIONS=suppressions=…:print_suppressions=1` and `ThreadSanitizer: Matched 1 suppressions` `1 mutex:libc.so.6` for the prebuilt runtime; the job's first run found a real race in the fake host (`clDstWritten`, now `thread_local`) ([`tsan.log`](../evidence/2026-12-03-thread-sanitizer/tsan.log)) **[V]** |
| ASan + UBSan, the reference, CUDA and inference templates | `SANITIZE=address,undefined` over the reference, CUDA and inference suites; in CI 2026-12-03 | the same check counts, 0 failed, no sanitizer report. In CI the `address-undefined` job of run [`47169281998`](https://github.com/cblinde/OFXPluginDeveloper/actions/runs/47169281998) on `80c778d` builds all three with `SANITIZE=address,undefined RUN_VALGRIND=0`: every stage header names the build (`host suite (g++, sanitizer: address,undefined)`, `compiling the shared contract harness (sanitizer: address,undefined)`), each memcheck stage prints `skipped: a -fsanitize build does not run under memcheck`, and the counts are 124 ×4 + 96 for the reference and 104 ×3 + 154 ×3 + 122 + 88 for the inference template, 0 failed. The log, job [`144477859468`](https://github.com/cblinde/OFXPluginDeveloper/actions/runs/47169281998/job/144477859468), is [`asan.log`](../evidence/2026-12-03-address-undefined/asan.log) **[V]** |
| 16F and 8-bit kernels | `CPU_ONLY=1 templates/minimal-cuda-ofx/test/run-tests.sh` (kernel equivalence, then the contract harness' `--depth` stages) | the shipped kernels match a bit-identical reference over 162 half shapes and 164 byte cases, and the plug-in renders both depths through its CPU path at 162 checks per profile, bit for bit against source × gain quantised to the depth; both kernels compile with nvcc 12.8.93 for `sm_89` (PTX entries, 0 spills, 18 and 16 registers) and the three launchers link into the bundle next to one `nv_fatbin` section; nothing executed on a device, so the launch's behaviour and throughput are **[U]** ([`cuda-depths.log`](../evidence/2026-11-26-linux/cuda-depths.log), [`cuda-nvcc-compile.log`](../evidence/2026-11-26-linux/cuda-nvcc-compile.log)) **[V]** |
| Static analysis | `REQUIRE_ANALYSIS=1 <template>/test/run-analysis.sh`, all five templates; in CI 2026-12-03 | shellcheck 0.11.0 and cppcheck **2.19.0** both clean, each template exit 0. The first run with 2.19.0 found eight style findings in three templates: six fixed in the code (an unused vector, a raw null-input loop as `std::find_if`, two raw mask extremes as `std::accumulate`, an unread holder read by `Check`) and the two "unset reads as auto" assertions kept with a documented inline suppression, because the default is a constant by construction. Green in the `static-analysis` job of run [`47166055295`](https://github.com/cblinde/OFXPluginDeveloper/actions/runs/47166055295), the whole run is green ([`cppcheck.log`](../evidence/2026-12-03-static-analysis/cppcheck.log)) **[V]** |
| memcheck | `RUN_VALGRIND=1` on the reference suite (three host profiles), `CPU_ONLY=1 RUN_VALGRIND=1` on the CUDA suite and on the inference contract harness (whole frame and tiled), valgrind 3.22.0 | `0 errors from 0 contexts` in all six passes, exit 0; the reference suite adds three memcheck runs at 118 checks each, and the inference suite two - the whole-frame contract run and the tiled render at 90 checks; needs `libc6-dbg`, which the valgrind package does not pull **[V]** |
| POSIX artifact check | `scripts/check-artifact.sh <ofx>` ×3 | two strong exports in each bundle; 5 and 6 weak C++ helpers reported, not counted **[V]** |
| glibc bound, real bundles | `tools/check-glibc.sh --max 2.17 <bundle>` ×3 | reference 2.14, CUDA 2.14, inference 2.32 with its bundled runtime at 2.28 **[V]** |
| ORT inspection | `python3 tools/check-runtime.py .validation/ort-1.32.0` | `ORT_API_VERSION 32`, every entry point this repository uses is declared, no provider in a CPU package **[V]** |

The ASan+UBSan and TSan rows are the 2026-11-26 measurement; they predate the
OFX 1.5.1 checks, so a fresh sanitizer run prints 118 / 144 / 168 per profile on
that Linux route instead of the counts written there - the Windows route prints
118 / 162 / 148, and [`test-runs-and-tools.md`](test-runs-and-tools.md) §1 carries both
rows. The suites themselves are the same.

Two consequences worth carrying forward:

- **The glibc 2.17 floor holds for two of the three bundles, not all three.** The
  inference bundle is built here with `GLIBC_2.32` in the plug-in and `GLIBC_2.28`
  in the ONNX Runtime it ships, so it cannot load on a CentOS 7 host at all; a
  prebuilt runtime and this container's libstdc++ set that floor, not the
  template's own code. `checklists.md` §6 and
  `packaging-standards.md` §1 now say so instead of implying one floor.
- **The provider label was observed, not inferred.** The contract output in all
  three host profiles carries `CPU (1 thread) - fallback: CUDA execution provider
  is not enabled in this build.` **[V]** — the format changed on 2026-11-26 and
  had no executed evidence before this run.

Not run there, and therefore not claimed: any GPU execution (no device, no
`nvcc`), and any host process — the host-free halves of `tests/resolve/` ran,
nothing spoke to Resolve, Nuke or Natron. valgrind and cppcheck *were* run in the
end, from packages unpacked into the workspace and pointed at a writable path
where the compiled-in directory would be; both were clean, and what that leaves
unproven is the CI job itself, not the tools - that part is
`test-runs-and-tools.md` §1.

## 5. The 2026-12-05 Windows run of the OpenCL template

One machine (Windows 10.0.26300.10075, MSVC 14.50.35717, CMake 4.4.4, RTX 3060
driver 621.40), no host application: the fake host sends `opencl=0` and a null
`pOpenCLCmdQ`, which is what a CUDA-mode Resolve sends. The machine, the loader
and the commands are in
[`machine.txt`](../evidence/2026-12-05-windows/opencl-own-device/machine.txt);
every line below came out of that run.

| What | Command | Result |
| --- | --- | --- |
| The plug-in's own context and queue | `MSYS2_ARG_CONV_EXCL='*' cmd /c 'test\run-tests.bat'` | `opencl_suite: 39 checks, 0 failed`: with no queue from the host the render answers `kOfxStatOK`, the frame is the source times two bit for bit, and the host's `cl_mem` is untouched **[V]** |
| The path decision, with no device at all | the same runner | `opencl_path_test: 31 checks, 0 failed` **[V]** |
| The contract harness | the same runner | 124 x 3 profiles and 100 on the forced-CPU pass, 0 failed **[V]** |
| The program cache | the same runner, twice | the first session wrote the two built programs as binaries; the second rendered the same checks with the exact frame and left both files' bytes and clock unchanged, so it loaded them **[V]** |
| The whole gate | `OFX_SOURCE_DIR=... ONNXRUNTIME_ROOT=... ./run-tests.sh` | exit 0, with `opencl_suite: 39 checks, 0 failed` in its log **[V]** |

The logs are [`opencl-own-device.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.log),
[`opencl-program-cache.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-program-cache.log)
and the whole gate's [`run-tests-full.log`](../evidence/2026-12-05-windows/opencl-own-device/run-tests-full.log);
the machine-readable result is
[`opencl-own-device.json`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.json).

What it does not prove: no host application rendered this pass, so
`verification-matrix.tsv` gains no row - that file records host renders, and this
is a suite through the fake host. It also does not measure the own path's two
copies against a host queue, and the Linux job is CI's, not this machine's.

## 6. The 2026-12-05 Windows run of the OpenCL template inside Resolve

The same machine and driver as section 5, now with Resolve Studio 21.2.1.7 in front
of it: `tests/resolve/matrix.py` builds a project through `--build-project`,
applies `OpenCL Gain` to one clip, renders one 1920x1080 frame and compares it
against the source times two. All three cases pass, the matrix's CPU/GPU comparison
is `mae 0.0` and `max 0` over 8,294,400 bytes, and the run took 162.9 s
(`matrix=0`). The records are the whole captured run:
[`matrix-run.log`](../evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix-run.log),
[`matrix.json`](../evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix/matrix.json)
with [`junit.xml`](../evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix/junit.xml) and
[`index.html`](../evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix/index.html),
and the per-case reports in `matrix/cases/<id>/` beside each case's own `path.log`,
`run.log` and `frames/poc00108000.png`.

| What | Command | Result |
| --- | --- | --- |
| The reference case | `.venv/Scripts/python.exe tests/resolve/matrix.py --cases tests/resolve/cases.json --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" --source build/resolve/source.png --reference build/resolve/source.png --ofx-dir "E:/Program Files/Common Files/OFX/Plugins" --out evidence/2026-12-05-windows/resolve-21.2.1.7-opencl/matrix --timeout 300` | `Reference Gain` applied in `DaVinci Resolve Studio 21.2.1.7` (connected through the scripting API in 31.0 s), one 1920x1080 render, `mae 0.0`, `max 0` **[V]** |
| The OpenCL case | the same command | `OpenCL Gain` applied and rendered in 58.5 s, exit 0, `mae 0.0`, `max 0` against the source times two over 8,294,400 bytes: the frame is the doubled source to the byte **[V]** |
| What the host did with it | the same command, `MCOFX_PATH_LOG` from `--path-log` | the host's own lines read `Compute API set to automatic, defaulting to CUDA.` and `Selected compute API: CUDA`, and all nine `render()` calls were declared `path=OpenCL 1920x1080 opencl=0 queue=null reason="the plug-in's own OpenCL device"` (one of them a 208x117 window): the host handed no queue and the plug-in's own device made the pixel work **[V]** |
| The CUDA case, in the same session | the same command | `Minimal CUDA Gain` rendered `mae 0.0`, `max 0` with all eight calls declared CUDA, and the matrix's CPU/GPU comparison is `mae 0.0`, `max 0` **[V]** |

The CUDA case needed its bundle rebuilt at `-DGAIN_DEFAULT=2.0` and, on this
machine, `/EHsc` added to the CUDA template's own sources: MSVC 14.44 warns C4530
on a `try`/`catch` under the Ninja generator, and `/WX` turns that warning into
the build's only error (`templates/minimal-cuda-ofx/CMakeLists.txt`). Without
gain 2.0 the host's project applies the effect at gain 1.0 and the frame
legitimately equals the source, so every pixel check would pass while proving
nothing.

What it does not prove: the host still hands no queue (`opencl=0` and
`pOpenCLCmdQ` null on every call), so the own-device path is the plug-in's and no
AMD or Intel GPU was involved; the session is headless, so nothing here says the
host would route its own GPU render through this plug-in; throughput, multi-GPU and
multi-stream ordering stay unverified; and no driver other than NVIDIA's was
exercised.

## 7. The 2026-12-05 Windows run of the ahead-of-time artifact

Section 1's spike stopped at the compile half because the machine had no Vulkan
device. On this Windows machine the load half runs: `iree-base-runtime` and
`iree-base-compiler` 3.14.0 publish `cp311-cp311-win_amd64` wheels, they went
into a `.venv-iree` (Python 3.11.3 - the repository's `.venv` is 3.10.6 and the
release has no `cp310` Windows wheel), the committed model and its fixtures were
compiled here, and both artifacts were executed through the wheel's
`iree-run-module`: the `llvm-cpu` one on `local-task`, and the Vulkan one on a
real device, which `iree.runtime`'s Vulkan driver enumerated without a Vulkan
SDK installed:

```
{'device_id': 1, 'path': 'GPU-779f0a2032e7cfd0d0f8f87f69ec5e2d',
 'name': 'NVIDIA GeForce RTX 3060 (NVIDIA 621.40)'}
```

| What | Command | Result |
| --- | --- | --- |
| The interpreter | `.venv-iree/Scripts/python.exe -m pip install iree-base-runtime==3.14.0 iree-base-compiler==3.14.0` | `pip download --no-deps` fetched `iree_base_runtime-3.14.0-cp311-cp311-win_amd64.whl` (12.9 MB); `iree.runtime.query_available_drivers()` answers `cuda, hip, local-sync, local-task, vulkan` **[V]** |
| The compile, here | `iree-import-onnx test_conv.onnx -o test_conv.mlir`, then `iree-compile` for `llvm-cpu` and for `vulkan` | MLIR 1827 bytes, `llvm-cpu` artifact 13358 bytes, Vulkan artifact 15931 bytes - the Linux spike's 1808 / 13.8 KB / 15.1 KB reproduced on this machine **[V]** |
| The CPU artifact | `iree-run-module --module=test_conv-cpu.vmfb --device=local-task --input=1x3x48x64xf32=@test_input.bin --output=@test_conv-cpu-out.bin` | 9216 floats, max difference `5.962e-08` against the golden: it loaded and executed **[V]** |
| The Vulkan artifact | the same with `--module=test_conv-vulkan.vmfb --device=vulkan` | 9216 floats, max difference `5.962e-08` against the golden **on the RTX 3060** - the run half section 1 could not do **[V]** |
| The records | the whole run | [`machine.txt`](../evidence/2026-12-05-windows/aot-iree/machine.txt), [`aot-runtime.log`](../evidence/2026-12-05-windows/aot-iree/aot-runtime.log), [`aot-runtime.json`](../evidence/2026-12-05-windows/aot-iree/aot-runtime.json), the three artifacts it built - [`test_conv.mlir`](../evidence/2026-12-05-windows/aot-iree/test_conv.mlir), [`test_conv-cpu.vmfb`](../evidence/2026-12-05-windows/aot-iree/test_conv-cpu.vmfb), [`test_conv-vulkan.vmfb`](../evidence/2026-12-05-windows/aot-iree/test_conv-vulkan.vmfb) - and what each run wrote, [`test_conv-cpu-out.bin`](../evidence/2026-12-05-windows/aot-iree/test_conv-cpu-out.bin) and [`test_conv-vulkan-out.bin`](../evidence/2026-12-05-windows/aot-iree/test_conv-vulkan-out.bin) **[V]** |

What it does not prove: the runtime **C API is not linked into a `.ofx`** - the
wheel carries a Python extension only (86 entries; the sole binary is
`iree/_runtime_libs/_runtime.cp311-win_amd64.pyd`, with no header and no import
library), so the plug-in still ships ONNX Runtime and this stays a measured option
rather than a promise; no host application applied or rendered an artifact; the
wheels are a test dependency the repository's `.venv` and `./run-tests.sh` do not
install; and nothing here is a throughput measurement.

## 8. The 2026-12-05 Windows run of the TensorRT execution provider

Row 62's blocker said "no TensorRT on this machine at any layer". It was right
about the toolkit executable and wrong about the runtime: the repository's
`.venv` already has ONNX Runtime **1.23.2**, whose Windows package ships
`onnxruntime_providers_tensorrt.dll` - a built-in provider with one export,
importing cuBLAS 12, the CUDA 12 runtime and cuDNN 9, and **not** `nvinfer_10`,
which the provider loads by name at session creation (`tools/check-runtime.py`).
NVIDIA publishes the TensorRT 10.9 runtime as a wheel on its own index -
`tensorrt_cu12_libs-10.9.0.34-py2.py3-none-win_amd64.whl`, 1 627 286 840 bytes,
sha256 `e43d38cc380d615bf8afab637c265f01a9452dc23deb9b9dd47b7662edf24531` - and
cuDNN 9.28.1.4 as a PyPI wheel. With those DLL sets on `PATH` the provider builds
an `sm86` engine from the repository's `test_conv.onnx` and runs it at 1080p on
the RTX 3060:

```
{"available_providers": ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"], "nvidia_smi": "NVIDIA GeForce RTX 3060, 621.40, 12288 MiB", "onnxruntime": "1.23.2", "platform": "Windows-10-10.0.26300-SP0", "python": "3.10.6", "step": "runtime"}
{"entries": [], "step": "cache_before"}
{"providers": ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"], "step": "trt_session"}
{"seconds": 1.457, "step": "cold_run"}
{"entries": ["TensorrtExecutionProvider_TRTKernel_graph_test_conv_5406501850722342211_0_0_sm86.engine", "TensorrtExecutionProvider_TRTKernel_graph_test_conv_5406501850722342211_0_0_sm86.profile", "TensorrtExecutionProvider_cache_sm86.timing"], "sizes": {"..._sm86.engine": 106948, "..._sm86.profile": 34, "TensorrtExecutionProvider_cache_sm86.timing": 1550}, "step": "cache_after_cold"}
{"seconds": 0.0252, "step": "warm_run"}
{"providers": ["CUDAExecutionProvider", "CPUExecutionProvider"], "step": "cuda_session"}
{"seconds": 0.2259, "step": "cuda_run"}
{"cold_seconds": 1.457, "cuda_seconds": 0.2259, "parity_cold": 1.1920928955078125e-07, "parity_warm": 1.1920928955078125e-07, "step": "parity", "warm_seconds": 0.0252}
```

| What | Command | Result |
| --- | --- | --- |
| The runtime | `.venv/Scripts/python.exe -m pip install --no-deps --force-reinstall build/trt-wheels/tensorrt_cu12_libs-10.9.0.34-py2.py3-none-win_amd64.whl` | `site-packages/tensorrt_libs` holds `nvinfer_10`, `nvinfer_builder_resource_10`, `nvinfer_plugin_10`, `nvonnxparser_10`; the wheel is not committed, the URL and digest are in `machine.txt` **[V]** |
| The DLL sets | cuDNN 9.28.1.4 (the wheel `.validation/cudnn` already held) and cuBLAS 12 / cuFFT 11 / cudart 12 (the previous GPU bundle's `Contents/Win64`) on `PATH` | without them the provider answers `Please install TensorRT libraries as mentioned in the GPU requirements page, make sure they're in the PATH or LD_LIBRARY_PATH, and that your GPU is supported.` and the session falls back to CPU (`trt-ep-attempts.log`) **[V]** |
| The boolean spelling | `trt_engine_cache_enable=1` | refused: `The value for the key 'trt_engine_cache_enable' should be 'True' or 'False'. Default value is 'False'.` - the provider's booleans are its own words, not `1`/`0` **[V]** |
| The cold run | Python 3.10.6 on the `.venv`'s ONNX Runtime, running the script committed beside the log (`trt-ep.py`, its steps in order) against an empty cache directory | 1.457 s at 1080p, and the directory then holds the engine (106 948 B), its `.profile` (34 B) and `cache_sm86.timing` (1 550 B) **[V]** |
| The warm run | the same script again, the same cache | 0.0252 s - the engine is deserialised, not rebuilt; both runs print the session's providers as `TensorrtExecutionProvider, CUDAExecutionProvider, CPUExecutionProvider` **[V]** |
| The CUDA parity | the same model and the same 1080p frame on the CUDA EP (`use_tf32=0`) | 0.2259 s and a maximum difference of `1.192e-07` to both TensorRT runs - the two providers agree to float32 rounding **[V]** |
| The repository's tool | `python tools/bench_ep.py test_conv.onnx --provider TensorrtExecutionProvider --provider-option trt_engine_cache_enable=True --provider-option trt_engine_cache_path=... --size 1920x1080 --iterations 20` | TRT median 12.994 ms, p90 15.918 ms, 76.96 fps; the CUDA EP in the same shape 6.747 ms, p90 7.858 ms, 148.21 fps - on this card the TensorRT engine is the *slower* one at 1080p **[V]** |
| The bundle's block | `$OFXPLUGIN_TRT_EP` in `templates/onnx-inference-ofx/src/ModelRunner.cpp` | `TrtCacheDirectory` answers `<model folder>/.trt-cache` (`$OFXPLUGIN_TRT_CACHE` overrides it), `AppendTensorrtProvider` sets `trt_engine_cache_enable`, `trt_engine_cache_path`, `trt_timing_cache_enable` and `trt_max_workspace_size` through `UpdateTensorRTProviderOptions`, and the template's suite passes with the block compiled (`test/test.bat`, `all checks passed`) **[V]** |
| The records | the whole run | [`trt-ep.log`](../evidence/2026-12-05-windows/trt-ep/trt-ep.log), [`trt-ep.json`](../evidence/2026-12-05-windows/trt-ep/trt-ep.json), [`trt-ep-attempts.log`](../evidence/2026-12-05-windows/trt-ep/trt-ep-attempts.log), [`bench-ep.log`](../evidence/2026-12-05-windows/trt-ep/bench-ep.log), [`machine.txt`](../evidence/2026-12-05-windows/trt-ep/machine.txt), the append attempt in [`trt-ep-append.log`](../evidence/2026-12-05-windows/trt-ep/trt-ep-append.log) and the engine cache the run wrote **[V]** |

What it does not prove: the C++ append's **accepted** path never ran.
`.validation/ort-gpu-1.32.0` does carry `onnxruntime_providers_tensorrt.dll`, but
it imports `cublas64_13` (a CUDA-12 host supplies 12), and a template built
against that tree still reports `provider: CUDA (device 0, 1 thread, bundled CUDA,
tf32 off, ...)` with `$OFXPLUGIN_TRT_EP` set and the provider exported beside
`onnxruntime-ofx.dll` - the append does not take, and the reason it gives back is
only printed when the device attempt reaches the CPU, so the cause is not
recorded ([`trt-ep-append.log`](../evidence/2026-12-05-windows/trt-ep/trt-ep-append.log)); the engine cache is proven across two sessions in one
process, not across a driver update or a second machine, and its name carries
`sm86` and the model's graph hash for that reason; `trtexec` is still not
installed (`where.exe trtexec` finds no file), so nothing here builds an engine
ahead of time; the parity frame is fp32 on both sides (`use_tf32=0`), so a TF32
or FP16 comparison is not in this run; and no host application renders with the
provider - the bundle `.validation` holds was built against a runtime without it.
The two fixes this run needed are the row's own lesson: the TensorRT libraries
are a **run-time** dependency of the provider, not a build-time toolkit flag.

## 9. The 2026-12-05 Windows run of the WebGPU plugin execution provider

Row 63's blocker said nothing here could run it. The Python half of that is
right for a different reason than the row gave: the plugin is real and on PyPI
(`onnxruntime-ep-webgpu` 0.6.0, `onnxruntime_ep_webgpu-0.6.0-py3-none-win_amd64.whl`,
18 122 790 bytes, sha256 `00853e24...`), it registers with `OrtApi`'s
`RegisterExecutionProviderLibrary`, and the repository's `.venv` refuses it -
`ORT runtime version "1.23.2" is below the minimum required version "1.24.4"` -
because PyPI's newest `onnxruntime` is 1.23.2 and `ort-nightly` publishes no
Windows wheel. The native half needed no new machine: the 1.32.0 tree the
repository already carries in `.validation/ort-1.32.0` registers it, `OrtApi
version 32` lists five devices, and the repository's `test_conv.onnx` runs on the
RTX 3060 through Dawn:

```
OrtApi version 32 from 1.32.0
provider library: onnxruntime_providers_webgpu.dll

step 1: CreateEnv                                      ok
step 2: RegisterExecutionProviderLibrary(WebGpuExecutionProvider) ok
step 3: GetEpDevices                                   ok
        5 device(s)
        [0] ep=CPUExecutionProvider vendor=Microsoft hw=Intel type=0
        [1] ep=WebGpuExecutionProvider vendor=Microsoft hw=NVIDIA type=1
        [2] ep=WebGpuExecutionProvider vendor=Microsoft hw=NVIDIA type=1
        [3] ep=WebGpuExecutionProvider vendor=Microsoft hw=NVIDIA type=1
        [4] ep=WebGpuExecutionProvider vendor=Microsoft hw=NVIDIA type=1
step 11: SessionGetOutputName                           ok
        input: input, output: output
step 12: Run                                            ok
        output: 12288 values
```

| What | Command | Result |
| --- | --- | --- |
| The package | the PyPI wheel, unpacked beside the probe | `onnxruntime_providers_webgpu.dll` (14 026 040) and `dxcompiler.dll` (17 986 360), with `D3D12/D3D12Core.dll` (5 814 072) and `D3D12/d3d12SDKLayers.dll` (5 680 992) - the preview Agility SDK the row says the Windows package needs **[V]** |
| The host | `tools/ep_register_probe.cpp` built with MSVC 2019 x64 against `.validation/ort-1.32.0`, run as `--ep-name WebGpuExecutionProvider --device WebGpu --preload C:\\Windows\\System32\\vulkan-1.dll --option dawnBackendType=Vulkan` | 14 steps, `Run` returns 12 288 values, exit 0 - the model ran through the WebGPU EP's Dawn **Vulkan** backend on the RTX 3060 **[V]** |
| The loader | the same run without the preload | `Couldn't load Vulkan: DynamicLib.Open: vulkan-1.dll Windows Error: 87`, then `No supported adapters`: Dawn's own open of the system loader fails in this process, and loading it first by absolute path is what the run needed **[V]** |
| The D3D12 backend | `--option dawnBackendType=D3D12`, with and without `dxil.dll`, with the package's `dxcompiler.dll` and with DXC v1.8.2502's | `Info: [AgilitySDK] active: SDK version = 721`, then `CreateSession` fails: `Failed to create a WebGPU compute pipeline: DXC compile failed with error: E_INVALIDARG.` - the machine's own D3D12 path does not build a session **[V]** |
| The shader compiler | the DXC v1.8.2502 release's `dxc.exe`, loading the package's `dxcompiler.dll` (1.8.2502.8) beside it, against `cs_6_6`, `cs_6_8`, `cs_6_9`, `cs_6_10` - the wheel carries no CLI of its own | the first two compile, `cs_6_9` answers `invalid profile` and `cs_6_10` `unable to parse shader model` - the compiler the package ships stops below the preview SDK's profile, which is where the D3D12 failure above sits **[V]** |
| The Python route | `.venv`'s `model_probe.py` and `register_execution_provider_library` | `providers CPUExecutionProvider`, and the registration refused with the version message above; `onnxruntime` on PyPI is 1.23.2 and `ort-nightly` has no Windows wheel **[V]** |
| The records | the whole run | [`webgpu-ep.log`](../evidence/2026-12-05-windows/webgpu-ep/webgpu-ep.log), [`webgpu-ep.json`](../evidence/2026-12-05-windows/webgpu-ep/webgpu-ep.json), [`webgpu-ep-attempts.log`](../evidence/2026-12-05-windows/webgpu-ep/webgpu-ep-attempts.log) and [`machine.txt`](../evidence/2026-12-05-windows/webgpu-ep/machine.txt) **[V]** |

What it does not prove: no host application rendered with it - the session came
from a throwaway probe, so the plug-in that would ship it has no measured path;
the devices are the NVIDIA adapter four times over, so a second vendor's device
(the row's own condition) is still untested; the D3D12 route, which is the row's
stated one on Windows, does not build a session on this machine, so the measured
backend is Vulkan and the D3D12 gap is the compiler's profile ceiling rather
than a confirmed cause; the Python route needs ONNX Runtime 1.24.4 and no wheel on
PyPI provides it; and nothing here measures throughput, so the provider is
proven to run, not to be faster than the CPU path it replaces.

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[M]** measured with the real toolchain, static/PTX or on the GPU
- **[R]** stated by a reference project
- **[S]** verified by reading the OFX source
- **[V]** verified in this repository - the command ran here
