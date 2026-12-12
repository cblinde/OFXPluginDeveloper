# Fault-injection table: the first document split (row 156)

Date: 2026-12-12. Tools: `tools/check-splits.py` and `tools/check-docs.py`.
Log: [`splits.log`](splits.log).

The split: the packaging page §2 in `references/packaging-and-install.md` (703 lines, the largest section
in the tree) moved into `references/packaging-standards.md` as its §1, §2 and §3.
The original is 897 lines before and 195 after; §1, §3 and §4 keep their numbers,
so the citations that point at them did not move. The frozen copy of the pre-split
page is `tools/doc-splits/packaging-and-install.before.txt`, and the registry row
that binds it to the parts is `tools/doc-splits/splits.tsv`.

Each fault is one edit in its own real copy (`cp -r`, no hard links) under the
system temp folder; nothing writes into the tree, and no scratch path is inside
`.validation`.

| Fault (one edit in a real copy) | Exit | What failed, with file and line |
| --- | --- | --- |
| clean copy of the whole tree | 0 | `check-docs: 49 documents, 0 problems`; `check-splits: 1 split(s), every moved line in one place` |
| one moved line deleted from the part | 1 | `references/packaging-and-install.md: the snapshot's line 39 ('**Bundle layout.** Hosts scan …') is in neither the hub nor a part: the split dropped it` |
| one moved line duplicated in the part | 1 | `references/packaging-and-install.md: the snapshot's line 40 ('\`ARCH\` is \`Win64\`, …') appears 2 times across the hub and its parts: a move that copied instead of moving` |
| a paragraph invented in the part | 1 | `references/packaging-standards.md:724: 'This paragraph was never in the original page…' is not in the moved sections of tools/doc-splits/packaging-and-install.before.txt; a split may move text, not write it` |
| a moved heading copied back into the hub | 1 | `references/packaging-and-install.md: the hub still carries the heading 'finding a bundled file at run time', so the section was copied rather than moved` |
| the hub's link to the part removed | 1 | `references/packaging-and-install.md:1: links no part named packaging-standards.md; the section moved and the reader never arrives at it` (the check-docs rule, and the same fault from `check-splits`) |
| the registry naming a part that is not there | 1 | `splits.tsv:8: names references/packaging-<fault>.md, which is not in the tree` (both tools) |

## What is not proven here

The check compares text, not meaning: a line moved into the wrong *section* of the
right document still passes, because the unit compared is the section range that
moved and the parts it moved to. It also cannot see a split that was never
registered - `check-docs.py` refuses a hub whose part is not linked, but a page
that quietly lost a paragraph and has no registry row is outside both tools, which
is why step 6 of the split instruction in `references/maintaining-this-skill.md` makes registration part of
the split.

## What remains of row 156

Row 156 named five documents. Package one is done (this one). The rest are
section 13 of `../references/testing-layers.md` (the tools, 485 lines), section 4 of
`../references/onnx-and-tensorrt.md`, the appendix of
`../references/resolve-automation.md`, and section 6 of
`../references/cmake-and-linking.md`;
so the next pass starts from the same tooling with no design work left.
