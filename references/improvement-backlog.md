# Improvement backlog

Improvements that are worth doing, known to be worth doing, and not done yet -
the list that keeps them from disappearing when a session ends in the middle of
something else. Every row names the document that would own the result, because
a backlog entry that lands nowhere is a wish, not a plan.

## 1. How this list works

- **Where the rows outside this repository come from.** Two projects used the skill end to end and
  wrote their findings down. Both reviews are kept verbatim under
  [`evidence/2026-11-30-feedback/`](../evidence/2026-11-30-feedback/), with the consolidation -
  what was confirmed against this tree, what was already covered, what became a row - in
  [`consolidation.log`](../evidence/2026-11-30-feedback/consolidation.log) beside them. A row from
  that source names the review it came from, and is still a candidate: the review describes
  another project, not this tree.

- **The second pair of reviews (2026-12-10).** Two more projects used the skill end to
  end - an ONNX-backed generator ([`SKILL_FEEDBACK.md`](../evidence/2026-12-10-feedback/SKILL_FEEDBACK.md))
  and a generator built from `templates/minimal-ofx`
  ([`skill-feedback-wordmosaic.md`](../evidence/2026-12-10-feedback/skill-feedback-wordmosaic.md)) -
  and each item they raised was either implemented in this pass or turned into a row.
  [`consolidation.log`](../evidence/2026-12-10-feedback/consolidation.log) says which, and
  names the document that now owns it.

- **The third pair of reviews (2026-12-13).** The PenGPT generator again
  ([`skill-feedback-2026-12-13.txt`](../evidence/2026-12-13-feedback/skill-feedback-2026-12-13.txt))
  and a temporal CUDA effect with a real host run
  ([`SKILL_FEEDBACK.md`](../evidence/2026-12-13-feedback/SKILL_FEEDBACK.md)). The
  items that were verified and fixed are in
  [`triage.md`](../evidence/2026-12-13-feedback/triage.md), beside them, and the
  items below with a 2026-12-13 date come from that triage.

- **The fourth review (2026-12-28).** A temporal OFX filter built with the skill
  on Resolve Studio 21.2.2.9 (Windows) sent a review and later addenda on
  caching, temporal ranges, premultiplied output, viewer overlays and MCP/UI
  automation ([`SKILL_FEEDBACK.md`](../evidence/2026-12-28-feedback/SKILL_FEEDBACK.md)).
  [`triage.md`](../evidence/2026-12-28-feedback/triage.md) says what was checked
  against this tree, what was already covered, what was written down, and which
  rows below come from it.

- **The usability-first direction (2026-12-29).** A usability audit
  ([`usability-audit.md`](usability-audit.md)) and a phased roadmap
  ([`strategic-roadmap.md`](strategic-roadmap.md)) set the order: make the
  existing capability easy to find, start and use before adding autonomous
  engineering. The P0 entry work (positioning, quick start, troubleshooting,
  doctor next steps, examples, `tools/ofx.py`) is implemented in that pass; the
  rows below are what remains open, each with measurable acceptance criteria,
  dependencies, complexity and verification requirements.

- **A row is a candidate, not a claim.** Nothing here describes how the code
  behaves; the documents it points at do that. Where a row quotes a number, the
  number comes from the evidence log beside it and keeps its label.
- **Every row names its owner, its acceptance criteria, its dependencies, its
  complexity and what verifies it.** When the work is done, the evidence goes
  into that document (and `test-runs-and-tools.md` §1 if it was a run) and the
  row is deleted. The backlog must not become a second source of truth: a fact
  that lives only here is a fact nobody will find.
- **Blocked is a status, not a reason to drop the row.** The remaining rows need
  something this machine does not have: a GPU runner and spend policy, an
  administrator, owner-authored held-out checks, or an agent transcript. They
  stay until someone with that resource runs them, because "unmeasured" is the
  honest state and it is easy to lose.
- **Labels carry over.** A row that quotes a number keeps that number's label:
  **[V]** verified here, **[I]** inferred, **[B]** external evidence, **[U]** not
  measured - defined in `cmake-and-linking.md`.
