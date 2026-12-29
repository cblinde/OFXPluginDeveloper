# Gallery: runnable commands, demonstrations and evidence

This page is the command-first index for the repository. Each entry names a
command you can run from a checkout and the checked evidence file that records a
run of that command or of the same workflow. The longer explanation of each
template is in [`examples.md`](examples.md); the shortest first run is in
[`quickstart.md`](quickstart.md).

**Labels:** **[V]** verified in this repository, **[I]** inferred from the tree
or a header, **[B]** external evidence, **[U]** not verified. Host claims are
owned by [`verification-matrix.tsv`](../references/verification-matrix.tsv), not
by this page.

## 1. Template ladders

All commands start at the repository root. On Windows use the template's `.bat`
twin (`build.bat Release` and `test\run-tests.bat Release`); `.bat` and `.sh`
ladders are tested separately.

| Entry | Runnable command | What it shows | Label | Evidence |
| --- | --- | --- | --- | --- |
| Reference gain (CPU filter) | `cd templates/minimal-ofx && ./build.sh && ./test/run-tests.sh` | Smallest host-loadable plug-in: two exports, contract in host profiles | [V] Linux CI and Windows clean clone | [`linux-suites.log`](../evidence/2026-12-28-backlog/linux-suites.log), [`quickstart.log`](../evidence/2026-12-29-usability/quickstart.log) |
| Solid gradient (generator) | `cd templates/minimal-generator-ofx && ./build.sh && ./test/run-tests.sh` | Generator context, no source clip, row order, binary16 and four mask runs | [V] Linux CI | [`linux-suites.log`](../evidence/2026-12-28-backlog/linux-suites.log) |
| Pan transform (transform) | `cd templates/minimal-transform-ofx && ./build.sh && ./test/run-tests.sh` | Whole-pixel pan, edge clamp, identity/shift/clamp goldens; Windows ladder passed, POSIX ladder not yet run | [V] Windows ladder, [U] POSIX ladder | [`transform.log`](../evidence/2026-12-29-parallel/transform.log) |
| Colour composite (compositing) | `cd templates/minimal-composite-ofx && ./build.sh && ./test/run-tests.sh` | Constant-colour blend over the source, opacity, preserved alpha, identity/blend/full goldens; Windows ladder passed, POSIX ladder not yet run | [V] Windows ladder, [U] POSIX ladder | [`composite.log`](../evidence/2026-12-29-continue/composite.log) |
| Crosshair overlay (overlay) | `cd templates/minimal-overlay-ofx && ./build.sh && ./test/run-tests.sh` | Pointwise crosshair overlay, enabled/thickness/intensity, preserved alpha, identity/crosshair/full goldens; Windows ladder passed, POSIX ladder not yet run | [V] Windows ladder, [U] POSIX ladder | [`overlay.log`](../evidence/2026-12-29-audit-fixes/overlay.log) |
| CUDA gain with CPU fallback | `cd templates/minimal-cuda-ofx && ./build.sh && ./test/run-tests.sh` | Device-free suite and GPU kernel harness; add `CPU_ONLY=1` without a GPU | [V] RTX 3060; a second GPU is [U] | [`gpu-nightly-cuda.log`](../evidence/2026-12-28-backlog/gpu-nightly-cuda.log) |
| OpenCL gain | `cd templates/minimal-opencl-ofx && ./build.sh && ./test/run-tests.sh` | Host-queue path, own device path, no-device exit 77; host-provided queue is [U] | [V] device suite on the test machines | [`gpu-nightly-opencl.log`](../evidence/2026-12-28-backlog/gpu-nightly-opencl.log) |
| Vulkan gain | `cd templates/minimal-vulkan-ofx && ./build.sh && ./test/run-tests.sh` | Path policy, contract and Vulkan device suite; commercial host device render is [U] | [V] lavapipe and validation layers | [`linux-vulkan.log`](../evidence/2026-12-28-backlog/linux-vulkan.log) |
| ONNX inference | `cd templates/onnx-inference-ofx && ./build.sh && ./test/run-tests.sh` | Model session, packing, tiling and provider label; requires `ONNXRUNTIME_ROOT` | [V] CPU provider and Windows CUDA provider; arithmetic in a host frame is [U] | [`onnx.log`](../evidence/2026-12-14-windows/onnx.log) |

