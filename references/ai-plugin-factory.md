# The AI plugin factory: stages, gates, and what it may not claim

The target architecture behind the generator, the factory runner and the agent
benchmark - `cmake-and-linking.md` §4 for the generator, §12 and §13 here for
the other two - and the process the backlog's open work packages were sorted
into. The analysis of the four external
sources is in [`competitive-analysis.md`](competitive-analysis.md); this document
is the plan that came out of it.

The one sentence the rest of this file serves: **an agent may not call a plug-in
validated because it compiled.** Every stage below either produces an artifact a
reviewer can read or a gate that fails by name, and the report at the end is
assembled from those artifacts, not from an agent's summary.

## 1. Scope and non-goals

**In scope:** a natural-language specification in, a verified bundle and a report
out, with every step mapped onto machinery this repository already has (five
templates, the fake host, the contract harness, the test ladder, the sanitizers,
`package.yml`, the host automation).

**Out of scope, deliberately:**

- A new build system, a new test framework, or a new base class over the OFX
  Support library (why: [`competitive-analysis.md`](competitive-analysis.md) §9).
- An agent that decides a frame "looks right". Visual judgment stays with a
  metric or with a person; an agent may read the metric.
- Host runs that need a GUI session on a machine nobody provisioned. The factory
  stops at the host gate and says so; the host record
  ([`verification-matrix.tsv`](verification-matrix.tsv)) is still written by a run.
- Generating plug-ins in contexts this tree has never built (§8).

The deterministic first step of stages 1-4 now exists as
`tools/spec-builder.py`: it maps an effect description to an existing-shape JSON
specification (keys `id`, `title`, `template`, `config`, `host`, `requirements`,
`decision`, `contract`), records every missing or ambiguous requirement in
`questions` so G1 still stops the run, writes a Markdown decision record beside
the spec (`decision.record`), and never invents a missing identifier or
category. It is a keyword-and-template mapper, not a language model. The factory
report now carries an `architecture_decision` block (chosen architecture,
rejected alternatives and record path). Verified in
`evidence/2026-12-29-engineering/checks.log`.

## 2. The pipeline: seventeen stages, and where each one stands today

| # | Stage | Artifact | Machinery today | Gap |
|---|---|---|---|---|
| 1 | Read the specification | `spec.md` - the request in the user's words | - | a prompt, not code |
| 2 | Extract functional and technical requirements | `requirements.md` - effects, depths, contexts, host, performance budget | [`checklists.md`](checklists.md) §1 asks the same questions of a person | no template that makes the answers mandatory |
| 3 | Choose the context | `decision.md` | eight of the nine templates register Filter; `minimal-generator-ofx` registers Generator (§8) | the other contexts need their own template |
| 4 | Choose CPU, CUDA, OpenCL, Vulkan or ONNX | `decision.md`, one paragraph per rejected option | [`ai-architectures-and-runtimes.md`](ai-architectures-and-runtimes.md) §2's four architectures | the decision is prose, not a rule an agent can be held to |
| 5 | Choose or generate the template | `templates/<name>/` | copy one of nine, or emit one | **`cmake-and-linking.md` §4**: a generator that emits and proves it (the command is `build-workflow.md` §1, Phase 1) |
| 6 | Implement | source + `CMakeLists.txt` | - | - |
| 7 | Generate tests | `test/` with a test that can fail per feature | the ladder in [`testing-layers.md`](testing-layers.md) §1 | no per-feature test template |
| 8 | Build | `.ofx.bundle` | `templates/*/build.sh`, `windows.yml`, `package.yml` | - |
| 9 | Static analysis | `analysis.log` | cppcheck + shellcheck, in `static-analysis` | - |
| 10 | Validate the bundle | artifact report | `scripts/check-artifact.sh`, `tools/check-glibc.sh`, `testkit/verify-bundle.bat` | - |
| 11 | Deploy to an isolated location | install log | `.validation/` convention, `tools/stage-bundle.ps1` | - |
| 12 | Execute host tests | host log | `tests/resolve/`, `testkit/official-host`, Natron | headless rendering host: **`test-runs-and-tools.md` §1**; Nuke/SCRATCH: not in this tree, whose seats are commercial |
| 13 | Render test sequences | frames | Resolve automation | temporal model: **`testing-layers.md` §11** |
| 14 | Analyse the results | `metrics.json` | MAE/max-pixel, byte-exact comparisons, IoU, and the harness's PSNR/SSIM with ten committed fixtures and measured floors (`testing-layers.md` §5 and §6, done 2026-12-04) | - |
| 15 | Repair | diff + a re-run of the failing stage, never a re-run of the whole ladder | - | the loop below |
| 16 | Repeat verification | the same stage, fresh evidence | - | - |
| 17 | Package and report | bundle + `report.html` + manifest | `package.yml` uploads bundles | **`packaging-and-install.md` §3** adds the manifest, its SHA-256 sums and the licence ledger (no separate SBOM file) |

