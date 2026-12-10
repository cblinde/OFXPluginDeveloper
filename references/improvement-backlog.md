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

- **A row is a candidate, not a claim.** Nothing here describes how the code
  behaves; the documents it points at do that. Where a row quotes a number, the
  number comes from the evidence log beside it and keeps its label.
- **Every row names its owner.** When the work is done, the evidence goes into
  that document (and `testing-layers.md` §13 if it was a run) and the
  row is deleted. The backlog must not become a second source of truth: a fact
  that lives only here is a fact nobody will find.
- **Blocked is a status, not a reason to drop the row.** Four of these need
  hardware, a runner registration or a commercial seat that this machine does not
  have. They stay until someone with that machine runs them, because
  "unmeasured" is the honest state and it is easy to lose.
- **Labels carry over.** A row that quotes a number keeps that number's label:
  **[V]** verified here, **[I]** inferred, **[B]** external evidence, **[U]** not
  measured - defined in `cmake-and-linking.md`.
- **Order is by what closes the most, not by size.** The cheap ones at the top
  turn an inference into evidence; the expensive ones need a second machine.

## 2. Open items

| # | Improvement | Why it matters | Owner | Cost | Status |
|---|---|---|---|---|---|
| 10 | Measure on a second GPU and a second driver | every CUDA number in this repository comes from one RTX 3060 with one driver; `EXHAUSTIVE`'s plan choice is the place where that matters | `onnx-and-tensorrt.md` §5, `AGENTS.md` rule 3 | another GPU | blocked: one GPU. `nvidia-smi -L` lists `GPU 0: NVIDIA GeForce RTX 3060` and `--query-gpu=index,name,driver_version,memory.total` answers exactly one row (`0, NVIDIA GeForce RTX 3060, 621.40, 12288 MiB`), so there is no second card and no second driver to run against (`../evidence/2026-12-02-windows/backlog-blockers.log` section 1). Close with: the same CUDA runs on a second GPU and a second driver, in the table form `onnx-and-tensorrt.md` section 5 uses |
| 44 | Template: a Metal image effect for Apple hosts | OFX 1.5 carries Metal buffer and texture handover, and every GPU path in this repository is Windows or Linux; a Metal template covers Resolve and Nuke on macOS, which is the part of the host list nothing here can reach | `cmake-and-linking.md` | a Metal build and a host run | blocked: no Apple machine and no Metal toolchain - `where.exe metal` and `where.exe xcrun` find no file and `uname -s` answers `MINGW64_NT-10.0-26300` (`../evidence/2026-12-02-windows/backlog-blockers.log` section 4). Close with: a macOS host with the Xcode command-line tools, a Metal build of the template and one host run in Resolve or Nuke, written into `../references/verification-matrix.tsv` |
| 73 | A GPU runner, so the device rows can close without a human | the device runs are hand runs, not jobs: the hybrid mode and the CUDA handover (`cuda-streams-and-memory.md` §4 and §2) are a log someone pasted, and this machine has the card they need. What no machine here supplies is the other half - a host that hands the plug-in a queue (`opencl-backend.md` §3: Resolve answers `opencl=0` and a null `pOpenCLCmdQ` on every run) - and row 10's second card. A self-hosted runner with an NVIDIA GPU and the CUDA toolkit would turn the hand runs into nightly jobs; `windows.yml` already declares which rows it does not run, so the gap is named rather than implied | .github/workflows/, `testing-layers.md` §13 | L: hardware, a runner registration, and a policy for what a GPU job may spend | blocked in part, 2026-12-09: the two 2026-12-02 blockers are gone. `gh` 2.106.1 is installed by winget, and a repository-level self-hosted runner `ofx-win-rtx3060` (runner 2.338.2, labels `self-hosted`, `Windows`, `X64`, `cuda`, `gpu`) is registered and answers `online` in the API; it runs from `%USERPROFILE%\actions-runner-ofx` in the logged-in session. What remains is not hardware: no workflow selects those labels, `gh` is installed but not logged in (the stored token lacks `read:org`), a Windows service needs an administrator, and there is no written policy for what a GPU job may spend. Close with: a nightly job on `[self-hosted, windows, x64, cuda]` for the device rows the runner's own card can close (row 10 still needs a second GPU), the service install, and that policy |
| 117 | **P2** - Nuke and SCRATCH in the host record | `verification-matrix.tsv` has rows for Resolve Studio 21.2.0.5 and NatronRenderer and nothing else, so the two hosts the repository discusses most (`host-nuke-scratch-natron.md`) are the two it has never run. Until 2026-12-08 the matrix's columns were host, template, path, date, label, evidence, note - they named neither the GPU, the driver nor the plug-in architecture, which is what makes two runs on different machines look comparable when they are not | `verification-matrix.tsv`, `host-nuke-scratch-natron.md`, `verification-status.md` section 1 | L: two commercial installs plus a licensing decision about what a seat may be used for | blocked: no Nuke and no SCRATCH on this machine, and both are paid seats - the decision is the user's, not a task. Close with: one row per host in `verification-matrix.tsv` from a real render, filled into the GPU/driver/architecture columns the table already carries, and `host-nuke-scratch-natron.md`'s grades raised only where a row exists. Partly done 2026-12-08: the columns are in - a row is host, template, path, date, label, `gpu`, `driver`, `arch`, evidence, note, `tools/check-docs.py` refuses a row with fewer than nine fields and its self-test tree carries them, and every existing row is filled from a record its own run left: `NVIDIA GeForce RTX 3060` / `621.40` on the two 2026-12-02 rows (same-day `nvidia-smi` in `../evidence/2026-12-02-windows/backlog-blockers.log`), `unrecorded` in both where a run wrote no machine line, `Win64` throughout as each bundle's own `Contents/Win64`. Still blocked, and unchanged by that: no Nuke and no SCRATCH render, so `host-nuke-scratch-natron.md`'s grades stay where they are |

