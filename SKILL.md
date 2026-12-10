---
name: ofx-cuda-plugin-development
description: Build, review and debug CUDA-accelerated OpenFX (OFX) plugins for DaVinci Resolve Studio, Nuke, SCRATCH and Natron on Windows and Linux. Use when creating a new OFX plugin, adding a CUDA or GPU render path to an existing one, diagnosing a black frame, mirrored image, shear, seam or host crash, fixing pitch/stride or rowBytes arithmetic, packaging a .ofx bundle (Contents/<arch>, RPATH, exports), putting an ONNX model or TensorRT engine inside a plug-in, or reviewing OFX+CUDA code against the 1.5.1 spec. Entry point routes to references/ for constants, streams, pixels, RoI, colour, host quirks, CMake, packaging, debugging, performance, ONNX, testing and checklists.
---

# OFX + CUDA plugin development

Master reference and agent workflow for CUDA-accelerated OpenFX image effects
that render correctly in DaVinci Resolve Studio, Nuke, SCRATCH and Natron, on
Windows (MSVC + CUDA Toolkit) and Linux (GCC/Clang + CUDA Toolkit).

**Provenance.** **[V]** verified in this repository (compiled, measured or run);
**[I]** inferred from a header or documented behaviour, not demonstrated;
**[B]** external evidence, grade B in `references/host-resolve.md`; the
2026-11-22 Windows runs (CUDA field test and ONNX review) are archived in
[`field-evidence.md`](references/field-evidence.md). Unmarked statements
are design guidance that follows from the model, not measurements. §5 records
what that vocabulary currently covers, including the 2026-11-24 currency check.

Read this file first, then only the companion whose subject the task touches:

This file is the entry point and stays short on purpose. The detail lives in
`references/`, one subject per file, and the table in §2 is the index. Load the
one file the task needs; load two only when the task genuinely spans them.

---

## 1. Ground rules

These are invariants, not style. Each one exists because violating it produces a
failure that is expensive to diagnose: black frames, silent corruption, or a host
crash with no stack trace.

1. **`kOfxImageEffectPropCudaEnabled` decides where the pixels are, not your
   descriptor.** `...CudaRenderSupported` only says what you *can* do; the
   per-render int says where the data actually is this call.
2. **Never dereference `kOfxImagePropData` on the CPU when CUDA is enabled.** It
   is a device pointer then; reading it faults or returns garbage.
3. **Never assume `rowBytes == width * bytesPerPixel`.** Address with the host's
   pitch, widened to a signed 64-bit offset. The pointer is the row at
   `bounds.y1` (the bottom) whatever the sign of the stride: rebase once onto a
   top-down view (`data + (h-1)*rowBytes`, negated stride) instead of scattering
   flips through the code. A **negative** stride is legal for CPU images only;
   `ofxImageEffect.h` excludes CUDA/Metal/OpenCL Buffers, and OpenCL Images have
   no row bytes at all. Handle it where it can occur and do not build a device
   path around it: a CUDA buffer with a negative stride is a host defect, not an
   input to support.
4. **Honour the stream contract exactly.** Host stream present: enqueue on it and
   return without waiting — the spec says the plug-in SHOULD NOT wait for
   completion and SHOULD NOT call `cudaDeviceSynchronize()` at any time. No
   stream: enqueue on your own (or the default) stream and **synchronise that
   stream before returning**, because the host may read the pixels the moment
   `render()` returns. `cudaDeviceSynchronize()` is the wrong tool in both modes:
   it blocks every stream on the device, deadlocks against hosts that submit from
   another thread, and destroys the host's pipelining. It is a SHOULD NOT, not a
   prohibition — if you conclude a case needs it, name the property the host does
   not set, say why a stream sync cannot replace it, and write that down beside
   the call. The gate for this rule is `templates/minimal-cuda-ofx/test/run-tests.bat`
   step `[4/5]`: it builds this template again with
   `OFXPLUGIN_SYNC_HOST_STREAM=ON`, whose render waits on any stream the host
   supplies, and requires the contract probe to fail that build. The twin needs a
   device, so with `CPU_ONLY=1` - which is how `windows.yml` runs the ladder - the
   step prints `skipped: CPU_ONLY=1 (a wait on the stream needs the device)` and
   the refusal is only proven on a machine that has one.