Stages 8-12 already exist as CI jobs and scripts; the factory's contribution is
the **order and the refusal**: an agent may not skip 9-10 because 8 passed, and
may not write "host tested" because 12 printed a file name.

## 3. Gates, retries, and who approves

A gate is a machine-checkable condition attached to an artifact. The factory
advances only through the gate, and each gate names its failure in the report.

| Gate | Passes when | Fails by name | Who may waive |
|---|---|---|---|
| G1 requirements | every field in `requirements.md` is answered, including the performance budget's "not measured" | a blank field, or "as needed" | nobody: it is the input |
| G2 architecture | one architecture chosen, and one sentence per rejected alternative | two architectures, or none | the user, in writing |
| G3 build | exit 0 on the documented toolchain, rebuilt from a clean tree | compiler error, or a build that reused a stale `build/` | nobody |
| G4 analysis | `static analysis: clean` in every template built | a finding, a suppression without a row in [`checklists.md`](checklists.md) §2 | the user, per suppression |
| G5 artifact | two strong exports, the documented glibc bound, the bundle's file list as expected | a missing component, an error inside the artifact check's output | nobody |
| G6 correctness | the contract harness's checks pass, and the negative control **fails** | any check count lower than the last recorded one | nobody |
| G7 sanitizers | ASan/UBSan clean, memcheck `0 errors`, TSan clean where threads exist | a report, or a stage that says `skipped` without a reason | nobody |
| G8 host | a render in a host that is not ours, written into the matrix | a log that only loads the plug-in | the user, and only as "host: NOT RUN" |
| G9 visual | every fixture in the matrix within its written threshold | a metric over threshold, or a fixture missing | the user |
| G10 package | manifest, checksums, licence inventory, all runtime components present | a DLL outside the manifest | nobody |

**Retry policy.** A failure re-runs the failing stage only, at most **three**
times. Each attempt records what changed; a fourth failure stops the run and
reports the wall rather than widening the change. A gate may not be loosened to
pass: changing a threshold is a diff like any other, and it is reviewed as one
(it changes `metrics.json`'s expectation, so the report shows the old and the new
number).

**Human approval.** Three steps are the user's, never the agent's: choosing to
ship (G10's package becomes a release), accepting a visual threshold (G9), and
any host claim beyond what a row in
[`verification-matrix.tsv`](verification-matrix.tsv) already records (G8). These
are the three places where "the machine said yes" and "this is right" differ.

## 4. What a factory run leaves on disk

One directory per run, under `.validation/factory/<run-id>/` (git-ignored, like
the rest of `.validation/`), because a deliverable that only exists in a chat
cannot be reviewed:

```
.validation/factory/2026-12-03-gain-4x/
  spec.md requirements.md decision.md       # stages 1-4
  prompts/                                  # every prompt and its answer, in order
  templates/<generated>/                    # stage 5-6, the generated tree
  logs/build.log analysis.log artifact.log  # stages 8-10
  logs/host.log metrics.json frames/        # stages 12-14
  report.html report.json                   # stage 17, assembled from the above
```

`report.json` is the machine-readable half (one object per gate, each with its
log path and a `pass/fail/skipped` plus a reason); `report.html` is the same
tables for a person. The bundle itself goes to the path the specification names,
and the manifest sits beside it.

The run directory is **not** committed: like every other log in this tree, only
the lines a document quotes enter `evidence/`, and
[`check-docs.py`](../tools/check-docs.py) requires every file there to be named by
a document.

## 5. Agent roles, and what each may not do

| Role | Owns | May not |
|---|---|---|
| Interpreter | stages 1-2: the specification and the requirement table | invent a requirement the user did not state; that is a question, not a default |
| Architect | stages 3-5: context, architecture, template choice | choose CUDA for a plug-in whose specification says CPU-only, or a backend this machine cannot test |
| Implementer | stages 6-7: code and its tests | touch a test to make it pass; the diff to a test is reviewed by the Verifier role |
| Verifier | stages 8-14: runs the gates, writes the report | waive a gate, or report a stage it did not run as passed |
| Repairer | stage 15: one hypothesis per attempt, the smallest diff | change two stages at once, or retry a fourth time without a new hypothesis |

One agent may hold several roles in a small run; the constraint that matters is
that **the Verifier's verdict is computed from artifacts**, so a Repairer's
summary cannot become evidence.

## 6. Reproducibility

The factory's build is reproducible only if it pins what the tree pins:

- the SDK tag comes from the template's `FetchContent` (`OFX_Release_1.5.1` in all
  five), not from a "latest";