- **Order is by what closes the most, not by size.** The cheap ones at the top
  turn an inference into evidence; the expensive ones need a second machine.

## 2. Open items

| # | Improvement | Why it matters | Owner | Complexity | Acceptance criteria | Depends on | Verification requirements | Status |
|---|---|---|---|---|---|---|---|---|
| 73 | A GPU runner, so the device rows can close without a human | the device runs are hand runs, not jobs: the hybrid mode and the CUDA handover (`cuda-streams-and-memory.md` §4 and §2) are a log someone pasted, and this machine has the card they need. What no machine here supplies is the other half - a host that hands the plug-in a queue (`opencl-backend.md` §3: Resolve answers `opencl=0` and a null `pOpenCLCmdQ` on every run) - and a second card. A self-hosted runner with an NVIDIA GPU and the CUDA toolkit would turn the hand runs into nightly jobs; `windows.yml` already declares which rows it does not run, so the gap is named rather than implied | .github/workflows/, `test-runs-and-tools.md` §1 | L: hardware, a runner registration, and a policy for what a GPU job may spend | service reports Running/Automatic, runner reports online, first `gpu-nightly` run on `main` is green and its URL is recorded in `test-runs-and-tools.md` §1 | owner GitHub login, elevated administrator, workflow pushed to `main` (`.github/workflows/gpu-nightly.yml` header) | the three logs named in the workflow header (auth, service query, run view) cited in `test-runs-and-tools.md` §1 | **not verifiable here in full** - blocked in part, 2026-12-09: the two 2026-12-02 blockers are gone. `gh` 2.106.1 is installed by winget, and a repository-level self-hosted runner `ofx-win-rtx3060` (runner 2.338.2, labels `self-hosted`, `Windows`, `X64`, `cuda`, `gpu`) is registered and answers `online` in the API; it runs from `%USERPROFILE%\actions-runner-ofx` in the logged-in session. `.github/workflows/factory.yml` already selects `[self-hosted, Windows, X64, cuda]` for the benchmark, but with `CPU_ONLY=1`, not as a nightly device-row job. What remains is not hardware: `gh` is installed but not logged in (the stored token lacks `read:org`), a Windows service needs an administrator, and there is no written policy for what a GPU job may spend. Owner must supply: a GitHub login with `read:org` (or admin) for `gh`, an administrator for the Windows service install, and a written policy for what a GPU job may spend. Close with: a nightly job on `[self-hosted, windows, x64, cuda]` for the device rows the runner's own card can close (a second GPU is still not here), the service install, and that policy. **Update 2026-12-28:** `.github/workflows/gpu-nightly.yml` now runs the CUDA and OpenCL template suites and the third-party host's CUDA case on that runner every night, with the spend policy written in its header; the exact commands ran green here on the RTX 3060 (`gpu-nightly-cuda.log`, `gpu-nightly-opencl.log`, `gpu-nightly-runner.log`, `gpu-nightly-runner.json`). **Update 2026-12-29:** the workflow and spend policy stay as written; the exact owner steps are in `.github/workflows/gpu-nightly.yml`, header "Owner steps still open", checked against this machine in [`runner-service.log`](../evidence/2026-12-29-backlog/runner-service.log). **Owner step 1 - GitHub login:** `gh auth login --hostname github.com --git-protocol https --web --scopes "read:org,workflow"` with an account that can manage the repository's runners, then `gh auth status`; this machine has no login. **Owner step 2 - administrator:** elevated PowerShell, because runner 2.338.2 has no `svc.cmd`; the runner has `.runner`, no `.service` and no service, so it must be removed with `config.cmd remove --local` and configured again with `config.cmd --runasservice --replace` under an account that can read `C:\Users\cblinde\actions-runner-ofx` (the service writes `.service` there, outside the project; AGENTS.md rule 7 keeps that with the owner). **Owner step 3 - publish and run:** push `gpu-nightly.yml` to `main`, then `gh workflow run gpu-nightly.yml --ref main`; the cron runs at 03:37 UTC. The row stays open until the service reports Running/Automatic, the runner reports online and a `gpu-nightly` run on `main` is green. |
| 161 | Verify the quick start on Linux/macOS and on a fresh machine with no toolchain | only a Windows 11 clean clone was run for `docs/quickstart.md`; a guide is not tested until another platform and a machine without a configured toolchain follow it | `docs/quickstart.md`, `test-runs-and-tools.md` §1 | S | one Linux and one macOS run of the quick start commands, plus one fresh-machine run with only the listed prerequisites, recorded with platform and exit status | a Linux/macOS machine and a fresh Windows or Linux machine | log each command and output under `evidence/`; cite in `docs/quickstart.md` and `test-runs-and-tools.md` §1 | open, P0 verification gap |
| 162 | AI-agent task routing and a checked template metadata manifest | agents should load the minimum reference set and a machine should read template metadata without parsing prose | `SKILL.md`, `tools/check-docs.py`, `templates/` (manifest location decided by owner) | M | a manifest names each template with context, formats, test command and verification state; the docs gate fails on drift; `SKILL.md` rows map each task to its minimum reference set | none | `check-docs.py --selftest` covers the new rule; docs gate green; no rule duplicated from an owner doc | open, P1 |
| 163 | Extend `tools/ofx.py` with `report` and `diagnose` and machine-readable build/test events | the current verbs cover doctor, examples, init, build, test and validate; a report and a diagnosis verb connect the existing factory/host reports without a new framework | `tools/ofx.py`, `test-runs-and-tools.md` §1 | M | `report` prints one summary from existing report JSON (factory, resolve matrix, fixtures); `diagnose` classifies a preserved log by the categories in `autonomous-validation.md`; both have `--json` and a selftest; both delegate to existing tools | rows 164-168 for full diagnosis; existing report tools | selftest counts grow; a seeded failure log is classified by name; `--help` lists the verbs | open, P1 |
| 164 | Natural-language specification builder with open questions | users describe an effect in prose; the factory needs structured JSON and must not invent missing critical requirements | `tools/factory.py` (drop-in extension), `references/ai-plugin-factory.md`, `references/autonomous-plugin-engineering.md` | L | a description becomes a valid existing-shape spec plus a list of blocking questions; missing critical fields are asked, never guessed; existing specs stay unchanged | row 163; factory runner | factory selftest extended with a complete description, an ambiguous description and a missing answer; G1 refusal still stops a blocking question | open, P1/P2 |
| 165 | Architecture selector and design decision record | a user should see why CPU, CUDA, OpenCL, Vulkan or ONNX was chosen and what was rejected | `tools/factory.py`, `references/autonomous-plugin-engineering.md` | M | chosen architecture matches a real template; every rejected alternative has a one-sentence reason; record written beside the spec and included in `report.json` | row 164; `tools/probe-env.py` facts | factory selftest on one CPU and one GPU spec; capability facts recorded in the report | open, P2 |
| 166 | Resolve host adapter with isolated install, project, render and collect | automated host execution is a differentiator and Resolve Studio is the priority host, but the current prototypes are per-run scripts | `tests/resolve/` (adapter module), `references/resolve-automation.md`, `references/autonomous-plugin-engineering.md` | L | adapter verbs `discover`, `version`, `install`, `prepare_project`, `insert`, `render`, `collect`, `cleanup`; only isolated staging paths touched; user projects, plug-ins and preferences unchanged; result labeled `host-rendered` only when frames are compared | a Studio seat for verification; row 164-165 for the generated bundle | run on one Studio seat with a dedicated test project; recorded output frames, host log, report JSON and cleanup proof in `evidence/` and a new `verification-matrix.tsv` row | open, P2 |
| 167 | Automated visual metric suite and full test material | golden/parity checks and fixtures exist, but a complete report with MAE/RMSE/PSNR/SSIM, per-channel, alpha, alignment, edge and temporal checks does not | `tools/check-fixtures.py`, `tests/fixtures/`, `references/autonomous-validation.md`, `references/testing-layers.md` | L | every metric in `autonomous-validation.md` §3 has a command and threshold; fixtures cover odd/non-square, 4K/8K where possible, depths, alpha, gradients, padded rows, partial windows and HDR where supported; visual inspection never replaces a numeric check | row 166 for host frames on Resolve | selftest shows each metric failing a seeded frame; measured thresholds committed; results referenced from `testing-layers.md` | open, P2 |
| 168 | Failure classification and bounded repair loop | agents should diagnose before editing and stop when confidence is low; unbounded repair risks hiding defects | `tools/factory.py`, `tools/sandbox-run.py`, `references/autonomous-plugin-engineering.md` | L | every failure classified before any edit; repair attempts limited and recorded with patch hash; regression tests kept; acceptance criteria never weakened; destructive/expensive actions need approval; stop reason recorded | rows 163, 166, 167 | seeded fault fixture: classify, narrow patch, rebuild, retest, stop after limit; selftest proves a threshold edit or test deletion is refused | open, P2 |
| 169 | Advanced generator categories | filters, one generator and inference are covered; transforms, compositing, temporal, overlay and detection-head effects need scaffolds with tests first | `templates/`, `tools/new-template.py`, `references/build-workflow.md`, `references/generators.md` | L | each new category is a template with its own ladder and test evidence before the generator accepts it; unsupported contexts still refuse at G2 | row 164-165; template spec coverage | build and test logs in CI per template; `new-template.py --check-spec`/`--check-fork`; docs gate green | open, P2 |
| 170 | Complete performance report per plug-in | existing benchmarks and cost model measure pieces; a cold/warm report across resolutions and stages is missing | `tools/bench-frames.py`, `references/runtime-comparison.md`, `references/performance-model.md` | M | report separates cold start from steady state and covers init, model load, first frame, steady frame, transfers, synchronisation and scaling at 1080p, 4K and 8K where hardware permits, with commands and environment | a device matrix (one RTX 3060 here; more for other GPUs) | measured logs under `evidence/`; numbers linked in `runtime-comparison.md`; no unmeasured claim | open, P2 |
| 171 | Security boundaries for generated code and dependencies | autonomous builds run generated source and fetched dependencies; a Git worktree is not an OS or container boundary | `tools/sandbox-run.py`, `tools/dependency-allowlist.json`, `references/autonomous-plugin-engineering.md` | M | every generated build and host run has resource/time limits, isolated scratch under the project or approved location, pinned dependencies with checked hashes, and a clear boundary statement in the report; unrestricted privileged execution is refused | row 168; available OS isolation mechanism on the build machine | selftest for a limit hit, an unlisted dependency and a tree-change refusal; report states which boundary ran | open, P2 |
| 172 | Additional hosts: Nuke, SCRATCH and others | the roadmap prioritizes Resolve, then Natron, Nuke, SCRATCH; their capabilities differ and must be probed | `references/host-nuke-scratch-natron.md`, `tests/` host adapter, `references/verification-matrix.tsv` | XL | for each added host: version, OS, plug-in version, GPU config, render path, tested formats, parameter behaviour, limits, reproduction command and evidence row; capability probe before any call | row 166 adapter interface; a host installation and licence per host | host log and compared frames under `evidence/`; new matrix row and matching `verification-status.md` record; docs gate green | open, P3 |
| 173 | Reference implementations, example gallery and community material | discoverability beyond the core experience: galleries, short demonstrations, real specifications and tutorials must stay evidence-backed | `references/reference-projects.md`, `docs/examples.md`, `references/competitive-analysis.md` | M | each added reference item has verified source, licence, what was borrowed vs original, and actual host/GPU verification; gallery entries link a reproducible command, not only a screenshot | rows 164-172 for generated examples and host results | licence check recorded in `reference-projects.md`; evidence links; no unverified compatibility claim | open, P3 |

