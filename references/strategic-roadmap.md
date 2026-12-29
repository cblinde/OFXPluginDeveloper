# Strategic roadmap: usability first, autonomous engineering second

This roadmap turns the usability-first direction into phases with acceptance
criteria and verification requirements. It does not claim that a phase is done:
what exists in the tree is owned by its document, what ran is in
[`verification-matrix.tsv`](verification-matrix.tsv) and
[`verification-status.md`](verification-status.md), and open work is a row in
[`improvement-backlog.md`](improvement-backlog.md).

**Labels:** **[V]** verified in this repository; **[I]** inferred from the tree
or a header; **[B]** external evidence; **[U]** not verified.

## 1. Current capabilities

| Capability | State | Owner |
| --- | --- | --- |
| Six buildable OFX templates: CPU filter, generator, CUDA, OpenCL, Vulkan, ONNX inference | Implemented and built in CI **[V]** | `templates/`, [`test-runs-and-tools.md`](test-runs-and-tools.md) |
| Shared fake-host contract, artifact checks, parity and golden checks | Implemented and run in CI **[V]** | `testkit/`, [`testing-layers.md`](testing-layers.md) |
| Documentation gate, provenance gate, split-loss registry and ledger | Implemented, green **[V]** | `tools/check-docs.py`, [`maintaining-this-skill.md`](maintaining-this-skill.md) |
| Machine capability probe | Implemented with self-test and `--json` **[V]** | `tools/probe-env.py` |
| Template generator from a JSON spec | Implemented with `--check-spec`, `--check-fork`, `--verify` **[V]** | `tools/new-template.py`, [`build-workflow.md`](build-workflow.md) |
| Factory runner with ten gates, reports and answer store | Implemented with self-test **[V]** | `tools/factory.py`, [`ai-plugin-factory.md`](ai-plugin-factory.md) |
| Nightly GPU device job | Workflow and spend policy written; first scheduled run waits on owner steps **[I]** | `.github/workflows/gpu-nightly.yml`, backlog row 73 |
| Resolve automation | Prototype and tested API probes on one Studio seat **[V]**; autonomous pipeline not built | [`resolve-automation.md`](resolve-automation.md), `tests/resolve/` |
| Documentation for a first-time user | Added in this pass: quick start, troubleshooting, examples, this roadmap **[V]** | [`../docs/quickstart.md`](../docs/quickstart.md), [`../docs/troubleshooting.md`](../docs/troubleshooting.md), [`../docs/examples.md`](../docs/examples.md) |
| Thin entry command | Added in this pass: `doctor`, `examples`, `init`, `build`, `test`, `validate` **[V]** | `tools/ofx.py` |

## 2. Missing capabilities

| Gap | Why it matters | Phase |
| --- | --- | --- |
| Natural-language specification to structured JSON with missing-requirement questions | The factory takes a JSON specification; a user describes an effect in prose | 7 |
| Architecture selection with a written decision record | Users should see why CPU, CUDA, OpenCL, Vulkan or ONNX was chosen | 7 |
| More generator categories (transforms, compositing, temporal, overlays, detection heads) | Current templates cover filters, a generator and inference; other categories need new scaffolds | 11 |
| Reusable host adapter for Resolve and other hosts | Automated host execution is a sequence of scripts today, not one interface | 8 |
| Automated visual and semantic checks with deterministic metrics | Golden and parity checks exist; a complete metric suite and report do not | 9 |
| Failure classification and bounded repair loop | Diagnosis is manual today; repair must be narrow, logged and reversible | 10 |
| Performance report per plug-in | Frame benchmarks and cost model exist; a complete cold/warm report does not | 11 |
| Additional hosts and a compatibility matrix beyond Resolve/Natron/third-party host | Compatibility needs evidence per host version and GPU | 12 |
| Security boundary beyond a Git worktree sandbox | `tools/sandbox-run.py` detects tree changes; it is not an OS or container boundary | 10/12 |

## 3. Proposed architecture

The platform keeps the existing factory as the engine and adds thin layers
around it. The component view and interfaces are in
[`autonomous-plugin-engineering.md`](autonomous-plugin-engineering.md); the
compatibility plan is in [`factory-evolution.md`](factory-evolution.md).

```text
user intent
  -> specification (JSON + open questions)
  -> architecture decision record
  -> existing factory gates G1..G10
  -> bundle + manifest
  -> host adapter (Resolve first): install, project, render, collect
  -> validation report (source, binary, contract, device, host, visual, performance)
  -> diagnosis -> bounded repair -> revalidation
```

