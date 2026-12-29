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

| # | Improvement | Why it matters | Owner | Cost | Status |
|---|---|---|---|---|---|
| 73 | A GPU runner, so the device rows can close without a human | the device runs are hand runs, not jobs: the hybrid mode and the CUDA handover (`cuda-streams-and-memory.md` §4 and §2) are a log someone pasted, and this machine has the card they need. What no machine here supplies is the other half - a host that hands the plug-in a queue (`opencl-backend.md` §3: Resolve answers `opencl=0` and a null `pOpenCLCmdQ` on every run) - and a second card. A self-hosted runner with an NVIDIA GPU and the CUDA toolkit would turn the hand runs into nightly jobs; `windows.yml` already declares which rows it does not run, so the gap is named rather than implied | .github/workflows/, `test-runs-and-tools.md` §1 | L: hardware, a runner registration, and a policy for what a GPU job may spend | **not verifiable here in full** - blocked in part, 2026-12-09: the two 2026-12-02 blockers are gone. `gh` 2.106.1 is installed by winget, and a repository-level self-hosted runner `ofx-win-rtx3060` (runner 2.338.2, labels `self-hosted`, `Windows`, `X64`, `cuda`, `gpu`) is registered and answers `online` in the API; it runs from `%USERPROFILE%\actions-runner-ofx` in the logged-in session. `.github/workflows/factory.yml` already selects `[self-hosted, Windows, X64, cuda]` for the benchmark, but with `CPU_ONLY=1`, not as a nightly device-row job. What remains is not hardware: `gh` is installed but not logged in (the stored token lacks `read:org`), a Windows service needs an administrator, and there is no written policy for what a GPU job may spend. Owner must supply: a GitHub login with `read:org` (or admin) for `gh`, an administrator for the Windows service install, and a written policy for what a GPU job may spend. Close with: a nightly job on `[self-hosted, windows, x64, cuda]` for the device rows the runner's own card can close (a second GPU is still not here), the service install, and that policy. **Update 2026-12-28:** `.github/workflows/gpu-nightly.yml` now runs the CUDA and OpenCL template suites and the third-party host's CUDA case on that runner every night, with the spend policy written in its header; the exact commands ran green here on the RTX 3060 (`gpu-nightly-cuda.log`, `gpu-nightly-opencl.log`, `gpu-nightly-runner.log`, `gpu-nightly-runner.json`). **Update 2026-12-29:** the workflow and spend policy stay as written; the exact owner steps are in `.github/workflows/gpu-nightly.yml`, header "Owner steps still open", checked against this machine in [`runner-service.log`](../evidence/2026-12-29-backlog/runner-service.log). **Owner step 1 - GitHub login:** `gh auth login --hostname github.com --git-protocol https --web --scopes "read:org,workflow"` with an account that can manage the repository's runners, then `gh auth status`; this machine has no login. **Owner step 2 - administrator:** elevated PowerShell, because runner 2.338.2 has no `svc.cmd`; the runner has `.runner`, no `.service` and no service, so it must be removed with `config.cmd remove --local` and configured again with `config.cmd --runasservice --replace` under an account that can read `C:\Users\cblinde\actions-runner-ofx` (the service writes `.service` there, outside the project; AGENTS.md rule 7 keeps that with the owner). **Owner step 3 - publish and run:** push `gpu-nightly.yml` to `main`, then `gh workflow run gpu-nightly.yml --ref main`; the cron runs at 03:37 UTC. The row stays open until the service reports Running/Automatic, the runner reports online and a `gpu-nightly` run on `main` is green. |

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