POSIX commands are the `.sh` ladders; on Windows run `build.bat Release` and
`test\run-tests.bat Release` in the same template directory. Each template also
has a fork or identity spec checked by
[`tools/new-template.py`](../tools/new-template.py); the transform, composite and
overlay templates were added in the row 169 passes and their fork checks are
recorded in [`checks.log`](../evidence/2026-12-29-parallel/checks.log),
[`checks.log`](../evidence/2026-12-29-continue/checks.log) and
[`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log).

## 2. Command-line walkthroughs

| Entry | Runnable command | What it shows | Label | Evidence |
| --- | --- | --- | --- | --- |
| Capability probe | `python tools/ofx.py doctor` | Platform, toolchain, GPU/host capabilities and the next steps for a missing one | [V] Windows smoke test | [`cli.log`](../evidence/2026-12-29-usability/cli.log) |
| Make a new plug-in | `python tools/ofx.py init my-effect` | Writes a child from a template spec with substituted identity; smoke-tested with a staging `--out` directory | [V] Windows smoke test | [`cli.log`](../evidence/2026-12-29-usability/cli.log) |
| Build, test and validate | `python tools/ofx.py build templates/minimal-ofx && python tools/ofx.py test templates/minimal-ofx && python tools/ofx.py validate templates/minimal-ofx` | One entry point over the existing build, test and install-check tools; smoke-tested on a generated plug-in | [V] Windows smoke test | [`cli.log`](../evidence/2026-12-29-usability/cli.log) |
| Summarize reports | `python tools/ofx.py report tests/fixtures/manifest.json` | Fixture manifest summary without opening the file; accepts factory reports and Resolve matrices too | [V] Windows check | [`checks.log`](../evidence/2026-12-29-engineering/checks.log) |
| Classify a failure | `python tools/ofx.py diagnose --text "nvcc: command not found"` | Names the failure category, likely cause, next step and owner document; a clean passing log returns unknown with exit 1 | [V] 29-check self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Specification builder | `python tools/spec-builder.py --selftest` | Deterministic description-to-spec mapper; asks for missing formats, budget and spatial choices (or takes `--pixel-formats`, `--performance-budget`, `--spatial`) and refuses an output outside the project | [V] 27-check self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Factory self-test | `python tools/factory.py --selftest` | Gate predicates, retry bound, timeout, answer store, token accounting and honest boundary state; a full `--spec` run needs a specification and stops at G8 when no host evidence exists | [V] 58-check self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Bounded repair loop | `python tools/repair-loop.py --selftest` | Classification first, realpath containment, protected tests/thresholds/fixtures, bounded attempts, approval gate and stop reasons | [V] 29-check self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Performance report | `python tools/performance-report.py --selftest` | Aggregates measured bench and ONNX logs into cold/warm and scaling reports; keeps measured zeros and refuses outputs outside the project | [V] 28-check self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Sandbox wrapper | `python tools/sandbox-run.py --selftest` | Project-local worktree, tree-change guard, time/memory limits, boundary statement and direct privileged-launcher refusal | [V] 12 checks here (14 on POSIX); not an OS boundary | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Resolve adapter offline test | `python tests/resolve/adapter.py --selftest` | Isolated staging verbs, protected-path snapshot, injected host parameter and the `host-rendered` label gate with a fake host | [V] 20-check offline test; real host run is [U] | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |

## 3. Test and quality gates

| Entry | Runnable command | What it shows | Label | Evidence |
| --- | --- | --- | --- | --- |
| Fixture thresholds | `python tools/check-fixtures.py --selftest` | MAE, RMSE, PSNR, SSIM, per-channel, alpha, boundary, alignment and temporal metrics with seeded failures; `--compare` refuses missing thresholds or profile | [V] 32-case self-test | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Fixture provenance | `python tools/make-fixtures.py --check` | Committed fixtures match their generator byte for byte | [V] 10 fixtures match | [`checks.log`](../evidence/2026-12-29-parallel/checks.log) |
| Visual regression matrix | `python tools/check-fixtures.py --harness templates/minimal-ofx/build/contract_test --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle/Contents/Linux-x86-64/ReferenceGain.ofx` (use `Win64` on Windows) | Runs the committed fixture thresholds through the built contract harness after building the reference template | [V] CI bench job | [`ci-bench.log`](../evidence/2026-12-04-fixtures/ci-bench.log) |
| Plug-in patterns | `python tools/check-patterns.py` | Builds and runs the shared pattern checks with no host | [V] 15 checks | [`patterns.log`](../evidence/2026-12-12-plugin-patterns/patterns.log) |
| Template generator self-test | `python tools/new-template.py --selftest` | Substitution, leftover-name refusal, spec checks and fork checks | [V] 15 checks | [`checks.log`](../evidence/2026-12-29-parallel/checks.log) |
| Documentation gate | `python tools/check-docs.py` | Links, anchors, counts, provenance labels, template/manifest coverage including `pixel_formats` | [V] 0 problems in the tree; 22-fault selftest | [`checks.log`](../evidence/2026-12-29-audit-fixes/checks.log) |
| Full gate | `./run-tests.sh` | Docs, self-tests, template builds and suites on POSIX; device-less machines list skipped device suites by name | [V] Linux CI run | [`linux-suites.log`](../evidence/2026-12-28-backlog/linux-suites.log) |

## 4. What this gallery does not add

- **No new external reference implementations.** The shipped projects already
  reviewed are in [`reference-projects.md`](../references/reference-projects.md);
  no third-party code is copied, and no new licence claim is made here.
- **No screenshots or video demonstrations.** Every entry links a command and a
  measured log. A host render is only claimed where
  [`verification-matrix.tsv`](../references/verification-matrix.tsv) has a row;
  a started host is not a render.
- **No unverified compatibility.** Additional hosts and versions remain covered
  by [`host-nuke-scratch-natron.md`](../references/host-nuke-scratch-natron.md)
  and the backlog; this page does not claim them.
- **Remaining row 173 work:** adding external reference implementations after a
  licence check, host-verified screenshots or short demonstrations, and
  community material beyond these runnable entries.
