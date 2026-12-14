# The fresh-copy run of 2026-12-12: what it found, and what it did not finish

Date: 2026-12-12. Method: one `cp -r` copy of the tree in the system temp folder
(every top-level entry except `build/` and `.validation/`, with the
`templates/*/build` folders left out and `.ofx-ref` and `.venv` copied so the
builds need no network), then `bash run-tests.sh` in it.

`.git` is in the copy on purpose. `tools/new-template.py` reads the parent
template's committed bytes (`git ls-files --stage`, `git cat-file HEAD:...`), so a
copy with the working tree alone is not a checkout the suite can run: it stops at
`new-template: git ls-files --stage templates/minimal-ofx failed: fatal: not a git
repository`. Reproducing the parent from its committed bytes is what that gate is
for, so the copy carries the repository.

**The goal of the pass was three clean runs in a row. It did not reach it**, and
this file says so: the first full run stopped at a tool selftest, and the two runs
that would have followed never wrote a line. No three-run claim is made anywhere
in this tree until that run exists.

## Three defects the copy found, all fixed

| Where it broke | What it said | Cause |
| --- | --- | --- |
| `check-docs` in a fresh copy, first run | `references/pixel-formats-and-pitch.md:263: names 'templates/minimal-generator-ofx/build/Release/SolidGradient-half-test.exe', which does not exist in the tree` | the path rule demanded a build output that only exists after a build, so the suite could pass in this tree and fail in every fresh checkout. A path under `build/` is now accepted as produced, and the rule says so ([`run-0-build-output.log`](run-0-build-output.log)) |
| the depth probe, under suite load | `FAIL: OfxGetPlugin is not exported` on a module that exports it, twice in three runs and never alone | three template copies were built at once and the artifact check raced on its own temp files; the probe builds them one at a time now |
| the CUDA twin, in a copy that kept a build folder | `CMake Error: The current CMakeCache.txt directory ... is different than the directory ... where CMakeCache.txt was created`, then `FAILED (the wait-on-the-stream twin did not build)` ([`run-0-twin-cache.log`](run-0-twin-cache.log)) | `test/run-tests.bat` reused `build-sync-twin` between runs, and a CMake cache names the path it was configured in, so a build folder carried into any copy stops the stage dead. The twin is removed and configured fresh on every run now |

The previous fault script had copied the half-test `.exe` into its "clean" copy,
which is how the first defect stayed hidden: the clean copy was not clean.

## What the logs hold

| Run | Log | Exit | What happened |
| --- | --- | --- | --- |
| 0, `check-docs` only | [`run-0-build-output.log`](run-0-build-output.log) | 1 | the build-output path defect above |
| 0, CUDA twin | [`run-0-twin-cache.log`](run-0-twin-cache.log) | 1 | the twin-cache defect above |
| 1 | [`run-1.log`](run-1.log) | 1 | the first full run stopped at `factory: selftest 40 checks, 4 failed` |
| 2 | [`run-2.log`](run-2.log) | - | the file is **empty**: the run never wrote a line |
| 3 | [`run-3.log`](run-3.log) | - | the file is **empty**: the run never wrote a line |

The four factory-selftest failures were not reproduced. `tools/factory.py
--selftest` on 2026-12-13 printed `factory: selftest 40 checks, 0 failed`, and a
whole `./run-tests.sh` that day exited 0 with the same self-test green, so the
cause of that day's failure is unknown and this file does not guess at one. What
stays open is the run itself: one full `bash run-tests.sh` in a fresh copy, to
completion, three times.

## The rules bite, in their own copies

[`../2026-12-12-anchors/anchors.log`](../2026-12-12-anchors/anchors.log), written
by [`../2026-12-12-anchors/anchors-faults.sh`](../2026-12-12-anchors/anchors-faults.sh),
and the table beside it. Four reversals, each in its own `cp -r` copy:

| Reversal | Exit | Named |
| --- | --- | --- |
| a heading moved to the wrong part | 1 | `references/packaging-standards-<part>.md:3` and `:53` - each says which heading it carries and which the snapshot expects next |
| two moved headings reordered | 1 | `references/packaging-standards.md:620` and `:670` |
| one link fragment broken | 1 | `references/testing-layers.md:46: anchor #1-what-it-used-to-run does not exist in references/test-runs-and-tools.md` |
| the anchor rule deleted from `check-docs.py` | 1 | `selftest case 2` and `case 3` print `FAILED (exit 0, expected 1)`; with the rule gone the same broken anchor is reported by nothing, which is the silence the selftest exists to break |

That log was written while the build-output defect above was still in the tree, so
its "clean copy" prints `check-docs: 1 problem(s)` and exit 1: the one problem is
the defect, not the copy. Read the fault rows, not those two lines.

## What this still does not prove

- **The three-run goal.** No run in this folder is the whole suite, from a fresh
  copy, to the end. It was reached on 2026-12-14, in its own folder:
  [`../2026-12-14-stability/stability.md`](../2026-12-14-stability/stability.md).
- The runs share one machine, one compiler and one copy. A different host (Linux,
  a clean container, a machine with no MSVC) is still unproven - the same gap rows
  135, 140 and 147 name.
- `check-anchors.py --root DIR` reads the documents of `DIR` with the rules of the
  tree it is run from, so a fault has to be run inside the copy, not against it.
  The selftest is what the suite runs, and it loads the tree's own `check-docs.py`.