5. **Never destroy, reset or free anything the host owns** — stream, command
   queue, context, or image buffers. You may only free what you allocated.
6. **Never switch devices without restoring the previous one.** RAII immediately
   after `cudaSetDevice`, including on every `throw` path.
7. **Zero-copy means zero *your* copies.** If the host gave device pointers, the
   kernel reads them directly. A `cudaMemcpy` into your own buffer is a bug, not a
   safety measure.
8. **One pixel model, two backends.** CPU and CUDA paths implement the same
   function; divergence is found by a client, not by you.
9. **RAII for every host image.** `clipGetImage`/`fetchImage` return owned
   handles; wrap them in `std::unique_ptr` on the line they are created.
10. **Throw specific OFX codes, never return silently.** `kOfxStatErrUnsupported`,
    `kOfxStatFailed`, `kOfxStatGPURenderFailed` (`1002`),
    `kOfxStatGPUOutOfMemory` (`1001`). A silent `return` is a black frame with no
    diagnostic anywhere.
11. **Nothing runtime-owned in a static with a destructor.** A host may unload and
    reload the module in one process. A function-local `static` whose destructor
    calls into CUDA, a thread pool or an inference runtime runs it at
    `DLL_PROCESS_DETACH` and breaks the **next** load. Allocate such state with
    `new` and never free it (`references/onnx-and-tensorrt.md` §1).
12. **Verify, then claim.** A plug-in that compiles is not a plug-in that renders.
    State exactly which hosts and GPU paths you exercised, in the `[V]`/`[I]`/`[B]`
    vocabulary.
13. **Row 0 of your own buffer is the top.** A plug-in that composes a frame
    itself - a generator, an overlay, a warp, a plate - builds it top-down and
    then writes row `r` at the host's `y2 - 1 - r`; reading an input goes the
    same way round. The host's pointer addresses `bounds.y1`, which is the
    bottom. A copy that maps row `y` to row `y` never notices, which is why a
    filter can be right for years and the same author's generator upside down:
    neither coverage nor colour nor mask checks can see a flip
    (`references/generators.md` §4).
14. **A seed is not a reproducible render.** `<random>` distributions differ
    between MSVC and libstdc++, so the same seed gives different sequences on
    another compiler, and a "random" parameter stops matching what the user
    approved. Write a small integer generator with fixed arithmetic
    (splitmix64 or a hash of `(seed, frame, x, y)`) for anything the render must
    reproduce, and test one frame twice.
15. **Keep the knowledge; split the file, do not delete the sentence.** This skill
    stays small by moving detail into one reference file per subject, never by
    dropping a fact that took a run, a host session or a bug to find. A fact has
    one owner document; every other document links to it instead of repeating it,
    and a change to the owner updates the links in the same pass. When the choice
    is between a shorter page and a lost sentence, keep the sentence and link it.
    How to do it: `references/maintaining-this-skill.md`.

---

## 2. Routing: which file to load

Load **one** row's file, not the set. Every file is self-contained; the paths are
relative to this file.