| 134 | The third-pass OFX behaviours no document owns yet | A plug-in that draws the user's data needs four rules that are still only in one project's notes: a choice menu cannot grow options after `describe` (a `StringParam` plus a status field instead), a failing render must write no parameter and no pixels, anything the plug-in writes must be per-user and created first, and a derived cache can be keyed by the library pointer that owns its source. Four packaging traps come with them: `POST_BUILD` refreshes a bundle copy only on relink, `robocopy /E` keeps a file a later build stopped shipping, a reader reached with arbitrary bytes must be fuzzed, and an overlay drag must clamp to the descriptor's range, not its own idea of it | `debugging-and-symptoms.md`, `packaging-and-install.md`, `host-resolve.md` | M: four short sections and one test each | open, and almost all of it is documentation work. The one exception now measured is "a failing render must write no pixels": the generator ladder's unsupported-mask run (`--mask rgb`) renders a baseline, then a frame the plug-in refuses, and asserts the destination is byte for byte the baseline (`generators.md` section 7, `evidence/2026-12-10-feedback/mask-runs.log`). That run does not check the parameter half of the rule, and the other seven behaviours - the choice menu, per-user paths, the library-pointer cache key, `POST_BUILD`, `robocopy /E`, the fuzzed reader, the overlay clamp - are exercised nowhere in this tree. Source is [`SKILL_FEEDBACK.md`](../evidence/2026-12-10-feedback/SKILL_FEEDBACK.md) section 8.1-8.11; the sections that already exist are named in [`consolidation.log`](../evidence/2026-12-10-feedback/consolidation.log) |
| 136 | The template-spec checks never run in CI | `tools/new-template.py --check-spec`, `--check-fork` and the tool's own selftest run from `./run-tests.sh` and from nowhere else: `grep -rn new-template .github/workflows/*.yml` finds no step, and `docs.yml` only mentions `run-tests.sh` in comments. So a fork that drifts from its parent, or a reference spec that stops reproducing `templates/minimal-ofx`, passes every pull request and fails only on a machine where someone ran the full script. The check exists and is green; it is just not on the path CI walks | `.github/workflows/docs.yml`, `tools/check-docs.py` (fold it in there and CI cannot forget it), `generators.md` section 5 | S: one step, or one call from the docs gate | open, measured 2026-12-10: no workflow invokes the tool |
| 137 | The generator's two ladders are copies of one stage list | `test/run-tests.bat` and `test/run-tests.sh` each carry the same nine stages, written twice. They have already diverged once: the top-origin control lived only in the `.sh` while the `.bat` printed "both controls are refused" after running one, and nothing failed, because the platform that ran was the platform with the gap. A reader cannot tell which copy is the truth, and the untested copy is the one a Linux runner would run | `templates/minimal-generator-ofx/test/`, `generators.md` section 5 | M: one stage list both platforms call, or a check that compares the two files' stage names | open; today both carry nine stages and the `.bat` proves its own, by hand |
| 138 | The duplicate-measurement table in `check-docs.py` is hand-kept | `MEASURED` lists seven numbers and the document each one belongs to, and it was wrong until 2026-12-10: its entry for the reference filter's count named a number the generator's mask run now prints, so the rule that is meant to catch a second copy of a measurement could pass or fire for the wrong reason. Relabelled that day; what remains is the shape - a table a person updates when a suite's count changes is a table that will be stale again. Nothing stops it, because the check cannot detect its own drift | `tools/check-docs.py` | S: derive the numbers from the suites' own logs, or have each suite write the count it owns | open: relabelled 2026-12-10 (the entry was the reference filter's count but named the generator's in-bounds mask run), hand-kept by design |
| 135 | The generator template: what runs on Windows, what still needs a host or Linux | Nine stages run on this machine today, all from `templates/minimal-generator-ofx/test/run-tests.bat`: the build and the artifact inspection; `test/half_test.cpp`, which compares the documented binary16 conversion with the F16C instruction over 1,158,765 values; 88 contract checks in two image layouts; the committed golden; two controls that must fail (the upside-down golden, the top-origin host); and four mask runs - `Alpha` in bounds, `Alpha` with the bounds inset, `RGBA`, and an unsupported `RGB` mask that must be refused - at 98, 102, 100 and 76 checks with 0 failed, which is what makes the mask rules of `generators.md` section 2 measured rather than inferred. `windows.yml` runs the same script, so CI repeats all nine. What is *not* run here: no host has rendered the template, so `verification-matrix.tsv` has no row for it and `generators.md` section 7 makes no host claim; `test/run-tests.sh` has never run on Linux, and `linux.yml` says why; and the root `./run-tests.sh` runs this ladder in its Windows branch (proved: `./run-tests.sh` reached it and it exited 0) but not in its POSIX branch, because that branch would run the shell ladder that has never run on Linux - a Linux runner is the missing dependency, not a stub | `generators.md` section 7, `.github/workflows/linux.yml`, `verification-matrix.tsv` | M: a host seat for the render; a Linux runner for the ladder | open - Windows: `evidence/2026-12-10-feedback/half-test.log` and `evidence/2026-12-10-feedback/mask-runs.log`; host: no run; Linux: no run |
The five published plug-ins were reviews, not imports: no code is copied until its licence is checked, and each result is a written note in `reference-projects.md`, in its "Resolve-specific plug-ins reviewed in depth" table, not a change to a template. The follow-ups those reviews produced are concrete and closed; I did not add rows for pitch/bounds, build paths, Linux CI, device-code checks or thread safety because this tree already tests them. Re-reading `openfx-runner` at the pinned commit after the harness work closed produced what its source does that `competitive-analysis.md` §5.2 said it did not, and the cases its command file can pose that `tests/openfx-runner/run.py` did not. That closed on 2026-12-08 with twelve cases in that harness and the numbers written into `competitive-analysis.md` §5.2, `pixel-formats-and-pitch.md` §1, `roi-tiling-and-render-hints.md` §1, `ofx-lifecycle-and-threads.md` §2, `performance-model.md` §1 and `testing-layers.md` §10-§11; the host's own limits stay its own.

On 2026-12-09 the rows that read `done` were deleted - twenty-eight of them - so
this file is the open list rather than the history of one. The work did not leave
with them: each row's result is in the document its Owner column named, and a row
that was a run is in `testing-layers.md` §13. Every `row NNN` citation outside
this file used to point into that table; each one now names the document and
section instead, because a number that points at a row nobody can read is worse
than no citation. What remains blocked - rows 10, 44, 73 and 117 - is the part that
needs a second GPU, an Apple machine, a runner registration or a Resolve, Nuke or
SCRATCH seat; rows 134 and 135 are open work in this tree and need no machine.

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
