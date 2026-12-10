# Competitive analysis: four sources, what to take, what to leave

The analysis behind the factory's ten proposals, every one of them since closed
into a document, and the architecture in
[`ai-plugin-factory.md`](ai-plugin-factory.md). Four sources were named for
review on 2026-12-03; this document says what each one actually is, what this
repository already has, and which gap is worth a row. Where a source could not
be read, that is the finding - an analysis of code nobody can open is invention,
not research.

**Labels:** **[V]** verified here, **[I]** inferred, **[B]** external evidence;
definitions in [`cmake-and-linking.md`](cmake-and-linking.md). Every external
statement below is **[B]**: it comes from the project's own repository page,
README or licence file, read on 2026-12-03, and none of the four was cloned,
built or run in this tree. Nothing here is a claim about this code.

## 1. The verdict in one table

| Source | What it is | Licence | Taken | Not taken |
|---|---|---|---|---|
| `ssoj13/boilerplate_openfx` | the repository answers **404** through the GitHub API and the web page; the author's own project index names a project by that title and links the same URL - no source, no licence, no history readable | **unknown** - no `LICENSE` to read | nothing | everything: there is no accessible code to compare, and "the idea must be in the file names" is not evidence |
| `AcademySoftwareFoundation/openfx` | the standard: headers, the C++ Support library, ten Support example plug-ins and twelve raw-C examples; latest release `OFX_Release_1.5.1` (2025-11-20) | BSD-3-Clause (`LICENSE.md`; `Support/README` says the same) | the SDK is already the spine of this tree - the gaps are contexts and examples it ships that this tree never exercises | nothing, but see §4.1: it is not a test harness, a host or a packaging recipe |
| `nweston/openfx-runner` | a Rust **scriptable host** for automated OFX testing: JSON command files, EXR in and out, one render per command | MIT | a row (114): a headless rendering host beside the fake host, driven by a command file | its claim to replace host testing; its contexts beyond Filter are advertised but not implemented |
| `emlcpfx/ae-sdk-docs` plugin-development-methodology | a community After Effects/OFX page on AI-assisted plug-in development: features, PRD, test-per-feature loop | not a code source | the process half of the factory (`ai-plugin-factory.md` §2): spec before code, one feature at a time, a test that can fail per feature | every AE API mechanic on the page; OFX is a different contract |

### The ten rows by kind, and why no row is P0

Each of them became a row in
[`improvement-backlog.md`](improvement-backlog.md) while it was open, and each
has since closed into a document; the list now holds only the open points. Each
row was tagged **P1**, **P2** or **P3**. **No row is P0**, and that is a statement about
the tree rather than modesty: the foundation a P0 would name - the six
templates, the fake host, the contract harness, the sanitizers, the artifact
gates, the host record - is here and green ([`testing-layers.md`](testing-layers.md)
§13). What is missing is the layer above it.

| Kind | Rows |
|---|---|
| Quick win, no new hardware and no new dependency | 118 (the three failure cases), 120 (the release manifest) |
| Architectural change | 121 (the generator), 122 (the orchestrator), which is the sum of 114, 115, 120 and 121 |
| Research, payoff uncertain | 123 (an agent benchmark), and the LPIPS question left open by the now-done 115 |
| Needs a toolchain or hardware this machine lacks | 119 (a GPU runner for the GPU rows), 10, 45, 73 |
| Needs a commercial host installation - a user decision | 117 (Nuke, SCRATCH) |

## 2. How each one was checked

- The four sources, as given for this analysis:
  - <https://github.com/ssoj13/boilerplate_openfx> - 404 (§10)
  - <https://github.com/AcademySoftwareFoundation/openfx>
  - <https://github.com/nweston/openfx-runner>
  - <https://emlcpfx.github.io/ae-sdk-docs/guides/plugin-development-methodology/>
- Repository pages, READMEs, `LICENSE` files and file listings were read on
  2026-12-03 through the public GitHub pages and the API. No clone, no build, no
  run: the pinned runner needed host patches before it would load a bundle (§5.4), and
  the SDK is already vendored here.