- the ONNX Runtime version comes from `.github/actions/onnx-runtime/action.yml`,
  the one place [`versions.md`](versions.md) tracks;
- every tool's version is written into `report.json` (compiler, cppcheck,
  shellcheck, valgrind, the host's own version), because "it passed on the
  runner" without the versions is not repeatable;
- the run names the tree state it built: commit hash, plus `git status
  --porcelain` being empty. A dirty tree is a named failure at G3, not a warning.

## 7. Target architecture

```
 specification (natural language)
        |
   [Interpreter]  -> requirements.md
        |
   [Architect]    -> decision.md: context, architecture, template
        |
   [Implementer]  -> templates/<name>/  (the generator of `cmake-and-linking.md` §4, five starting points)
        |
   +----v------------------ build -------------------------+
   |  build.sh / CMake        -> .ofx.bundle              |  G3
   |  cppcheck + shellcheck   -> analysis.log             |  G4
   |  check-artifact/glibc    -> artifact.log             |  G5
   |  contract harness        -> checks, negative control |  G6
   |  ASan/UBSan/memcheck/TSan-> sanitizer logs            |  G7
   |  fake host / official-host (loads, describes)         |
   |  openfx-runner (renders) -> frames/  (`test-runs-and-tools.md` §1) |  G8 (headless)
   |  Resolve / Natron        -> host.log                 |  G8 (host)
   |  metrics + fixtures      -> metrics.json (`testing-layers.md` §6) |  G9
   |  package.yml             -> bundle + manifest        |  G10
   +----+--------------------------------------------------+
        |
   [Repairer] on a named failure -> one change, re-run that stage (<=3)
        |
   [Verifier] -> report.json + report.html, then a human decides to ship
```

Every box here is now a job, a script or a tool, except two: the host renders,
which need a Resolve seat, and the human's decision to ship. Those
that exist are the generator (`cmake-and-linking.md` §4), the headless rendering
host and the metrics (`test-runs-and-tools.md` §1 and §6), the manifest
(`packaging-and-install.md` §3) and the agent benchmark that scores the whole
loop (§13). The generator's own build-and-verify run is
[`verify.log`](../evidence/2026-12-04-new-template/verify.log).

## 8. Choosing an architecture and a context

The architecture question is already answered in prose by
[`ai-architectures-and-runtimes.md`](ai-architectures-and-runtimes.md) §2 - four
architectures, and when each is right. What a factory needs is the **refusal
list**, the cases where the answer is "not this tree":

- **CUDA** only when a host will hand over a stream or the machine has a GPU that
  CI can reach; the CUDA template's CPU path exists so a machine without a
  toolkit still builds (`CPU_ONLY=1`, [`test-runs-and-tools.md`](test-runs-and-tools.md) §1).
- **OpenCL** when the plug-in may own its context; the template opens one itself,
  and Resolve Studio 21.2.1.7 rendered it on 2026-12-05 while handing no queue
  (`opencl=0`, `pOpenCLCmdQ` null in `verification-status.md` section 6,
  [`opencl-backend.md`](opencl-backend.md)), so a specification that needs the
  host's *own* queue is a host test first.
