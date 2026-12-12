# Fault-injection table: the five document splits (row 156)

Date: 2026-12-12. Tools: `tools/check-splits.py` and `tools/check-docs.py`.
Log: [`splits.log`](splits.log), produced by [`splits-faults.sh`](splits-faults.sh).
Suite: [`run-tests.log`](run-tests.log).

Row 156 named five documents over 750 lines. All five are split, each as a move:

| Document | Was | Now |
| --- | --- | --- |
| `packaging-and-install.md` | 897 lines, §2 at 703 | 195 lines; §2 is sections 1 to 3 of `../../references/packaging-standards.md` |
| `testing-layers.md` | 1793 lines, §13 at 498 | 1300 lines; §13 is section 1 of `../../references/test-runs-and-tools.md` |
| `onnx-and-tensorrt.md` | 1684 lines, §4 at 654 | 1030 lines; §4 is section 1 of `../../references/onnx-template.md` |
| `resolve-automation.md` | 1464 lines, appendix at 479 | 986 lines; the appendix is section 1 of `../../references/resolve-prototypes.md` |
| `cmake-and-linking.md` | 974 lines, §6 at 285 | 689 lines; §6 is section 1 of `../../references/toolchain-failures.md` |

Each hub keeps the moved section's number as a pointer section, so the sections
around it did not renumber and their citations did not move. The frozen copy of
each pre-split page is in `tools/doc-splits/`, and `tools/doc-splits/splits.tsv`
binds each hub to its part and its copy.

Each fault is one edit in its own real copy (`cp -r`, no hard links) under the
system temp folder; nothing writes into the tree.

| Fault (one edit in a real copy) | Exit | What failed, with file and line |
| --- | --- | --- |
| clean copy of the whole tree | 0 | `check-docs: 54 documents, 0 problems`; `check-splits: 5 split(s), every moved line in one place` |
| one moved line deleted from `test-runs-and-tools.md` | 1 | `references/testing-layers.md: 'Reproduce all of it from a clean checkout…' is in the snapshot but in no part: the split dropped it` |
| one moved line duplicated in `test-runs-and-tools.md` | 1 | `references/testing-layers.md: 'Reproduce all of it…' appears 2 time(s) in the parts, 1 in the snapshot: a move that copied instead of moving` |
| a sentence invented in `test-runs-and-tools.md` | 1 | `references/test-runs-and-tools.md:502: 'A sentence the frozen copy never had…' is not in the moved sections of testing-layers.before.txt` |
| the moved heading copied back into the `testing-layers.md` hub | 1 | `references/testing-layers.md: the hub still carries '## 13. What this repository actually runs', which moved` |
| the `cmake-and-linking.md` hub's link removed | 1 | `references/cmake-and-linking.md:1: links no part named toolchain-failures.md; the section moved and the reader never arrives at it` (the check-docs rule, and the same fault from `check-splits`) |
| the registry naming a part that is not there | 1 | `tools/doc-splits/splits.tsv:9: names references/test-runs-<fault>.md, which is not in the tree` (both tools) |

## What is not proven here

The comparison is text, not meaning: a line moved into the wrong section of the
right document still passes. It also cannot see a page that lost a sentence and
was never registered, which is why step 6 of `../../references/maintaining-this-skill.md` makes registration part of the split. And the renamed headings are checked by
their words only, so a move that renumbers a section is invisible to it by
design - numbering is what the split changes.
