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

- **A row is a candidate, not a claim.** Nothing here describes how the code
  behaves; the documents it points at do that. Where a row quotes a number, the
  number comes from the evidence log beside it and keeps its label.
- **Every row names its owner.** When the work is done, the evidence goes into
  that document (and `test-runs-and-tools.md` §1 if it was a run) and the
  row is deleted. The backlog must not become a second source of truth: a fact
  that lives only here is a fact nobody will find.
- **Blocked is a status, not a reason to drop the row.** The remaining rows need
  something this machine does not have: a Linux runner, a second GPU or host UI,
  an administrator and a spend policy, owner-authored held-out checks, or an
  agent transcript. They stay until someone with that resource runs them, because
  "unmeasured" is the honest state and it is easy to lose.
- **Labels carry over.** A row that quotes a number keeps that number's label:
  **[V]** verified here, **[I]** inferred, **[B]** external evidence, **[U]** not
  measured - defined in `cmake-and-linking.md`.
- **Order is by what closes the most, not by size.** The cheap ones at the top
  turn an inference into evidence; the expensive ones need a second machine.

## 2. Open items

| # | Improvement | Why it matters | Owner | Cost | Status |
|---|---|---|---|---|---|
| 73 | A GPU runner, so the device rows can close without a human | the device runs are hand runs, not jobs: the hybrid mode and the CUDA handover (`cuda-streams-and-memory.md` §4 and §2) are a log someone pasted, and this machine has the card they need. What no machine here supplies is the other half - a host that hands the plug-in a queue (`opencl-backend.md` §3: Resolve answers `opencl=0` and a null `pOpenCLCmdQ` on every run) - and a second card. A self-hosted runner with an NVIDIA GPU and the CUDA toolkit would turn the hand runs into nightly jobs; `windows.yml` already declares which rows it does not run, so the gap is named rather than implied | .github/workflows/, `test-runs-and-tools.md` §1 | L: hardware, a runner registration, and a policy for what a GPU job may spend | **not verifiable here in full** - blocked in part, 2026-12-09: the two 2026-12-02 blockers are gone. `gh` 2.106.1 is installed by winget, and a repository-level self-hosted runner `ofx-win-rtx3060` (runner 2.338.2, labels `self-hosted`, `Windows`, `X64`, `cuda`, `gpu`) is registered and answers `online` in the API; it runs from `%USERPROFILE%\actions-runner-ofx` in the logged-in session. `.github/workflows/factory.yml` already selects `[self-hosted, Windows, X64, cuda]` for the benchmark, but with `CPU_ONLY=1`, not as a nightly device-row job. What remains is not hardware: `gh` is installed but not logged in (the stored token lacks `read:org`), a Windows service needs an administrator, and there is no written policy for what a GPU job may spend. Owner must supply: a GitHub login with `read:org` (or admin) for `gh`, an administrator for the Windows service install, and a written policy for what a GPU job may spend. Close with: a nightly job on `[self-hosted, windows, x64, cuda]` for the device rows the runner's own card can close (a second GPU is still not here), the service install, and that policy |