| Task in front of you | Load | Do not load |
| --- | --- | --- |
| A property string, a depth/support name, "which constant does X" | `references/ofx-api-constants.md` | host quirks, performance |
| A frame with no source clip: a generator, a page, a layout, an optional or mask clip, an upside-down page | `references/generators.md` | pitch arithmetic (that file points at it) |
| Which version is pinned where, which the machine supplies, what a run observed | `references/versions.md` | host quirks, performance |
| Where a fact belongs, how to split a page without losing a sentence, what the docs gate does and does not prove | `references/maintaining-this-skill.md` | the subject documents themselves |
| How fast each runtime is on the same frame, and what the whole suite costs | `references/runtime-comparison.md` | host quirks, colour |
| Plugin/instance/render lifecycle, what may block, thread safety | `references/ofx-lifecycle-and-threads.md` | colour, packaging |
| The stream contract, `cudaDeviceSynchronize`, zero-copy, who owns a GPU object | `references/cuda-streams-and-memory.md` | pitch arithmetic |
| An OpenCL context the plug-in owns: platform/device choice, the gate table, which buffer demotes to the CPU, the program cache | `references/opencl-backend.md` | kernel syntax; the host's queue contract is in `host-detection-and-acceptance.md` |
| What to build next, and how an outside project or an agent platform changes the plan | `references/improvement-backlog.md` -> `references/competitive-analysis.md` -> `references/ai-plugin-factory.md` | rows that need hardware or a commercial seat |
| Whether Resolve can be driven headlessly, and what its scripting API does not expose | `references/resolve-automation.md` | §14 was measured on a Studio seat (2026-11-25); §15 maps the API, its version gates and its gaps |
| `rowBytes`, stride, padded rows, depth matrix, drawing into the frame | `references/pixel-formats-and-pitch.md` | RoD/RoI |
| RoD, RoI, tiles, `kOfxImageEffectPropNoSpatialAwareness`, render hints | `references/roi-tiling-and-render-hints.md` | colour |
| Colour management, premultiplication, where alpha lands | `references/colour-and-alpha.md` | constants |
| Resolve: pages, GPU switch, crashing-plug-in blacklisting, Free vs Studio | `references/host-resolve.md` | Nuke/SCRATCH/Natron |
| Nuke, SCRATCH, Natron: no GPU buffer path, eager RoD, headless renderer | `references/host-nuke-scratch-natron.md` | Resolve |
| Capability probing instead of host sniffing; the host acceptance run | `references/host-detection-and-acceptance.md` | per-host tables |
| CMake, link flags, `-fPIC`, visibility, the artifact contract, toolchain | `references/cmake-and-linking.md` | packaging |
| Bundle layout, `Contents/<arch>`, RPATH, licence texts, install | `references/packaging-and-install.md` | CMake internals |
| A symptom: black frame, crash, seam, mirror, slow render | `references/debugging-and-symptoms.md` | the design docs |
| "Is this fast enough", the cost model, measured numbers | `references/performance-model.md` | kernel syntax |
| ONNX Runtime or TensorRT inside the plug-in: exact API names, tensors | `references/onnx-and-tensorrt.md` | which architecture |
| Whether to use a model at all, per-language runtimes, CUDA worth it | `references/ai-architectures-and-runtimes.md` | ORT calls |
| "I need to do X" as a task list, with the proving file in this repo | `references/pattern-index.md` | reading plan |
| Testing to ship: layers L0-L10, goldens, sanitizers, CI, what runs here | `references/testing-layers.md` | host behaviour |
| What was verified, by which command, and what was not | `references/verification-status.md` | design guidance |
| A new ONNX Runtime version: what its header and provider must have, what changed when | `references/onnx-and-tensorrt.md` §7, `tools/check-runtime.py` | model choice |
| Improvements that are known, worth doing and not done, with their owner, and the field reports from projects that used the skill | `references/improvement-backlog.md` | reading order |
| The archived Windows GPU runs behind every external claim | `references/field-evidence.md` | current guidance |
| What other shipped plug-ins did, and the seven-step reading plan | `references/reference-projects.md` | this repo's own code |
| Pre-flight review, sign-off, the questions with their settling sentence | `references/checklists.md` | tutorials |
| Run it: artifact + contract with no host, then a headless host render | `testkit/README.md` | prose |
| Copy a working scaffold | `templates/minimal-ofx/` (CPU), `templates/minimal-cuda-ofx/` (CUDA + fallback), `templates/minimal-opencl-ofx/` (the host's OpenCL queue + fallback),
`templates/minimal-vulkan-ofx/` (Vulkan compute the plug-in owns + fallback), `templates/onnx-inference-ofx/` (model per frame) | the docs |

Two rules for this table. If the task is "make it work at all", it is §3 below,
not a reference file. If two rows seem to apply, the narrower one is the one to
load first; the other is usually a consequence.

---

## 3. Generation workflow

Each phase ends in a buildable state.

### Phase 0 — Decide the contract

Write down, before code:

- Plugin identifier: reverse-DNS plus name (`com.company.effectname`).
- Context: `filter` (`eContextFilter`) and/or `general`. A plug-in that invents
  the frame is `generator` (`eContextGenerator`): it declares the source clip
  optional, answers `getRegionOfDefinition` from `getProjectSize()` and returns
  `false` from every `isIdentity` (`references/generators.md` §1-§3).
- Pixel formats: start with `eBitDepthFloat` + `ePixelComponentRGBA`.
- Spatial: does output(x,y) depend only on input(x,y)? This decides
  `kOfxImageEffectPropNoSpatialAwareness`
  (`references/roi-tiling-and-render-hints.md` §2).
- Temporal: needs frames other than `time`?
- `isIdentity`: expressible? It is the cheapest optimisation you have.
- Declarations from OFX 1.5.1 that apply: CPU fallback
  (`kOfxImageEffectPropCPURenderSupported`), thumbnail behaviour
  (`kOfxImageEffectPropThumbnailRender`), colour management
  (`kOfxImageEffectPropColourManagementStyle`,
  `references/colour-and-alpha.md`).

If the effect needs neighbouring pixels, read
`references/roi-tiling-and-render-hints.md` §2 before writing the kernel: the
answer changes the architecture, not just the code.

### Phase 1 — Scaffold

Ask the machine before choosing, not after the build fails:

```bash
python3 tools/probe-env.py          # what it has; --json for the contract
```

It reports the compilers, every CUDA toolkit that actually has an `nvcc`, the
device, whether Resolve is installed and (with `--connect`) whether that Resolve
is Studio, plus the ONNX Runtime tree - and then names, per repository suite,
whether this machine can run it and which capability is missing. A template whose
capability is absent is not a template to start from; the table below is what the
probe is choosing between.

| Effect | Start from | Why that one |
| --- | --- | --- |
| CPU-only pixel maths | `templates/minimal-ofx/` | smallest host-loadable module; no CUDA, no model |
| A generator, with no source clip to copy | `templates/minimal-generator-ofx/` | generator context, optional source clip, RoD from the project, top-down row mapping with a golden that fails on a flip, and a canvas-size parameter pair |
| CUDA path with CPU fallback | `templates/minimal-cuda-ofx/` | stream contract, pitch arithmetic and `DeviceGuard` already correct |
| OpenCL path, host queue or its own device | `templates/minimal-opencl-ofx/` | `cl_mem`/image2d lifetime, queue ordering and the no-device fallback are written; the host's queue is the fast path when `opencl=1`, and with `opencl=0` (a CUDA-mode host) the plug-in opens its own context and queue, copies in and out, and loads its kernel from `%TEMP%\ofxplugin-opencl-cache`; `opencl-backend.md` has the gate table and the refusals |
| Vulkan compute with no host property | `templates/minimal-vulkan-ofx/` | own instance, device and queue; host-visible and device-local staging paths with their barriers; the unload-safe device lifetime is written; the path is six gates in `src/VulkanMode.h`, `OFXPLUGIN_VULKAN_MODE=cpu|gpu|vulkan` forces one (`vulkan` is `gpu`'s synonym), and the policy is tested without a device; `vulkan-compute.md` says when a GPU round trip is the wrong tool |
| ONNX model per frame | `templates/onnx-inference-ofx/` | session, packing, tiling, goldens; CUDA EP first, CPU fallback (`references/onnx-and-tensorrt.md` §4) |
| Model whose output is not an image | `templates/onnx-inference-ofx/` for session and packaging only | `ModelRunner` requires out shape == in shape; the head decoder is yours |

The same choice, with what each template is *not* for and what it costs, is in
README's "What each template is for"; this table is the short form.

When generating a new plugin, emit it from a spec instead of copying a template
and renaming it by hand:

```bash
python3 tools/new-template.py --spec tools/template-specs/saturate-ofx.json --out plugins/<youreffect>
python3 tools/new-template.py --verify tools/template-specs/saturate-ofx.json
```

The generator substitutes the bundle name, the plug-in identifier, the label and
the `describe()` text into the parent's committed bytes, and refuses to emit any
file that still names the parent. Copy `tools/template-specs/saturate-ofx.json`,
change `slug`, `target`, `display_name`, `identifier` and `description`, and point
`parent` at the template whose structure you want - `templates/minimal-cuda-ofx/`
for the CUDA layer split and the stream, pitch and device code,
`templates/onnx-inference-ofx/` for everything a model adds. `--check-spec`
regenerates the reference template and compares it with the committed bytes;
`--verify` builds the emitted template, runs its parent's ladder, and fails when
the artifact's dynamic imports name a CUDA, OpenCL or Vulkan library - so a
CPU-only template refuses a GPU dependency instead of asking for one in a
sentence. Then write the pixel work in `Plugin.cpp`.

### Phase 2 — Describe

`describe()` sets what the plugin can do; `describeInContext()` defines clips and
params. Keep them separate; fetch no image and read no param value in either.

Mandatory in `describe()`: supported contexts, bit depths, tiling and
multi-resolution flags, thread safety, GPU capability flags, and any 1.5.1
declaration from Phase 0. Mandatory in `describeInContext()`: the source clip
(`kOfxImageEffectSimpleSourceClipName`) and output clip
(`kOfxImageEffectOutputClipName`), each with
`addSupportedComponent(OFX::ePixelComponentRGBA)`.

### Phase 3 — Params

Every param needs `setLabels`, `setScriptName`, `setHint`, `setDefault`, and a
sensible range. `setDoubleType(OFX::eDoubleTypeScale)` makes a slider instead of a
number box. Group related params with `defineGroupParam` + `setParent`, and add
every param to a page with `page->addChild`.

`setRange` is the clamp; `setDisplayRange` is the slider. A grade that cannot
exceed 1.0 is a bug.

**OFX has no file parameter.** A font, a LUT, a model or an asset path arrives as
a `StringParam` with a bundled fallback, never as a file chooser the host owns.
`StringParamDescriptor::setFilePathExists` is a hint to the host's chooser only;
it does not make the value a file, and a host may ignore it. Resolve the path
against the module's own directory before the parameter's value, and say in the
hint which one wins (`references/packaging-and-install.md` §2).

### Phase 4 — Host wrapper

```cpp
std::unique_ptr<OFX::Image> dst(_dstClip->fetchImage(args.time));  // owned
std::unique_ptr<OFX::Image> src(_srcClip->fetchImage(args.time));  // owned

processor.setDstImg(dst.get());      // borrowed
processor.setSrcImg(src.get());      // borrowed
processor.setGPURenderArgs(args);    // selects CUDA / CPU inside ImageProcessor
processor.setRenderWindow(args.renderWindow);
processor.process();
```

`setGPURenderArgs` is what makes `OFX::ImageProcessor` call `processImagesCuda()`
instead of `multiThreadProcessImages()`. Omitting it means the CUDA path never
runs and nobody notices, because the CPU path still produces a correct image.

### Phase 5 — Kernel

- Boundary check against the **image bounds**, not the render window.
- Pitch in bytes, signed 64-bit, applied through `char*` arithmetic.
- Base pointers already offset to the render window (host-side).
- `__restrict__` on both pointers; no atomics; no shared memory unless measured.
- `dim3(16,16)` to start; grid rounded up.
- `cudaGetLastError()` checked immediately after the launch.
- No `cudaDeviceSynchronize()` in the kernel; the host wrapper synchronises the
  stream it used (rule 4).

### Phase 6 — Build

Linux: `./build.sh` → `build/bundle/<Name>.ofx.bundle/Contents/Linux-x86-64/<Name>.ofx`
Windows: `.\build.bat` → `build\bundle\<Name>.ofx.bundle\Contents\Win64\<Name>.ofx`

Verify the artifact, not the intent:

```bash
find build/bundle -name '*.ofx' -type f
nm -D --defined-only <bundle>/Contents/Linux-x86-64/<Name>.ofx | grep ' T '
```

The requirement is **two exported entry-point names**, `OfxGetNumberOfPlugins`
and `OfxGetPlugin` - plus `OfxSetHost`, which is legal and optional and which
`references/cmake-and-linking.md` §3.6 describes; the templates here do not
define it, so two is what they export, and an artifact check accepts a third
only when it is `OfxSetHost` (any other third fails it). Total dynamic-symbol count depends on
the build: `-fvisibility=hidden` alone still exports five weak `std::` helpers
(measured: 7 symbols **[V]**); the version script in
`templates/minimal-ofx/exports.map` removes those too, to 2. A count of 5 `T`
means `CUDA_VISIBILITY_PRESET` is missing (`references/cmake-and-linking.md` §3.5).

The build scripts have three rules of their own, because a script that reports
success without checking the artifact is not a passing build: name the artifact
path in **one** variable at the top (bundle name, target name and output
directory all derive from it); call `%SystemRoot%\System32indstr.exe` by full
path, because Git-for-Windows' `find` shadows `cmd`'s and walks the whole disk;
and `exit /b 1` when the artifact check fails
(`references/cmake-and-linking.md` §6).

Then prove the fallback still builds where no toolkit exists:

```bash
templates/minimal-cuda-ofx/test/run-cpu-only.bat
```

It asks for the CUDA path with `CMAKE_CUDA_COMPILER=NOTFOUND`, so a configure
that finds a compiler is not the one under test. It fails on a `.cu` file in the
build graph, a CUDA import or launcher symbol, or a Device label other than
`CPU_ONLY`, then renders one CPU frame. `windows.yml` runs it before the toolkit
is installed.

### Phase 7 — Install and smoke test

Copy the bundle into the host's plugin directory (`references/packaging-and-install.md`
§1), start the host, then:

1. Does the plugin appear under the expected group?
2. Apply it: does the image change as expected?
3. Set the neutral value: does `isIdentity` short-circuit the render?
4. Switch the host's GPU mode (CUDA ↔ CPU/OpenCL) and repeat.
5. Render to file, not just to the viewer — many bugs only appear in the render
   path.

### Phase 8 — Debug and profile

`references/debugging-and-symptoms.md` §1. The host-visible channel is
`setPersistentMessage`, not `printf` and not
`OFX::Log::print` (which writes a file only in a `DEBUG` build).

For what a render actually did, set `MCOFX_RENDER_LOG` and read one record per
render: path, window, `passes`, `srcCopied`, `dstCopied`, `uploaded`, `tiles`,
`overlap`, `allocs`. `templates/minimal-cuda-ofx` writes it, and
`testkit/contract_main.cpp` compares the last record with the frame it asked for;
`--selftest-render-log` covers the parser, and a plug-in that declares no record
is skipped by name.

---

## 4. Mandatory git workflow

**If the project is a repository.** A directory that is not one has nowhere to
commit or push, and the phases above still end in a buildable state - do not
`git init` a user's folder to satisfy this section.

Commit and push continuously — after a new file compiles, a working build, a
behaviour fix, a doc milestone:

```bash
git add <only the files in this change>
git commit -m "<type>(<scope>): <imperative summary>"
git push
```

One logical change per commit (if the subject needs "and", split it); never a
broken build on `main`; never build output or machine paths; write the body for
the next reader ("use rowBytes so padded thumbnails do not shear", not "fix
stride"); verify before pushing, not after. Types: `feat`, `fix`, `build`, `docs`,
`refactor`, `perf`, `test`, `chore`; scopes: `template`, `kernel`, `cmake`,
`skill`, `hosts`.

---

## 5. Verification status of this skill

The full ledger - what is **V**erified, by which command, and what is not - is
`references/verification-status.md`. The short version, so it is not skipped:

- Compiled and run here: the six templates, the contract harness and its
  negative controls, the GPU kernel harness on an RTX 3060 (bit-exact),
  `compute-sanitizer` clean, and the CPU-only configure gate that hides the CUDA
  compiler.
- Rendered by real hosts: `NatronRenderer` and Resolve Studio 21.2 in CPU, CUDA,
  host-stream, OpenCL-mode and inference sessions, and `openfx-runner` through a
  third host's Filter path - padded rows, a window smaller than the frame and a
  CUDA render with no host stream included. `references/verification-matrix.tsv`
  is the per-run record.
- The template ladders, the tools' self-tests and the docs gate run in
  `.github/workflows/`, so a change that breaks the pattern fails there too.
- Not verified: Nuke and SCRATCH; a CUDA execution provider's arithmetic at a
  host's frame; OpenCL through a host's queue; Linux; a second GPU, multi-GPU and
  MIG; a tiled host; a colour-managed session.

State which of those you exercised whenever you report a result.