Nothing in this chain may skip a gate or upgrade a result label: a built bundle
is not a rendered host result, and a host start is not a host render.

## 4. Phases, priorities and dependencies

| Phase | Objective | Priority | Depends on | Complexity |
| --- | --- | --- | --- | --- |
| 0 | Repository and user-journey audit | Critical | nothing | S |
| 1 | README positioning and maturity overview | Critical | phase 0 | S |
| 2 | Quick start and first-plugin experience | Critical | phase 0, machine with a toolchain | M |
| 3 | Setup diagnostics and actionable errors | Critical | phase 2 | M |
| 4 | Simplified workflows and examples | Critical | phase 2 | M |
| 5 | AI-agent usability: task routes, minimal context, manifest | High | phases 1-4 | M |
| 6 | Consistent CLI entry point | High | phases 2-3 | M |
| 7 | Unified specification and generation pipeline | High | phase 6, factory runner | L |
| 8 | Resolve host execution adapter | High | phase 7, Studio seat for verification | L |
| 9 | Automated rendering and visual validation | High | phase 8, committed fixtures | L |
| 10 | Failure diagnosis and bounded repair | High | phases 8-9, sandbox limits | L |
| 11 | Advanced generation and performance reports | Medium | phase 7, benchmark tools | L |
| 12 | Additional hosts and community material | Medium | phase 8, host installations | XL |

Complexity: S is days, M is one to two weeks, L is several weeks, XL needs a
host machine or seat per host.

## 5. Acceptance criteria per phase

- **Phase 1 (done in this pass):** the README first screen gives the value
  statement, audience, quick start, workflow sketch and maturity table; every
  planned item says planned and links its owner.
- **Phase 2 (started in this pass):** a clean clone reaches a passing contract
  test through `docs/quickstart.md`; the guide states what each stage proves
  and what it does not; on a second operating system it must be run and logged.
- **Phase 3 (started in this pass):** `docs/troubleshooting.md` covers the
  common setup, build, bundle, host and test failures; `probe-env.py` prints
  the next action for a missing capability; error codes stay stable where a
  tool already uses them.
- **Phase 4 (started in this pass):** `docs/examples.md` has one example per
  template with commands, expected output, limits and verification status;
  `tools/ofx.py examples` lists them.
- **Phase 5:** `SKILL.md` routes by task and names the minimum reference set;
  a machine-readable template manifest exists and is checked by the docs gate;
  no rule is duplicated where one owner already holds it.
- **Phase 6 (started in this pass):** `tools/ofx.py --help` lists every verb;
  every verb delegates to an existing tool; exit codes distinguish usage (2),
  missing prerequisite (1) and success (0); CI uses non-interactive mode.
- **Phase 7:** a free-text effect description becomes a JSON specification
  with open questions listed, never silently invented; the factory rejects an
  incomplete specification at G1; an architecture decision record names the
  chosen path, rejected alternatives and their reasons.
- **Phase 8:** a Resolve adapter can install, open a dedicated project, insert
  the plug-in, render a range and collect logs and frames, with no change to
  user projects or preferences; a host result is only labeled rendered when
  frames were compared.
- **Phase 9:** deterministic metrics cover exact equality, MAE, RMSE, PSNR,
  SSIM, channel and alpha difference, alignment and temporal consistency; a
  report names each metric and threshold; optional visual inspection never
  replaces a numeric check.
- **Phase 10:** each failure is classified before repair; repair attempts are
  bounded; every patch is recorded; regression tests are preserved; destructive
  or expensive actions need approval; the loop stops when confidence is low.
- **Phase 11:** performance reports separate cold start from steady state and
  cover initialization, model load, first frame, steady frame, transfers and
  scaling at 1080p, 4K and 8K where hardware permits, with no unmeasured claim.
- **Phase 12:** each additional host has a version, OS, plug-in version, GPU
  configuration, render path, tested formats, limits, reproduction commands and
  evidence entry in the matrix.

## 6. Verification requirements

Every phase ends with the same proof discipline:

- commands that ran, their platform, date and log under `evidence/`;
- a row in the owning document and in the backlog only while open;
- labels that match the strongest thing actually run; a compile-only result
  never claims a host render;
- the docs gate green, the provenance gate green and no weakened test
  threshold;
- a no-go statement: what the phase did not verify, and what it would take.

## 7. What must not be reordered

Usability phases 0-4 come before autonomous work because an autonomous pipeline
that is hard to start, hard to diagnose or undocumented multiplies confusion
instead of removing it. The only technical reason to move a later phase earlier
would be a safety boundary (for example, restricting what generated code may
execute); record that reason in the backlog row before reordering.