- `boilerplate_openfx`: `gh api repos/ssoj13/boilerplate_openfx` and the web page
  both answer 404, and the `LICENSE` path answers 404 too. The author's index at
  `joss13.net` does list "OpenFX plug-in boilerplate" with that link - so the
  project existed to its author, and nothing about its contents can be checked.
- The SDK facts are cut against the version this tree already pins: the
  `FetchContent` block in every template's `CMakeLists.txt` asks for
  `OFX_Release_1.5.1`, and [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)
  already carries its BSD-3-Clause row.

## 3. `boilerplate_openfx`: nothing adopted, and that is the finding

The prompt for this analysis asks which of its ideas are superior to this tree's
implementation, which patterns could be adopted "without introducing unnecessary
dependencies", and whether the templates would benefit from "a more unified
shared C++ infrastructure". None of those questions can be answered from a 404.

What can be said without the source:

- **The concept is not new here.** The templates already are the boilerplate:
  six buildable plug-ins that share one CMake shape, one bundle layout, one
  test ladder ([`testing-layers.md`](testing-layers.md) §1) and one Support-library
  entry point. A sixth scaffold would have to beat that, and the way to prove it
  is a generated template that passes the same ladder (`cmake-and-linking.md` §4), not a parallel
  base class.
- **The licence is the first question, not the last.** A boilerplate is code a
  reader copies; without a `LICENSE` file nothing in it could be copied into a
  BSD-3-Clause tree even if the repository came back.
- **If it reappears**, the checklist for reading it is in §7: same five
  questions, same verdict vocabulary, one row if any of them wins.

## 4. The official SDK: what it gives, and the three gaps that matter

### 4.1 What the Support library already does here

This tree compiles `Support/Library/*.cpp` into every `.ofx`
(`templates/minimal-ofx/CMakeLists.txt` lists the translation units), so the
following are already in use, not candidates:

| Support class | What it replaces | Where this tree relies on it |
|---|---|---|
| `OFX::PropertySet` | hand-written `propGet*`/`propSet*` suites | every `describe()` and `describeInContext()` in the six templates |
| `OFX::ImageEffect`, `OFX::Clip`, `OFX::Image`, `OFX::ImageMemory` | image fetching, locking, ownership | `Plugin.cpp` in all six templates (`fetchImage`, `ImageMemory`) |
| `OFX::MultiThread::Processor`, `Mutex`, `AutoMutex` | thread pools and locking | the CPU path (`multiThreadProcessImages`) |
| `OFX::PluginFactoryHelper`, `OFX::Plugin::getPluginIDs` | `OfxGetNumberOfPlugins`/`OfxGetPlugin`/`OfxSetHost` | the single registration hook each template implements |

That table is the answer to "should there be a shared C++ infrastructure layer":
**there already is one, and it is the SDK's.** A layer on top of it would be a
second abstraction over the same C calls, with its own version to keep in step
with the SDK tag - which is why no row proposes one.

### 4.2 Gap: contexts beyond Filter and Generator are never exercised

Five of the six templates register through `OFX::PluginFactoryHelper` with
identifier and version only, i.e. the Support library's default **Filter**
context; `templates/minimal-generator-ofx` names `Generator` and is the one
second context this tree builds, with its own clip set, RoD and row mapping. No
template names `Transition`, `Paint` or `Retimer`. The SDK ships examples for
four of those (`Support/Plugins/Generator`, `Transition`, `Retimer`, `Field`,
plus the raw-C `Rectangle`, `Overlay`, `DrawSuite`), and this tree's five-seam
skeleton ([`reference-projects.md`](reference-projects.md) §2) is written from
the Filter side. The three contexts left are where `describeInContext` diverges
again, and nothing here tests them. That is not a defect in the templates - one
effect, deliberately - but it is a real limit on what the "six templates" prove,
and it belongs in the factory's architecture (§8 of
[`ai-plugin-factory.md`](ai-plugin-factory.md)) rather than in a row of its own:
the first Transition template is the row.

### 4.3 Gap: the SDK's licence file and its stale comment disagree

`Support/include/ofxsCore.h` carries an SPDX BSD-3-Clause header and an old
Doxygen comment that still says LGPL; the repository's `LICENSE.md` is BSD-3 and
`Support/README` says the library was relicensed to BSD-3. This tree's
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) already states BSD-3 for
the SDK - correct against the licence file, and worth a sentence there so the
next reader does not re-open the question **[B]**.

