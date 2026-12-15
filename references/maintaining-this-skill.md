# Maintaining this skill: split, never delete

The rule this document owns: **a fact that took a run, a host session or a bug to
find stays.** The skill is kept small by moving detail into one reference file per
subject, not by dropping sentences. `SKILL.md` ground rule 15 and `AGENTS.md`
rule 4 carry the short form and point here; this page is the long form, because it
is the only place that says how a split is done and what the gate can and cannot
prove.

It exists because the opposite has already cost time: the 2026-12-10 feedback pass
([`../evidence/2026-12-10-feedback/`](../evidence/2026-12-10-feedback/)) produced
sections that lived only in one project's notes, and the backlog rows that came out
of it (134, 139-146) are expensive exactly because nobody wrote them down while the
project was open.

## 1. One owner per fact

A fact has exactly one document that owns it. Every other place links to it.

- **A measurement, a count, a command output** is owned by the document that ran
  it. A second copy is a link, or it is removed - and removing the second copy is
  allowed, because the first one keeps the fact.
- **A rule** (a pitch formula, a stream contract, a gate) is owned by the document
  whose subject it is, and the templates and `SKILL.md` link to it.
- **A refusal** ("this tree has not run X", "no host has rendered this") is owned
  by the document that records the runs, and it names the evidence or the missing
  dependency.

`tools/check-docs.py` enforces part of this. Its duplicate-measurement rule
refuses a second copy of a listed number outside the document that owns it, and
its count rules refuse a document that states a subset as if it were the whole
tree. Both fail by name and by line.

## 2. How to split a document

Splitting is the sanctioned way to keep a page short. The order matters:

1. Move the sentences into a new subject file or an existing one. Do not rewrite
   them on the way: a move that also edits cannot be reviewed as a move.
2. Leave a link at the original place, in the routing table or in the sentence
   that used to hold the detail. The routing table in `../SKILL.md` §2 and the
   "Read order" table in `../AGENTS.md` are where a reader finds it.
3. Name the new owner in the backlog row that asked for the split, so the next
   pass knows where the text went.
4. Run `python3 tools/check-docs.py`. It proves every link and anchor resolves,
   every backticked path exists (a path under `build/` is accepted: a fresh
   checkout has none, and the document that names it says how to make it), and the
   counts still match the tree.
5. Update the counts this page does not own: the document count in
   `../README.md` is checked against the `.md` files in this directory, and
   `llms.txt` is generated (`python3 tools/check-docs.py --write-llms`).

6. Register the split in `doc-splits/splits.tsv`: the hub, the section numbers
   that moved, the parts that carry them, and a frozen copy of the page the split
   came from. Then run `python3 tools/check-splits.py`. It compares the frozen copy
   with the parts line by line: a moved line has to appear exactly once across the
   hub and its parts, a part is an owner document and may grow with lines the
   snapshot did not have, a moved heading must sit in one part and not in the hub,
   the parts in registry order must carry the snapshot's headings in the
   snapshot's order and at the snapshot's nesting level, and the hub has to link
   every part. A snapshot line that a later owner edit intentionally replaced or
   removed is retired in `tools/doc-splits/amendments.tsv`; without that row a
   missing line is a dropped line. A dropped (unamended) or duplicated line, an
   orphaned part and a heading that changed part, order or level each fail by file
   and line (`--selftest` covers growth, retirement, heading swap/misplacement and
   a drop).
7. Run `python3 tools/check-anchors.py`. A moved section takes its anchors with
   it: `x.md#13-what-it-ran` still resolves to the file after the split and lands
   on no heading, which the file check cannot see. The tool drives the link check
   of `tools/check-docs.py` and its GitHub slug rule, so a heading inside a fenced
   block is not an anchor and a repeated heading is `-1`; `--selftest` proves a
   real anchor passes, a broken one is refused, and fence text is not a heading.

