# OFXPluginDeveloper

A complete engineering reference and starting template for **CUDA-accelerated
OpenFX (OFX) plugins** — the effect plugin format used by DaVinci Resolve Studio,
Nuke, Assimilate SCRATCH and Natron. It is also packaged as an agent skill:
`SKILL.md` carries the frontmatter, ground rules and routing table an AI coding
agent loads first, `AGENTS.md` is the shorter router, and `references/` is what
they route to.

## What this is

**OFXPluginDeveloper is an AI-assisted engineering toolkit for creating and
validating OpenFX plug-ins.** It gives a developer or an AI agent a working
template, a build and test harness that inspects what it produced, and the
reference facts that decide whether an effect renders correctly in a host.

**Who should use it:** developers writing, porting, reviewing or debugging
OpenFX plug-ins on Windows or Linux, primarily for DaVinci Resolve Studio, and
secondarily for Nuke, SCRATCH and Natron. AI coding agents are a first-class
user through `SKILL.md` and `AGENTS.md`.

**The problem it solves:** OpenFX is easy to start and hard to get right. The
choices that decide whether a frame is correct - where the pixels live, the row
stride, whether the host owns the GPU queue, how alpha is premultiplied - are
documented across a specification and several host applications. A mistake shows
up as a black frame, a sheared image or a host crash with no stack trace.

**Why not a generic AI coding agent:** a generic agent can write C++ against the
OpenFX API, but it does not bring the verified stream contract, pitch rules,
host behaviour table, bundle checks, golden comparison and evidence labels that
this repository maintains. Here every claim carries a label and a command.

**Workflow at a glance:**

```text
choose a template (or describe the effect)
  -> emit a plug-in (tools/ofx.py init / tools/new-template.py)
  -> build (build.sh or build.bat)
  -> test (template tests or ./run-tests.sh)
  -> validate the bundle (tools/ofx.py validate)
  -> install and test in a host
  -> report what ran and what did not
```

### Capability and maturity

Labels: **[V]** verified in this repository, **[I]** inferred, **[B]** external
evidence, **[U]** not verified. This table is a summary; the linked document is
the owner of each claim.

| Capability | State | Owner |
| --- | --- | --- |
| Nine buildable OFX templates (CPU filter, generator, transform, compositing, overlay, CUDA, OpenCL, Vulkan, ONNX inference) | Implemented and tested in CI for the build and device-free suites **[V]**; transform, composite and overlay templates ran on Windows here, their Linux CI run is added and not yet run | `templates/`, [test-runs-and-tools.md](references/test-runs-and-tools.md) |
| Fake-host contract, artifact checks, parity and golden checks | Implemented and tested **[V]**; real-host behaviour is a separate layer | [testing-layers.md](references/testing-layers.md), [verification-matrix.tsv](references/verification-matrix.tsv) |
| Host execution: Resolve Studio 21.2 and NatronRenderer | Implemented and tested for the runs in the matrix **[V]**; other host versions, formats and GPUs **[U]** | [verification-status.md](references/verification-status.md) |
| Machine capability probe and template generator | Implemented and self-tested **[V]** | `tools/probe-env.py`, `tools/new-template.py` |
| One entry command for common tasks (`ofx.py`) | Implemented and smoke-tested on Windows for `doctor`, `examples`, `init`, `build`, `test`, `validate`, `report`, `diagnose` **[V]** | `tools/ofx.py`, [quickstart](docs/quickstart.md) |
| Template catalogue (`templates/manifest.json`) | Implemented; checked by `tools/check-docs.py` against the tree **[V]** | `templates/manifest.json`, `tools/check-docs.py` |
| Specification builder and decision record (`spec-builder.py`) | Deterministic keyword-to-spec pass asks for missing formats, budget and spatial choices and is self-tested **[V]**; a full language-model intake and dialogue remain **planned** **[U]** | `tools/spec-builder.py`, [autonomous-plugin-engineering.md](references/autonomous-plugin-engineering.md) |
| Factory runner with ten gates and held-out answer store | Implemented and self-tested **[V]**; host gate stops at `host: NOT RUN` | [ai-plugin-factory.md](references/ai-plugin-factory.md) |
| Nightly GPU device job | Workflow and spend policy written; first scheduled run waits on the owner steps **[I]** | `.github/workflows/gpu-nightly.yml`, backlog row 73 |
| Autonomous specification, host adapter, diagnosis and repair pipeline | Specification builder, keyword diagnosis and bounded repair loop exist **[V]**; the Resolve adapter is offline-tested only, with no host run **[U]** | [strategic-roadmap.md](references/strategic-roadmap.md), [autonomous-plugin-engineering.md](references/autonomous-plugin-engineering.md) |
| Visual metric suite | MAE, RMSE, PSNR, SSIM, per-channel, alpha, boundary, alignment and temporal metrics implemented with selftests **[V]**; host-rendered frames remain **planned** **[U]** | [testing-layers.md](references/testing-layers.md), `tools/check-fixtures.py` |
| Performance report | `tools/performance-report.py` builds a cold/warm and scaling report from measured logs **[V]**; CUDA stream and ONNX CUDA transfer/synchronisation stages are measured separately **[V]**; CPU, OpenCL and Vulkan stages remain unmeasured **[U]** | [test-runs-and-tools.md](references/test-runs-and-tools.md), [runtime-comparison.md](references/runtime-comparison.md) |
| Sandbox boundary | Worktree scratch under `.validation/`, tree-change guard, timeout/memory limits, honest boundary state in `report.json` (environment declaration marked unverified) and refusal of direct privileged launchers **[V]**; not an OS or container boundary **[U]** | `tools/sandbox-run.py`, [autonomous-plugin-engineering.md](references/autonomous-plugin-engineering.md) |
| Additional hosts (Nuke, SCRATCH) | No row in the host verification matrix; documented from references, not from a run here | [host-nuke-scratch-natron.md](references/host-nuke-scratch-natron.md) |

## Quick start

A first successful CPU-only build from a clean clone:

```bash
git clone https://github.com/cblinde/OFXPluginDeveloper.git
cd OFXPluginDeveloper
python tools/probe-env.py
cd templates/minimal-ofx
./build.sh && ./test/run-tests.sh
```

On Windows PowerShell or cmd, the last two commands are `build.bat Release` and
`test\run-tests.bat Release` (from `templates\minimal-ofx`). The complete path,
with prerequisites, expected output, what each stage proves, installing into a
host and next steps, is [`docs/quickstart.md`](docs/quickstart.md).