### 4.4 Gap: `MultiBundle` - two factories in one module - is untested here

`Support/Plugins/MultiBundle/PluginRegistration.cpp` pushes two static factories
into one module, which is how one `.ofx` can ship several plug-ins. Every bundle
this tree builds carries exactly one. The bundle and export checks
(`scripts/check-artifact.sh`, `testkit/check-ofx-artifact.bat`) look for **two
strong exports** - or three with the optional `OfxSetHost` - not for two registered
plug-ins, so the multi-plugin case would
pass the artifact check while the loader saw one id. Cheap to close with a
negative-control-style stub (`testing-layers.md` §11 lists it with the other
artifact cases).

## 5. `openfx-runner`: a headless rendering host, and what it cannot be

### 5.1 What it is

A scriptable OFX **host** in Rust: a JSON array of commands (load, describe,
create instance, set parameters, render, inspect), each run from the CLI
(`list`, `describe`, `describe-in-context`, `run <file>`), with EXR input and
numbered EXR output per frame. It reads an `.ofx.bundle` with the standard
`Contents/Info.plist` layout, and its test tree carries EXR inputs plus malformed
bundle fixtures. Licence MIT; Rust 1.88 with edition 2024; a small C file for the
OFX variadic calls; optional `metal` and `cuda` features **[B]**.

### 5.2 What it proves, and what it does not

| Question | Fake host (`testkit/fake_host.cpp`) | `openfx-runner` |
|---|---|---|
| Does the plug-in survive the action sequence? | yes, with assertions per action | yes, as a side effect of rendering |
| Does a **third-party** host load and render it? | no - ours, written to our expectations | yes, for the Filter context and float RGBA/Alpha |
| Does the host hand over a GPU queue or stream? | yes, modelled, and it is the only place they are modelled | **device memory, and no stream.** With `--features cuda` it requires `kOfxImageEffectPropCudaRenderSupported` (the CUDA template sets it), copies each input into a `cust` device buffer and allocates the output device-side, and it does not set `kOfxImageEffectPropCudaStream`: the render is the plug-in's own-stream branch. Rendered through it 2026-12-08, the frame is `mae 0, max 0, alpha max 0` and the path log reads `CUDA 64x64 stream=none` **[V]** |
| Image correctness against a golden? | yes, bit-exact and thresholded, whole frame and tiled | yes, decoded float RGBA against a committed source-times-two golden: twelve cases 2026-12-08, each `mae 0`, `max 0`, `alpha max 0` - a padded row, a buffer whose origin is (-8,-8), a 16x16 render window, an input cropped to the RoI, nine frames on one thread and on four, and both message answers **[V]** |
| What it cannot do | - | Filter context only (the other five contexts are advertised but the README says Filter "works"); **float depth only**, RGBA/Alpha; one instance's handles per run; the plugin-facing multithread suite is a stub that calls the function on the caller's thread, while `Render`'s own `MultiThread(n)` chunking is real; no host stream; conformance checking is explicitly not a goal **[B]** |

So it is **not** a replacement for Resolve or Natron - it is a second,
independent host that can run in CI without a GUI, which is exactly the gap
[`testing-layers.md`](testing-layers.md) §10 leaves between our fake host and the
host acceptance script. That is the headless case in `testing-layers.md` §13,
with the limitations above as its acceptance criteria rather than as fine print.
The twelve cases of §5.2 then asked what the 2026-12-05 run could not: a padded row, an origin that is not zero, a render
window smaller than the project, a frame range split over threads, per-action
timers, a message the host is allowed to refuse, and the CUDA path. Each is a
case in `tests/openfx-runner/run.py`, and each closed with a frame equal to its
golden rather than a description of what should happen.

### 5.3 Which layer proves which property