That closes the gap this page used to admit: a sentence deleted rather than moved
was invisible to the link and ledger checks, and `tools/check-splits.py` sees it
for every split that carries a frozen copy. What stays unseen is a sentence cut
from a page whose split was never registered - so a restructure that moves text
registers the split in the same commit, and `tools/check-docs.py` refuses a hub
whose part is not linked or a registry row naming a file that is not there.

Measured 2026-12-12: five documents are split this way - the packaging page,
`testing-layers.md` §13, `onnx-and-tensorrt.md` §4, the `resolve-automation.md`
appendix and `cmake-and-linking.md` §6 - and a dropped line, a duplicated line,
a heading left in the hub, an unlinked part and a registry row naming a missing
file each exit 1 by file and line, while the clean tree and a clean copy exit 0
([`fault-injection.md`](../evidence/2026-12-12-splits-complete/fault-injection.md)).

A fresh `cp -r` copy of the tree on 2026-12-12 found a defect this tree could not
show: a document names a build output, so the path rule passed here and failed in
any checkout. That copy did **not** reach the three-run goal it was made for - the
first full run stopped at the factory selftest (40 checks, 4 failed) and the two
runs that would have followed wrote nothing - so no three-run claim is made here,
and [`stability.md`](../evidence/2026-12-12-stability/stability.md) records the
logs as they are. The factory selftest passes now (`40 checks, 0 failed`,
2026-12-13). The goal was reached on 2026-12-14: three full runs in a row from a
fresh checkout of that day's commit, all exit 0, recorded in
[`stability.md`](../evidence/2026-12-14-stability/stability.md).

## 3. The ledger

[`knowledge-ledger.tsv`](knowledge-ledger.tsv) is the missing half, and it exists
now: one row per reference document - the subject it owns, the document, the scope
in a few words, and the number of `##` sections the page had when the row was
written.

`tools/check-docs.py` reads it and refuses three shapes, each by row and line:

- a reference document with no row, because a page that falls out of this list
  falls out of the tree's account of itself;
- a row whose document is not there, because that is the deletion this policy
  forbids, made visible at the one line a reviewer reads;
- a page with fewer `##` sections than its row records, because a section that
  leaves without a word is what a split looks like when it is really a cut.
  Growing is free - only a drop is refused, and raising the number is the line that
  says the drop was meant.

The limit is worth stating: the check sees sections, not sentences. A sentence cut
from inside a surviving section is invisible to it, which is why a move is still one
commit whose diff is a deletion and an addition of the same text (`git log -S`
finds it), why the row that commissioned a split says where the text went, and why
a fact quoted in a summary links its owner instead of restating the number.

Measured 2026-12-11: every reference document has a row and the gate is green on the
tree; a deleted row, a row for a document that is gone, a duplicated row and a page
that lost a section each exit 1 with the row named
([`../evidence/2026-12-11-knowledge-ledger/ledger.log`](../evidence/2026-12-11-knowledge-ledger/ledger.log)).

## 4. What is never done

- **No deletion to make a page shorter.** The page is split; the sentence keeps an
  owner. `AGENTS.md` rule 4 says this in one line and it has no exception that an
  agent may take on its own.
- **No second copy of a measurement.** A summary links the number; it does not
  print it again, because two copies drift and the drift is invisible until one of
  them is wrong.
- **No rewriting during a move.** Move first, edit in a second commit, so the
  review can tell that nothing was lost.
- **No `README`, `SKILL.md` or `AGENTS.md` line added without checking the file's
  own limit.** `AGENTS.md` has a 60-line cap that the docs gate enforces; the
  router getting longer is the first sign this policy is being ignored rather than
  applied.

## 5. Why this is worth the effort

The repository's value is the sentences that came out of a failure: the padded-row
render measured through a host that is not ours, the binary16 conversion compared
with the F16C instruction over 1,158,765 values, the mask rule that a plug-in
scales colour and alpha or fails, the four host requirements FilmLight states, the
two ways an installer silently does nothing. Every one of them is a paragraph.
Nothing in this repository is expensive because it is long; it is expensive
because it was learned once, in one session, and a shorter page is not worth
learning it again.