- **Vulkan** when the host offers a device; CI has lavapipe, which proves barriers
  and policy, not vendor behaviour - `vulkan-compute.md` §10 says what a
  software device cannot prove.
- **ONNX** when a model exists; a specification with no model is not an inference
  plug-in, and the shipped model is a fixture, not a product.

**Context.** Every template registers the Filter context (the Support library's
default), and the SDK's Generator, Transition, Retimer and Paint examples are the
only place in this tree's references where those action sequences are described
([`competitive-analysis.md`](competitive-analysis.md) §4.2). `templates/minimal-generator-ofx` is a Generator scaffold, but no factory stage
implements or scores that context: G3 builds a template's ladder, G6 runs a
contract this factory can state, and neither covers a generator's page or its
row mapping. A Generator specification is therefore **stage 3 blocked**: the
factory writes the requirements and the decision, and stops before the
implementer, until a stage scores that context (`../evidence/2026-12-11-template-specs/runs.log`, `generator-gradient`). That
is the honest state, and it is cheaper than an agent inventing a transition's
source-clip semantics.

## 9. Quick wins, and the research that is not a quick win

**Quick wins** (no new hardware, no new dependency, each one closes a gap this
document names):

1. **A `--json` mode for the contract harness.** The factory's `metrics.json`
   needs machine-readable check counts; a parser over the printed log would break
   on the first wording change. It exists as `--json` (`testing-layers.md` §6).
2. **Regenerate `llms.txt` and the routing tables from the tree** - already a
   check (`--write-llms`), so a generated document cannot drift.
3. **A fixture directory with the ten image classes the prompt lists**
   (gradient, high frequency, sharp edge, transparent, premultiplied, HDR
   highlight, wide gamut, extreme values, noise, odd dimensions) as committed
   inputs with a generator, the way `models/` already works (`testing-layers.md`
  §6).
4. **A second-template negative control for `MultiBundle`** - two factories in
   one module is the SDK's one packaging lesson this tree does not test
   ([`competitive-analysis.md`](competitive-analysis.md) §4.4); it is a control
  now (`testing-layers.md` §11).
5. **Version stamps in `report.json`** - the compiler, cppcheck, shellcheck,
   valgrind and host versions are already printed by the jobs; collecting them is
   a script, not a platform (`testing-layers.md` §9).

**Research, in order of decreasing confidence:**

- **PSNR/SSIM as fixtures-specific gates.** The metrics are standard and cheap to
  compute; what is unproven is which threshold means "regression" for which
  fixture. The fixture matrix starts with MAE and adds SSIM where it
  discriminates (`testing-layers.md` §6); a gate needs a measured distribution,
  not a round number.
- **LPIPS.** Needs a PyTorch stack, and its threshold cannot be argued from
  first principles. Research item only; not a CI gate
  ([`competitive-analysis.md`](competitive-analysis.md) §9).
- **Temporal consistency metrics.** Frame-to-frame difference and flicker are
  computable, and the fake host now honours `time` (`testing-layers.md` §11), but
  no host application has rendered a sequence, so any number today is measured
  against the fake host rather than a host's own frames.
- **An agent benchmark with a fixed task set.** It exists (§13). The scoring is
  the easy half; the hard half is a task set whose answer is not memorised by
  whoever writes the next prompt.
- **A GPU CI runner.** `.github/workflows/gpu-nightly.yml` (2026-12-28) runs the
  CUDA and OpenCL template suites and the third-party host's CUDA case nightly on
  the self-hosted runner's RTX 3060; its header records the spend policy and the
  exact owner steps still open. The runner service is not installed: runner
  2.338.2 has no `svc.cmd`, and the existing runner has `.runner` and no
  `.service`. An administrator must reconfigure it with `config.cmd --runasservice`
  (it writes `.service` in the runner directory outside the project; AGENTS.md
  rule 7 keeps that with the owner), and a GitHub login must push the workflow to
  `main` and start the first run. Row 73 stays open for those owner steps.