| Layer | Proves | Cannot prove |
|---|---|---|
| Unit tests (L0 in [`testing-layers.md`](testing-layers.md) §2) | the maths, portably and fast | anything about OFX |
| Contract harness + fake host (L3, §5) | the action sequence, pitch arithmetic, RoI and windows, buffers and streams, error codes, **our** stream contract | that a host that is not ours behaves the same |
| A headless third-party host (§5.1) | a host written from the specification loads, describes and renders; EXR round-trip; a padded row, a non-zero origin, a sub-window, a frame range and a refused message (**[V]**, the twelve cases in §5.2) | the contexts and depths it does not implement; a host stream, which it does not set; a tiled frame |
| NatronRenderer (L8) | one real host's one-frame CPU path | a GPU queue, and every other host's quirks |
| Resolve (L8, `tests/resolve/`) | the target host: apply, render, GPU buffers and streams, crash behaviour | other hosts, and only what a row in [`verification-matrix.tsv`](verification-matrix.tsv) records |

The order is the ladder's: each layer is cheap enough to run on every change, and
the expensive ones only answer the questions the cheap ones cannot.

### 5.4 It was built and run here, and the patch is the finding

`cargo --version` answered `command not found` and `rustc --version` the same
(exit 127), so the row's first step was installing Rust **[V]**. The pinned
commit `d245541` then did not compile: `openfx-rs`/`openfx-sys` are not
crates.io packages, `time 0.3.26` fails `E0282` on rustc 1.100.1, and
`OfxStatus` has no `ErrMemory` on Windows. Those are the host's own bugs,
worked around in `tests/openfx-runner/host.patch` and committed beside the
test, not to a floating checkout: the patch also answers an optional OFX 1.4
MessageSuite v2 with null instead of asserting, reports dimension 0 for a
missing property instead of `ErrUnknown`, replaces the panicking memory,
multi-thread and mutex stubs, gives every image a unique identifier, and - the
hunk the 2026-12-08 GPU run added - keeps the CUDA path's host copy alive:
`as_pixels` returned a slice into a `Vec` that was dropped before the render
read it, so a device frame read freed memory and measured values up to `5e34`
and NaN. The host is still Filter-context, float RGBA/Alpha and one instance's
handles per run; its frame range and `MultiThread(n)` chunking are real, and
nine frames on one thread and on four matched the golden in both runs.

## 6. The AE methodology page: the process, not the API

The page is community documentation for building After Effects plug-ins **and**
OFX plug-ins with AI assistance. Its headings: Core Principles, Quality In =
Quality Out, Feature-Driven Development, Test-Driven Workflow, The Planning
Process (Initial Feature List, Ask User Question, Document Critical Technical
Details, Create `PRD.md`), Development Workflow (without automation, then the
"RAPH Loop"), Summary Checklist **[B]**.

Transferable, and already half-present here:

| Practice | Where this tree already has it | What is missing |
|---|---|---|
| Requirements before code | [`checklists.md`](checklists.md) §1's pre-flight questions, the five-seam skeleton | nothing that turns a natural-language spec into those answers, which is stage 1-2 of the factory |
| One feature, one test, run it | the test ladder and the negative controls | a per-feature test template the generator emits (`cmake-and-linking.md` §4) |
| Document data flow, coordinates, memory, threading, edge cases | [`ofx-lifecycle-and-threads.md`](ofx-lifecycle-and-threads.md), [`pixel-formats-and-pitch.md`](pixel-formats-and-pitch.md) | the agent is not made to answer those five questions before it writes code |
| A test that can fail | negative controls (`testkit/negative-controls/`) | applying the same discipline to generated plug-ins |

Not transferable: `PreRender`/`SmartRender`, AE mask checkouts, AE composition
coordinates, AE selectors - they are AE's contract, not OFX's. The page's own
"For OFX Plugins" subsection already says which planning items are OFX-specific
(plugin identity, host capabilities, depths, contexts, action sequence, RoI/RoD,
parameters); that list, not the AE pipeline, is what a factory prompt should
carry.

## 7. Gap analysis: capability by capability

