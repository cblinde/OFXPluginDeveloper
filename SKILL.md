---
name: ofx-cuda-plugin-development
description: Build, review and debug CUDA-accelerated OpenFX (OFX) plugins for DaVinci Resolve Studio, Nuke, SCRATCH and Natron on Windows and Linux. Use when creating a new OFX plugin, adding a CUDA or GPU render path to an existing one, diagnosing a black frame, mirrored image, shear, seam or host crash, fixing pitch/stride or rowBytes arithmetic, packaging a .ofx bundle (Contents/<arch>, RPATH, exports), putting an ONNX model or TensorRT engine inside a plug-in, or reviewing OFX+CUDA code against the 1.5.1 spec. Entry point routes to references/ for constants, streams, pixels, RoI, colour, host quirks, CMake, packaging, debugging, performance, ONNX, testing and checklists.
---

# OpenFX image effects, from bundle to host render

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
| A first plug-in as a person: quick start, a failing step, or what to run next | `docs/quickstart.md`, `docs/troubleshooting.md`, `docs/examples.md` | the design and roadmap docs until the first build passes |
| Why the entry path is shaped this way, and the first-time friction behind it | `references/usability-audit.md` | the architecture design |
| What to build next: phases, priorities, dependencies and acceptance criteria | `references/strategic-roadmap.md` | the detailed interfaces |
| The autonomous pipeline's components, data flow, interfaces and security boundaries | `references/autonomous-plugin-engineering.md` | the current factory gates |
| How the factory can grow without breaking existing specs, templates or evidence | `references/factory-evolution.md` | the validation layer table |
| What each validation layer proves and what it does not | `references/autonomous-validation.md` | how to implement a gate |
| A property string, a depth/support name, "which constant does X" | `references/ofx-api-constants.md` | host quirks, performance |
| Building a plug-in end to end, phase 0 to phase 8, and what each phase ends in | `references/build-workflow.md` | host quirks until a phase names one |
| A frame with no source clip: a generator, a page, a layout, an optional or mask clip, an upside-down page | `references/generators.md`, and `templates/minimal-generator-ofx/` as the worked example | pitch arithmetic (that file points at it) |
| Which version is pinned where, which the machine supplies, what a run observed | `references/versions.md` | host quirks, performance |
| Where a fact belongs, how to split a page without losing a sentence, what the docs gate does and does not prove | `references/maintaining-this-skill.md` | the subject documents themselves |
| What a full run prints, per platform: the routes, the counts and the tools on their own | `references/test-runs-and-tools.md` | how a layer is chosen |
| The ONNX inference template: its files, adapting it to a model, the halo, the provider, the overlay | `references/onnx-template.md` | the runtime facts, which stay in `references/onnx-and-tensorrt.md` |
| The Resolve prototypes, and the fact that none of them has been run | `references/resolve-prototypes.md` | the automation that did run |
| Toolchain failures: OpenCL and Vulkan without an SDK, nvcc, cudart, Windows and Linux specifics, MSVC traps | `references/toolchain-failures.md` | the target and link rules |
| How fast each runtime is on the same frame, and what the whole suite costs | `references/runtime-comparison.md` | host quirks, colour |
| Plugin/instance/render lifecycle, what may block, thread safety | `references/ofx-lifecycle-and-threads.md` | colour, packaging |
| A slow render: progress bar, Cancel, host abort, a frame that looks frozen | `references/progress-and-abort.md` | lifecycle detail unless the question is who owns the thread |
| The stream contract, `cudaDeviceSynchronize`, zero-copy, who owns a GPU object | `references/cuda-streams-and-memory.md` | pitch arithmetic |
| An OpenCL context the plug-in owns: platform/device choice, the gate table, which buffer demotes to the CPU, the program cache | `references/opencl-backend.md` | kernel syntax; the host's queue contract is in `host-detection-and-acceptance.md` |
| What to build next, what is known and not done with its owner, and how an outside project or an agent platform changes the plan | `references/improvement-backlog.md` -> `references/competitive-analysis.md` -> `references/ai-plugin-factory.md` | rows that need hardware or a commercial seat |
| Whether Resolve can be driven headlessly, what its scripting API does not expose, and the Fusion-page MCP recipe | `references/resolve-automation.md` | §14 was measured on a Studio seat (2026-11-25); §15 maps the API, its version gates and its gaps; §17 is the working Fusion-page add/wire/parameter/export recipe (2026-12-20) |
| A viewer overlay (`OverlayInteractV1`): draw, hit-test, drag, pixel scale, keyframe traps | `references/viewer-overlays.md` | the drawn-in-frame overlay, which is pixel work in `references/onnx-template.md` §1 |
| `rowBytes`, stride, padded rows, depth matrix, drawing into the frame | `references/pixel-formats-and-pitch.md` | RoD/RoI |
| RoD, RoI, tiles, `kOfxImageEffectPropNoSpatialAwareness`, render hints | `references/roi-tiling-and-render-hints.md` | colour |
| Colour management, premultiplication, where alpha lands | `references/colour-and-alpha.md` | constants |
| Resolve: pages, GPU switch, crashing-plug-in blacklisting, Free vs Studio | `references/host-resolve.md` | Nuke/SCRATCH/Natron |
| Nuke, SCRATCH, Natron: no GPU buffer path, eager RoD, headless renderer | `references/host-nuke-scratch-natron.md` | Resolve |
| Capability probing instead of host sniffing; the host acceptance run | `references/host-detection-and-acceptance.md` | per-host tables |
| CMake, link flags, `-fPIC`, visibility, the artifact contract, toolchain | `references/cmake-and-linking.md` | packaging |
| Bundle layout, `Contents/<arch>`, install, uninstall, the did-it-load check | `references/packaging-and-install.md` | CMake internals |
| The standards a bundle is built to: the layout, what ships beside the module, finding a bundled file at run time, the packaging build in CI | `references/packaging-standards.md` | the installer |
| A temporal effect - a blur, a retime, a denoise - that reads frames other than `time`, and what a host does when asked | `references/temporal-effects.md` | the symptom tables unless the render is already wrong |
| A symptom: black frame, crash, seam, mirror, slow render | `references/debugging-and-symptoms.md` | the design docs |
| What may cross the entry point, what may be freed, which strides and clips to refuse - the rules that keep the host process alive | `references/hardening-and-crash-safety.md` | the symptom tables until one names a file |
| "Is this fast enough", the cost model, measured numbers | `references/performance-model.md` | kernel syntax |
| ONNX Runtime or TensorRT inside the plug-in: exact API names, tensors, and what a new runtime version's header and provider must have | `references/onnx-and-tensorrt.md` (§7 for a version bump), `tools/check-runtime.py` | which architecture |
| Whether to use a model at all, per-language runtimes, CUDA worth it | `references/ai-architectures-and-runtimes.md` | ORT calls |
| "I need to do X" as a task list, with the proving file in this repo | `references/pattern-index.md` | reading plan |
| Testing to ship: layers L0-L10, goldens, sanitizers, CI, what runs here | `references/testing-layers.md` | host behaviour |
| What was verified, by which command, and what was not | `references/verification-status.md` | design guidance |
| The archived Windows GPU runs behind every external claim | `references/field-evidence.md` | current guidance |
| What other shipped plug-ins did, and the seven-step reading plan | `references/reference-projects.md` | this repo's own code |
| Pre-flight review, sign-off, the questions with their settling sentence | `references/checklists.md` | tutorials |
| Run it: artifact + contract with no host, then a headless host render | `testkit/README.md` | prose |
| Vulkan compute the plug-in owns: its own device, its pipeline, barriers, the validation layer | `references/vulkan-compute.md`, and `templates/minimal-vulkan-ofx/` | host behaviour |
| Copy a working scaffold | `templates/minimal-ofx/` (CPU), `templates/minimal-transform-ofx/` (whole-pixel pan and clamped coordinate map), `templates/minimal-composite-ofx/` (constant-colour blend over the source), `templates/minimal-overlay-ofx/` (pointwise crosshair overlay), `templates/minimal-cuda-ofx/` (CUDA + fallback), `templates/minimal-opencl-ofx/` (the host's OpenCL queue + fallback),
`templates/minimal-vulkan-ofx/` (Vulkan compute the plug-in owns + fallback), `templates/onnx-inference-ofx/` (model per frame), `templates/minimal-generator-ofx/` (generator with no source clip) | the docs |

Two rules for this table. If the task is "make it work at all", it is §3 below,
not a reference file. If two rows seem to apply, the narrower one is the one to
load first; the other is usually a consequence.

For a person rather than an agent, start at [`docs/quickstart.md`](docs/quickstart.md);
the command-line entry point over the existing tools is `python3 tools/ofx.py --help`.
The machine-readable template list is `templates/manifest.json` (checked by
`tools/check-docs.py`), and `python3 tools/spec-builder.py --help` turns an
effect description into a factory specification with blocking open questions.

---

## 3. Generation workflow

The phases now live in
[`references/build-workflow.md`](references/build-workflow.md), moved there
unchanged on 2026-12-10: Phase 0 decide the contract, 1 scaffold, 2 describe,
3 params, 4 host wrapper, 5 kernel, 6 build, 7 install and smoke test, 8 debug
and profile. Read that file before you write code; this page stays the router.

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

- Compiled and run here: the nine templates, the contract harness and its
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
