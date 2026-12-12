# Fault-injection table: the two verification gaps (row 156 follow-up)

Date: 2026-12-12. Tools: `tools/check-anchors.py`, `tools/check-splits.py` and
`tools/check-docs.py`, all driven by `bash run-tests.sh`.

Logs: [`anchors.log`](anchors.log), produced by [`anchors-faults.sh`](anchors-faults.sh).
Suite: [`run-tests.log`](run-tests.log).

The last pass named two gaps: the split check compared text and not placement, and
nothing visibly proved that a `path.md#anchor` names a heading. Both are closed.

| Rule | Where it lives | Named test |
| --- | --- | --- |
| a moved heading keeps its part, its order and its nesting level | `tools/check-splits.py` | `== split headings: a moved heading keeps its part, its order and its level ==`, then `--selftest` cases 2 and 3 |
| every `path.md#anchor` names a heading in the target | the link check of `tools/check-docs.py`, driven by `tools/check-anchors.py` | `== markdown anchors: every path.md#anchor names a heading in the target ==`, then `--selftest` cases 1 to 3 |

Two fix-ups the rules forced, rather than a weakened rule:

- `headings()` in `check-docs.py` now skips fenced blocks and generates GitHub's
  `-1` suffix for a repeated heading. Before it, a shell comment starting with
  `# ` inside a transcript counted as a heading, so an anchor naming one passed.
- `references/packaging-standards.md` had its two `###` subsections promoted to
  `##` when it was created. The level rule refused that, so they are `###` again
  and the page is one section; the §2 citations elsewhere in the tree were
  retargeted to §1.

| Fault (one edit in a real copy) | Exit | What failed, with file and line |
| --- | --- | --- |
| clean tree and clean copy of the whole tree | 0 | `check-anchors: 51 in-file and cross-document anchor(s) in 55 documents, all resolve`; `check-splits: 5 split(s), every moved line in one place`; `check-docs: 55 documents, 0 problems` |
| one link fragment changed in `testing-layers.md` (`#1-what-it-used-to-run`) | 1 | `references/testing-layers.md:46: anchor #1-what-it-used-to-run does not exist in references/test-runs-and-tools.md` (check-anchors and check-docs) |
| the packaging split given two parts, with a heading moved into the later one | 1 | `references/packaging-standards-<part>.md:3: carries the heading 'the packaging build in ci', but the snapshot's next heading is 'finding a bundled file at run time'; a heading changed part or order` |
| the same two parts, with two moved headings swapped | 1 | `references/packaging-standards-<part>.md:3` and `:53`, each naming the heading that changed part or order |
| selftest, a clean split | 0 | `selftest case 1: a clean split passes ... ok (exit 0, expected 0)` |
| selftest, two moved headings swapped | 1 | `selftest case 2: two moved headings swapped are refused ... ok (exit 1, expected 1)` |
| selftest, a heading moved to the later part | 1 | `selftest case 3: a heading moved to the later part is refused ... ok (exit 1, expected 1)` |
| selftest, an anchor that names no heading | 1 | `hub.md:1: anchor #13-what-it-used-to-run does not exist in references/<target>.md` |
| selftest, an anchor naming fence text | 1 | `hub.md:1: anchor #not-a-heading does not exist in references/<target>.md` |

Copies were real `cp -r` copies of a clean tar copy under the system temp folder.
Nothing wrote into the tree, and no path under `.validation` was touched.

## What is still not proven

The anchor rule reads a heading's slug, not the rendered page: an anchor that is
unique in the file but lands under a collapsed section is not visible to it. The
split rule knows the part a heading belongs to and its level, not whether the
sentences under it still belong to it.