The five published plug-ins were reviews, not imports: no code is copied until its licence is checked, and each result is a written note in `reference-projects.md`, in its "Resolve-specific plug-ins reviewed in depth" table, not a change to a template. The follow-ups those reviews produced are concrete and closed; I did not add rows for pitch/bounds, build paths, Linux CI, device-code checks or thread safety because this tree already tests them. Re-reading `openfx-runner` at the pinned commit after the harness work closed produced what its source does that `competitive-analysis.md` §5.2 said it did not, and the cases its command file can pose that `tests/openfx-runner/run.py` did not. That closed on 2026-12-08 with twelve cases in that harness and the numbers written into `competitive-analysis.md` §5.2, `pixel-formats-and-pitch.md` §1, `roi-tiling-and-render-hints.md` §1, `ofx-lifecycle-and-threads.md` §2, `performance-model.md` §1 and `testing-layers.md` §10-§11; the host's own limits stay its own.

On 2026-12-09 the rows that read `done` were deleted - twenty-eight of them - so
this file is the open list rather than the history of one. The work did not leave
with them: each row's result is in the document its Owner column named, and a row
that was a run is in `test-runs-and-tools.md` §1. Every `row NNN` citation outside
this file used to point into that table; each one now names the document and
section instead, because a number that points at a row nobody can read is worse
than no citation. Rows 138, 147 and 150 closed on 2026-12-15 and were removed: the count table
now derives its numbers from the committed suite logs (`tools/check-docs.py`;
`test-runs-and-tools.md` §1), and the results for 147 and 150 are in
`testing-layers.md` §13 and `generators.md` §9, with their logs in
`evidence/2026-12-15-backlog/`. The remaining row is **not verifiable here in full**, for a reason recorded
in its Status cell. Row 73 now has its nightly job and written spend policy
(`gpu-nightly.yml`, 2026-12-28); its remaining owner steps - GitHub login,
administrator service configuration, push and first run - are separated by name,
with the exact commands in that workflow's header and the 2026-12-29 machine
check in `evidence/2026-12-29-backlog/runner-service.log`. Rows 140
and 144 closed on 2026-12-29: `tools/answer-store.py` composes one held-out
check per task into the project's ignored `.validation/answer-store/v1`
(`ai-plugin-factory.md` §13, `test-runs-and-tools.md` §1,
`evidence/2026-12-29-backlog/answer-store.log`), and the score sums transcript
tokens in and out (`evidence/2026-12-29-backlog/transcript-score.log`). Rows 135 and
154 closed on 2026-12-28 when the Linux CI run at commit `8d4d863` ran the
generator's nine-stage ladder and all six `build.sh` POSIX branches, recorded in
`generators.md` §5 and §7, `test-runs-and-tools.md` §1 and
`evidence/2026-12-28-backlog/linux-suites.log` and `linux-vulkan.log`. Row 135
closed the Linux half; rendering inside a commercial host remains **[U]** in
`generators.md` §7. Rows
156-160 arrived on 2026-12-28 from the temporal-filter review and closed the same
day: their results are in `tests/resolve/README.md`, `resolve-automation.md` §18,
`testkit/README.md`, `temporal-effects.md` §9, `cmake-and-linking.md` §5 and
`packaging-standards.md` §1, with the run logs in
`evidence/2026-12-28-backlog/`. On 2026-12-29 the usability-first pass added
`references/usability-audit.md`, `docs/quickstart.md`, `docs/troubleshooting.md`,
`docs/examples.md`, `tools/ofx.py` and the doctor next-step lines, with
`docs/quickstart.md` run on a clean Windows clone and `tools/ofx.py`
smoke-tested there (`evidence/2026-12-29-usability/quickstart.log`, `cli.log`,
`audit.log`); its remaining phases and verification gaps are rows 161-173.
Row 73 and rows 161-173 remain open.

## 3. What this list does not hold

- **A bug with a reproduction.** That is a fix, not a candidate: it goes into the
  code and its evidence into the owning document in the same change.
- **A verification gap that a document already states.** "No second GPU" is
  written into §5 and into `AGENTS.md` rule 3, so it is visible without this list;
  it is repeated here only because a row is what makes someone schedule it.
- **A preference.** Two ways of writing the same CMake is not an improvement, and
  a row that argues about style crowds out the ones that need a machine.

## Provenance labels

**[V]** verified here, **[I]** inferred, **[B]** external evidence; definitions in
`cmake-and-linking.md`. Nothing in this file carries a label of its own: the rows
point at documents that do, and a row is a candidate rather than a statement about
behaviour.