| 140 | The factory's checks are the same tests the agent can read, so a passing run can prove the tests are weak | Every gate the factory trusts is in the tree the agent edits: the contract harness, the fixture floors, the task's expected outcome in `tools/agent-tasks/`. Held-out grading exists because a visible suite saturates: **SpecBench** (2026) gave agents a spec plus per-feature visible tests and graded on held-out tests that compose the features - every frontier agent passed the visible suite, and the gap grew 28 points per 10x code size (**[B]** arXiv 2605.21384). **TestJack** (2026) evolved per-trial tests and refuted 34.4% of passing trials; **UTBoost** (ACL 2025) reclassified 345 "passed" patches as wrong and moved 18 leaderboard ranks. The factory's own answer - the negative control at G6 and the impossible task at G2 - names a refusal, not a hidden check | `tools/agent-benchmark.py`, `ai-plugin-factory.md` sections 3 and 13, `testing-layers.md` section 1 | L: a held-out composer that derives checks from the specified behaviour and never enters the run tree, plus one held-out check per task | **not verifiable here** - partly done 2026-12-11: `FACTORY_ANSWER_STORE` reads every named check from a directory outside the checkout (refused by name when it resolves inside it) and never opens the in-tree copy, proven by the self-test and by a run whose in-tree check contradicts the specification while the store's agrees. **Decision proposed 2026-12-11:** `C:\ofx-answer-store\v1`, outside the checkout and the same path on the runner, named by `--answer-store` or `FACTORY_ANSWER_STORE`, with the owner authoring the checks there. A run with that path read the store and completed, and the store's own sentence appeared in a refusal when it disagreed (`evidence/2026-12-11-answer-store/answer-store.log`). **Done 2026-12-11:** task 09-same-effect is graded from a check that exists only at `C:\ofx-answer-store\v1\tools\factory-specs\checks\09-same-effect.json`. Without the store the run stops at G2 with `the check file cannot be read` and exit 3; with it the task completes at 126 contract checks (`evidence/2026-12-11-held-out/task09.log`). Open on one thing only: a held-out check for the other eleven tasks, authored where the run tree cannot reach them - an owner-side act, since a check written here can be read here. Owner must supply: the eleven remaining held-out check files in the answer store outside the checkout |
| 144 | The score records wall time but not what a run cost | Two runs of the same task can differ by up to 30x in tokens, and accuracy peaks at intermediate cost then saturates (**[B]** arXiv 2604.22750); agent logs now carry tokens, cache hits, tool calls and the termination reason as first-class fields (**[B]** AgentLens, EMNLP Industry 2026; AgentLogs, arXiv 2608.29204). `score.json` has `runtime_s` and the environment hash, so two models can look equal while one spent an order of magnitude more. The factory's report says which gate passed; it does not say what the attempt cost | `tools/agent-benchmark.py`, `tools/factory.py` | S: tokens in, tokens out, tool calls and cost per gate in `report.json`, summed per task in the score | **not verifiable here** - partly done 2026-12-11: `report.json` now carries a `cost` block (wall seconds, child processes and log bytes, per gate and in total) and the score carries it per task with `tool_calls` and `log_bytes` in its totals; open: tokens in and out, which need an agent transcript the factory does not produce - it runs child processes, not a model. Owner must supply: agent transcripts that expose tokens in and out for the scored runs, or a decision to score only process cost |
| 135 | The generator template: what runs on Windows, what still needs a host or Linux | Nine stages run on this machine today, all from `templates/minimal-generator-ofx/test/run-tests.bat`: the build and the artifact inspection; `test/half_test.cpp`, which compares the documented binary16 conversion with the F16C instruction over 1,158,765 values; 88 contract checks in two image layouts; the committed golden; two controls that must fail (the upside-down golden, the top-origin host); and four mask runs - `Alpha` in bounds, `Alpha` with the bounds inset, `RGBA`, and an unsupported `RGB` mask that must be refused - at 100, 104, 102 and 76 checks with 0 failed, which is what makes the mask rules of `generators.md` section 2 measured rather than inferred. `windows.yml` runs the same script, so CI repeats all nine. `openfx-runner` renders the template through its Generator path at 64x48 against `test/golden-gradient.bin` (mae 0.0 and max 0.0), recorded in `verification-matrix.tsv` and `generators.md` section 7; what is *not* run here: no Resolve, Nuke, SCRATCH or Natron session has rendered the template, and `test/run-tests.sh` has never run on Linux (see `linux.yml`); the root `./run-tests.sh` runs this ladder in its Windows branch (proved: `./run-tests.sh` reached it and it exited 0) but not in its POSIX branch, because that branch would run the shell ladder that has never run on Linux - a Linux runner is the missing dependency, not a stub | `generators.md` section 7, `.github/workflows/linux.yml`, `verification-matrix.tsv` | M: a host seat for the render; a Linux runner for the ladder | **not verifiable here** - partly done 2026-12-15: Windows ladder evidence at `evidence/2026-12-10-feedback/half-test.log` and `evidence/2026-12-10-feedback/mask-runs.log`; host render proved through `openfx-runner` ([`render-templates.log`](../evidence/2026-12-15-backlog/render-templates.log), [`render-templates.json`](../evidence/2026-12-15-backlog/render-templates.json)); open: Linux ladder. Owner must supply: a Linux machine or runner with cmake, ninja and a C++ compiler to run `test/run-tests.sh` and the root POSIX branch |
| 154 | The `build.sh` generator and configuration work is Windows evidence only | The six `build.sh` scripts (one per template) that now name a generator, a platform and a configuration were validated on this machine, and every log behind that change is Windows (`evidence/2026-12-13-vulkan-config/`, `evidence/2026-12-14-windows/`). Under a single-config generator such as Unix Makefiles or Ninja the `-A` branch never runs and `cmake --build` ignores `--config`, so the POSIX path should be unchanged in shape - and nothing here has run it. This machine has no `cc` and no `g++`, so the `test/run-tests.sh` ladders stay unrun here; `linux.yml` already says that per template in its `not built here:` lines. Linux is the next platform by the 2026-12-14 request, taken after Windows passes | `.github/workflows/linux.yml`, `maintaining-this-skill.md` section 2 | M: a Linux runner with cmake, ninja and a C++ compiler, then one gate run for each branch that script selects | **not verifiable here** - open, deferred by the 2026-12-14 request ("at first ... windows, linux will be another step"). Windows evidence for that pass: the whole gate in [`run-tests.log`](../evidence/2026-12-14-windows/run-tests.log), the inference template on its CPU path in [`onnx.log`](../evidence/2026-12-14-windows/onnx.log), and the runtime download with its pinned hash in [`fetch-ort.log`](../evidence/2026-12-14-windows/fetch-ort.log). Owner must supply: a Linux machine or runner with cmake, ninja and a C++ compiler to run each `build.sh` branch and the POSIX gate |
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
`evidence/2026-12-15-backlog/`. The rows before 156 are **not verifiable here**,
for a reason recorded in its Status cell: row 73 (a GitHub login, a Windows
administrator and a spend policy; the runner is registered and `factory.yml`
already uses its labels for the CPU-only benchmark), rows 135 and 154 (no Linux
runner or toolchain on this Windows machine), and rows 140 and 144 (the eleven
held-out checks must be authored outside the checkout; token counts need an
agent transcript the factory does not produce, or an owner decision to score
only process cost). Rows 156-160 arrived on 2026-12-28 from the temporal-filter review and closed
the same day: their results are in `tests/resolve/README.md`,
`resolve-automation.md` §18, `testkit/README.md`, `temporal-effects.md` §9,
`cmake-and-linking.md` §5 and `packaging-standards.md` §1, with the run logs in
`evidence/2026-12-28-backlog/`. Only the blocked rows above remain.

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