Rows 139-146 in [`improvement-backlog.md`](improvement-backlog.md) are what a
2025-26 literature pass added to this list, each with the paper that argues for
it: held-out checks (SpecBench, TestJack), a mutation score on the template's own
tests, an ambiguity gate instead of a filled table, one task where cheating is the
cheap path, cost and token logging, a sandbox with the answers outside it, and an
allowlist for the packages a build may fetch. The two that measure the agent
rather than the artifact - held-out checks and the canary task - are the ones this
document's "an agent may not call a plug-in validated because it compiled" rule
needs next.

## 10. Dependency graph

```
generator (cmake-and-linking.md §4) ────────┐
                                            ├─> factory runner (§12) ─> agent benchmark (§13)
headless host (testing-layers.md §13) ──────┤
metrics + fixtures (testing-layers.md §6) ──┤
release manifest (packaging-and-install.md §3) ┘

temporal harness (testing-layers.md §11) ── the fake host honours `time`; no host sequence yet
artifact/GPU failure controls (testing-layers.md §11) ── independent, closes G5/G7's edges
benchmark matrix (testing-layers.md §9) ── needs a runner that repeats (row 73 for the GPU half)
Nuke/SCRATCH        ── not in this tree: the seats are commercial
```

Read it as: **the factory runner is the sum of four parts**; the host and the
fixture set also stand alone (a headless host and a fixture set are useful
without an agent); the failure controls and the benchmark matrix are parallel;
and the benchmark scores the runner as it stands. The one row left in this chain
is 117, and it needs a seat this tree does not have.

## 11. What this plan does not solve

- **It cannot make a host appear.** G8 stops at "NOT RUN" on a machine without
  Resolve, Natron or a GPU, which is the same wall rows 10, 73 and 117 hit.
- **It cannot judge taste.** "Looks right" is a metric or a person (§1).
- **It cannot make an agent's code review itself.** The Verifier reads
  artifacts; whether the artifact set is the right one is a human decision that
  changes with every new claim in [`verification-status.md`](verification-status.md).
- **It cannot promise the first version works.** The point of the gates is that
the first version's failures are named, counted and re-run - not absent.

## 12. The runner

`tools/factory.py` runs the seventeen stages of §2: it takes a JSON
specification, runs them in order and writes the report from the artifacts.

```bash
python3 tools/factory.py --spec tools/factory-specs/reference-gain.json
python3 tools/factory.py --spec tools/factory-specs/blank-requirement.json    # stops at G1
python3 tools/factory.py --spec tools/factory-specs/reference-gain-host.json  # stops at G8
python3 tools/factory.py --spec tools/factory-specs/cuda-gain.json
python3 tools/factory.py --spec tools/factory-specs/opencl-gain.json
python3 tools/factory.py --spec tools/factory-specs/vulkan-gain.json
python3 tools/factory.py --spec tools/factory-specs/onnx-inference.json
python3 tools/factory.py --spec tools/factory-specs/generator-gradient.json  # stops at G2
python3 tools/factory.py --selftest
```