### Supported environments and prerequisites

| | Linux | Windows |
| --- | --- | --- |
| Build and device-free test, CPU template | GCC or Clang, CMake 3.21+ | MSVC 2022 with C++ workload, CMake 3.21+ |
| CUDA template | CUDA Toolkit with `nvcc`, a device for the GPU path | same |
| Optional extras | Vulkan SDK for the Vulkan template; `ONNXRUNTIME_ROOT` for the inference template | same |
| Host application | not needed to build or test; needed for a host render | same |

The full requirement table is under [Requirements](#requirements); the quick
start lists the minimal set for the CPU example.

### First plug-in, examples and testing

- **First plug-in:** [`docs/quickstart.md`](docs/quickstart.md) builds the CPU
  filter, then makes your own with `python tools/ofx.py init my-effect`.
- **Examples:** [`docs/examples.md`](docs/examples.md) names one runnable
  example per template, its command, expected output, limits and verification
  status; `python tools/ofx.py examples` lists them, and
  [`docs/gallery.md`](docs/gallery.md) indexes runnable commands with evidence.
- **Testing:** all layers and what each proves are in
  [testing-layers.md](references/testing-layers.md); commands and counts are in
  [test-runs-and-tools.md](references/test-runs-and-tools.md); host runs are in
  [verification-matrix.tsv](references/verification-matrix.tsv).
- **Troubleshooting:** [`docs/troubleshooting.md`](docs/troubleshooting.md)
  maps each common failure to a cause, diagnostic, action, command and owner.

### AI-agent integration and documentation

- `SKILL.md` is the agent entry point (front matter, ground rules, routing
  table); `AGENTS.md` is the shorter router; `llms.txt` is the generated index.
- Planning documents: [strategic-roadmap.md](references/strategic-roadmap.md),
  [autonomous-plugin-engineering.md](references/autonomous-plugin-engineering.md),
  [factory-evolution.md](references/factory-evolution.md),
  [autonomous-validation.md](references/autonomous-validation.md),
  [usability-audit.md](references/usability-audit.md) and the open rows in
  [improvement-backlog.md](references/improvement-backlog.md).
- Contributing: keep the docs gate green (`python tools/check-docs.py`), keep
  one owner per fact, record evidence for every claim, do not commit build
  output, and declare the licence on source files. Details in
  [maintaining-this-skill.md](references/maintaining-this-skill.md) and the
  [checklists](references/checklists.md).

## Purpose

OpenFX is easy to start and hard to get right. The API is small, but the parts
that decide whether a plugin renders correctly — where the pixels actually live,
what the scanline stride is, whether you may block the host's GPU queue, whether
the host even enabled the GPU path for this frame — are spread across a
specification, four host applications, and a handful of scattered open-source
plugins. Getting one of them wrong produces a black frame or a host crash with no
stack trace, in a process you cannot attach a debugger to easily.

This repository exists so that work is done once:

- **`SKILL.md`** encodes the rules and a repeatable generation workflow, so a new
  plugin starts from a known-good architecture instead of a blank file.
- **`templates/minimal-cuda-ofx/`** is a complete, compiling plugin with a
  zero-copy CUDA path *and* a CPU fallback, correct bundle packaging, and a build
  that proves what it produced.
- **The reference documents** cover the parts you only learn from a bug
  report: the GPU/stream contract, pitch arithmetic, RoD/RoI, colour and alpha,
  and per-host differences graded by evidence quality.

**Who it is for:** an engineer (or an AI agent) about to write, port, review or
debug a GPU-accelerated OFX plugin, on Linux or Windows, primarily targeting
DaVinci Resolve Studio.

**What it is not:** not a plugin *collection*, not a wrapper library, and not a
substitute for testing in a real host. Two hosts have run it: `NatronRenderer`,
headless, and DaVinci Resolve Studio 21.2 through `tests/resolve/`, whose frames
are the source to the byte at the default gain and twice the source at
`-DREFERENCE_GAIN_DEFAULT=2.0` (`mae 0.0` over 8,294,400 bytes in both runs). Each run, its date and its committed
report are a row in
[`references/verification-matrix.tsv`](references/verification-matrix.tsv).
Nuke and SCRATCH have run nothing. See
[What has actually been verified](#what-has-actually-been-verified).

**How it improves:** the rules here come from plug-ins built with it. A project
that ships a plug-in writes a report - what worked, what cost time, replacement
text - and the report stays unchanged under `evidence/<date>-feedback/`. Four
projects have done it: two reports of 2026-11-30
([`skill-feedback-lama.txt`](evidence/2026-11-30-feedback/skill-feedback-lama.txt),
[`skill-feedback-sam3.txt`](evidence/2026-11-30-feedback/skill-feedback-sam3.txt))
and two of 2026-12-10
([`SKILL_FEEDBACK.md`](evidence/2026-12-10-feedback/SKILL_FEEDBACK.md),
[`skill-feedback-wordmosaic.md`](evidence/2026-12-10-feedback/skill-feedback-wordmosaic.md)).
[`references/improvement-backlog.md`](references/improvement-backlog.md) §1 says
what each report changed, what the tree already covered, and what became a row. A
report describes another project, not this tree, so nothing is copied in until
it is checked here.

## Where everything lives

| Path | What it is |
| --- | --- |
| `SKILL.md` | The entry point: ground rules, the build workflow, and the routing table |
| `references/` | 46 single-subject documents, including constants, lifecycle, progress and abort, streams, pixels, RoI, colour, host quirks, CMake, packaging, debugging, crash safety, temporal effects, viewer overlays, performance, ONNX, AI architectures, pattern index, testing, verification status, field evidence, reference projects, checklists, Resolve automation, versions, runtime comparison, generators, the generation workflow, the usability audit, the strategic roadmap, autonomous engineering architecture, factory evolution, autonomous validation, and how this skill itself is maintained |
| `docs/` | User guides: `docs/quickstart.md`, `docs/troubleshooting.md` and `docs/examples.md` |
| `templates/` | `templates/manifest.json` (the checked catalogue of each template's contexts, architecture, prerequisites, build and test entry points, owner and verification label) and nine complete plug-ins: `minimal-ofx` (CPU filter), `minimal-generator-ofx` (generator: composes a page, optional source, row-order golden), `minimal-transform-ofx` (whole-pixel pan transform with edge clamping, golden shift and clamp), `minimal-composite-ofx` (constant-colour blend over the source with opacity and preserved alpha), `minimal-overlay-ofx` (crosshair overlay with enabled, thickness and intensity parameters), `minimal-cuda-ofx` (CUDA + fallback), `minimal-opencl-ofx` (OpenCL through the host's queue + fallback),
`minimal-vulkan-ofx` (Vulkan compute the plug-in owns + fallback), `onnx-inference-ofx` (ONNX model per frame; CUDA execution provider first, CPU execution provider as the fallback) |
| `testkit/` | The host harness: `dlopen` + contract checks, the official OFX host, and the headless Natron render |
| `tools/` | `ofx.py` (one entry point over the existing tools: `doctor`, `examples`, `init`, `build`, `test`, `validate`, `report`, `diagnose`; `--selftest` has 29 checks), `spec-builder.py` (turns an effect description into a factory JSON specification; missing formats, budget and spatial choices become blocking questions and explicit flags `--pixel-formats`, `--performance-budget` and `--spatial` answer them; refuses an output outside the project root; `--selftest` has 27 checks), `repair-loop.py` (classifies a failure, applies narrow single-file repairs from a JSON plan with a SHA-256 per patch, uses realpath containment so symlinks cannot escape, refuses edits to tests, thresholds, fixtures and held-out tasks, bounds attempts, requires `--approve` for expensive/destructive actions and writes a stop reason; `--selftest` has 29 checks), `performance-report.py` (aggregates measured bench and ONNX logs into cold/warm and scaling Markdown/JSON, keeps missing stages `n/a` and measured zero values, computes ratios only where both sizes were measured, and refuses outputs outside the project root; `--selftest` has 31 checks), `answer-store.py` (composes one held-out check per task into the project's git-ignored `.validation/answer-store/v1`, the check derived from the specification's `pixel_formats` answer while task 12-conflict keeps its deliberate contradiction; it refuses a store outside that directory and names the project store; `--selftest` has four checks), `agent-benchmark.py` (scores an agent on twelve factory tasks - a first pass, its repairs, runtime, visual correctness and human intervention - with `--runs N` per task, pass@1 with its interval over tasks and pass^k, a refresh date on every task with `--max-age-days` refusing a stale set, a task whose repeats disagree named as flaky and refused, and writes one score file per model with the environment recorded), `factory.py` (the factory orchestrator: runs a JSON specification through the ten gates, writes `report.json` and `report.html` from the artifacts, reads a held-out check store from `FACTORY_ANSWER_STORE` (only under the project's git-ignored `.validation/answer-store` directory; any other path, inside or outside the checkout, is refused and the error names that directory), renders a declared `contract.scale_param` at 2 with two instances at 1.5 and 2.5, stops at G1 on a blank requirement or an open question, refuses a visible check that contradicts the specification at G2, hashes the checks before and after the run, and stops at G8 with `host: NOT RUN`, and retries a failing stage at most three times; `tools/factory-specs/` holds the end-to-end specification and the four refusal fixtures), `new-template.py` (emits a template from a JSON spec instead of a hand-copy: identity substitution into the parent's committed bytes, a refusal when the parent's name is left anywhere, `--check-spec` reproducing the reference template file-for-file, `--check-fork` holding a hand-written fork to the files its spec calls identical to its parent or its own (the generator template, which an identity substitution cannot express), and `--verify` building the emitted template, running its ladder and asserting the artifact imports no CUDA/OpenCL/Vulkan library), `probe-env.py` (which capabilities this machine has, and which suites that unblocks), `fetch-ort.ps1` (an ONNX Runtime NuGet package, SHA-256 checked against a pinned hash, unpacked into an `ONNXRUNTIME_ROOT`), `unpack-ort-nuget.py` (the unpack step the ONNX Runtime action and a reader share, which checks the package's SHA-256 against a pin in its own table before it writes anything: headers from `*/native/include/`, `bin/` and `lib/` from `runtimes/<platform>/native/`), `stage-bundle.ps1` (transactional bundle staging: a manifest of files, the first complete source, SHA-256 per copy, one rename into place, and named failures for a missing file, a mid-copy read error, a wrong `cudnn64_<n>.dll` generation and an unchecked licence; `stage-bundle-test.ps1` is its 25-check suite), `check-docs.py` (documentation drift: the heading skeleton in `heading-manifest.tsv`, an inventory of the tools below, the template list across README/AGENTS/SKILL, which scaffold each table offers, the reference paths (a path under `build/` counts as produced, because a fresh checkout has no build output), the CI coverage of the templates, the negated host claims against `verification-matrix.tsv`, and the ONNX Runtime pin across the documents and the action; `--selftest` shows each of the inventory rules failing), `check-parity.py` (CPU/device parity: compares two rendered frames per channel against one table shared with `tests/resolve/parity.py` - `host-byte`, `cuda-float`, `opencl-float`, `vulkan-float`, `onnx-float` - so a failure names R, G, B or A, and `--selftest` runs its 23 cases), `check-runtime.py` (an ONNX Runtime root's entry points and provider exports), `check-workflows.py` (every action pinned to a commit, plus the workflow shape faults a YAML error leaves behind), `check-shell.sh` (every tracked `*.sh` parsed with `bash -n`, so a script no workflow happens to call still fails here), `mutate.py` (the mutation score of a template's tests: each target in `tools/mutation-targets.json` is applied in a detached worktree, committed, and run through the factory's gates; a failure after the build is a kill and a completed run a survivor; `--selftest` covers the three verdicts - measured 3 killed of 3 on the reference template, score 1.000, after G6 was made to render the declared `scale_param` at 2), `sandbox-run.py` (runs a command in a throwaway detached git worktree under `.validation/sandbox-run/`: every tracked file is hashed before and after, a run that changes the tree it is graded in exits 2 instead of being credited, a wall-clock limit (`SANDBOX_TIMEOUT_SECONDS`) and, where the platform has it, an address-space limit (`SANDBOX_MEMORY_MB`) apply, a boundary statement is printed and passed to `report.json`, and privileged launchers are refused with exit 4 before any worktree; `--selftest` runs twelve checks here (fourteen on POSIX) - it is not a container), `check-deps.py` (the dependency allowlist and its pins: every `FetchContent_Declare` in `templates/*/CMakeLists.txt` and every NUGet package id in `tools/fetch-ort.ps1` needs a row in `tools/dependency-allowlist.json` with the URL it may come from, a missing `GIT_TAG`/`URL_HASH` is a failure, and `--selftest` feeds it nine faults), `check-model-canary.py` (the shipped model on whatever runtime is installed), `check-glibc.sh` (the glibc bound over a built bundle), `bundle-manifest.py` (a release manifest per bundle: every file's size and SHA-256 and the `THIRD_PARTY_NOTICES.md` row it answers to, `create`/`verify`, with a file that matches no licence rule an error and a self-test that plants one), `ofx-install.py` (the install step a build folder never had: `install` copies a `.ofx.bundle` into a plugin folder and writes `.ofx-install.json` with every file it copied, `uninstall` removes exactly that and refuses when there is no record, and `check` is the did-it-load diagnostic - the layout a host needs, then dlopen and `OfxGetNumberOfPlugins`/`OfxGetPlugin`, printing the plug-in identifiers or `NOT LOADED:` with the reason and exit 1 for an empty folder or a module that is not a library), `check-install.py` (its ten-check harness, run by `run-tests.sh`: the verbs read from the tool's own usage line, install, load, uninstall, an emptied folder, a module that is not a library, a reinstall keeping the user's Resources files and an uninstall leaving a user asset in place - deleting the `check` verb fails it), `check-splits.py` (a document split proven lossless against the frozen copy it came from: every moved line in exactly one place across the hub and its parts; a part is an owner document and may grow, while a snapshot line intentionally retired is listed in `tools/doc-splits/amendments.tsv`; no moved heading left behind in the hub; every part linked from the hub; every moved heading in the part the registry gives it and in the snapshot's order and nesting level; and `tools/doc-splits/splits.tsv` the registry of what moved where; `--selftest` covers growth, retirement, swapped headings, a misplaced heading and a drop), `check-anchors.py` (every `path.md#anchor` in the tree against the headings the target really has, through the link check of `check-docs.py` and its GitHub slug rule - a heading in a fenced block is not one, a repeated heading is `-1`; `--selftest` shows an anchor naming no heading, and one naming fence text, refused by file and line), `check-generator-stages.py` (the generator's `.bat` and `.sh` ladders must print the same nine stages, compared stage by stage after the Windows escapes and the sanitizer parenthetical are removed, because they have diverged once and nothing failed), `check-patterns.py` (builds and runs `testkit/patterns/`: the six plug-in patterns of `references/debugging-and-symptoms.md` §9, each with a check that prints its name - the choice menu frozen after `describe`, a failed render that writes no parameter and no pixel, a per-user write target whose folder is created first, a derived value cached by its source pointer, a reader fuzzed with truncations and random bytes, and a drag clamped to the descriptor's range), `check-hosts.py` (the host-property table `references/hosts-properties.tsv` held to the fake-host profiles and to the host documents: a duplicate, a drifted profile value, a row for a profile that is gone, a document that does not name its host, or a `[B]` row whose document does not carry the property name all fail, with a seven-check selftest), `check-bundles.py` (one bundle path: every template must go through `cmake/OpenFXBundle.cmake` and write none of the layout itself, and every built bundle is installed and load-checked), `coverage-check.py` (restructure proof), `_model_shape.py` (the frame a model and its
`test_shape.txt` agree on, shared by the three tools that feed one), `make-testmodels.py`, `model_probe.py`, `compare-instances.py` (per-instance IoU against a golden that carries one PGM per instance, plus the instance count - the gate a union comparison cannot be), `bench_ep.py` (model load, first frame and a standalone CUDA copy/sync probe per provider), `make-vram-model.py` (a generated model whose two 1x1 convolutions carry `--mib` of weights, so the VRAM sweep reaches a real OOM instead of `no OOM up to core 128`; deterministic, `--selftest`), `measure-halo.sh` and `measure-halo.cpp`, `aot-compile-model.sh`, `opencl-spike.sh` and `opencl-spike.cpp` (a real OpenCL context and two kernels through the loader, no vendor SDK), `sweep-vram.sh`, `bench-frames.py` and the shared `testkit/bench_main.cpp` (one frame-timing protocol over every gain bundle: CPU, OpenCL and Vulkan at 1080p, 4K, 8K and thumbnail sizes, with the plug-in's own device label beside each number; `--cuda --cuda-stream` adds separate CUDA sync/transfer stages - the table in `references/runtime-comparison.md` §3), `make-fixtures.py` and `check-fixtures.py` (the visual-regression matrix: ten committed planar-RGB fixtures with a SHA-256 each and a generator that re-derives them byte for byte, plus the runner that holds their measured PSNR/SSIM floors from `tests/fixtures/thresholds.json` and measures them again with `--measure`), `bench-ep-frame.sh`, `bench-ep-frame.bat` and `bench-ep-frame.cpp` (one frame on the CPU and the CUDA execution providers, from a bundled package's own DLLs: the frame-time table in `references/runtime-comparison.md` §5, reproducible from the tree, plus `--json-out` and a CUDA copy/sync probe), `host_cuda_probe.cpp`, `ep_register_probe.cpp` |
| `scripts/` | `check-artifact.sh` - the POSIX twin of the testkit artifact check (exports, dependents, device code) |
| `evidence/` | Raw logs of every run the documents cite |
| `LICENSE`, `THIRD_PARTY_NOTICES.md` | BSD-3-Clause, and what the fetched dependencies oblige |

### What each template is for

Six plug-ins. Five are one per way a host can hand work to a GPU (or to none), and
the sixth is a generator: no source clip, and it creates the frame. They are not
nine variants of the same effect: each one exists because a different layer decides
whether the plug-in works - the OFX lifecycle, a CUDA stream, a host-owned OpenCL
queue, the plug-in's own Vulkan device, a model session, or no input at all. Copy
the one whose layer you need; the pixel maths in five of them is a gain, the
generator draws a gradient, and every one of them is meant to be replaced.

| If the effect is … | Copy | Because |
|---|---|---|
| per-pixel maths a CPU does in a few passes, or the first plug-in from this repository | `templates/minimal-ofx/` | nothing to install, nothing to fall back from, and the smallest module a host will load |
| per-pixel maths that only a GPU wins at, on a host that supplies a CUDA stream | `templates/minimal-cuda-ofx/` | the stream contract, pitch arithmetic, `DeviceGuard` and the CPU fallback are already correct |
| per-pixel maths on a host that owns an OpenCL queue (Nuke and Resolve on AMD/Intel) | `templates/minimal-opencl-ofx/` | `cl_mem`/image2d lifetime, queue ordering and the no-device path are written; no vendor SDK is linked |
| per-pixel maths where no host property exists, or the plug-in must own its GPU path | `templates/minimal-vulkan-ofx/` | own instance, device, queue and pipeline; SPIR-V inside the `.ofx` |
| a model, one inference per frame | `templates/onnx-inference-ofx/` | session, packing, tiling with halo, goldens and the provider label are written |
| a frame with no source clip (a generator): a page, a gradient, a layout | `templates/minimal-generator-ofx/` | the generator context, the optional source clip, the RoD from the project and the top-down row mapping are written, with a golden that fails on a flip |
| a whole-pixel pan or clamped coordinate shift | `templates/minimal-transform-ofx/` | two integer offset parameters, edge clamping, identity and shift/clamp goldens, and a fork spec that holds it to the reference layout |
| a colour blend over the source | `templates/minimal-composite-ofx/` | a constant-colour blend with an `opacity` parameter, preserved alpha, blend/full/identity goldens and a failing unblended control |
| a pointwise overlay such as a crosshair or grid | `templates/minimal-overlay-ofx/` | enabled, thickness and intensity parameters, preserved alpha, crosshair/full/identity goldens and a failing unchanged-source control |

**`templates/minimal-ofx/` - the smallest host-loadable plug-in (CPU).** One
source file, two exported symbols ([`templates/minimal-ofx/exports.map`](templates/minimal-ofx/exports.map)),
one pass over the frame, no GPU and no runtime dependency. It is the reference for
the OFX lifecycle - describe, create, render, destroy, and nothing else - and the
one to start from when the answer is "a CPU does this in 3 ms". Adding CUDA later
is a copy of the layer split from `minimal-cuda-ofx`, not a rewrite. It does not
tile, does not touch colour management, and has no fallback because it has nothing
to fall back from.

**`templates/minimal-cuda-ofx/` - the CUDA path with a CPU fallback.** This is the
reference for the layer split (`Plugin.cpp` is the host wrapper, `Kernel.cu` is
device code with one launcher per pixel format), for the host's CUDA stream
contract, for pitch arithmetic on 8/16/32-bit images, and for `DeviceGuard` - the
RAII that restores the host's device after every launch. Three pixel paths travel
with it (vec4 RGBA32F, 16F and 8-bit), each with a CPU twin, so a difference
between them is a bug in one path and not in the effect. Copy it when the effect
is worth a GPU and the host gives you a stream; do not copy it to avoid deciding
whether a GPU helps - the throughput documents measure where that line falls
([`references/performance-model.md`](references/performance-model.md)).

**`templates/minimal-opencl-ofx/` - the host's OpenCL queue, without linking
OpenCL.** The loader is `dlopen`ed, the kernels are source built by the host's own
driver, and both handovers the OFX spec defines are implemented: `cl_mem` buffers
and `image2d_t` images. The point is the path where the host owns the context: the
plug-in must not create one, must not link `libOpenCL`, and must degrade to the CPU
loop when the property is null. That last case is measured rather than assumed -
Resolve in CUDA mode applies the effect and calls render with `opencl=0`
([`references/test-runs-and-tools.md`](references/test-runs-and-tools.md) §1). Copy it when
your target host is in OpenCL mode; there is no device here that hands over a
queue, which is the one verification this template does not have.

**`templates/minimal-vulkan-ofx/` - Vulkan compute the plug-in owns.** No host
property supplies a queue, so this plug-in creates its own instance, device and
command buffer, compiles one shader to SPIR-V at build time and carries it inside
the `.ofx`. It exists to show what that costs: the device is the plug-in's, so the
VRAM budget, the barriers, the fence wait and both memory arrangements (one
host-visible buffer, or device-local with a staging copy) are the plug-in's too -
and both arrangements are measured on this machine, including the case where the
second one is slower at 1080p
([`references/vulkan-compute.md`](references/vulkan-compute.md) §3). The path is a
table of six gates (`src/VulkanMode.h`, tested on a machine with no device), and
`OFXPLUGIN_VULKAN_MODE=cpu` forces the fallback, so a run on a machine that has a
GPU still proves the CPU half. Copy it when no host property exists or the effect
needs a modern API; do not copy it for a pointwise multiply, which the CPU wins.

**`templates/onnx-inference-ofx/` - a model, one inference per frame.** Four
layers, each one a document: `ModelRunner` owns the ONNX Runtime session and the
provider label, `AiCore` packs planar frames into NCHW and back, the plug-in
computes the frame a model actually sees (window plus halo) and tiles when the
model's receptive field needs it, and the bundle carries the runtime the plug-in
loads privately. It is the only template with a golden tensor, a negative control
and a tiling comparison, because a model is the one case where "it looks plausible"
is not a test. Copy it for inference; the model must keep the frame's shape - an
output that is not an image needs a new plug-in around `ModelRunner`, not a copy of
`Plugin.cpp` ([`references/onnx-and-tensorrt.md`](references/onnx-and-tensorrt.md)).

**What all nine share.** A bundle layout a host will load, an export list of
exactly two symbols, a `build.sh`/`build.bat` that inspects the artifact it
produced, and a `test/` that runs the host contract with the same harness
(`testkit/`) - so a template that stops building, or a contract that changes,
fails on the machine that changed it. The per-template detail below is the file
inventory; `SKILL.md` §2 is the same choice as a routing table.

### What is inside each template

`templates/` carries no README of its own - this is the map.

```text
templates/minimal-ofx/
  CMakeLists.txt                     reference build: module, support sources, export list
  src/Plugin.cpp                     the smallest host-loadable plug-in
  exports.map                        version script: exactly two dynamic symbols
  build.sh / build.bat               fetch headers, build, inspect the artifact
  test/run-tests.sh                  contract harness against the reference plug-in
  test/run-tests.bat                 the same, through LoadLibraryExW and dumpbin
templates/minimal-cuda-ofx/
  CMakeLists.txt                     bundle-producing build, CUDA optional
  src/Plugin.h  src/Plugin.cpp       OFX host wrapper: params, dispatch, isIdentity
  src/Kernel.cuh src/Kernel.cu       CUDA interface + vec4/scalar, 16F and 8-bit kernels, one launcher each
  test/run-tests.sh                  GPU-free suite: equivalence, concurrency, PTX, bundle, memcheck
  test/run-analysis.sh               cppcheck + shellcheck over sources and scripts
  test/kernel_equivalence.cpp        host harness for kernels and CPU loop
  test/shim/                         minimal <cuda_runtime.h> for host builds
  test/gpu-kernel-test.cu            hardware harness: 28 cases, streams, zero-copy, throughput
  build.sh  build.bat                toolkit discovery, bootstrap, build + artifact check
templates/minimal-opencl-ofx/
  CMakeLists.txt                     bundle build; links the dynamic loader, never libOpenCL
  src/Plugin.cpp                     RGBA gain: OpenCL Buffers and Images paths + CPU fallback
  src/ClRuntime.h  src/ClRuntime.cpp  dlopen'd OpenCL 1.2 entry points, program per handover
  src/ClKernel.h                     both kernels as source: buffer and image2d_t, built by the host's driver
  exports.map                        version script: exactly two dynamic symbols
  build.sh                           fetch headers, build, inspect the artifact
  test/opencl_suite.cpp              real context, queue, cl_mem buffers and image2d images from the fake host
  test/run-tests.sh                  build, contract x 3 profiles, the OpenCL suite, memcheck
  test/run-analysis.sh               cppcheck + shellcheck over sources and scripts
templates/minimal-vulkan-ofx/
  CMakeLists.txt                     bundle build; Vulkan headers + one shader, no vulkan-1.lib
  src/Plugin.cpp                     RGBA gain: gather the window, dispatch, scatter back; CPU fallback
  src/VulkanGain.h  src/VulkanGain.cpp  instance, device, pipeline, both memory arrangements, barriers, fence
  src/VulkanMode.h                   six gates choosing device vs CPU, no Vulkan headers
  shaders/gain.comp                  the kernel: RGBA32F in place, alpha copied
  cmake/spv-header.cmake             SPIR-V to a generated header, so the bundle carries no .spv
  test/vulkan_suite.cpp              26 checks: workgroup edges, 1080p/4K, both arrangements, throughput
  test/vulkan_mode_test.cpp          29 checks: the path gates and the override, no device needed
templates/onnx-inference-ofx/
  CMakeLists.txt                     bundle build, ONNX Runtime detection + bundling
  src/Plugin.h  src/Plugin.cpp       OFX wrapper: window addressing, alpha, render
  src/ModelRunner.h  src/ModelRunner.cpp   one ORT session behind a pimpl
  src/AiCore.h  src/AiCore.cpp       packing, tiling, whole/tiled inference
  models/                            committed 611-byte model + golden tensor
  tools/make-testmodels.py           regenerates model and golden
  test/run-tests.sh                  packing, golden, tiling, negative control, bundle
  test/ai_pipeline_test.cpp          the harness
  build.sh  build.bat                configure + build + report (Windows needs
                                     ONNXRUNTIME_ROOT, a tree inside this
                                     repository such as .validation/ort-1.32.0;
                                     the DLL is bundled)
  bundle output                      Contents/<ARCH>/<Name>.ofx (Win64 on Windows,
                                     Linux-x86-64 on Linux), Resources/ with icons,
                                     models and LUTs, and the libraries the plug-in loads
```

The detail that used to live in thirteen root documents is now in `references/`,
one subject per file; `SKILL.md` §2 is the map from a task to the file that
answers it.

---

## Usage

### 1. Read the skill first

Start with [`SKILL.md`](SKILL.md). §1 (ground rules) and the pre-flight
[checklists](references/checklists.md) are the parts that prevent the expensive
mistakes; the workflow in `references/build-workflow.md` is the order to build in. If you are an AI agent, `SKILL.md` is written to be the entry point:
it names the invariants, the exact constants, and the files to copy.

### 2. Start a plugin from the template

```bash
cp -r templates/minimal-cuda-ofx plugins/my-effect
cd plugins/my-effect
```

For a CPU-only effect start from `templates/minimal-ofx/`; for a model,
`templates/onnx-inference-ofx/`. `references/build-workflow.md` §1 names which scaffold belongs to
which effect and why the CUDA one is the wrong start for the other two.

Then rename these, in this order:

| Where | What |
| --- | --- |
| `CMakeLists.txt` | `PLUGIN_TARGET`, `PLUGIN_BUNDLE` |
| `src/Plugin.cpp` | `kPluginIdentifier` (reverse-DNS), `kPluginName`, `kPluginGrouping`, `kPluginDescription`, parameter names |
| `src/Plugin.h` | class names, if you want them specific |
| `src/Plugin.cpp` | the maths in `multiThreadProcessImages` (CPU) |
| `src/Kernel.cu` | the maths in `ScalePixel`, which both kernels call (must match the CPU path) |
| `src/Kernel.cuh` / `Kernel.cu` | the launcher argument struct, if your parameters changed |

Leave alone: `processImagesCuda`'s pitch/offset arithmetic, the stream-policy
branch, `DeviceGuard`, the loader `CMakeLists.txt` logic, and the visibility/RPATH
settings. Those are the parts that took longest to get right.

### 3. Build

```bash
cd templates/minimal-cuda-ofx
./build.sh --bootstrap-cuda      # no toolkit, no root: fetches real nvcc + headers
./build.sh                       # toolkit already installed/discovered
./build.sh Release install       # build, then copy into /usr/OFX/Plugins
CPU_ONLY=1 ./build.sh            # CPU path only (no CUDA compile at all)
```

Windows (the leading `.\` matters when `NoDefaultCurrentDirectoryInExePath=1`):

```bat
cd templates\minimal-cuda-ofx
.\build.bat Release install
```

The shell script also finishes on Windows: its artifact stage needs `nm` and
`readelf`, which Git for Windows does not ship, so when they are absent it hands
the same checks to `testkit/check-ofx-artifact.bat` (dumpbin and cuobjdump) and
labels the two ELF-only probes as not applicable on PE.

`build.bat` has no bootstrap — Windows toolkits come from an installer. It probes
`CUDA_HOME`, `CUDA_PATH`, `where nvcc` and the default
the newest series under `%ProgramFiles%\NVIDIA GPU Computing Toolkit\CUDA\v*`,
and if all of those
miss it prints the paths it searched plus
[https://developer.nvidia.com/cuda-downloads](https://developer.nvidia.com/cuda-downloads)
before failing, so a CPU-only build is never produced silently.

The template's checks are one command on Windows too: `test\run-tests.bat
Release` runs the artifact check, executes `test/gpu-kernel-test.cu` on the real
GPU, and drives the built `.ofx` through the contract harness. It is the
counterpart of `test/run-tests.sh` where `g++`, `nm -D`, `readelf`, `dlopen` and
valgrind do not exist. The reference and CUDA templates each have one, and the
counts are not the same on the two routes - a count without its route is a claim
about the wrong harness: the Linux `.sh` route prints 118 checks per reference
profile, 144 per CUDA profile and 168 per inference profile plus 90 on the tiled
pass, the Windows `.bat` route 118, 162 and 148 plus a 150-check shipped-model
pass and an 84-check tiled pass. `references/test-runs-and-tools.md` §1 has both rows.

`./run-tests.sh` notices which platform it is on. On Windows it hands the work to
those `.bat` runners instead of failing at the first missing `nm`, so one command
still means every build and every suite the machine can run.

#### Arguments accepted by the scripts

| Script | Argument | Effect |
| --- | --- | --- |
| `build.sh` | `Debug`, `Release`, `RelWithDebInfo`, `MinSizeRel` | Sets `CMAKE_BUILD_TYPE` and passes the same name to `cmake --build --config`, which is the flag a multi-config generator reads. Default `Release`. |
| `build.sh` | `install` | After building, runs the `install-bundle` target, which copies the bundle into `OFX_INSTALL_DIR`. Needs write permission there. |
| `build.sh` | `--bootstrap-cuda` | When no toolkit is found, downloads and unpacks the CUDA packages, then builds with CUDA. |
| `build.sh` | `-h`, `--help` | Prints the usage header. |
| `build.bat` | `%1` (`Release`, `Debug`, …) | Passed to `cmake --build --config`. Default `Release`. |
| `build.bat` | `%2` equal to `install` | Runs the `install-bundle` target, which `minimal-cuda-ofx` and `onnx-inference-ofx` define. |

`build.sh` accepts these in any order and rejects anything else with exit code 2.
On every template it also reads
`build/CMakeCache.txt` first and reuses the generator it finds, adding `-A x64`
for a Visual Studio generator - the same generator and platform `build.bat` asks
for, which is how `build.sh` and the suite can share one `build/` folder. One
helper does it for all nine templates, `testkit/cmake-generator.sh`;
[`testing-layers.md`](references/testing-layers.md) §18.3 owns that rule and its
evidence. `build.bat` picks the newest Visual Studio
instance that actually has the C++ toolset (through `vswhere`), reuses the
generator a previous run left in `build\CMakeCache.txt`, and falls back to Ninja
when that instance has no NVIDIA CUDA build customisations. Set `CMAKE_GENERATOR`
to override it.

#### Options and environment variables

All optional. `build.sh` / `build.bat` translate their environment into CMake
cache variables, so either layer can be driven directly.

| Variable | Accepted by | Default | Meaning |
| --- | --- | --- | --- |
| `CUDA_HOME` | `build.sh` | unset | Toolkit root containing `bin/nvcc`. Discovery order when unset: `CUDA_HOME`, then `nvcc` on `PATH`, then `/usr/local/cuda`, `/usr/local/cuda-*`, `/opt/cuda`, then a directory bootstrapped by this script. Passed on as `CMAKE_CUDA_COMPILER` and `CUDAToolkit_ROOT`. |
| `CUDA_PATH` | `build.bat` | unset | Windows equivalent of `CUDA_HOME`. Discovery order: `CUDA_HOME`, `CUDA_PATH`, `where nvcc`, then the newest series under `%ProgramFiles%\NVIDIA GPU Computing Toolkit\CUDA\v*` (`dir /o-n`). |
| `CUDA_ARCHS` | both | unset | Semicolon list, e.g. `86;89`, passed as `CMAKE_CUDA_ARCHITECTURES`. When unset, CMake uses `75;80;86;89;90`, plus `100;120` if the toolkit is ≥ 12.8. |
| `OFX_SOURCE_DIR` | both, and the CMake cache | empty | Use an existing OpenFX tree instead of fetching. It must contain `include/ofxImageEffect.h` — for Resolve's SDK that is its `OpenFX-1.4` subdirectory, not the `Support/Developer/OpenFX` parent. CMake aborts with a message if the file is missing; the offline build works with this set. |
| `OFX_CUDA_TOOLKIT_DIR` | `build.sh` | `${XDG_CACHE_HOME:-$HOME/.cache}/ofx-cuda-toolkit` | Where the bootstrap puts `debs/`, `stage/` and the `home` symlink. |
| `CUDA_VER` | `build.sh` | `12.9` | Toolkit series to bootstrap; package names are derived from it (`12.9` becomes `-12-9`). |
| `CUDA_REPO` | `build.sh` | `https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64` | apt repository holding the packages. The default targets Ubuntu 24.04 x86-64; set this for another distribution or architecture. |
| `CPU_ONLY` | both | unset | `1` skips discovery and bootstrap and sets `OFXPLUGIN_ENABLE_CUDA=OFF`. |
| `OFX_INSTALL_DIR` | CMake (used by the `install` step) | `/usr/OFX/Plugins`, `%COMMONPROGRAMFILES%/OFX/Plugins` on Windows, `/Library/OFX/Plugins` on macOS | Destination of `install-bundle`. |
| `OFXPLUGIN_ENABLE_CUDA` | CMake | `ON` | Compile the CUDA render path. Falls back to `OFF` with a warning if no compiler is found, so the plugin keeps its CPU path. |
| `OFXPLUGIN_CUDA_STATIC_RUNTIME` | CMake | `OFF` | `ON` links `CUDA::cudart_static` instead of the shared runtime. Verified: the resulting `.ofx` drops `libcudart.so.12` from `NEEDED` and has zero undefined `cuda*` symbols. |
| `CMAKE_CUDA_COMPILER`, `CUDAToolkit_ROOT` | CMake | set by the scripts from `CUDA_HOME` | Seam for a toolkit in an unusual location. |
| `CMAKE_BUILD_TYPE`, `CMAKE_CUDA_ARCHITECTURES`, `CMAKE_CUDA_VISIBILITY_PRESET` | CMake | set by the scripts | Standard CMake variables; use these when invoking CMake without the wrapper scripts. |

The build ends by printing what it produced: the bundle path, the `.ofx` path,
the exported dynamic symbol count (must be 2) and which CUDA launchers are in the
binary - one per depth, all three required of a CUDA build.

> **Note on the bootstrap.** The `nvidia-cuda-nvcc-cu12` pip wheel is *not*
> enough — it ships `ptxas` and NVVM but no `nvcc`/`cudafe++`/`nvlink`, so it
> cannot compile a translation unit. The bootstrap instead unpacks NVIDIA's
> official `.deb` packages with `ar`/`tar` into a private prefix, which needs no
> root and no system packages. It requires network access and `curl`, `tar`,
> `gzip`, `awk` and binutils (`ar`); `nm` from the same binutils is used for the
> end-of-build symbol check.

#### Known gaps in the repository

Documented rather than hidden, because each one is a trap for the next reader:

1. **The Windows path was executed on another machine, not here.** The 2026-11-22
   field test built, loaded and rendered through `.\build.bat`; this checkout can
   only syntax-review it, so the graded evidence for the Windows path is the
   archived run **[B]** ([field-evidence](references/field-evidence.md)). A Windows
   machine now runs the same checks through `./run-tests.sh`, which dispatches to
   the `.bat` runners; that is a local run, and it is not new archived evidence.
2. **`install` needs write access** to `OFX_INSTALL_DIR`. The default
   `/usr/OFX/Plugins` is root-owned on most Linux systems, so run that step with
   `sudo` or point `OFX_INSTALL_DIR` at a writable host plugin directory.
   Loading the plug-in outside a host needs `LD_LIBRARY_PATH` pointing at the
   bundled libraries, or a copy of them placed beside the `.ofx`. A toolkit
   fetched by `--bootstrap-cuda` keeps `libcudart` in `<toolkit>/lib64`.


### 4. Verify before you test in a host

Cheap checks that catch the common failures:

```bash
O=build/bundle/MinimalCudaGain.ofx.bundle/Contents/Linux-x86-64/MinimalCudaGain.ofx
nm -D --defined-only "$O" | grep ' T '      # exactly 2: OfxGetNumberOfPlugins, OfxGetPlugin
nm "$O" | grep -E 'LaunchGainRGBA(32F|16F|8)'  # all three depth launchers (CUDA build)
readelf -d "$O" | grep NEEDED               # libcudart.so.12 when CUDA is on
readelf -S "$O" | grep nv_fatbin            # device code is embedded
```

Then install and work through the per-host protocol in
[`host-resolve.md`](references/host-resolve.md) — in a real
host, render to file, at an odd resolution such as 1919×1081 (1920×1080 hides
stride bugs).

The repository also ships a host test suite that needs no GPU:

```bash
./test/run-tests.sh
```

It compiles the real `Kernel.cu` with a shim, checks the alignment predicate,
compares both kernels over 3,240 emulated grid launches **[V]**, compares the hoisted CPU
loop against the per-pixel form, runs both kernels concurrently from six threads
on disjoint buffers, and — when `nvcc` is on `PATH` — asserts the PTX instruction
counts of all four kernels (vec4/scalar, 16F, 8-bit). Exit status is non-zero on any mismatch.

The same suite runs under the checkers that need no GPU:

```bash
SANITIZE=address,undefined ./test/run-tests.sh   # memory + UB
SANITIZE=thread            ./test/run-tests.sh   # races, in the concurrent test
RUN_VALGRIND=1             ./test/run-tests.sh   # memcheck, full leak check
./test/run-analysis.sh                           # cppcheck + shellcheck
```

Each stage prints why it skipped if a tool is missing, so a run with no sanitizer
installed cannot look like a clean run. What these checks can and cannot prove is
tabulated in [`checklists.md`](references/checklists.md) §2.

If the plugin stops loading after a crash, the host has blacklisted it: clear
Resolve's `OFXPluginCacheV2.xml` and re-enable it under Preferences → Video
Plugins. Details in `references/debugging-and-symptoms.md` §1.

---

---

## Requirements

| | Linux (verified) | Windows |
| --- | --- | --- |
| Compiler | GCC 13.3 as nvcc's host compiler | MSVC 2022 or 2026 (x64). CUDA 13 accepts `_MSC_VER` up to 1949, so `build.bat`, `test\run-tests.bat` and `CMakeLists.txt` pin the newest `14.4x` toolset on disk (19.44 here) instead of taking the instance's default 19.50 - a Visual Studio generator cannot be pinned that way, which is why a CUDA build uses Ninja |
| CUDA | 12.9 series (nvcc 12.9.41 verified), or `--bootstrap-cuda` | 13.0 (nvcc 13.0.48 verified), or any series the newest-first scan finds |
| Bootstrap tooling | `curl`, `tar`, `gzip`, `awk`, binutils (`ar`, `nm`) | not applicable — no bootstrap on Windows |
| CMake | ≥ 3.21 (verified 3.31.6) | ≥ 3.21 |
| OpenFX | `OFX_Release_1.5.1`, fetched automatically or `OFX_SOURCE_DIR` | same |
| glibc (load-time floor) | ≥ 2.17 for the reference and CUDA bundles; ≥ 2.32 for the inference bundle, whose bundled ONNX Runtime needs 2.28 and whose plug-in links 2.32 — `references/cmake-and-linking.md` §5 has the one symbol behind it | not applicable — a Windows host loads a DLL |
| GPU | not needed to build; needed to run the CUDA path | same |

---

## What has actually been verified

The full ledger, with the command behind every line and the list of what is
*not* verified, is `references/verification-status.md`. The raw runs it cites are
in `evidence/`. The inference template's first Windows build, with ONNX Runtime
1.20.1, is [`evidence/2026-11-24-windows/onnx-inference-suite.log`](evidence/2026-11-24-windows/onnx-inference-suite.log);
it ran the CPU execution provider. The CUDA provider followed on 2026-11-25, bundled
from the GPU package with cuDNN 9: [`evidence/2026-11-25-windows/onnx-inference-cuda.log`](evidence/2026-11-25-windows/onnx-inference-cuda.log).
The template is exercised with ONNX Runtime **1.32.0** as well; its GPU package is
built against CUDA 13 and ships the CUDA provider as an EP plugin, which needs no
change in the template's source:
[`evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log`](evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log).

---

## Licence

BSD-3-Clause, in [`LICENSE`](LICENSE); every source file declares it with an SPDX
identifier on its first line - or after the shebang, after `@echo off` in a batch
file and after `#version` in a shader, where a comment cannot go first.
`python3 tools/check-provenance.py` fails a tracked source file without that line,
and fails a substantive line that also appears verbatim in the OpenFX SDK, so "no
code was copied" is a check rather than a promise. Third-party code is fetched,
not vendored, and what each component obliges you to do is in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

Nothing here grants rights in OpenFX, NVIDIA CUDA, DaVinci Resolve, Nuke, SCRATCH
or Natron beyond what their own licences give you.
