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
| 73 | A GPU runner, so the device rows can close without a human | the device runs are hand runs, not jobs: the hybrid mode and the CUDA handover (`cuda-streams-and-memory.md` §4 and §2) are a log someone pasted, and this machine has the card they need. What no machine here supplies is the other half - a host that hands the plug-in a queue (`opencl-backend.md` §3: Resolve answers `opencl=0` and a null `pOpenCLCmdQ` on every run) - and row 10's second card. A self-hosted runner with an NVIDIA GPU and the CUDA toolkit would turn the hand runs into nightly jobs; `windows.yml` already declares which rows it does not run, so the gap is named rather than implied | .github/workflows/, `testing-layers.md` §13 | L: hardware, a runner registration, and a policy for what a GPU job may spend | blocked: no `gh` and no second machine - `where.exe gh` finds no file and `gh api /repos/:owner/:repo/actions/runners` answers `gh: command not found` (exit 127), so no runner can be registered or queried from here (`../evidence/2026-12-02-windows/backlog-blockers.log` section 8). Close with: `gh` on a machine that holds the token, one self-hosted runner with an NVIDIA GPU and the CUDA toolkit, and a nightly job for the device rows that runner's own card can close (row 10 still needs a second GPU) |
| 117 | **P2** - Nuke and SCRATCH in the host record, with the columns a claim needs | `verification-matrix.tsv` has rows for Resolve Studio 21.2.0.5 and NatronRenderer and nothing else, so the two hosts the repository discusses most (`host-nuke-scratch-natron.md`) are the two it has never run. Until 2026-12-08 the matrix's columns were host, template, path, date, label, evidence, note - they named neither the GPU, the driver nor the plug-in architecture, which is what makes two runs on different machines look comparable when they are not | `verification-matrix.tsv`, `host-nuke-scratch-natron.md`, `verification-status.md` section 1 | L: two commercial installs plus a licensing decision about what a seat may be used for | blocked: no Nuke and no SCRATCH on this machine, and both are paid seats - the decision is the user's, not a task. Close with: one row per host in `verification-matrix.tsv` from a real render, the GPU/driver/architecture columns added and backfilled for the existing rows, and `host-nuke-scratch-natron.md`'s grades raised only where a row exists. Partly done 2026-12-08: the columns are in - a row is host, template, path, date, label, `gpu`, `driver`, `arch`, evidence, note, `tools/check-docs.py` refuses a row with fewer than nine fields and its self-test tree carries them, and every existing row is filled from a record its own run left: `NVIDIA GeForce RTX 3060` / `621.40` on the two 2026-12-02 rows (same-day `nvidia-smi` in `../evidence/2026-12-02-windows/backlog-blockers.log`), `unrecorded` in both where a run wrote no machine line, `Win64` throughout as each bundle's own `Contents/Win64`. Still blocked, and unchanged by that: no Nuke and no SCRATCH render, so `host-nuke-scratch-natron.md`'s grades stay where they are |

The five published plug-ins were reviews, not imports: no code is copied until its licence is checked, and each result is a written note in `reference-projects.md`, in its "Resolve-specific plug-ins reviewed in depth" table, not a change to a template. The follow-ups those reviews produced are concrete and closed; I did not add rows for pitch/bounds, build paths, Linux CI, device-code checks or thread safety because this tree already tests them. Re-reading `openfx-runner` at the pinned commit after the harness work closed produced what its source does that `competitive-analysis.md` §5.2 said it did not, and the cases its command file can pose that `tests/openfx-runner/run.py` did not. That closed on 2026-12-08 with twelve cases in that harness and the numbers written into `competitive-analysis.md` §5.2, `pixel-formats-and-pitch.md` §1, `roi-tiling-and-render-hints.md` §1, `ofx-lifecycle-and-threads.md` §2, `performance-model.md` §1 and `testing-layers.md` §10-§11; the host's own limits stay its own.

On 2026-12-09 the rows that read `done` were deleted - twenty-eight of them - so
this file is the open list rather than the history of one. The work did not leave
with them: each row's result is in the document its Owner column named, and a row
that was a run is in `testing-layers.md` §13. Every `row NNN` citation outside
this file used to point into that table; each one now names the document and
section instead, because a number that points at a row nobody can read is worse
than no citation. What remains - rows 10, 44, 73 and 117 - is the part that needs
a second GPU, an Apple machine, a runner registration or a Resolve, Nuke or
SCRATCH seat.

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