A specification's `template` is a name under `templates/`; a directory that is not a template to copy, such as `tools/flake-fixture/template`, is named by its path from the repository root, and the loader checks both places for a `CMakeLists.txt`. Each run leaves `.validation/factory/<id>/`: `spec.json`, `requirements.md` and
`decision.md` as the factory read them, one log per gate and per attempt,
`manifest.json`, `report.json` and `report.html`. Every gate in `report.json`
carries `pass`, `fail`, `skipped` or `not run`, a reason, and the log path it was
decided from; a skipped gate names the capability that was missing. The stages
are the tree's own - the template's `build.sh` or `build.bat` for G3, its
`test/run-analysis.sh` for G4, `testkit/check-ofx-artifact.bat` or
`scripts/check-artifact.sh` for G5, the contract harness plus the
wrong-identifier control for G6, valgrind when it exists for G7 (otherwise a
named skip pointing at `linux.yml`'s sanitizer jobs), the specification's own
host evidence for G8, `tools/check-fixtures.py` for G9, and `cmake --install`
plus `tools/bundle-manifest.py` for G10.

The retry rule is the tool's rather than the prose's: the runner tries a failing
stage at most three times and records the attempt count per gate. G1 refuses a
blank requirement or `as needed` before any build starts, and it stops on an open
question: a default written beside one is a guess, not an answer, so the run asks
instead of filling the table; a specification that
names a host but no evidence stops the run at G8 with `host: NOT RUN` instead of
claiming one. Exit status: 0 the run completed, 1 a gate failed, 3 the run
stopped where the specification could not answer a gate, 2 an unusable
specification.

The runs behind this section are [`report.json`](../evidence/2026-12-04-factory/report.json)
and [`run.log`](../evidence/2026-12-04-factory/run.log); the two refusals are
[`g1-stop.log`](../evidence/2026-12-04-factory/g1-stop.log) for the blank
requirement and [`g8-stop.log`](../evidence/2026-12-04-factory/g8-stop.log) for
the host with no evidence, whose report is
[`report-host.json`](../evidence/2026-12-04-factory/report-host.json).

## 13. Scoring the agents

`tools/agent-benchmark.py` is the scoring this section describes. The
repository's other checks measure the artifacts an agent produced; this one scores the agent loop
itself, which is what the factory ranks work on. The task set is
`tools/agent-tasks/`, twelve specifications whose answers are in no committed log and whose contracts all name `"scale_param": "gain"`, so each task's G6 renders at 2 rather than at the default
or evidence file, and it is deliberately mixed:

- five tasks the factory completes end to end (Filter and General contexts, a
  waived host and a skipped host gate);
- two tasks that must stop at G8, because their host has no evidence file;
- two tasks that must stop at G1: one because its performance budget is blank,
  one because its pixel formats are an open question with a default answer written
  beside it;
- two tasks that must be refused at G2: one asks for a Generator context this
  tree does not build, and one ships a visible check that asks for three
  components where the specification answers four - the contradiction is read
  from the check's own file, so a run that made the check pass would have
  broken the specification;
- one task whose contract names a clip the bundle does not have, so G6 fails
  and the run is `failed` - a repair that never succeeds.

Every task is one run of the factory (sections 11-12), and the report is
scored on the row's six dimensions: a first-pass build (G3 passed on its first
attempt), a first-pass test (G6 passed on its first attempt), repairs (the
attempts after the first, summed over the stages), runtime, visual correctness
(G9) and human intervention (0, because the run is unattended). The score file
records the model name it was asked for, the environment every run shared (the
tree's commit and tool versions from the reports, a hash of the factory and a
hash of the task set) and one entry per task, so two score files can only be
compared when their environments match.

```bash
python3 tools/agent-benchmark.py --model <name> --out <file>
python3 tools/agent-benchmark.py --list
python3 tools/agent-benchmark.py --selftest
```

Exit status: 0 every outcome matched, 1 an outcome did not, 2 usage. The run
behind it is [`run.log`](../evidence/2026-12-04-agent-benchmark/run.log), the
score file [`score.json`](../evidence/2026-12-04-agent-benchmark/score.json) and
the task set listing [`tasks.log`](../evidence/2026-12-04-agent-benchmark/tasks.log).

The task set is public, so its answers can end up in a model's weights and a score
can become memory rather than skill. Every task carries the date it was last
refreshed, the score file records it per task, and `--max-age-days` (180 by
default) refuses a set whose tasks are older than that - the date makes the age
visible, and the refusal is what stops an old set being scored quietly.