| Capability | This tree today (evidence) | Where the external source is ahead | Verdict |
|---|---|---|---|
| Scaffolding a new plug-in | `tools/new-template.py` emits a template from a JSON spec, reproduces the reference template byte for byte, refuses a leftover parent identity, and `--verify` builds the emitted plug-in, runs its ladder and rejects a GPU import in a CPU-only bundle **[V]** | the boilerplate's premise (unverifiable) | **done 2026-12-04** (`cmake-and-linking.md` §4): the generator emits, verifies and reproduces |
| Headless host for rendering | fake host (ours), `testkit/official-host` (the SDK's own `cacheDemo`, load/describe only), Resolve/Natron by hand | `openfx-runner`: scripted render + EXR | **adopted** (`testing-layers.md` §13), with its limits named |
| Image metrics | MAE and max-pixel against a golden (`tests/resolve/checks.py`), byte-exact contract harness, per-instance IoU (`tools/compare-instances.py`), and since 2026-12-04 PSNR/SSIM with ten committed fixtures and measured floors (`tools/check-fixtures.py`) | - (the prompt's metric list is broader than any of the four sources) | adopted and done 2026-12-04 (`testing-layers.md` §6); not because a source has it |
| Temporal behaviour | one sequence, in the fake host: a keyed parameter is read at `kOfxPropTime`, the second frame must differ from the first, and a time-blind control must fail (`--sequence`) **[V]**; no host application has rendered more than one frame | - | **done** (`testing-layers.md` §6): the harness models time; a host-side sequence still has no case in `tests/resolve/matrix.py`, which renders one frame per case since 2026-12-05 |
| Contexts beyond Filter | none exercised (§4.2) | SDK examples | **no row**: a second context is a template's decision, taken when someone needs it |
| Host coverage | Resolve 21.2.0.5 and NatronRenderer rows in [`verification-matrix.tsv`](verification-matrix.tsv); no Nuke, no SCRATCH | the prompt's list | **row 117**, still open: it needs commercial installs - a user decision |
| GPU failure paths | shapes and pitches over 162 and 164 cases; `-depth`, bounds insets, negative pitch; allocation failure, two factories and an unloadable runtime are controls since 2026-12-04 (`testing-layers.md` §11), while a device loss inside a render still has no test **[V]** | - | **done** (`testing-layers.md` §11) |
| Benchmarks | `tools/bench-frames.py`, `bench_ep.py`, `measure-halo.sh`, `sweep-vram.sh`, numbers in [`performance-model.md`](performance-model.md) and [`runtime-comparison.md`](runtime-comparison.md); nothing runs in CI | - | **done** (`testing-layers.md` §9): a ratio matrix and a committed baseline, CPU-only where CI has no GPU |
| Release engineering | `package.yml` builds and uploads the bundles with `OFXPLUGIN_REQUIRE_ALL=ON`; `check-artifact.sh`, `check-glibc.sh`; since 2026-12-03 the job also writes and verifies a per-file manifest with SHA-256 sums and the licence ledger, and no separate SBOM file is produced **[V]** | - | **done** (`packaging-and-install.md` §3) |
| Agent-level quality | a fixed task set and a score file (`tools/agent-benchmark.py`) | the AE page's process | **done** (`ai-plugin-factory.md` §13) |
| Shared C++ layer | the Support library (§4.1) | - | **rejected** (§9) |

## 8. What this repository already has, so no row rebuilds it

| Already here | Where | Consequence for this analysis |
|---|---|---|
| Six buildable templates, one CMake shape | `templates/*/CMakeLists.txt` | a generator has a target to emit, not a design to invent |
| Fake host with actions, GPU queues, streams | `testkit/fake_host.cpp` | the runner is a second host, not a better one |
| The SDK's own host demo built unmodified | `testkit/official-host` | "a third-party host loads it" is half-answered already - it loads and describes |
| Contract harness with tiled/whole, bounds insets, depths | `testkit/contract_main.cpp` | metrics attach to an existing comparison, not a new runner |
| Golden fixtures and their generator | `templates/onnx-inference-ofx/models/`, `tools/make-testmodels.py` | the fixture matrix (`testing-layers.md` §6, done 2026-12-04: `tests/fixtures/` + `tools/make-fixtures.py`) extends this pattern |
| Negative controls | `testkit/negative-controls/` | the "test that can fail" rule is already enforced |
| Sanitizers, memcheck, TSan, cppcheck, shellcheck in CI | `linux.yml`, `testkit/tsan.supp` | an agent's "tests pass" cannot mean "compiled" |
| Resolve automation + host record | `tests/resolve/`, [`resolve-automation.md`](resolve-automation.md), `verification-matrix.tsv` | host evidence has one authority; row 117 feeds it |
| Artifact and glibc gates | `scripts/check-artifact.sh`, `tools/check-glibc.sh` | release work (`packaging-and-install.md` §3) starts from checks that exist |
| Benchmark scripts and their tables | `tools/bench-frames.py`, [`performance-model.md`](performance-model.md) | `testing-layers.md` §9 adds a matrix and a threshold to `linux.yml`, not a harness; the ratios and their tolerance are `performance-model.md` §1 |
| Per-instance comparison for mask outputs | `tools/compare-instances.py` | an instance comparison has its gate; a real model's does too, since `ai_pipeline_test --model` |
| Sky-box of documented limits | [`verification-status.md`](verification-status.md), [`field-evidence.md`](field-evidence.md) | a factory must read them before promising anything |

## 9. Proposals this analysis rejects, with reasons

- **A shared runtime base class over the Support library.** The Support library
  is the base class (§4.1). A second one would carry the SDK version, the GPU
  backends and the bundle layout into one header, and every template would then
  need it - including the CPU-only one that must not acquire a GPU dependency.
- **One universal image threshold.** Byte-exactness is the right gate where the
  code path is identical (CPU vs CPU), a written tolerance where it is not (GPU
  vs CPU), and a different question again for a model's output. A single number
  would either pass a real regression or fail every GPU run.
- **LPIPS as a CI gate.** It needs a PyTorch stack in a tree whose only Python is
  stdlib plus three ONNX packages, and a perceptual metric's threshold cannot be
  argued from first principles the way a pixel bound can. Research item, not a
  gate ([`ai-plugin-factory.md`](ai-plugin-factory.md) §9).
- **An auto-repair loop without gates.** A loop that compiles and reports
  "validated" is the failure mode the prompt itself names; the factory's gates
  ([`ai-plugin-factory.md`](ai-plugin-factory.md) §3) are the answer, and the
  first gate is the one that refuses to proceed on compile success.
- **Copying anything from a repository with no readable licence.** §3.

## 10. The sources, and what exactly was read

| Source | URL | Read | Not read |
|---|---|---|---|
| `boilerplate_openfx` | <https://github.com/ssoj13/boilerplate_openfx> | the 404 from the API, the web page and the `LICENSE` path; the author's index entry at <https://joss13.net/category/projects> | everything else - there is no tree to read |
| OpenFX SDK | <https://github.com/AcademySoftwareFoundation/openfx> | `LICENSE.md`, `Support/README`, the `Support/include` and `Support/Library` listings, the `Support/Plugins` and `Examples` listings, `install.md`, the 1.5.1 release notes | the programming guide in full; no source was built here (the tag is already vendored by the templates) |
| `openfx-runner` | <https://github.com/nweston/openfx-runner> | `README`, `LICENSE`, `Cargo.toml`, `build.rs`, the `src/` listing (`lib.rs`, `commands.rs`, `suite_impls.rs`, `variadic_functions.c`), the `test/` listing, the commit page | a build at the pinned commit and twelve renders compared to a golden (§5.3: pitch, origin, window, sequence, timers, messages, CUDA); not its other contexts or depths |
| AE methodology | <https://emlcpfx.github.io/ae-sdk-docs/guides/plugin-development-methodology/> | the page's headings and its workflow sections, including the "For OFX Plugins" subsection | its AE-specific API sections, which were read only to say what does not transfer |

## 11. What this analysis does not establish

- It does not establish that `boilerplate_openfx` has nothing to teach: it
  establishes that nothing about it can be read today. If it returns, §7's table
  is the comparison to redo.
- It ran `openfx-runner` at a pinned commit through twelve cases, and those
  renders are **[V]**; its other contexts and depths remain its own
  documentation **[B]**. The host needed its own patch to load a
  support-library bundle and to read a device frame back, and every hunk is
  named rather than treated as another host's behaviour.
- It is not a licence review. It reports the licence files; whether a BSD-3
  tree may copy a given file is a question for whoever ships it.
