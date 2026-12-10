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
   every backticked path exists, and the counts still match the tree.
5. Update the counts this page does not own: the document count in
   `../README.md` is checked against the `.md` files in this directory, and
   `llms.txt` is generated (`python3 tools/check-docs.py --write-llms`).

What the gate cannot see: a sentence that was deleted rather than moved. A link
check proves that what is linked resolves, not that nothing was lost. That is why
step 1 is a move and not a rewrite.

## 3. The ledger (planned)

Row 155 in [`improvement-backlog.md`](improvement-backlog.md) asks for the missing
half: a `knowledge-ledger.tsv` with one row per subject - the subject, the document
that owns it, and the scope in a few words - which the docs gate reads, so a
reference that falls out of the tree fails there instead of disappearing from
review.

Until that exists, three habits carry it:

- a move is one commit whose diff is a deletion and an addition of the same text,
  so `git log -S` finds it;
- the backlog row that commissioned the split says where the text went;
- a fact that is quoted in a summary links its owner instead of restating the
  number.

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