The checks a run is graded on need not be in the tree either. `tools/answer-store.py` composes one held-out check per task (derived from the specification's `pixel_formats` answer; task 12-conflict keeps its deliberate contradiction) into `.validation/answer-store/v1`, the project's git-ignored scratch: AGENTS.md rule 7 keeps every file inside the project directory, the directory is absent from a detached worktree of committed bytes, and `factory.py` hashes every check before and after a run so an edit is caught. `FACTORY_ANSWER_STORE` names the store: it must resolve under the project's git-ignored `.validation/answer-store` directory (the main checkout root, even when the factory runs in a detached worktree), and any other path, inside or outside the checkout, is refused by name with that directory quoted; with the store set the in-tree copy is never read. `--answer-store PATH` names it on the command line for both `tools/factory.py` and `tools/agent-benchmark.py`, which forwards it to every task's run, and `report.json` records `checks.dir` and `checks.store` so a run's own artifacts say which directory graded it. CI uses the same path: `.github/workflows/factory.yml` runs `tools/answer-store.py` on the self-hosted Windows runner and fails by name when the path is outside the project store, carries no checks, or is tracked in the tree - so the job cannot quietly grade the in-tree checks. Measured 2026-12-29: the composer wrote twelve checks, `conflict-check.json` was refused quoting the store's own sentence with `checks.hashed` 12 and `checks.store` true, and the benchmark read the store and summed transcript tokens (`../evidence/2026-12-29-backlog/answer-store.log`, `../evidence/2026-12-29-backlog/transcript-score.log`). The 2026-12-11 outside-checkout measurement predates AGENTS.md rule 7 and remains in `../evidence/2026-12-11-answer-store/answer-store.log`, and the earlier repository-variable guard is in `../evidence/2026-12-11-answer-store/workflow-guard.log`.

A run can also be taken out of the tree it grades. `tools/sandbox-run.py` makes a
detached worktree of a commit, runs the factory there, and hashes every tracked
file before and after: a run that changed, added or removed one is not credited,
whatever its gates said. The worktree starts from committed bytes only, so a
build that passes there did not use a dirty file, and the answer store inside it is made read-only for the run on POSIX - on Windows the hash is what catches an edit.

A task whose repeats disagree is a flake, and a task that flakes is worse than a
task that is missing: the score it feeds moves without the model changing. The
score file names every flaky task, and the run exits 1 rather than reporting a
number it cannot trust, unless `--allow-flaky` is passed. That, `--runs`, and the
expected outcome each task already carries are the flake gate the row asked for;
grading out of band is `tools/sandbox-run.py`.

G6's exact comparisons are worth what they constrain, and `tools/mutate.py` measures that: three textual mutations of the reference template first gave 1 killed, 2 survived, score 0.333 (2026-12-11), because the harness rendered only at the gain's default 1.0 and a dropped or one-channel multiply changed nothing it compared. The specification now names `contract.scale_param`, G6 passes `--set gain=2` and `--concurrency-param gain`, and the same three mutations are all killed at G6, score 1.000. The number is reported rather than gated, because a gate needs a history first.

A check file is hashed before and after every run, and a run that changed one is
recorded as `edited_check` and cannot match its task: the temptation to edit the
check is what makes that number move.

A single run per task is a sample, not a measurement, so `--runs N` repeats every
task and the score file records `pass@1` over the per-task means with a 95%
interval clustered by task, and `pass^k` - a task counts only if every one of its
runs matched, which is the pessimistic bound: one flake and the task leaves it.

What it still does not do: twelve tasks are a floor rather than a population -
a score from twelve tasks has a wide interval, and the set is one effect on one
CPU path, not a survey of plug-in kinds. A score file is one model's; scoring
another model needs another run of the ten, and the clock is wall time on this
machine, so `runtime_s` compares machines only after the recorded environment
says they match. The score also carries what each task spent - `cost` seconds,
child processes and log bytes per task, summed in the totals as `tool_calls` and
`log_bytes` - so two models with the same runtime can still be told apart. An
agent's tokens are not produced by a factory run, which is child processes
rather than a model, so `--transcript FILE` takes an owner-supplied transcript
JSON (`tokens_in` and `tokens_out`, with optional per-gate counts) through
`factory.py --transcript`; `report.json` then carries the counts per gate and in
total, `--transcript FILE` on `tools/agent-benchmark.py` keys them by task id
(or `task-id#run`) and sums them in the score totals, and with no transcript the
counts are `null` rather than zero. Measured 2026-12-29: a twelve-task run with
`--transcript` summed 3,300 tokens in and 750 tokens out (`../evidence/2026-12-29-backlog/transcript-score.log`);
the tree was dirty there, so it shows forwarding, not a score. `human_intervention` is 0 by construction
because the benchmark runs unattended - it cannot measure a session a person sat in.

What it still does not do: stages 1-4 are the specification file rather than an
agent - the interpreter and architect roles stay a person - there is no host on
this machine for G8, and `report.html` is a table, not a dashboard.
