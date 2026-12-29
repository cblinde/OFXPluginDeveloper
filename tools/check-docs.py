#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Check this repository's documentation for drift.

Standard library only. Run from anywhere:

    python3 tools/check-docs.py            # the tree above this script
    python3 tools/check-docs.py --root .   # an explicit root

Exit status: 0 when clean, 1 when any check fails. Every failure prints
`path:line: message`, so an editor jump or `grep` finds it.

What it checks, and why each one exists:

1. Links and anchors. A `[x](file.md#anchor)` whose file or heading is gone is
   indistinguishable from prose to a reader and to an agent.
2. Cross-references of the form `` `FILE.md` §12 `` (and `§3.5`, checked
   against a heading that starts with that number). These are not links, so no
   renderer catches them; they rot silently when sections are renumbered. A
   quoted fragment after the number (`§4, "Models that only accept certain
   sizes"`) is resolved against that section's text as well: three rows of
   `pattern-index.md` named headings that live in another document, and the
   number alone had looked fine. A bare `§4 "Detection heads"` names no
   document, so the title resolves it - exactly one document must have that
   text in that section, which is also how a reference that lost its document
   is caught.
3. Count drift. The number of templates, testing layers and AI repositories is
   derived from the tree at run time and compared with the prose that counts
   them. This is what caught "both templates" after a third template landed.
4. Duplicated measurements. A figure that exists in more than one document must
   carry a provenance mark (`[V]` or `[M]`) on the line, so a change to the
   measurement cannot leave an unmarked copy behind.
5. Provenance labels. Documents use one vocabulary (`[V]/[I]/[B]` for the build
   and correctness docs, `[S]/[M]/[D]/[R]/[A]/[U]` for the performance synthesis)
   and must define every label they use.
6. `path:123` anchors. A backticked file:line is a promise to an agent that the
   symbol is there: inside this tree the file must exist and must still be that
   long. A bare header name or a path whose first segment is not in this
   repository points into an external checkout and is skipped.
7. AGENTS.md shape: present, and a router rather than an essay.
8. Section references in code. A comment that says `references/foo.md` section 7
   is a pointer an agent follows without a renderer to warn it. Fifteen such
   comments pointed at a section that had never existed, in the template, in the
   tools and in one test script; creating section 7 for a different subject made
   them actively wrong instead of merely dangling. Every `<doc>.md` followed by
   `section N` or `§N` in a source file is now resolved against that document's
   numbered headings.
9. Heading skeleton. tools/heading-manifest.tsv records every heading the 14
   pre-restructure documents carried and the file that holds it now. A heading
   that stops existing is a failed check, so the one failure mode a
   reorganisation cannot hide - a whole section quietly lost - becomes visible
   as a line number. Renumbering is ignored on purpose: it was the point. Two
   rows that claim the same heading in the same file are an error rather than
   tolerance, because a dedupe that keeps one of them removes the other from
   coverage while leaving a believable row count.
10. The host record. references/verification-matrix.tsv is the only authority on
    what ran in a host, and §1 of verification-status.md carries the same rows as a
    table. Every matrix tuple has to be in that table and every table row in the
    matrix - host, template, path, date and evidence filename - so a row that went
    stale fails whichever direction it went stale, which the first version of this
    check could not see. A "never ran" sentence fails for any host with a row, in
    either word order, and the other documents that talk about hosts link the
    matrix instead of keeping a count of their own.
11. Template inventory. Every directory under `templates/` is named by README.md,
    AGENTS.md and SKILL.md, and every `templates/<name>` any document writes is a
    directory that carries a CMakeLists.txt. A fourth template landed while two of
    the three entry documents still offered three; every link resolved and every
    count that was checked was correct, so nothing fired until a reader asked
    which template to copy and got a list without it.
12. Scaffold selection. A template mentioned only in passing cannot be chosen:
    SKILL.md's scaffold table or README.md's layout table needs a row for it. One
    row in either is enough - the first version wanted one in both, which made a
    second copy of the same list the price of adding a template.
13. Reference paths. A `references/<name>.md` has to exist even where it is a
    plain backticked mention rather than a link, and every reference document has
    to be named by some document. Being named from the reference that owns the
    subject is enough: the four entry documents are not the only way a reader
    arrives, and requiring one of them made every detail document add a line to a
    list it does not belong in.
14. CI coverage. Every template is named by `run-tests.sh` or by a workflow. A
    workflow that names two or more templates is enumerating the family and has to
    name all of them, or say why one is missing; a workflow that builds exactly
    one is a dedicated job, not a claim about the set, and is left alone.
    windows.yml listed three of four, so the fourth's Windows breakage would have
    landed on a contributor.
15. Negated host claims. "Never ran" was the only vocabulary the host check knew;
    a bullet saying a GPU path is "not verified inside any host" is the same claim
    in other words and contradicted a matrix row recording exactly that. Each
    `;`-separated item is judged on its own, and only the host it names can
    contradict it - "unverified in Natron" is true while Resolve is the only GPU
    row - with "any host" read as every host.
16. Evidence citations. Every file under `evidence/` is named by at least one
    tracked text - a document, the host matrix, or a script. A fact that lives
    only in one place is a fact nobody finds: twenty of the 135 logs were named
    by no file, so a reader following the prose never saw them and nothing could
    tell a log that backs a claim from one left behind by an experiment. The rule
    is deliberately about the *name*: a directory reference (`evidence/2026-.../`)
    is not a citation, because it does not say which file to open. A log that no
    longer backs anything is deleted rather than cited to satisfy the checker.
17. Counts of the tree itself. Documents, tracked shell scripts, workflows, the
    negative controls and the size of a testkit file all have an authority in the
    checkout, and none of them was compared with the prose. So the
    negative-control count reached 723 in one document while another still said
    fifteen, `check-provenance.py` printed 114 SPDX files while the suite table
    quoted 109, and two line counts in the testkit table were off by 2x and 4x.
    A line that carries a date records a run and is left alone - it says what a
    run printed then, not what the tree is now.
18. Section 1 of `runtime-comparison.md` against the log it cites. It is the one
    table whose counts and clocks must describe the same pass, and both had
    drifted from the log while the gate stayed green: the negative-control row
    said 737 across sixteen runs where the log printed 723 from fifteen, at
    13.6 s against the log's 15.2 s. The eight stage rows are compared with the
    log's eight stage rows, the total with its row sum and its stopwatch, and the
    paragraph quoting an earlier pass with the passes under `evidence/`.
19. Paths named in backticks. The routing table is a list of code spans, so the
    link check never saw it and a row could name a file that does not exist - a
    reader following the table finds nothing, and an agent following it literally
    finds nothing either. Two external reviews opened with that symptom; the first
    run here found three live cases, one of them a generator named
    `make-test-model.py` against the real `make-testmodels.py`.
20. `path:line` citations must point at code. `check_anchors` validated the file
    and the end of it, so a citation that survived three refactors landed on
    `{`, `}`, `};`, `return;` or a blank line and still passed: eight of the
    tree's citations did. A reader who follows a citation learns nothing from a
    brace, and the citation is the navigation aid the library is built on.
21. The OFX suite member counts against the headers. "All 18 `OfxPropertySuiteV1`
    functions" was a claim about a header that is not tracked, so nothing read
    it; an SDK release that adds a member would leave the document claiming
    coverage it no longer has. Silent without `.ofx-ref`, like the anchors.
22. The skill contract. `SKILL.md`'s front-matter description has to say when to
    use the skill, its H1 may not be the skill's name repeated, and no reference
    may be reachable only through a sibling document. A 2026 audit of 138,133
    public `SKILL.md` files found 89.3% breaking at least one spec rule, and this
    tree broke the H1 one until the rule was written.
23. The knowledge ledger. `references/knowledge-ledger.tsv` names the subject,
    document, scope and `##` section count of every reference, so the split-never-
    delete policy of `maintaining-this-skill.md` is a refusal rather than a habit: a
    page with no row, a row whose document is gone, a duplicated row and a page
    that lost a section each fail by row and line.
"""

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# Configuration: everything here is derived from the tree or is a fixed
# vocabulary, never a copy of a sentence that lives in the docs.
# ---------------------------------------------------------------------------

# `.validation` is the scratch tree the fault-injection passes write; scanning it
# made this tool walk 13 GB of copies and take 78 s instead of a few. Build
# output ignored by .gitignore (build-*/, cmake-build-*/, out/, _deps/ and the
# tool caches) is skipped too: a FetchContent OpenFX checkout in
# build-cpu-only/_deps/openfx-src carries its own Markdown whose anchors are not
# this repository's documents (Linux suites, 2026-12-15).
SKIP_DIRS = {".git", ".ofx-ref", ".validation", ".venv", ".venv-iree", ".ort",
             ".natron", ".cuda-toolkit", "build", "out", "__pycache__",
             "node_modules", "_deps"}


def is_build_dir(name):
    """True for a generated or ignored directory that the checks must not walk."""
    return (name in SKIP_DIRS or name.startswith("build-")
            or name.startswith("cmake-build-"))

# `path/file.cpp:123` inside backticks: an anchor into a real file.
ANCHOR_RE = re.compile(
    r"`([A-Za-z0-9_./-]+\.(?:h|hpp|c|cc|cpp|sh|py|txt|map|cmake|json|yml)):(\d+)`")

# Provenance vocabularies. A document may use one of these families and must
# define every tag it uses. `[B]` appears in two families with the same meaning
# (external evidence), which is why it is not treated as a conflict.
FAMILIES = {
    "VIB": {
        "V": "verified in this repository",
        "I": "inferred from a header or documented behaviour, not demonstrated",
        "B": "external evidence (grade B)",
    },
    "SRDMAU": {
        "S": "verified by reading the OFX source",
        "M": "measured here with the real toolchain",
        "D": "stated by official documentation",
        "R": "stated by a reference project",
        "A": "arithmetic derived from a formula in the document",
        "U": "not verified",
    },
}
# `[B]` is shared, so a document using SRDMAU may also contain [B].
SHARED = {"B"}

# Figures that are measurements of this repository, derived from the committed
# suite logs that printed them: (log, reader with one count group, what it
# measures, document pattern). No count is written here. A missing log, a log
# with no match or a log whose matches disagree is an error. If a derived figure
# appears in more than one document, every copy outside the source document must
# be marked.
#
# 647 and 663 (Linux export counts with visibility removed) are not in a
# committed suite log. 647 is stated only in cmake-and-linking.md; 663 is owned
# by testing-layers.md section 3 and linked from reference-projects.md. A number
# with no log to read is not guarded here instead of keeping a hand-kept row.
MEASURED = [
    ("evidence/2026-12-03-linux/suites.log",
     re.compile(r"^\s*(\d[\d,]*) grid launches", re.M),
     "grid launches", r"\b{number}\b"),
    ("evidence/2026-12-03-linux/suites.log",
     re.compile(r"^\s*(\d[\d,]*) components compared", re.M),
     "components compared", r"\b{number}\b"),
    ("evidence/2026-12-11-mask-baseline/mask-baseline-alpha.log",
     re.compile(r"after the change:.*?contract_test: (\d[\d,]*) checks, 8 skipped", re.S),
     "generator contract checks, in-bounds mask run", r"\b{number} checks\b"),
    ("evidence/2026-12-03-linux/suites.log",
     re.compile(r"== reference plug-in: minimal-ofx.*?contract_test: (\d[\d,]*) checks", re.S),
     "ReferenceGain contract checks", r"\b{number} checks\b"),
]
# Documents that own a measurement and may state it unmarked. Both the flat and
# the references/ layout are listed so the check holds during the restructure
# that introduced references/.
MEASUREMENT_SOURCES = {"TESTING_STRATEGY.md", "BUILD_PLAYBOOK.md",
                       "references/testing-layers.md", "references/cmake-and-linking.md",
                       "references/test-runs-and-tools.md"}
PROVENANCE_MARKS = ("[V]", "[M]")

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20,
}
# Hyphenated compounds ("twenty-four controls") are the form the harness README
# and the runners use; a word-only table could not read them, which is why the
# count in words drifted without a check noticing.
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
        "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def num(word):
    word = word.lower()
    if word.isdigit():
        return int(word)
    if word in NUMBER_WORDS:
        return NUMBER_WORDS[word]
    tens, _, unit = word.partition("-")
    if tens in TENS and unit in NUMBER_WORDS and 1 <= NUMBER_WORDS[unit] <= 9:
        return TENS[tens] + NUMBER_WORDS[unit]
    raise KeyError(word)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def markdown_files(root):
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if not is_build_dir(d) and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith(".md"):
                # Forward slashes on every platform: the paths are used as
                # dictionary keys and compared with literals like
                # 'references/testing-layers.md', and os.sep is '\\' on Windows.
                found.append(os.path.relpath(os.path.join(dirpath, name), root)
                             .replace(os.sep, "/"))
    return found


def slug(title):
    """The anchor GitHub gives a heading, spelled the way this repo links to it."""
    bare = re.sub(r"[^\w\s-]", "", title.strip().lower())
    # GitHub replaces each space, it does not collapse runs: "AI / ONNX" loses
    # the slash and keeps both spaces, so its anchor has two hyphens.
    return re.sub(r"\s", "-", bare)


def headings(text):
    """heading text -> slug, using the GitHub algorithm this repo's links use.

    A fenced block is not a document: a shell comment that starts with `# ` in a
    transcript used to register as a heading, so an anchor naming one passed the
    check and jumped nowhere a reader can go. GitHub also suffixes a repeated
    heading with `-1`, `-2`; the duplicate rule refuses such a file, and the
    suffix is generated here so the anchor map is the one a renderer builds.
    """
    out, fenced, seen = {}, False, {}
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not match:
            continue
        title = match.group(2).strip()
        base = slug(title)
        count = seen.get(base, 0)
        seen[base] = count + 1
        key = base if count == 0 else f"{base}-{count}"
        out[key] = title
    return out


def section_numbers(text):
    return {int(m.group(1)) for m in re.finditer(r"^## (\d+)\.", text, re.M)}


def section_title(text, number):
    match = re.search(r"^## %d\.[ \t]*(.*)$" % number, text, re.M)
    return match.group(1).strip() if match else ""


def section_bodies(text):
    """Section number -> its whole text, from the `## N.` heading to the next one.

    A reference that names what it expects usually quotes a `####` heading or a
    bold lede rather than the numbered title - "the halo is measured, not
    guessed" is a paragraph, not a section - so the comparison is against the
    section's text. What it refuses is a fragment the named section does not
    contain anywhere, which is what a re-pointed reference looks like when the
    number still exists.
    """
    out = {}
    marks = list(re.finditer(r"^## (\d+)\.", text, re.M))
    tops = [m.start() for m in re.finditer(r"^## ", text, re.M)] + [len(text)]
    for mark in marks:
        end = next(start for start in tops if start > mark.start())
        out[int(mark.group(1))] = text[mark.start():end]
    return out


def mask_code(line):
    return re.sub(r"`[^`]*`", "CODE", line)


def strip_comments(text):
    """Drop HTML comments before scanning prose.

    Slices carry `<!-- SKILL.md lines 599-647 -->` provenance comments. Those
    numbers are addresses in the file the text came from, not measurements, and
    the duplicated-measurement check read 647 as an export count.
    """
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


class Report:
    def __init__(self):
        self.problems = []

    def error(self, path, line, message):
        self.problems.append((path, line, message))

    def show(self):
        for path, line, message in self.problems:
            print(f"{path}:{line}: {message}")
        return 1 if self.problems else 0


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def check_links(root, files, texts, report):
    for path in files:
        text = texts[path]
        own_headings = headings(text)
        for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", text):
            target = match.group(1)
            line = text.count("\n", 0, match.start()) + 1
            if target.startswith(("http://", "https://", "mailto:", "#")):
                if target.startswith("#") and target[1:] not in own_headings:
                    report.error(path, line, f"anchor #{target[1:]} does not exist in this file")
                continue
            target = target.split(" ", 1)[0]
            file_part, _, anchor = target.partition("#")
            resolved = os.path.normpath(os.path.join(root, os.path.dirname(path), file_part))
            if not os.path.exists(resolved):
                report.error(path, line, f"link target '{file_part}' does not exist")
                continue
            if anchor and resolved.endswith(".md"):
                relative = os.path.relpath(resolved, root).replace(os.sep, "/")
                if relative in texts and anchor not in headings(texts[relative]):
                    report.error(path, line, f"anchor #{anchor} does not exist in {relative}")


def check_duplicate_anchors(root, files, texts, report):
    """Two headings in one file that slug to the same anchor.

    The map in headings() is keyed by anchor, so a duplicate silently overwrote
    its twin and every link check passed: §1 and §6 of
    ai-architectures-and-runtimes.md both read "What their own documentation says
    to avoid", and a link to that anchor always landed in the first one. GitHub
    disambiguates the later heading to `-1`, which nothing in this tree writes,
    so the second section was reachable only by scrolling.
    """
    for path in files:
        seen, fenced = {}, False
        for line_no, line in enumerate(texts[path].splitlines(), 1):
            if line.strip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            match = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
            if not match:
                continue
            title = match.group(2)
            anchor = slug(title)
            if anchor in seen:
                first_line, first_title = seen[anchor]
                report.error(path, line_no,
                             f"#{anchor} is already the anchor of '{first_title}' on "
                             f"line {first_line}; GitHub renames this one to "
                             f"#{anchor}-1, which no link here uses, so a link to "
                             f"#{anchor} lands in that other section - rename one")
            else:
                seen[anchor] = (line_no, title)


def check_empty_tables(root, files, texts, report):
    """A table header and separator with no data row under them.

    README carried `| File | What it is |` and its separator after a restructure
    deleted the rows and replaced the table further down: nothing was broken, so
    every link, anchor and count check passed, and the page showed an empty
    bordered box above the table that had taken its place.
    """
    separator = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")
    for path in files:
        lines = texts[path].splitlines()
        fenced = False
        for index, line in enumerate(lines):
            if line.strip().startswith("```"):
                fenced = not fenced
                continue
            if fenced or not line.lstrip().startswith("|"):
                continue
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if "-" not in following or not separator.match(following):
                continue                  # not a header row at all
            after = lines[index + 2] if index + 2 < len(lines) else ""
            if not after.lstrip().startswith("|"):
                report.error(path, index + 1,
                             f"table header '{line.strip()[:48]}' is followed by a "
                             f"separator and no data row; add the rows or drop the "
                             f"header, because it renders as an empty box")


def check_link_numbers(root, files, texts, report):
    """`[§4](other.md#6-...)` - the number shown must be the number landed on.

    Renumbering moved a heading and its anchor together, but a link's label is
    hand-written text beside the link. `[§4](x.md#6-external-...)` reads as a
    promise about §4 and delivers §6, and no renderer objects.
    """
    for path in files:
        text = texts[path]
        for match in re.finditer(r"\[(?:§\s?)?(\d+(?:\.\d+)*)\.?[^\]]*\]\(([^)\s]+)\)", text):
            label, target = match.group(1), match.group(2)
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            file_part, _, anchor = target.partition("#")
            if not anchor:
                continue
            if file_part:
                resolved = os.path.normpath(os.path.join(root, os.path.dirname(path), file_part))
                if not resolved.endswith(".md") or not os.path.exists(resolved):
                    continue
                relative = os.path.relpath(resolved, root).replace(os.sep, "/")
            else:
                relative = path
            title = headings(texts[relative]).get(anchor) if relative in texts else None
            if title is None:
                continue                  # an anchor that does not exist: check_links
            number = re.match(r"\s*(\d+(?:\.\d+)*)", title)
            if number and number.group(1) != label:
                line = text.count("\n", 0, match.start()) + 1
                report.error(path, line,
                             f"link is labelled §{label} but #{anchor} is §{number.group(1)}")


def check_absence_claims(root, files, texts, report):
    """A document that says a file is absent has to be right about it.

    README described this repository as having "no top-level `LICENSE` file"
    while `LICENSE` sat in the root and two other paragraphs linked to it. Every
    link and anchor check passed, because there was nothing broken to find: the
    reference was not to the file, but to its supposed absence. The claim is
    cheap to verify - it names a path - so verify it.
    """
    claims = [re.compile(r"no top-level `([^`]+)`", re.I),
              re.compile(r"no `([^`]+)` file (?:at|in) the (?:repository )?root", re.I)]
    for path in files:
        for pattern in claims:
            for match in pattern.finditer(texts[path]):
                claimed = match.group(1).strip()
                if os.path.exists(os.path.join(root, claimed)):
                    line = texts[path][:match.start()].count("\n") + 1
                    report.error(path, line,
                                 f"claims there is no `{claimed}`, but it exists")


HOST_RECORD_DOC = "references/verification-status.md"
HOST_RECORD_HEADING = "### What ran in a host"
# The documents through which a reader learns that a template exists and which
# one to copy. A fourth template that is missing from one of these is invisible to
# whoever reads that one first.
TEMPLATE_DOCS = ("README.md", "AGENTS.md", "SKILL.md")
# Windows workflows write `templates\minimal-ofx\build.bat`, so both separators
# have to match or the coverage check reads a file it cannot see into.
TEMPLATE_MENTION = re.compile(r"templates[/\\]([A-Za-z0-9][A-Za-z0-9._-]*)")
# A line that runs a template rather than naming it: `bash -n` on a build script is
# a syntax check, not a build, so it does not make docs.yml a build workflow.
TEMPLATE_RUN = re.compile(r"(?:build|run-tests|test)\.(?:sh|bat)\b")
# A workflow that cannot cover a template for a stated reason says so in the file
# rather than leaving a reader to conclude it forgot: `# not built here:
# templates/x - no OpenCL device on this runner`.
TEMPLATE_EXCUSED = re.compile(r"not built here:\s*templates[/\\]([A-Za-z0-9][A-Za-z0-9._-]*)")
REFERENCE_MENTION = re.compile(r"references/([A-Za-z0-9._-]+\.md)")
HOST_WORD = re.compile(r"\b(?:host|hosts|Resolve|Nuke|SCRATCH|Natron)\b", re.I)
GPU_WORD = re.compile(r"\b(?:GPU|CUDA|OpenCL)\b", re.I)
GPU_PATH = re.compile(r"\b(?:gpu|cuda|opencl)\b", re.I)

HOST_DOCS = ("README.md", "AGENTS.md", "references/checklists.md",
             "references/host-resolve.md", "references/host-nuke-scratch-natron.md")


def host_matrix_rows(root, report):
    """The matrix as (host, template, path, date, evidence basename) tuples.

    The evidence basename is part of the key because two runs of one template on
    one day differ only by which report they wrote - Resolve's default-gain run
    and its gain-2.0 run share host, template, path and date.
    """
    matrix = os.path.join(root, "references", "verification-matrix.tsv")
    if not os.path.exists(matrix):
        report.error("references/verification-matrix.tsv", 1,
                     "missing: a claim that a host ran or never ran has no authority")
        return None
    rows = []
    for number, line in enumerate(read(matrix).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [field.strip() for field in line.split("\t")]
        if len(parts) < 9:
            report.error("references/verification-matrix.tsv", number,
                         "row needs at least nine tab-separated fields: host, template, "
                         "path, date, label, gpu, driver, arch, evidence")
            continue
        evidence = parts[8]
        if not os.path.exists(os.path.normpath(os.path.join(root, evidence))):
            report.error("references/verification-matrix.tsv", number,
                         f"evidence `{evidence}` does not exist")
        rows.append((parts[0], parts[1], parts[2], parts[3], os.path.basename(evidence)))
    return rows


def host_record_table(text, report):
    """The table under HOST_RECORD_HEADING, as the same tuple shape."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip() == HOST_RECORD_HEADING:
            start = index
            break
    if start is None:
        report.error(HOST_RECORD_DOC, 1,
                     f'no "{HOST_RECORD_HEADING}" section: the host record has to be a '
                     "table, because that is the only form the matrix can be checked "
                     "against")
        return None
    rows = []
    header_seen = False
    for index in range(start + 1, len(lines)):
        line = lines[index].strip()
        # The section ends at the next heading, and the table ends at the first
        # line that is neither blank nor a row - §1 has three other tables below
        # this one (the kernel timings among them), and reading into them made
        # every timing row look like a host claim.
        if line.startswith("#"):
            break
        if not line.startswith("|"):
            if header_seen and rows and line:
                break
            continue
        cells = [cell.strip().strip("`") for cell in line.strip("|").split("|")]
        if not header_seen:
            if cells and cells[0].lower() == "host":
                header_seen = True
            continue
        joined = "".join(cells)
        if joined and set(joined) <= set("-: "):
            continue
        if len(cells) < 5:
            report.error(HOST_RECORD_DOC, index + 1,
                         "host record row needs host, template, path, date and evidence")
            continue
        link = cells[4]
        name = link.replace(")", "").replace("]", "").rsplit("/", 1)[-1]
        rows.append((cells[0], cells[1], cells[2], cells[3], name))
    return rows


def check_host_run_claims(root, files, texts, report):
    """The matrix and the host record have to agree, in both directions.

    The first version of this check could only see one sentence shape - "a host has
    never run this template" - and only in one direction, so a row added to the
    matrix or removed from it went unnoticed until a reader compared the two by
    hand. Two runs of the same template on the same day made even a count check
    impossible, which is why the record is a table with one row per matrix row:
    every tuple in the matrix has to be in it, every tuple in it has to be in the
    matrix, and the evidence files have to be the same ones.

    The never-claims stay, widened to both word orders ("Nuke and SCRATCH have run
    nothing" puts the host first) and to rendered/executed/loaded, and scoped to a
    sentence so a host named two lines earlier is not dragged in.

    The other documents that talk about hosts link `verification-matrix.tsv`
    instead of keeping their own record; a claim kept in two places is the bug
    this check exists for.
    """
    rows = host_matrix_rows(root, report)
    if rows is None:
        return

    record = host_record_table(texts.get(HOST_RECORD_DOC, ""), report)
    if record is not None:
        for row in rows:
            if row not in record:
                report.error(HOST_RECORD_DOC, 1,
                             "the matrix records '{0}' ({1} {2} {3}, {4}) and the record does not: "
                             "the record cannot be older than the runs it reports".format(*row))
        for row in record:
            if row not in rows:
                report.error(HOST_RECORD_DOC, 1,
                             "the record claims '{0}' ({1} {2} {3}, {4}) and the matrix has no "
                             "such row: the matrix is the authority".format(*row))

    hosts = sorted({row[0] for row in rows}, key=len, reverse=True)
    if hosts:
        alternatives = "|".join(re.escape(host) for host in hosts)
        verbs = r"(?:run|ran|rendered|executed|loaded)"
        # A sentence, at most: `[^.\n]` keeps a host named in the previous sentence
        # from being read as the subject of this one.
        patterns = (
            re.compile(r"(" + alternatives + r")[^.\n]{0,120}?\b(?:never|not)\b[^.\n]{0,40}?\b" + verbs, re.I),
            re.compile(r"(" + alternatives + r")[^.\n]{0,120}?\b(?:have|has|had)\s+" + verbs +
                       r"\s+nothing", re.I),
            re.compile(r"\b(?:never|nothing)\b[^.\n]{0,60}?\b" + verbs +
                       r"[^.\n]{0,60}?\b(" + alternatives + r")", re.I),
        )
        for name in files:
            body = strip_comments(texts[name])
            for pattern in patterns:
                for match in pattern.finditer(body):
                    line = body[:match.start()].count("\n") + 1
                    report.error(name, line,
                                 "claims {0} never ran, but references/verification-matrix.tsv "
                                 "records a run".format(match.group(1)))

    # "Never ran" is not the only way to make the claim. A sentence that calls a
    # GPU path unverified inside a host says the same thing in other words, and
    # SKILL.md carried one while the matrix held a Resolve session in the host's
    # CUDA processing mode. Items are split on `;` first: "a CUDA execution
    # provider" names no host, so it is not read as a host claim.
    gpu_rows = [row for row in rows if GPU_PATH.search(row[2])]
    if gpu_rows:
        negations = re.compile(
            r"\b(?:not verified|unverified|unproven|not proven|never verified)\b"
            r"(?P<tail>[^.\n]{0,200})", re.I)
        for name in files:
            body = strip_comments(texts[name])
            for match in negations.finditer(body):
                for item in match.group("tail").split(";"):
                    if HOST_WORD.search(item) is None or GPU_WORD.search(item) is None:
                        continue
                    term = GPU_WORD.search(item).group(0).lower()
                    # Which host the item names decides which rows can contradict
                    # it. "The GPU path is unverified in Natron" is true while only
                    # Resolve has a GPU row, and the first version of this rule
                    # fired on it because it matched the word, not the host.
                    named = {host.lower() for host in hosts if host.lower() in item.lower()}
                    universal = re.search(r"\b(?:any|no|every|each)\s+host", item,
                                          re.I) is not None
                    if not named and not universal:
                        continue
                    claimed = [row for row in gpu_rows
                               if (term == "gpu" or term in row[2].lower())
                               and (universal or row[0].lower() in named)]
                    if not claimed:
                        continue
                    line = body[:match.start()].count("\n") + 1
                    report.error(name, line,
                                 "calls a {0} path unverified in a host, but "
                                 "references/verification-matrix.tsv records '{1}' "
                                 "({2} {3}, {4})".format(term.upper(), *claimed[0]))

    for name in HOST_DOCS:
        if name in texts and "verification-matrix.tsv" not in texts[name]:
            report.error(name, 1,
                         "does not link references/verification-matrix.tsv: what ran in a host "
                         "is recorded in one place, and the others point at it")


def check_section_numbering(root, files, texts, report):
    """A numbered document's sections run 1..N in reading order.

    The numbers are a section's declared position. The split into references/
    once left files reading 7, 11, 2, 4, 5, 10, 9, 12 because each section kept
    the number it had in the root document it came from: not an ordering nobody
    needed, but a contradiction a reader meets on the second screen. It also
    makes every § reference ambiguous - `§5` may be the fifth section or a
    section that no longer exists - so the two checks belong together.

    A section with exactly one numbered child is the third version of the same
    problem: §12 of reference-projects.md carried 12.1 while its heading also
    held the practices table, so the file read as half restructured. Two or
    more children are a structure; one child is a numbering decision nobody
    finished, and either the other parts get numbers or this one loses its.
    """
    for path in files:
        numbers = [int(m.group(1)) for m in re.finditer(r"^## (\d+)\.", texts[path], re.M)]
        if not numbers:
            continue                      # an unnumbered router or readme
        if numbers != list(range(1, len(numbers) + 1)):
            first_wrong = next(i for i, n in enumerate(numbers) if n != i + 1)
            line = texts[path].splitlines().index(
                next(l for l in texts[path].splitlines()
                     if re.match(rf"^## {numbers[first_wrong]}\.", l))) + 1
            report.error(path, line,
                         f"sections run {numbers}, not 1..{len(numbers)} in order; "
                         f"number them by position so § references mean one thing")
        # The same discipline one level down: 5.1 under §2 means the heading
        # kept a number from the section it was cut out of, and a reader who
        # follows §2.1 lands nowhere.
        current, subsections, fenced = None, [], False

        def close_section():
            if current is None or len(subsections) != 1:
                return
            line_no, dotted = subsections[0]
            report.error(path, line_no,
                         f"{dotted} is the only numbered subsection of §{current}; "
                         f"a lone child reads as a half-finished restructure - "
                         f"number the section's other parts or drop this number")

        for line_no, line in enumerate(texts[path].splitlines(), 1):
            if line.strip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            if line.startswith("## "):
                close_section()
                section = re.match(r"^## (\d+)\.", line)
                current = int(section.group(1)) if section else None
                subsections = []
                continue
            subsection = re.match(r"^### (\d+)\.(\d+)\b", line)
            if subsection and current is not None:
                if int(subsection.group(1)) != current:
                    report.error(path, line_no,
                                 f"subsection {subsection.group(1)}.{subsection.group(2)} "
                                 f"sits in §{current}; number it {current}.N")
                else:
                    subsections.append((line_no, f"{current}.{subsection.group(2)}"))
        close_section()


def check_section_refs(root, files, texts, report):
    """`FILE.md` §12 / §3.5 - a cross-reference no renderer validates."""
    bodies_all = {path: section_bodies(texts[path]) for path in files}
    for path in files:
        text = texts[path]
        claimed = []
        # Both spellings: `FILE.md` §5 and [`FILE.md`](FILE.md) §5. The link
        # form put `)` between the name and the §, so an optional-backtick
        # pattern skipped every reference written that way - the whole class
        # went unchecked.
        # A quoted fragment after the number is the reference saying what it
        # expects to find there: `x.md` §7 "the halo is measured, not guessed".
        # Only an adjacent quote counts - a quote a few words later is prose
        # quoting the document, not a claim about which section it is.
        for match in re.finditer(
                r"([A-Za-z0-9_./-]+\.md)[`'\")\\]]*[ \t]*§[ \t]*(\d+(?:\.\d+)*)"
                r"(?:[ \t]*,?[ \t]*[\"“]([^\"”\n]{3,90})[\"”])?", text):
            claimed.append(match.span())
            target, dotted = match.group(1), match.group(2)
            named = match.group(3)
            parts = dotted.split(".")
            number = int(parts[0])
            line = text.count("\n", 0, match.start()) + 1
            resolved = os.path.normpath(os.path.join(root, os.path.dirname(path), target))
            if not os.path.exists(resolved):
                report.error(path, line, f"{target} does not exist (referenced as §{dotted})")
                continue
            relative = os.path.relpath(resolved, root).replace(os.sep, "/")
            if relative not in texts:
                continue
            if number not in section_numbers(texts[relative]):
                have = sorted(section_numbers(texts[relative]))
                report.error(path, line, f"{target} has no §{number} (sections: {have})")
                continue
            if len(parts) > 1:
                # A subsection is a heading whose text starts with N.M; the
                # parent section exists, so §3.5 could otherwise point at a
                # heading that was renumbered to 3.6.
                prefix = re.escape(".".join(parts))
                if not any(re.match(rf"^\s*{prefix}(?![\d.])", title)
                           for title in headings(texts[relative]).values()):
                    report.error(path, line, f"{target} has no §{dotted} heading")
            if named:
                # The number exists and may still point at the wrong section:
                # what the reference says it will find there is the only part of
                # it a renumbering cannot fake.
                body = section_bodies(texts[relative]).get(number, "")
                if " ".join(named.split()).lower() not in " ".join(body.split()).lower():
                                        report.error(
                        path, line,
                        f"{target} §{number} does not contain \"{named}\"; that "
                        f"section is \"{section_title(texts[relative], number)}\"")

        # A bare `§4 "Detection heads"` does not name its document: the file was
        # usually named earlier in the sentence. The title is enough to resolve
        # it when exactly one document has that text in that section - and
        # when none or two do, the reference is worth a line number, because
        # that is what a renumbering produces. References already claimed by a
        # named match above are skipped: their `§` sits in the same match.
        for match in re.finditer(
                r"§[ \t]*(\d+(?:\.\d+)*)[ \t]*,?[ \t]*[\"“]([^\"”\n]{3,90})[\"”]", text):
            if any(start <= match.start() < end for start, end in claimed):
                continue
            dotted, named = match.group(1), match.group(2)
            number = int(dotted.split(".")[0])
            flat = " ".join(named.split()).lower()
            homes = [doc for doc in files
                     if flat in " ".join(bodies_all[doc].get(number, "").split()).lower()]
            if len(homes) == 1:
                continue
            line = text.count("\n", 0, match.start()) + 1
            if not homes:
                report.error(path, line,
                             f"§{dotted} \"{named}\" is in no document's §{number}; "
                             f"either the number or the title moved")
            else:
                report.error(path, line,
                             f"§{dotted} \"{named}\" matches {len(homes)} documents "
                             f"({', '.join(sorted(homes))}); name the one you mean")


def check_counts(root, files, texts, report):
    template_count = len(
        [d for d in os.listdir(os.path.join(root, "templates"))
         if os.path.exists(os.path.join(root, "templates", d, "CMakeLists.txt"))]
    )
    # Either layout: the L-sections live in tests/testing-layers.md once the
    # references/ split happens, and in TESTING_STRATEGY.md before it.
    layers_doc = (texts.get("references/testing-layers.md")
                  or texts.get("TESTING_STRATEGY.md", ""))
    layer_count = len(re.findall(r"^## \d+\. L\d+:", layers_doc, re.M))
    ai_doc = (texts.get("references/ai-architectures-and-runtimes.md")
              or texts.get("AI_MODEL_INTEGRATION.md", ""))
    ai_section = re.search(r"^## 1\..*?^## 2\.", ai_doc, re.M | re.S)
    ai_rows = len(re.findall(r"^\| \[", ai_section.group(0), re.M)) if ai_section else 0

    for path in files:
        for line_number, line in enumerate(texts[path].splitlines(), 1):
            plain = mask_code(line)

            # Only the phrases that claim the template set: "two plug-ins in one
            # binary", "84 plug-ins" in a contract log and "32 plug-ins" of a
            # reference project are counts of something else.
            for match in re.finditer(
                    r"\b(two|three|four|five|six|seven|eight|nine|ten|\d+) "
                    r"(?:buildable|complete) (?:OpenFX )?plug-?ins?\b", plain, re.I):
                try:
                    stated = num(match.group(1).lower())
                except KeyError:
                    continue
                # "two-input plug-ins" is a model shape, not a count.
                if re.search(r"input plug-?ins?$", match.group(0), re.I):
                    continue
                if stated != template_count:
                    report.error(path, line_number,
                                 f"says {match.group(1)} plug-ins but templates/ holds "
                                 f"{template_count} with a CMakeLists.txt")

            if re.search(r"\b(both|two) templates\b", plain, re.I) and template_count != 2:
                report.error(path, line_number,
                             f"says 'both templates' but there are {template_count} templates "
                             f"(templates/*/CMakeLists.txt)")

            # "both" and "two" were the only words this rule knew, so "All four
            # templates guard the write" survived the fifth template in two
            # documents. Two phrasings claim the whole set and nothing else, so
            # those are the ones checked: a sentence-initial "All N templates"
            # and "none of the N templates". A subset ("the three templates that
            # carry SANITIZE") and a dated record ("all three templates" in a
            # 2026-11-26 row, true of the tree then) stay legal - which is why
            # the match is case-sensitive and the qualifier forms are out.
            for match in re.finditer(
                    r"\bAll (three|four|five|six|seven|eight|nine|ten|\d+) templates\b"
                    r"|\bnone of the (three|four|five|six|seven|eight|nine|ten|\d+) templates\b",
                    plain):
                try:
                    stated = num(match.group(1) or match.group(2))
                except KeyError:
                    continue
                if stated != template_count:
                    report.error(path, line_number,
                                 f"says '{match.group(0)}', but there are {template_count} "
                                 f"templates (templates/*/CMakeLists.txt)")

            # "the five templates" and "Six buildable templates" were two more
            # whole-set phrasings that outlived the sixth template: the rules above
            # need "plug-ins", a sentence-initial "All N" or "both". A line that
            # carries a date is a record of the tree then, so it is exempt.
            if not re.search(r"\b20\d\d-\d\d-\d\d\b|\bthen\b|\bof that (?:report|table)\b",
                             plain):
                for match in re.finditer(
                        r"\b(?:the|all|all of the|one of) (three|four|five|six|seven|eight|"
                        r"nine|ten|\d+) (?:buildable |complete )?templates\b"
                        r"|\b(three|four|five|six|seven|eight|nine|ten|\d+) (?:buildable|complete) "
                        r"templates\b",
                        plain, re.I):
                    try:
                        stated = num((match.group(1) or match.group(2)).lower())
                    except KeyError:
                        continue
                    if stated != template_count:
                        report.error(path, line_number,
                                     f"says '{match.group(0)}' but there are "
                                     f"{template_count} templates (templates/*/CMakeLists.txt)")

            for match in re.finditer(r"\b([A-Za-z]+|\d+) layers?\b", plain):
                try:
                    stated = num(match.group(1))
                except KeyError:
                    continue
                # "two layers" is a subset ("the two layers that..."); only a
                # count of five or more can be a claim about the whole set.
                if stated >= 5 and stated != layer_count:
                    report.error(path, line_number,
                                 f"says {match.group(1)} layers but references/testing-layers.md has "
                                 f"{layer_count} L-sections (L0-L{layer_count - 1})")

            for match in re.finditer(
                    r"\b([A-Za-z]+|\d+) shipped (?:AI )?(projects|repositories)\b", plain, re.I):
                try:
                    stated = num(match.group(1))
                except KeyError:
                    continue
                if stated != ai_rows:
                    report.error(path, line_number,
                                 f"says {match.group(1)} shipped projects but "
                                 f"references/ai-architectures-and-runtimes.md §1 lists {ai_rows} repositories")


def check_suite_totals(root, files, texts, report):
    """The suite table in runtime-comparison.md against the run it summarises.

    That table is where a reader takes a count from, and nothing compared it to
    the log: the inference template's 778 and the 2,929 total survived every gate
    while the log printed 148 x 3 + 150 + 84 = 678. The excerpt committed under
    evidence/ keeps the section headers and every `contract_test: N checks` line,
    which is enough to add the counts up per template - so the numbers the prose
    quotes are checked against the numbers the suites printed, not against each
    other.
    """
    relative = "references/runtime-comparison.md"
    text = texts.get(relative)
    if text is None:
        return
    evidence = os.path.join(root, "evidence")
    logs = sorted(
        os.path.join(evidence, name, "run-tests-full.log")
        for name in (os.listdir(evidence) if os.path.isdir(evidence) else [])
        if os.path.exists(os.path.join(evidence, name, "run-tests-full.log"))
    )
    if not logs:
        # A checkout that never took a full run has nothing to compare against;
        # saying so would be noise on every clone, so the check stays silent.
        return
    log = read(logs[-1])

    templates = [d for d in os.listdir(os.path.join(root, "templates"))
                 if os.path.exists(os.path.join(root, "templates", d, "CMakeLists.txt"))]
    counted = {}
    section = None
    for line in log.splitlines():
        if line.startswith("== ") and not line.startswith("== ["):
            section = next((name for name in templates if name in line), None)
            continue
        match = re.match(r"^(?:contract_test|opencl_suite|vulkan_suite|vulkan_mode_test|"
                         r"opencl_path_test): (\d+) checks", line)
        if match and section:
            counted[section] = counted.get(section, 0) + int(match.group(1))

    totals = {}
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 5:
            continue
        label, count_cell = cells[1], cells[3]
        owner = next((name for name in templates if name in label), None)
        if owner is None:
            total = re.match(r"^\*\*(\d[\d,]*)\b", count_cell)
            if total:
                totals["stated"] = int(total.group(1).replace(",", ""))
                totals["line"] = line_number
            continue
        numbers = [int(value) for value in re.findall(r"\d+", count_cell)]
        if not numbers:
            continue
        stated = sum(numbers)
        if owner not in counted:
            continue
        if stated != counted[owner]:
            report.error(relative, line_number,
                         f"{owner} is {stated} checks here but the log adds up to "
                         f"{counted[owner]} ({os.path.relpath(logs[-1], root)})")
    if "stated" in totals and counted:
        actual = sum(counted[name] for name in counted if name in templates)
        if totals["stated"] != actual:
            report.error(relative, totals["line"],
                         f"total says {totals['stated']} passing but the per-template rows of "
                         f"{os.path.relpath(logs[-1], root)} add up to {actual}")


def check_routing_table(root, files, texts, report):
    """SKILL.md's routing table: one row per reference document, and no dead name.

    The table is the skill's interface - a question is answered by whichever
    document its row names - so a document no row names is one an agent will not
    find, a name that is not in the tree routes nowhere, and two rows naming the
    same document leave the reader guessing which to open. The Load cell is the
    column read here, because it is the column a reader follows.

    This replaced a keyword scorer of twenty questions (`tools/check-routing.py`,
    deleted 2026-12-11): its floor of 18 of 20 let two rows point at the wrong
    documents and still pass, so it could not fail for the reason it existed.
    This one fails on the first stale name.
    """
    relative = "SKILL.md"
    text = texts.get(relative)
    if text is None:
        return
    rows, inside = [], False
    for line_number, line in enumerate(text.splitlines(), 1):
        if line.startswith("| Task in front of you |"):
            inside = True
            continue
        if not inside:
            continue
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) < 4 or set(cells[1]) <= set("-: "):
            continue
        rows.append((line_number, cells[1], cells[2]))
    if not rows:
        report.error(relative, 1, "no routing table row was found where this check reads it")
        return
    named = {}
    for line_number, task, load in rows:
        for path in re.findall(r"references/[A-Za-z0-9._-]+\.md", load):
            named.setdefault(path, []).append(line_number)
            if not os.path.exists(os.path.join(root, path)):
                report.error(relative, line_number,
                             f"row '{task[:48]}' names {path}, which is not in the tree")
    directory = os.path.join(root, "references")
    if not os.path.isdir(directory):
        return
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".md"):
            continue
        document = "references/" + name
        owners = named.get(document, [])
        if not owners:
            report.error(relative, 1,
                         f"{document} is named by no row of the routing table, so no "
                         f"question routes to it")
        elif len(owners) > 1:
            report.error(relative, owners[1],
                         f"{document} is named by {len(owners)} rows "
                         f"({', '.join(str(n) for n in owners)}); one row answers one question")


def check_skill_contract(root, files, texts, report):
    """SKILL.md against the three rules the skill ecosystem now measures (row 151).

    A 2026 audit of 138,133 public SKILL.md files found 89.3% breaking at least one
    spec rule and 91.8% carrying a reusability defect: no "use when" guidance 52.3%,
    the skill's name repeated as the H1 44.3%, and defect density rising with length
    (arXiv 2608.08453). The vendor guidance says the same thing in prose (platform
    .claude.com skill best practices, 2026). This repository already had links,
    anchors and counts under check; it had nothing measuring those three.

    The rules, and what each is for:

    * the front-matter `description` says when to use the skill, because that string
      is what an agent reads before deciding to load the file at all;
    * the document's H1 is not the name repeated - the name is already the folder,
      and an H1 that repeats it spends the first line saying nothing new;
    * no reference document is reachable only through a sibling. A reference found
      only from another reference is a document a reader arrives at by luck; the
      routing table in SKILL.md is the one index that has to name it (the table
      rule above enforces one row per document - this rule catches the case where
      the row is missing and a sibling link is the only path left).
    """
    relative = "SKILL.md"
    text = texts.get(relative)
    if text is None:
        return
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        report.error(relative, 1, "there is no YAML front matter, so the skill has no "
                                  "description for an agent to read before loading it")
        return
    try:
        closing = lines.index("---", 1)
    except ValueError:
        report.error(relative, 1, "the front matter is not closed by a second ---")
        return
    fields = {}
    for line in lines[1:closing]:
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if match:
            fields[match.group(1).lower()] = match.group(2).strip()
    name = fields.get("name", "")
    description = fields.get("description", "")
    if not name:
        report.error(relative, 1, "the front matter has no name")
    if not description:
        report.error(relative, 1, "the front matter has no description")
    else:
        if len(description) < 40:
            report.error(relative, 2, "the description is %d characters; it has no room to "
                                      "say what the skill is for" % len(description))
        if not re.search(r"\buse (?:this |it )?when\b|\bwhen to use\b|\buse (?:this|it) for\b",
                         description, re.IGNORECASE):
            report.error(relative, 2, "the description never says when to use the skill "
                                      "(no 'Use when' clause)")
    heading = None
    for line_number, line in enumerate(lines[closing + 1:], closing + 2):
        if line.startswith("# "):
            heading = (line_number, line[2:].strip())
            break
    if heading is None:
        report.error(relative, 1, "there is no H1 after the front matter")
    elif name:
        normal = lambda value: re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
        if normal(heading[1]) == normal(name):
            report.error(relative, heading[0],
                          "the H1 repeats the skill's name; the name is already the folder "
                          "and the description, so the first line says nothing new")
    body = "\n".join(lines[closing + 1:])
    directory = os.path.join(root, "references")
    if not os.path.isdir(directory):
        return
    for entry in sorted(os.listdir(directory)):
        if not entry.endswith(".md"):
            continue
        document = "references/" + entry
        if document in body:
            continue
        for other in files:
            if not other.startswith("references/") or other == document:
                continue
            if document in texts.get(other, ""):
                report.error(other, 1,
                             f"names {document} but SKILL.md does not, so the document is "
                             f"reachable only through a sibling reference")
                break


LEDGER_TSV = "references/knowledge-ledger.tsv"


def check_knowledge_ledger(root, files, texts, report):
    """Every reference document has one ledger row, and no row outlives its document (row 155).

    The rule this guards is `maintaining-this-skill.md` §4: a page is split, never
    shortened by deletion, so a fact that took a run to find keeps an owner. Prose
    could not enforce it - a restructure pass and a loss look the same in a diff -
    so the ledger says what each document owns, and this check refuses three
    shapes:

    * a reference document with no ledger row: it fell out of the tree's account of
      itself, and the next reader has no list that would notice;
    * a ledger row naming a document that is not there: the subject was dropped,
      which is the deletion the policy forbids, made visible at the one line a
      reviewer reads;
    * a document with fewer ## sections than its row records: a section left the
      page without the ledger saying so. Growing is free - only a drop is refused,
      because a drop is what a split looks like when it is really a cut.

    What it cannot see is a sentence removed from inside a surviving section, and
    the ledger does not pretend otherwise: `maintaining-this-skill.md` says so.
    """
    path = os.path.join(root, LEDGER_TSV)
    if not os.path.exists(path):
        report.error(LEDGER_TSV, 1, "there is no knowledge ledger, so nothing lists what each "
                                    "reference document owns")
        return
    rows = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) != 4:
                report.error(LEDGER_TSV, line_number,
                             f"{len(fields)} column(s), expected 4 (subject, document, scope, sections)")
                continue
            subject, document, scope, count = (field.strip() for field in fields)
            row_number = line_number
            if not subject:
                report.error(LEDGER_TSV, row_number, "a row with no subject owns nothing")
            if not scope:
                report.error(LEDGER_TSV, row_number, "a row with no scope does not say what the "
                                                     "document covers")
            if not document.startswith("references/") or not document.endswith(".md"):
                report.error(LEDGER_TSV, row_number,
                             f"{document!r} is not a reference document (references/<name>.md)")
                continue
            if document in rows:
                report.error(LEDGER_TSV, row_number,
                             f"{document} has a second row; one document, one subject")
                continue
            if not count.isdigit():
                report.error(LEDGER_TSV, row_number,
                             f"the sections column is {count!r}, which is not a number")
                continue
            rows[document] = (row_number, subject, int(count))
    for document, (row_number, subject, count) in rows.items():
        full = os.path.join(root, document)
        if not os.path.exists(full):
            report.error(LEDGER_TSV, row_number,
                         f"the row for {document} outlives its document: {subject!r} has nowhere "
                         f"to live, which is the deletion this ledger exists to make visible")
            continue
        actual = len([line for line in texts.get(document, "").splitlines() if line.startswith("## ")])
        if actual < count:
            report.error(LEDGER_TSV, row_number,
                         f"{document} has {actual} ## section(s), the ledger records {count}; a "
                         f"section left the page - split it and retarget the ledger, or say here "
                         f"why it went")
    for document in files:
        if not document.startswith("references/") or not document.endswith(".md"):
            continue
        if document not in rows:
            report.error(LEDGER_TSV, 1,
                         f"{document} has no ledger row, so nothing in the tree says what it owns")


PATTERNS_TSV = "references/plugin-patterns.tsv"
PATTERN_TESTS = {"testkit/patterns/main.cpp": "testkit/patterns/main.cpp",
                 "tools/check-install.py": "tools/check-install.py",
                 "tools/check-docs.py": "tools/check-docs.py"}


def check_plugin_patterns(root, files, texts, report):
    """Each plug-in pattern the third feedback pass reported has a test that names it (row 134).

    A rule in prose is a rule that survives until the next restructure; `references/
    plugin-patterns.tsv` binds each pattern to the document that states it and to the
    check that proves it, and this reads all three sides: the document has to carry
    the pattern's own token, and a check has to print the test's name. A pattern whose
    test is renamed or deleted fails here rather than quietly becoming prose again.
    """
    path = os.path.join(root, PATTERNS_TSV)
    if not os.path.exists(path):
        report.error(PATTERNS_TSV, 1, "there is no table of plug-in patterns, so nothing binds a "
                                      "rule to the check that proves it")
        return
    tests = {name: texts.get(name, "") for name in PATTERN_TESTS}
    for source in PATTERN_TESTS:
        full = os.path.join(root, source)
        if os.path.exists(full) and source not in texts:
            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                tests[source] = handle.read()
    seen = set()
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) != 4:
                report.error(PATTERNS_TSV, line_number,
                             f"{len(fields)} column(s), expected 4 (pattern, document, token, test)")
                continue
            pattern, document, token, test = (field.strip() for field in fields)
            if not pattern or not token or not test:
                report.error(PATTERNS_TSV, line_number, "a row with an empty field binds nothing")
                continue
            if pattern in seen:
                report.error(PATTERNS_TSV, line_number, f"{pattern!r} has a second row")
                continue
            seen.add(pattern)
            if document not in texts:
                report.error(PATTERNS_TSV, line_number,
                             f"{document} is not a document in the tree, so the rule has no owner")
                continue
            if token not in texts[document]:
                report.error(PATTERNS_TSV, line_number,
                             f"{document} never says {token!r}, so the table claims a rule the "
                             f"prose does not state")
            where = [source for source, body in tests.items() if test in body]
            if not where:
                report.error(PATTERNS_TSV, line_number,
                             f"no check prints {test!r}; the pattern is prose again")


def check_staging_runs_always(root, files, texts, report):
    """A file staged into a bundle comes from a target that runs on every build (row 134, 8.6).

    `add_custom_command(... POST_BUILD ...)` hangs off one target, so it fires when
    that target relinks and not when the staged file's content changes: a docs-only
    edit left a stale text file inside a bundle and nothing noticed, because the
    plug-in never reads it (third feedback pass, section 8.6). The rule is structural
    because the only template here that stages non-source files is the ONNX one,
    which this machine cannot build without ONNXRUNTIME_ROOT - so the check reads the
    instructions instead of trusting a bundle nobody built.
    """
    directory = os.path.join(root, "templates")
    if not os.path.isdir(directory):
        return
    # A CMakeLists.txt is not a Markdown document, so it is read from the tree
    # rather than from `texts`: a rule that watches a file nobody loads watches
    # nothing, which is how this check passed its first draft.
    for entry in sorted(os.listdir(directory)):
        document = "templates/%s/CMakeLists.txt" % entry
        full = os.path.join(directory, entry, "CMakeLists.txt")
        if not os.path.isfile(full):
            continue
        with open(full, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
        start = None
        depth = 0
        block = []
        for line_number, line in enumerate(lines, 1):
            if start is None and re.search(r"add_custom_command\s*\(", line):
                start = line_number
                block = []
                depth = line.count("(") - line.count(")")
                block.append(line)
                if depth <= 0:
                    start, block = None, []
                continue
            if start is not None:
                block.append(line)
                depth += line.count("(") - line.count(")")
                if depth <= 0:
                    body = "\n".join(block)
                    # Only the bundle matters: a copy next to a test executable is a
                    # build-tree file the test reads itself, and it is rebuilt when the
                    # test is. The failure this rule exists for is a file inside the
                    # bundle, which is what a user's copy of the plug-in ships.
                    into_bundle = ("$<TARGET_FILE_DIR:${PLUGIN_TARGET}>" in body
                                   or "Contents/" in body)
                    if ("POST_BUILD" in body and re.search(r"-E\s+copy(_if_different)?\b", body)
                            and into_bundle):
                        report.error(document, start,
                                     "stages a file into the bundle from a POST_BUILD step, which "
                                     "fires on relink and not on a content change; use an "
                                     "add_custom_target(... ALL) with add_dependencies")
                    start, block = None, []


def measured_entries(root, report):
    """Read each measurement count from its committed suite log.

    The log is the authority: a number that changes in a suite writes a new log,
    and a changed log count is compared against the documents on the next run.
    Returns `(document pattern, formatted count, what, log)`; a missing log, a
    missing match or conflicting matches is reported instead of skipped.
    """
    entries = []
    for log, reader, what, doc_pattern in MEASURED:
        path = os.path.join(root, log)
        if not os.path.isfile(path):
            report.error("tools/check-docs.py", 0,
                         f"MEASURED source log '{log}' ({what}) does not exist; "
                         "the duplicate rule has no authority to read")
            continue
        values = reader.findall(read(path))
        if not values:
            report.error("tools/check-docs.py", 0,
                         f"MEASURED source log '{log}' has no count for '{what}'; "
                         "update the reader to match the log the suite wrote")
            continue
        numbers = {int(value.replace(",", "")) for value in values}
        if len(numbers) != 1:
            report.error("tools/check-docs.py", 0,
                         f"MEASURED source log '{log}' has conflicting counts for "
                         f"'{what}': {sorted(numbers)}")
            continue
        number = f"{numbers.pop():,}"
        entries.append((re.compile(doc_pattern.replace("{number}", re.escape(number))),
                        number, what, log))
    return entries


def check_measurements(root, files, texts, report):
    for pattern, label, what, log in measured_entries(root, report):
        owners = [p for p in files if pattern.search(strip_comments(texts[p]))]
        # An entry that matches nothing is a stale rule: the suite's count moved
        # in its log, the document was corrected, and the row now guards a number
        # nobody states - so a second copy of the real figure is not caught, and
        # the row reads as coverage.
        if not owners:
            report.error("tools/check-docs.py", 0,
                         "MEASURED entry '%s' (%s from %s) matches no document, so the "
                         "duplicate rule guards nothing: the suite's count moved, "
                         "or the document that stated it links somewhere else; "
                         "update the entry or delete it" % (label, what, log))
            continue
        if len(owners) < 2:
            continue
        for path in owners:
            if path in MEASUREMENT_SOURCES:
                continue
            for line_number, line in enumerate(strip_comments(texts[path]).splitlines(), 1):
                if pattern.search(line) and not any(mark in line for mark in PROVENANCE_MARKS):
                    report.error(path, line_number,
                                 f"duplicated measurement '{label}' ({what}) without a "
                                 f"provenance mark; link to references/testing-layers.md §13 or mark "
                                 f"the line [V]")


def check_labels(root, files, texts, report):
    tag_re = re.compile(r"\[([A-Z])\]")
    for path in files:
        text = texts[path]
        used = set(tag_re.findall(text))
        if not used:
            continue
        families = []
        for name, tags in FAMILIES.items():
            if used & set(tags) - SHARED:
                families.append(name)
        # A document assembled from several sources (references/*.md) may carry
        # more than one vocabulary; the invariant that matters is that every tag
        # used is defined in the same document, which is checked below. A file
        # that mixes families and defines them all is honest; one that smuggles a
        # tag in without a legend is not.
        family = families[0] if families else None
        if len(families) > 1:
            family = None
        if family is None:
            allowed = set().union(*(set(tags) for tags in FAMILIES.values())) | SHARED
        else:
            allowed = set(FAMILIES[family]) | SHARED
        unknown = sorted(used - allowed)
        if unknown:
            report.error(path, 1, f"unknown provenance label(s) {unknown}; see the legend in "
                                  f"references/performance-model.md")
        for tag in sorted(used):
            if not re.search(rf"\*\*\[{tag}\]\*\*", text):
                line = next((i for i, l in enumerate(text.splitlines(), 1) if f"[{tag}]" in l), 1)
                report.error(path, line, f"uses [{tag}] but never defines it; add "
                                         f"'**[{tag}]** ...' to the legend")


def check_anchors(root, files, texts, report):
    """`path:123` must exist and must still have line 123.

    Anchors into an OFX checkout are validated when the checkout is present
    (`.ofx-ref`) and skipped otherwise, so a fresh clone without one passes.
    """
    for path in files:
        text = texts[path]
        for match in ANCHOR_RE.finditer(text):
            target, number = match.group(1), int(match.group(2))
            line_number = text.count("\n", 0, match.start()) + 1
            resolved = os.path.normpath(os.path.join(root, target))
            if not os.path.exists(resolved):
                relative = os.path.normpath(
                    os.path.join(root, os.path.dirname(path), target))
                if not os.path.exists(relative):
                    # Distinguish a promise about this tree from a pointer into an
                    # external checkout: `Support/Library/...`, `Merge/Merge.cpp`
                    # and a bare `ofxImageEffect.h` all live in the OpenFX or
                    # Resolve trees. A target whose first segment exists in this
                    # repository is a claim about this repository, and a file
                    # that is gone is exactly the drift this check catches.
                    first = target.split("/", 1)[0]
                    internal = "/" in target and first in os.listdir(root)
                    if internal and not target.startswith(".ofx-ref/"):
                        report.error(path, line_number,
                                     f"anchor {target}:{number} names a file that does not exist")
                    continue
                resolved = relative
            total = sum(1 for _ in open(resolved, encoding="utf-8", errors="replace"))
            if number > total:
                report.error(path, line_number,
                             f"anchor {target}:{number} is past the end of the file "
                             f"({total} lines)")
                continue
            # Existing and inside the file is not the same as pointing at
            # something: eight citations in this tree landed on `{`, `}`, `};`,
            # `return;` or a blank line after the code moved, and a reader who
            # follows one learns nothing. Only this tree's sources are checked;
            # an external header's formatting is not this repository's claim.
            if target.startswith(".ofx-ref/") or resolved.startswith(
                    os.path.join(root, "testkit", "official-host")):
                continue
            if not target.endswith((".cpp", ".h", ".hpp", ".c", ".py", ".sh", ".bat", ".ps1",
                                    ".yml", ".yaml", ".cmake", ".txt")):
                continue
            with open(resolved, encoding="utf-8", errors="replace") as handle:
                lines = handle.read().replace("\r\n", "\n").split("\n")
            content = lines[number - 1].strip()
            if not content or content in ("{", "}", "};", "});", "return;", "return 0;"):
                report.error(path, line_number,
                             f"anchor {target}:{number} points at "
                             f"{'a blank line' if not content else repr(content)}, not at code")


def check_link_shape(root, files, texts, report):
    """A link written `[label(target)` instead of `[label](target)`.

    check_links only looks at what it can parse, so a bracket lost by a rewrite
    is invisible to it: the label simply stops being a link. That happened to
    four links when the documents moved, so scan for the shape directly.
    """
    shape = re.compile(r"\[[^\[\]]*\([^()\[\]]*\.md[^()\[\]]*\)")
    for path in files:
        text = strip_comments(texts[path])
        for match in shape.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            report.error(path, line,
                         f"malformed link {match.group(0)[:60]!r}: missing `]` before `(`")


# The entry points use a bare "§3" for "§3 of SKILL.md". That was safe while
# one long file held every section. After the split into references/ the numbers
# are not contiguous any more, so a bare number that names a section SKILL no
# longer has - the checklists' old §10, verification status's old §12 - reads as
# a live pointer to nothing. Qualified citations ("references/x.md §3.8") are
# checked by check_section_refs; this one covers the short form.
BARE_SECTION_FILES = ("README.md", "AGENTS.md", "SKILL.md")

# The heading skeleton, written once after the split into references/ and
# committed. Regenerate it only on purpose: it is the record of what existed,
# not a description of the tree today.
HEADING_MANIFEST = "tools/heading-manifest.tsv"



def check_text_hygiene(root, files, texts, report):
    """A control character, or a link whose target is a code span.

    A rewrite that ate a letter leaves a form feed where the letter was, and the
    line still reads as a sentence: one `findstr.exe` became `indstr.exe` that
    way and no check looked. The second shape is the one the SKILL.md split
    produced, a code span where a link target belongs, and the link check simply
    stops parsing the line.
    """
    for path in files:
        for number, line in enumerate(texts[path].splitlines(), 1):
            bad = [c for c in line if ord(c) < 32 and c != "\t"]
            if bad:
                report.error(path, number,
                             "carries control character U+%04X; a rewrite that ate "
                             "a letter hides here" % ord(bad[0]))
            if "](" + "`" in line:
                report.error(path, number,
                             "has `](` followed by a backtick: a link target that "
                             "is a code span")

def check_bare_sections(root, files, texts, report):
    skill_sections = section_numbers(texts.get("SKILL.md", ""))
    for path in BARE_SECTION_FILES:
        text = texts.get(path)
        if text is None:
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            for match in re.finditer(r"\u00a7\s?(L?\d+)", line):
                before = line[:match.start()]
                if ".md" in before:
                    continue          # qualified: check_section_refs has it
                number = match.group(1)
                if number.startswith("L") or int(number) not in skill_sections:
                    report.error(path, line_number,
                                 f"bare §{number} names no section of SKILL.md "
                                 f"(it has {sorted(skill_sections)}); cite the file, "
                                 f"e.g. 'references/x.md §{number}'")


def heading_titles(text):
    """Every heading's text, ignoring fenced blocks.

    A fenced block can start a line with '# ' (a shell comment in a transcript)
    and check_links' slug map tolerates that; here it would let a deleted
    heading "match" a line of output.
    """
    titles, fenced = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
        if match:
            titles.append(match.group(1))
    return titles


def heading_key(text):
    """The comparison form: words only, no markup, no section number.

    The restructure renumbered sections deliberately (old §11 became §4), so a
    number cannot be part of a heading's identity; losing the number is fine,
    losing the words is not.
    """
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"^\s*(L?\d+(?:\.\d+)*)[.)]?\s+", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def check_heading_manifest(root, files, texts, report):
    path = os.path.join(root, HEADING_MANIFEST)
    if not os.path.exists(path):
        report.error(HEADING_MANIFEST, 1,
                     "missing; it is the record of which headings a restructure "
                     "had to preserve")
        return

    rows, declared = [], None
    for number, line in enumerate(read(path).splitlines(), 1):
        if line.startswith("# headings:"):
            try:
                declared = int(line.split(":", 1)[1])
            except ValueError:
                report.error(HEADING_MANIFEST, number, f"unreadable count: {line!r}")
            continue
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 4:
            report.error(HEADING_MANIFEST, number,
                         f"{len(parts)} columns, expected 4 "
                         f"(source, heading, home file, current heading)")
            continue
        rows.append((number, parts))

    if declared is not None and declared != len(rows):
        report.error(HEADING_MANIFEST, 1,
                     f"declares {declared} headings but lists {len(rows)}; a "
                     f"partial write or a truncated row would hide sections")

    present = {}
    for doc in files:
        present[doc] = {heading_key(title) for title in heading_titles(texts[doc])}

    # A row that duplicates another row's claim covers nothing extra: the two
    # normalise to one heading, so a later dedupe keeps whichever it meets first
    # and the count still looks right. That is how PATTERN_INDEX.md's Contents
    # row disappeared after the split. Reject the shape, name both lines, and let
    # the fix be one row that lists both sources.
    seen = {}
    for number, (source, heading, home, current) in rows:
        claim = (home, heading_key(current or heading))
        if claim in seen:
            first_number, first_heading, first_source = seen[claim]
            report.error(HEADING_MANIFEST, number,
                         f"duplicate row: '{heading}' from {source} claims the same "
                         f"heading in {home} as line {first_number} "
                         f"('{first_heading}' from {first_source}); make it one row "
                         f"whose first column names both documents")
            continue
        seen[claim] = (number, heading, source)

    for number, (source, heading, home, current) in rows:
        if home not in present:
            report.error(HEADING_MANIFEST, number,
                         f"'{heading}' from {source} maps to {home}, which is not "
                         f"a document in this tree")
            continue
        wanted = current or heading
        if heading_key(wanted) not in present[home]:
            report.error(HEADING_MANIFEST, number,
                         f"'{heading}' (from the pre-split {source}) is no longer "
                         f"a heading of {home}; if it was renamed, put the new "
                         f"text in the fourth column, otherwise the section was lost")


CODE_SUFFIXES = (".cpp", ".h", ".c", ".hpp", ".bat", ".sh", ".py", ".cmake")
CODE_SKIP_DIRS = {".git", ".validation", ".ofx-ref", "build", "build-sanitize",
                  "__pycache__", "cmake-build-debug"}
CODE_SKIP_PREFIXES = ("build-", "cmake-build-")
# `references/onnx-and-tensorrt.md` section 4 / `foo.md` §4 / bar.md §4.5.
# One optional line break between the name and the marker, and the break has to
# carry a comment marker: a wrapped reference is the normal case ("... see
# references/foo.md\n# section 7"), while a bare line break would let a name at the
# end of one paragraph claim a "section 3" from the next.
# A markdown link between the name and the marker is the same reference in
# another dress: `[`references/x.md`](references/x.md) §5`. The old pattern
# required the marker adjacent to the name, so that spelling - the one a comment
# picks when it wants the reference clickable - was never checked at all.
# A quoted fragment right after the number is the comment saying what it
# expects to find: the same rule as in the documents (rule 2).
SECTION_REF = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_.-]*\.md)`?"
    r"(?:\]\([^)\n]*\))?[ \t]*"
    r"(?:\n[ \t]*(?:#|//|\*)[ \t]*)?"
    r"(?:section|§)[ \t]*(\d+)"
    r"(?:[ \t]*,?[ \t]*[\"“]([^\"”\n]{3,90})[\"”])?")


def code_files(root):
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in CODE_SKIP_DIRS
                   and not d.startswith(CODE_SKIP_PREFIXES) and not is_build_dir(d)]
        for name in files:
            if name.endswith(CODE_SUFFIXES) or name == "CMakeLists.txt":
                found.append(os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/"))
    return sorted(found)


def check_code_section_refs(root, files, texts, report):
    """`references/foo.md` section 7 inside a comment must exist in foo.md.

    The document-level equivalent (rule 2) only reads the documents. A comment is
    where an agent looks while editing, and it is the copy nobody re-reads when a
    section number moves - fifteen of them pointed at section 7 of
    onnx-and-tensorrt.md, which had sections 1 to 6.
    """
    sections = {}
    bodies = {}
    for path in files:
        numbers = set()
        for match in re.finditer(r"^#{2,3}\s+(\d+)", texts[path], re.MULTILINE):
            numbers.add(int(match.group(1)))
        sections[path] = numbers
        bodies[path] = section_bodies(texts[path])
    for path in code_files(root):
        try:
            text = read(os.path.join(root, path))
        except OSError:
            continue
        for match in SECTION_REF.finditer(text):
            name, number = match.group(1), int(match.group(2))
            candidates = [f"references/{name}", name]
            target = next((c for c in candidates if c in sections), None)
            if target is None:
                continue  # a document this tree does not hold: not our claim
            if number not in sections[target]:
                line_number = text.count("\n", 0, match.start()) + 1
                report.error(path, line_number,
                             f"says {name} section {number}, but that document has "
                             f"sections {sorted(sections[target]) or 'none'}")
                continue
            named = match.group(3)
            if named:
                body = bodies[target].get(number, "")
                if " ".join(named.split()).lower() not in " ".join(body.split()).lower():
                    line_number = text.count("\n", 0, match.start()) + 1
                    report.error(
                        path, line_number,
                        f"says {name} section {number} contains \"{named}\"; that "
                        f"section is \"{section_title(texts[target], number)}\"")


TOOL_DATA_FILES = {
    # Not programs: a shared import helper and two data files the tools read.
    "_ort_common.py",
    "heading-manifest.tsv",
    "coverage-exceptions.txt",
}


def template_names(root):
    """The templates in the tree: a `templates/<name>/CMakeLists.txt` is one."""
    directory = os.path.join(root, "templates")
    if not os.path.isdir(directory):
        return []
    return sorted(name for name in os.listdir(directory)
                  if os.path.isfile(os.path.join(directory, name, "CMakeLists.txt")))


def check_template_inventory(root, files, texts, report):
    """The entry documents and the tree agree on which templates exist, by name.

    The count check can only see a stated number, and a table row that is simply
    absent states nothing. This walks the names in both directions: a template in
    the tree that README, AGENTS or SKILL never names, and a `templates/<name>`
    in any document that is not a template any more.
    """
    names = template_names(root)
    for doc in TEMPLATE_DOCS:
        text = texts.get(doc)
        if text is None:
            continue
        mentioned = set(TEMPLATE_MENTION.findall(text))
        for name in names:
            if name not in mentioned:
                report.error(doc, 1,
                             f"does not name templates/{name}/, which is in the tree; "
                             f"the entry documents are how a reader learns a template exists")
    for path in files:
        for match in TEMPLATE_MENTION.finditer(texts[path]):
            if match.group(1) not in names:
                # A real file directly under templates/ (templates/manifest.json) is
                # not a template directory and must not be reported as a stale name.
                if os.path.isfile(os.path.join(root, "templates", match.group(1))):
                    continue
                line = texts[path][:match.start()].count("\n") + 1
                report.error(path, line,
                             f"names templates/{match.group(1)}/, which is not a template "
                             f"in this tree (templates/*/CMakeLists.txt)")


def check_template_selection(root, files, texts, report):
    """Every template is offered by a table row, not only named in passing.

    The scaffold table in SKILL.md and the layout table in README.md are where a
    reader chooses a starting point. A template that appears in prose but in no
    row cannot be chosen, which is how the OpenCL template stayed invisible while
    three reference documents named it.

    One row in either document is enough. Demanding a row in both made a second
    copy of the same list the price of adding a template, and the two tables serve
    different readers - README's is about what the tree contains, SKILL's about
    what to copy. A single-template project therefore spends its effort where the
    choice is actually made.
    """
    names = template_names(root)
    rows = [line
            for doc in ("SKILL.md", "README.md")
            for line in texts.get(doc, "").splitlines()
            if line.lstrip().startswith("|")]
    for name in names:
        # README's layout row names the directory (`minimal-ofx`) and gives the
        # path only once, so both spellings count as offering it.
        offered = (f"templates/{name}/", f"`{name}`")
        if not any(any(form in row for form in offered) for row in rows):
            report.error("SKILL.md", 1,
                         f"no table row in SKILL.md or README.md offers templates/{name}/ "
                         f"as a starting point; prose elsewhere does not choose a scaffold")


def check_reference_paths(root, files, texts, report):
    """A `references/<name>.md` exists, and every reference is routed to.

    A broken link is caught by the link check, but the mention an agent follows is
    a backticked path in prose, and a document nobody links is invisible even
    though every link in the tree resolves.
    """
    directory = os.path.join(root, "references")
    if not os.path.isdir(directory):
        return
    present = {name for name in os.listdir(directory) if name.endswith(".md")}
    for path in files:
        for match in REFERENCE_MENTION.finditer(texts[path]):
            if match.group(1) not in present:
                line = texts[path][:match.start()].count("\n") + 1
                report.error(path, line,
                             f"names references/{match.group(1)}, which does not exist")
    # Reachable from anywhere, not only from the four documents that route: a
    # detail document linked from the reference that owns the subject is routed
    # just as well, and requiring an entry-document mention made every new
    # reference add a line to a list it does not belong in. What the rule still
    # catches is the document nobody names at all - a file that may as well not
    # be in the tree.
    for name in sorted(present):
        own = "references/" + name
        if not any(name in texts[path] for path in files if path != own):
            report.error(own, 1,
                         "is named by no document; a reference nothing routes to is "
                         "invisible even though every link in the tree resolves")


def check_ci_template_coverage(root, files, texts, report):
    """A template no workflow builds is one whose breakage lands on a contributor.

    `linux.yml` runs `run-tests.sh`, which builds all four, so a mention in the
    gate script counts as coverage. A workflow that enumerates templates itself
    has to enumerate all of them: `windows.yml` listed three of four.
    """
    names = template_names(root)
    if not names:
        return
    gate_path = os.path.join(root, "run-tests.sh")
    gate = read(gate_path) if os.path.exists(gate_path) else ""
    covered = set(TEMPLATE_MENTION.findall(gate))
    workflows = {}
    directory = os.path.join(root, ".github", "workflows")
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            if not name.endswith(".yml"):
                continue
            relative = f".github/workflows/{name}"
            # Only the lines that run a template make a workflow a build workflow;
            # a canary that names one model, or a `bash -n` on a script, is not
            # claiming to cover the set.
            builds = set()
            text = read(os.path.join(directory, name))
            excused = set(TEMPLATE_EXCUSED.findall(text))
            for line in text.splitlines():
                if TEMPLATE_RUN.search(line) and "bash -n" not in line:
                    builds |= set(TEMPLATE_MENTION.findall(line))
            if builds:
                covered |= builds
                # A workflow that builds one template is not claiming the set:
                # a dedicated job for a single template is a legitimate shape,
                # and demanding the other three (or an excuse comment) made that
                # shape cost a comment nobody reads. From two templates upward
                # the workflow is enumerating the family and has to be complete.
                if len(builds) >= 2:
                    workflows[relative] = (builds, excused)
    for name in names:
        if name not in covered:
            report.error("run-tests.sh", 1,
                         f"no workflow and no step of the gate builds templates/{name}/")
    for relative, (mentioned, excused) in workflows.items():
        missing = [name for name in names
                   if name not in mentioned and name not in excused]
        for name in missing:
            report.error(relative, 1,
                         f"names {len(mentioned)} template(s) and not templates/{name}/; "
                         f"build it here or say in the step why it is missing")


TEMPLATE_MANIFEST = "templates/manifest.json"


def check_template_manifest(root, files, texts, report):
    """Every template has one accurate row in templates/manifest.json.

    The manifest is the machine-readable list of what each template is for: its
    context, architecture, prerequisites, build and test entry points, owning
    document and verification label. The docs gate refuses a missing template, a
    row for a template that is gone, a duplicate row, a missing field, a build or
    test path that does not exist, an owner that does not exist, or a
    verification field with no provenance label. A catalogue that drifts from the
    tree is worse than no catalogue, so it is checked like the reference ledger.
    """
    path = os.path.join(root, TEMPLATE_MANIFEST)
    if not os.path.exists(path):
        report.error(TEMPLATE_MANIFEST, 1,
                     "missing; templates need one checked manifest row each")
        return
    try:
        data = json.loads(read(path))
    except ValueError as error:
        report.error(TEMPLATE_MANIFEST, 1, f"is not JSON: {error}")
        return
    rows = data.get("templates") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        report.error(TEMPLATE_MANIFEST, 1, "has no templates list")
        return
    template_dir = os.path.join(root, "templates")
    present = sorted(name for name in os.listdir(template_dir)
                     if os.path.isfile(os.path.join(template_dir, name, "CMakeLists.txt")))
    seen = {}
    required = ("name", "path", "contexts", "architecture", "pixel_formats",
                "prerequisites", "build", "test", "verification", "owner")
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            report.error(TEMPLATE_MANIFEST, 1, f"templates[{index}] is not an object")
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            report.error(TEMPLATE_MANIFEST, 1, f"templates[{index}] has no name")
            continue
        if name in seen:
            report.error(TEMPLATE_MANIFEST, 1, f"{name} has a second manifest row")
            continue
        seen[name] = row
        for field in required:
            value = row.get(field)
            if isinstance(value, str):
                empty = not value.strip()
            else:
                empty = not value
            if empty:
                report.error(TEMPLATE_MANIFEST, 1, f"{name} has no {field}")
        if row.get("path") != f"templates/{name}":
            report.error(TEMPLATE_MANIFEST, 1,
                         f"{name} path is {row.get('path')!r}, expected templates/{name}")
        for field in ("build", "build_windows", "test", "test_windows"):
            target = row.get(field)
            if target and not os.path.exists(os.path.join(root, target)):
                report.error(TEMPLATE_MANIFEST, 1,
                             f"{name} {field} names {target}, which does not exist")
        owner = row.get("owner")
        if owner and not os.path.exists(os.path.join(root, owner)):
            report.error(TEMPLATE_MANIFEST, 1, f"{name} owner {owner} does not exist")
        verification = str(row.get("verification") or "")
        if verification and not re.search(r"\[[VIBU]\]", verification):
            report.error(TEMPLATE_MANIFEST, 1,
                         f"{name} verification carries no [V]/[I]/[B]/[U] label")
    for name in present:
        if name not in seen:
            report.error(TEMPLATE_MANIFEST, 1,
                         f"does not list templates/{name}, which has a CMakeLists.txt")
    for name in seen:
        if name not in present:
            report.error(TEMPLATE_MANIFEST, 1,
                         f"lists templates/{name}, which has no CMakeLists.txt in the tree")


def check_tool_inventory(root, files, texts, report):
    """Every program in tools/ has to be findable from the two places that list them.

    A tool that no document names is a tool nobody runs, and the README's tools
    row had gone four entries stale before anything noticed: `check-runtime.py`,
    `check-model-canary.py` and two C++ probes were in the
    directory and in no list. The rule is deliberately the weakest useful one -
    the file name appears somewhere in README.md and in
    references/testing-layers.md - because a table row's wording is not something
    a checker can judge.
    """
    tools_dir = os.path.join(root, "tools")
    if not os.path.isdir(tools_dir):
        return
    listed_where = ("README.md", "references/test-runs-and-tools.md")
    for name in sorted(os.listdir(tools_dir)):
        if name in TOOL_DATA_FILES or name.startswith(".") or name == "__pycache__":
            continue
        if not os.path.isfile(os.path.join(tools_dir, name)):
            continue
        # The tools table moved to references/test-runs-and-tools.md when §13 left
        # testing-layers.md, and a split part may not grow a row of its own: the
        # losslessness check compares it with the frozen copy line for line. A tool
        # added after the split is named in the hub sentence instead, so either
        # document satisfies this rule.
        hub_sentence = texts.get("references/testing-layers.md", "")
        for place in listed_where:
            text = texts.get(place)
            if text is None:
                continue
            if name not in text and name not in hub_sentence:
                report.error(place, 1,
                             f"tools/{name} is not mentioned here; a tool no document lists "
                             f"is a tool nobody runs")


# ---------------------------------------------------------------------------
# The ONNX Runtime pin
# ---------------------------------------------------------------------------

ORT_ACTION = ".github/actions/onnx-runtime/action.yml"
ORT_RELEASE_PATH = re.compile(r"onnxruntime-linux-x64-(?:gpu_cuda\d+-)?(\d+\.\d+\.\d+)")
ORT_VERSION = re.compile(r"(\d+\.\d+\.\d+)")


def tree_counts(root):
    """The counts about the checkout itself that a document may quote."""
    workflows_dir = os.path.join(root, ".github", "workflows")
    workflows = (len([name for name in os.listdir(workflows_dir)
                      if name.endswith((".yml", ".yaml"))])
                 if os.path.isdir(workflows_dir) else 0)
    scripts = 0
    for directory, _, filenames in os.walk(root):
        relative = os.path.relpath(directory, root).replace(os.sep, "/")
        parts = [] if relative == "." else relative.split("/")
        if any(is_build_dir(part) for part in parts):
            continue
        scripts += len([name for name in filenames if name.endswith(".sh")])
    controls, variants = 0, 0
    runner = os.path.join(root, "testkit", "run-negative-controls.sh")
    if os.path.exists(runner):
        text = read(runner)
        for line in text.splitlines():
            # A call puts a quoted title after the name; the definitions start with
            # the same word and `()` - counting those made the runner look like it
            # ran nineteen controls.
            if re.match(r"^(run_control|run_pass|run_pass_mentioning) \"", line):
                controls += 1
            if "negative-controls/stub_roi_context.c" in line:
                variants += 1
    stubs = 0
    stub_dir = os.path.join(root, "testkit", "negative-controls")
    if os.path.isdir(stub_dir):
        stubs = len([name for name in os.listdir(stub_dir) if name.endswith(".c")])
    references_dir = os.path.join(root, "references")
    references = (len([name for name in os.listdir(references_dir)
                       if name.endswith(".md")])
                  if os.path.isdir(references_dir) else 0)
    return {"documents": len(markdown_files(root)), "scripts": scripts,
            "workflows": workflows, "controls": controls,
            "references": references, "stubs": stubs, "variants": variants}


def check_tree_counts(root, files, texts, report):
    """Numbers about this checkout, compared with the checkout.

    Every count here has a file it is derived from, and each one had already
    drifted while a green gate said nothing: the negative controls were "fifteen"
    in one document and sixteen in the runners, the SPDX line count was 109 in the
    suite table and 114 in the tool's own output, and the testkit table's line
    counts were a quarter of the files they describe. The comparison is on the
    number, not on the wording, and a line carrying a date is skipped: a dated row
    records what a run printed on that day.

    File sizes are compared within 30%, because the table writes them as
    approximations (`~1,100`) and an exact rule would be a second source of truth
    for a number nobody needs to know precisely. A 2x miss is still a miss.
    """
    counts = tree_counts(root)
    dated = re.compile(r"\b20\d\d-\d\d-\d\d\b")
    for path in files:
        for number, line in enumerate(texts[path].splitlines(), 1):
            if dated.search(line):
                continue
            plain = mask_code(line)

            match = re.search(r"\b(\d[\d,]*) documents?, 0 problems", plain)
            if match and int(match.group(1).replace(",", "")) != counts["documents"]:
                report.error(path, number,
                             f"says {match.group(1)} documents but the tree holds "
                             f"{counts['documents']} markdown files")

            match = re.search(r"\b(\d[\d,]*) scripts?\b", plain, re.I)
            if match and int(match.group(1).replace(",", "")) != counts["scripts"]:
                report.error(path, number,
                             f"says {match.group(1)} scripts but {counts['scripts']} "
                             f"tracked *.sh files exist")

            match = re.search(r"\b(\d[\d,]*) workflows?\b", plain, re.I)
            if match and int(match.group(1).replace(",", "")) != counts["workflows"]:
                report.error(path, number,
                             f"says {match.group(1)} workflows but "
                             f".github/workflows holds {counts['workflows']}")

            match = re.search(r"\b(\d[\d,]*) controls?\b", plain, re.I)
            if match and int(match.group(1).replace(",", "")) != counts["controls"]:
                report.error(path, number,
                             f"says {match.group(1)} controls but "
                             f"testkit/run-negative-controls.sh runs {counts['controls']}")

            # The harness README and the two runners state the count in words
            # ("twenty-four controls"), which the digit rule above never read.
            # The count belongs to the runner, so this is scoped to the files
            # that describe it.
            if path in ("testkit/README.md", "references/testing-layers.md"):
                for match in re.finditer(
                        r"builds (?:those|the) ([A-Za-z]+(?:-[A-Za-z]+)?) controls"
                        r"|the same ([A-Za-z]+(?:-[A-Za-z]+)?) controls",
                        plain, re.I):
                    word = match.group(1) or match.group(2)
                    try:
                        stated = num(word)
                    except KeyError:
                        continue
                    if stated != counts["controls"]:
                        report.error(path, number,
                                     f"says {word} controls but "
                                     f"testkit/run-negative-controls.sh runs "
                                     f"{counts['controls']}")

            match = re.search(
                r"\b([A-Za-z]+(?:-[A-Za-z]+)?|\d[\d,]*) single-subject "
                r"documents?\b", plain, re.I)
            if match:
                try:
                    stated = num(match.group(1))
                except KeyError:
                    stated = None
                if stated is not None and stated != counts["references"]:
                    report.error(path, number,
                                 f"says {match.group(1)} single-subject "
                                 f"documents but references/ holds "
                                 f"{counts['references']} .md files")

            match = re.search(r"\b(\d+) stubs? \+ (\d+) ([a-z]+)-way", plain, re.I)
            if match:
                ways = match.group(3).lower()
                wanted_ways = num(ways) if ways in NUMBER_WORDS else None
                if int(match.group(1)) != counts["stubs"] - 1:
                    report.error(path, number,
                                 f"says {match.group(1)} separate stubs but "
                                 f"testkit/negative-controls holds {counts['stubs']} files")
                if wanted_ways is not None and wanted_ways != counts["variants"]:
                    report.error(path, number,
                                 f"says the ROI stub is built {ways}-way but the runner "
                                 f"builds it {counts['variants']} ways")

            # File sizes, when the row names the file it is describing.
            # The path is inside backticks, so this part reads the raw line: mask_code
            # replaces inline code, and the target would be gone.
            size = (re.search(r"\|\s*~\s*(\d[\d,]*)\s*\|", line) or
                    re.search(r"about\s+(\d[\d,]*)\s+lines", line))
            target = re.search(r"`(testkit/[\w./+-]+)`", line)
            if size and target and not target.group(1).endswith("/"):
                candidate = os.path.join(root, target.group(1))
                if os.path.isfile(candidate):
                    actual = len(read(candidate).splitlines())
                    stated = int(size.group(1).replace(",", ""))
                    if abs(stated - actual) > 0.3 * actual:
                        report.error(path, number,
                                     f"says {target.group(1)} is about {stated} lines; "
                                     f"it is {actual}")


    # The two runners state the count in their own headers, which are not
    # markdown files and so are not in the loop above.
    for relative, pattern in (
            ("testkit/run-negative-controls.sh",
             r"the same ([A-Za-z]+(?:-[A-Za-z]+)?) controls built with"),
            ("testkit/run-negative-controls.bat",
             r"== \[4/4\] ([A-Za-z]+(?:-[A-Za-z]+)?) controls ==")):
        candidate = os.path.join(root, relative)
        if not os.path.exists(candidate):
            continue
        match = re.search(pattern, read(candidate))
        if not match:
            continue
        try:
            stated = num(match.group(1))
        except KeyError:
            continue
        if stated != counts["controls"]:
            report.error(relative, 1,
                         f"says {match.group(1)} controls but the runner "
                         f"invokes {counts['controls']}")


# --------------------------------------------------------------- §1 against its log
TIMINGS_LOG = re.compile(r"evidence/[0-9a-z][\w-]*/suite-timings\.log")
TIMINGS_ROW = re.compile(
    r"^(?P<stage>[a-z][a-z0-9-]*)\s+(?P<sec>\d+(?:\.\d+)?)\s*s\s+(?P<rest>\S.*)$")


def read_timings(path):
    """The last pass a suite-timings.log records: stage -> seconds and what it printed.

    A file may hold several passes (the 2026-11-27 one holds four), so the last row
    for a stage wins, as does the last footer. Rows without a printed line after
    the clock are not stage rows and are skipped.
    """
    stages, order = {}, []
    footer = {}
    for line in read(path).splitlines():
        match = TIMINGS_ROW.match(line)
        if match:
            stage = match.group("stage")
            if stage not in stages:
                order.append(stage)
            stages[stage] = (float(match.group("sec")), match.group("rest").strip())
            continue
        for key, needle in (("sum", "sum of the eight rows"),
                            ("stopwatch", "one stopwatch around the block")):
            if needle in line:
                number = re.search(r":\s*(\d+(?:\.\d+)?)\s*s", line)
                if number:
                    footer[key] = float(number.group(1))
    return order, stages, footer


def check_runtime_section(root, texts, report):
    """Section 1 of runtime-comparison.md, compared with the log it cites.

    That table is the one place where a count and a clock are meant to describe the
    same pass, and until now nothing compared either with the log the section
    names: the negative-control row kept 737 across sixteen runs while the log
    printed 723 from fifteen, and its clock said 13.6 s against the log's 15.2 s.
    A reader could see the contradiction only by opening the log; the gate sees it
    the same way, by parsing the eight stage rows and the two footers.

    Three comparisons, all against the cited pass:

    * every stage row's clock equals the log's clock for that stage;
    * the assertions column adds up to the count the log prints for that stage
      (the log prints the stage's total, the table its parts - `486 + 98` for the
      584 the CUDA stage printed);
    * the total row carries the log's row sum and its stopwatch.

    Any other `N s` inside the section has to be a clock some pass in evidence/
    recorded, or the difference between two of them: that is what makes the
    paragraph quoting an earlier pass (127.3 s, 0.9 s, 3.1 s) checkable instead of
    free text.
    """
    path = "references/runtime-comparison.md"
    if path not in texts:
        return
    text = texts[path].replace("\r\n", "\n")
    start = text.find("## 1.")
    if start < 0:
        return
    end = text.find("\n## ", start + 1)
    section = text[start:end if end > 0 else len(text)]
    first_line = text[:start].count("\n") + 1

    cited = TIMINGS_LOG.search(section)
    if not cited:
        report.error(path, first_line,
                     "§1 quotes no suite-timings.log, so its table answers to nothing")
        return
    log = cited.group(0)
    if not os.path.isfile(os.path.join(root, log)):
        return  # the link check owns a path that is not there
    order, stages, footer = read_timings(os.path.join(root, log))
    if not stages:
        report.error(path, first_line, f"§1 cites {log}, which records no pass")
        return

    rows = []
    header_seen = False
    for offset, line in enumerate(section.splitlines()):
        if not line.startswith("|") or set(line) <= set("|-: \t"):
            continue
        if not header_seen:
            header_seen = True
            continue
        rows.append([first_line + offset, line])

    used = set()
    for stage in order:
        wanted = re.compile(r"\b" + re.escape(stage).replace("\\-", "[- ]") + r"\b")
        index = next((i for i, (_, line) in enumerate(rows)
                      if i not in used and wanted.search(line)), None)
        if index is None:
            continue
        used.add(index)
        number, line = rows[index]
        seconds, printed = stages[stage]
        clock = re.search(r"(\d+(?:\.\d+)?)\s*s\b", line)
        if clock and abs(float(clock.group(1)) - seconds) > 0.05:
            report.error(path, number,
                         f"says {clock.group(1)} s for {stage} where {log} recorded "
                         f"{seconds:g} s")
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if stage.startswith("negative"):
            continue  # its count is a whole-suite figure, compared below
        counted = re.search(r"^(\d[\d,]*)\s+check", printed)
        if not counted or int(counted.group(1).replace(",", "")) == 0 or len(cells) < 3:
            continue
        wanted_total = int(counted.group(1).replace(",", ""))
        parts = [int(part.replace(",", ""))
                 for part in re.findall(r"\d[\d,]*", cells[2])]
        if parts and sum(parts) != wanted_total:
            report.error(path, number,
                         f"the assertions for {stage} add up to {sum(parts)}, but "
                         f"{log} printed {wanted_total}")

    # The negative controls: the suite's own log is the authority, because the
    # pass in suite-timings.log names only the row it summed.
    controls_log = newest_evidence(root, "negative-controls.log")
    if controls_log and "negative-controls" in stages:
        text_of_log = read(controls_log)
        runs = re.findall(r"^contract_test: (\d+) checks", text_of_log, re.M)
        headers = len(re.findall(r"^--- negative control", text_of_log, re.M))
        # The result line is indented; the log's own prose mentions the word too.
        caught = len(re.findall(r"^\s+caught \(exit", text_of_log, re.M))
        for index, (number, line) in enumerate(rows):
            # The stage loop above already matched this row for its clock; the
            # counts are a second question about the same line.
            if "negative control" not in line.lower():
                continue
            used.add(index)
            stated = {int(part.replace(",", ""))
                      for part in re.findall(r"\d[\d,]*", line)}
            for wanted, what in ((sum(int(r) for r in runs), "assertions"),
                                 (headers, "controls"),
                                 (caught, "intended failures")):
                if wanted not in stated:
                    report.error(path, number,
                                 f"the negative-control row does not name {wanted} "
                                 f"{what}; " + os.path.relpath(controls_log, root).replace(os.sep, "/") + " "
                                 f"shows {wanted}")
            break

    # The total row: the pass's row sum and the stopwatch around it.
    if footer:
        for index, (number, line) in enumerate(rows):
            if index in used:
                continue
            if "total" not in line.lower():
                continue
            used.add(index)
            clocks = {float(value) for value in
                      re.findall(r"\d+(?:\.\d+)?", line)}
            for key, word in (("sum", "the rows add up to"),
                              ("stopwatch", "the stopwatch read")):
                if key in footer and not any(abs(value - footer[key]) < 0.05
                                             for value in clocks):
                    report.error(path, number,
                                 f"says nothing that matches {footer[key]:g} s, where "
                                 f"{log} recorded {word} {footer[key]:g} s")

    # Every other clock in the section, against every pass in evidence/. A clock
    # with a decimal is a stopwatch reading and has to match one to a tenth, or the
    # difference between two that is stated beside it ("the 0.9 s between them");
    # an integer is prose rounding ("the five template suites are 93 s") and may
    # instead be the sum of the stages it names, so it gets the half second that
    # rounding costs it.
    from itertools import combinations

    recorded = set()
    stage_clocks = []
    for candidate in evidence_logs(root, "suite-timings.log"):
        _, known, known_footer = read_timings(candidate)
        recorded.update(seconds for seconds, _ in known.values())
        recorded.update(known_footer.values())
        stage_clocks.extend(seconds for seconds, _ in known.values())
    spread = set(recorded)
    spread |= {round(abs(a - b), 1) for a in recorded for b in recorded if a != b}
    sums = set(recorded)
    for size in range(2, 7):
        sums |= {round(sum(combo), 1)
                 for combo in combinations(sorted(set(stage_clocks)), size)}
    for offset, line in enumerate(section.splitlines()):
        for value in re.findall(r"(\d+(?:\.\d+)?)\s*s\b", line):
            clock = float(value)
            if "." in value:
                allowed = any(abs(clock - known) < 0.05 for known in spread)
            else:
                allowed = any(abs(clock - known) < 0.6 for known in sums)
            if not allowed:
                report.error(path, first_line + offset,
                             f"quotes {value} s, which no pass under evidence/ recorded")


def evidence_logs(root, name):
    """Every evidence/<pass>/<name>, oldest first: the same walk the suite table does."""
    evidence = os.path.join(root, "evidence")
    if not os.path.isdir(evidence):
        return []
    return sorted(os.path.join(evidence, entry, name)
                  for entry in os.listdir(evidence)
                  if os.path.exists(os.path.join(evidence, entry, name)))


def newest_evidence(root, name):
    found = evidence_logs(root, name)
    return found[-1] if found else None


# ---------------------------------------------------------- paths in backticks
DOC_PATH = re.compile(
    r"`((?:\.github|evidence|models|references|templates|testkit|tests|tools)/[^`\s]+)`")
# Not paths a reader can open: globs, brace lists, alternations, placeholders.
DOC_PATH_EXOTIC = set("*<>{}$|")


# ---------------------------------------------------- OFX suite member counts
SUITE_CLAIM = re.compile(r"\b(\d+)\s*\*{0,2}\s*`?(Ofx\w+SuiteV\d)`?\s+functions\b")
SUITE_STRUCT = re.compile(r"typedef struct (Ofx\w+SuiteV\d)\s*\{(.*?)\}\s*\1;", re.S)


def check_suite_members(root, files, texts, report):
    """`all N Ofx…SuiteV1 functions` against the SDK header that defines them.

    `testing-layers.md` claims full coverage of 18 property-suite and 13
    image-effect-suite functions. Those numbers live in the header, which is not
    tracked, so nothing read them: an SDK release that adds a function leaves the
    document claiming complete coverage while the new member is untested.
    Silent on a clone without `.ofx-ref`, the same rule the anchors follow.
    """
    include = os.path.join(root, ".ofx-ref", "include")
    if not os.path.isdir(include):
        return
    counts = {}
    for name in sorted(os.listdir(include)):
        if not name.endswith(".h"):
            continue
        text = read(os.path.join(include, name))
        for match in SUITE_STRUCT.finditer(text):
            suite = match.group(1)
            counts[suite] = len(re.findall(r"\(\s*\*\s*\w+\s*\)", match.group(2)))
    if not counts:
        return
    for path in files:
        for number, line in enumerate(texts[path].splitlines(), 1):
            for match in SUITE_CLAIM.finditer(line):
                stated, suite = int(match.group(1)), match.group(2)
                if suite in counts and counts[suite] != stated:
                    report.error(path, number,
                                 f"says {stated} {suite} functions; "
                                 f".ofx-ref/include defines {counts[suite]}")


def check_doc_paths(root, files, texts, report):
    """Every workspace path a document names in backticks has to be there.

    The routing table in SKILL.md is a list of paths in code spans, not links, so
    the link check never saw it: a row could name `references/whatever.md` and a
    reader - or an agent, which follows the table literally - would find nothing.
    Two rounds of external feedback began with exactly that, and a probe of this
    tree found three live cases: `tools/make-test-model.py` (the file is
    make-testmodels.py), `models/cpu_node.onnx` (it lives under
    templates/onnx-inference-ofx/) and a PowerShell entry point that exists only
    as a sketch in the document.

    A citation may carry a `:line` suffix, and a directory is a path too, so both
    are accepted. A path under build/ is accepted without looking, because a build
    output cannot exist in a fresh checkout, and each one is named by the document
    that says how to make it. Evidence folders are skipped: what lives there is another
    project's text, quoted, and its paths are not this tree's claims.
    """
    for path in files:
        if path.startswith("evidence/"):
            continue
        text = texts[path].replace("\r\n", "\n")
        for match in DOC_PATH.finditer(text):
            span = match.group(1)
            if any(char in span for char in DOC_PATH_EXOTIC):
                continue
            target = re.sub(r":\d+(?:-\d+)?$", "", span)
            target = target.rstrip(".,;:")
            if not target or target.endswith("..."):
                continue
            # A build output is named by the document that says how to make it, and
            # a fresh checkout - which is where the suite has to pass - has none of
            # them. The rule is about a source reference a reader can follow, so a
            # path under a build/ directory counts as produced, not as missing.
            if "/build/" in "/" + target or target.startswith("build/"):
                continue
            candidates = [os.path.join(root, target),
                          os.path.join(root, os.path.dirname(path), target)]
            if any(os.path.exists(candidate) for candidate in candidates):
                continue
            report.error(path, text.count("\n", 0, match.start()) + 1,
                         f"names '{span}', which does not exist in the tree")


# Suffixes whose files may cite an evidence log. A log is evidence for prose
# (markdown, the host matrix) or for a script that produces or reads it; nothing
# else in this tree has a reason to name one.
CITING_SUFFIXES = (".md", ".tsv", ".sh", ".bat", ".py", ".yml", ".yaml", ".ps1")


def check_evidence_citations(root, files, texts, report):
    """Every log under evidence/ has to be named by something a reader reads.

    The folder is evidence, not an archive: a file nobody names is a file nobody
    finds, and the prose around it has no way to say whether it still holds. The
    first version of this rule did not exist, and twenty logs - whole build
    experiments and every sanitizer transcript - were reachable only by someone
    who already knew their names.

    The comparison is on the file's name, not its path: `docs.yml` names
    `run-tests-full.log` the way a reader would, and a directory reference
    (`evidence/2026-11-27-windows/`) deliberately does not count, because it
    names no file. `llms.txt` is skipped - it is generated from the documents, so
    counting it would let every quoted log cite itself.
    """
    evidence = os.path.join(root, "evidence")
    if not os.path.isdir(evidence):
        return
    citing = dict(texts)
    for directory, names, filenames in os.walk(root):
        relative_dir = os.path.relpath(directory, root).replace(os.sep, "/")
        parts = [] if relative_dir == "." else relative_dir.split("/")
        if any(is_build_dir(part) or part == "evidence" for part in parts):
            continue
        for name in filenames:
            if not name.lower().endswith(CITING_SUFFIXES) or name == LLMS_TXT:
                continue
            relative = name if not parts else "/".join(parts + [name])
            if relative in citing:
                continue
            citing[relative] = read(os.path.join(directory, name))
    blob = "\n".join(citing.values())
    for directory, _, filenames in os.walk(evidence):
        for name in sorted(filenames):
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if name in blob:
                continue
            report.error(relative, 1,
                         "no tracked text names this file: cite it where it backs a "
                         "claim, or delete it - an evidence file nobody names is one "
                         "nobody finds")


def read_ort_pin(root):
    """The `default:` of the `version` input, and the reason when there is none.

    Reading the first `default:` in the file works only while `version` is the
    first input; `package` and `platform` carry defaults too, and a second
    version-shaped one above it would be read as the pin without anything
    failing. So the walk is scoped: inside `inputs:`, track which input the line
    belongs to and take a default only from `version`.

    Every way the walk can come up empty returns the missing part, because a
    check that quietly read no pin would report that every document agrees with
    nothing, which is the most convincing kind of green.
    """
    try:
        lines = read(os.path.join(root, ORT_ACTION)).splitlines()
    except OSError as exc:
        return None, f"cannot be read: {exc.strerror}"

    in_inputs = False
    seen_inputs = False
    seen_version = False
    current = None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line.startswith(" "):
            in_inputs = stripped == "inputs:"
            seen_inputs = seen_inputs or in_inputs
            current = None
            continue
        if not in_inputs:
            continue
        if len(line) - len(line.lstrip()) == 2 and stripped.endswith(":"):
            current = stripped[:-1]
            seen_version = seen_version or current == "version"
            continue
        if current == "version" and stripped.startswith("default:"):
            value = stripped.split(":", 1)[1].strip().strip("\"'")
            match = ORT_VERSION.search(value)
            if not match:
                return None, f"the `version` default is not a version: {value!r}"
            return match.group(1), None

    if not seen_inputs:
        return None, "there is no top-level `inputs:` block"
    if not seen_version:
        return None, "`inputs:` has no `version` entry"
    return None, "`inputs.version` has no `default:`"


def check_ort_pin(root, files, texts, report):
    """Documents that name a release path have to name the pinned version.

    This was `tools/check-ort-pin.py`. It is documentation drift like the rest of
    this file - one `default:` in the composite action, compared against every
    `onnxruntime-linux-x64-<version>` path in the prose - and a second entry point
    meant a second thing to wire into `run-tests.sh` and CI, which is how a local
    gate ends up not running it.

    Plain mentions of a version elsewhere are *measurements* - "verified against
    1.32.0" - and keep their historical number, so only release-layout paths are
    failed; the two are different claims and only the first one is about what CI
    downloads.
    """
    pin, problem = read_ort_pin(root)
    if problem is not None:
        report.error(ORT_ACTION, 1,
                     f"{problem}. This check reads the `default:` of that input, so the "
                     f"action file's shape is part of what it enforces; a file that "
                     f"changed shape has to be re-read, not passed.")
        return
    for path in files:
        text = texts.get(path)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for found in ORT_RELEASE_PATH.findall(line):
                if found != pin:
                    report.error(path, number,
                                 f"names {found} in a release path; the pin is {pin} "
                                 f"({ORT_ACTION}, `inputs.version.default`)")


def check_agents(root, report):
    path = os.path.join(root, "AGENTS.md")
    if not os.path.exists(path):
        report.error("AGENTS.md", 1, "missing; it is the entry point for generic coding agents")
        return
    lines = read(path).splitlines()
    if not 15 <= len(lines) <= 60:
        report.error("AGENTS.md", 1,
                     f"{len(lines)} lines; keep it a router (15-60 lines), not an essay")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def selftest():
    """The new checks, each shown failing on a tree that carries the fault.

    Two trees: one with every fault, one clean. The clean one is the half that
    catches a rule too broad to survive - the failure mode this file exists for is
    a check that rejects correct prose, not one that misses broken prose.
    """
    import tempfile

    def build(base, content):
        for relative, text in content.items():
            target = os.path.join(base, relative)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(text)
        return base

    matrix = ("Host X\treference\tGPU\t2026-11-26\tV\tunrecorded\tunrecorded\tWin64\t"
              "evidence/run.json\n")
    record = ("### What ran in a host\n\n"
              "| Host | template | path | date | evidence |\n"
              "|---|---|---|---|---|\n"
              "| Host X | reference | GPU | 2026-11-26 | [run](evidence/run.json) |\n")
    broken = {
        "templates/a/CMakeLists.txt": "",
        "templates/b/CMakeLists.txt": "",
        "templates/c/CMakeLists.txt": "",
        "run-tests.sh": "templates/a/test/run-tests.sh\ntemplates/b/test/run-tests.sh\n"
                        "templates/c/test/run-tests.sh\n",
        # The broken manifest deliberately omits pixel_formats from row a and
        # omits templates b and c; both faults are checked below.
        "templates/manifest.json": (
            "{\"version\": 1, \"templates\": ["
            "{\"name\": \"a\", \"path\": \"templates/a\", \"contexts\": [\"Filter\"], "
            "\"architecture\": \"cpu\", \"prerequisites\": [\"cmake\"], "
            "\"build\": \"templates/a/CMakeLists.txt\", "
            "\"test\": \"templates/a/CMakeLists.txt\", "
            "\"verification\": \"[V] synthetic\", "
            "\"owner\": \"references/one.md\"}]}"),
        "README.md": "| `templates/a/` | the CPU one |\n\nreferences/verification-matrix.tsv\n\n"
                     "There are 2 workflows here.\n\n"
                     "There are 5 single-subject documents here.\n\n"
                     "The timings are in `references/runtime-comparison.md`.\n",
        "testkit/README.md":
            "| `run-negative-controls.sh` | builds those three controls. |\n",
        "testkit/run-negative-controls.sh":
            "# the same three controls built with MSVC\n"
            "run_control \"a\" \"x\"\nrun_pass \"b\" \"y\"\n",
        "testkit/run-negative-controls.bat":
            "echo == [4/4] three controls ==\n",
        "AGENTS.md": "# Router\n\nNo scaffold is named here. references/verification-matrix.tsv\n",
        # Three routing-table faults, one per rule: a document no row names, a
        # document two rows name, and a row naming a document that is not there.
        "SKILL.md": "| Task in front of you | Load | Do not load |\n"
                    "| --- | --- | --- |\n"
                    "| Read the first document | `references/one.md` | nothing |\n"
                    "| Read the first document again | `references/one.md` | nothing |\n"
                    "| Read what was verified | `references/verification-status.md` | nothing |\n"
                    "| Read the timings | `references/runtime-comparison.md` | nothing |\n"
                    "| Read a page that was deleted | `references/gone.md` | nothing |\n\n"
                    "| Copy a scaffold | `templates/a/` |\n\n"
                    "- Not verified: a GPU path inside any host.\n\n"
                    "Read `references/one.md` and `references/missing.md`.\n\n"
                    "The generator is `tools/no-such-generator.py`.\n",
        "references/one.md": "# one\n\nA brace: `templates/a/CMakeLists.txt:2`.\n\n"
                             "Coverage: all **3** `OfxFakeSuiteV1` functions.\n",
        ".ofx-ref/include/ofxFake.h":
            "typedef struct OfxFakeSuiteV1 {\n"
            "    OfxStatus (*a)(void);\n"
            "    OfxStatus (*b)(void);\n"
            "} OfxFakeSuiteV1;\n",
        "templates/a/CMakeLists.txt": "# a\n\n{\n",
        "references/two.md": "# two\n",
        "references/verification-matrix.tsv": matrix,
        "references/verification-status.md": record,
        "evidence/run.json": "{}\n",
        # Named by nothing: the host record above cites run.json, not this one.
        "evidence/lonely.log": "camera was here\n",
        # Two of three: a workflow that enumerates the family has to finish the
        # list.
        ".github/workflows/w.yml":
            "name: w\njobs:\n  a:\n    runs-on: x\n    steps:\n"
            "      - run: templates/a/build.sh && templates/b/build.sh\n",
        # A table and the log it cites, one clock apart.
        "references/runtime-comparison.md":
            "# Runtime comparison\n\n## 1. The whole suite, timed\n\n"
            "Every number comes from [`../evidence/timing/suite-timings.log`]"
            "(../evidence/timing/suite-timings.log).\n\n"
            "| Suite | Wall clock | Assertions |\n|---|---|---|\n"
            "| docs: `check-docs.py` | 5.0 s | 0 |\n\n## 2. Next\n\nprose\n",
        "evidence/timing/suite-timings.log":
            "docs 1.0 s  0 check(s)  check-docs: 1 documents, 0 problems\n"
            "# sum of the eight rows, each stopped on its own:      1.0 s\n"
            "# one stopwatch around the block:                      2.0 s\n",
    }
    clean = dict(broken)
    clean.update({
        "templates/manifest.json": json.dumps({"version": 1, "templates": [
            {"name": name, "path": "templates/" + name, "contexts": ["Filter"],
             "architecture": "cpu", "pixel_formats": "RGBA float32",
             "prerequisites": ["cmake"],
             "build": "templates/%s/CMakeLists.txt" % name,
             "test": "templates/%s/CMakeLists.txt" % name,
             "verification": "[V] synthetic", "owner": "references/one.md"}
            for name in ("a", "b", "c")]}),
        "README.md": "| `templates/a/` | CPU |\n| `templates/b/` | the other |\n\n"
                     "The CUDA one is `templates/c/`.\n\n"
                     "references/verification-matrix.tsv\n\n"
                     "There are 3 workflows here.\n\n"
                     "There are 4 single-subject documents here.\n\n"
                     "The timings are in `references/runtime-comparison.md`.\n",
        "testkit/README.md":
            "| `run-negative-controls.sh` | builds those two controls. |\n",
        "testkit/run-negative-controls.sh":
            "# the same two controls built with MSVC\n"
            "run_control \"a\" \"x\"\nrun_pass \"b\" \"y\"\n",
        "testkit/run-negative-controls.bat":
            "echo == [4/4] two controls ==\n",
        "AGENTS.md": "# Router\n\nCopy `templates/a/`, `templates/b/` or `templates/c/`. "
                     "references/verification-matrix.tsv\n",
        # A row in README covers a and b, a row in SKILL covers c: one document is
        # enough, and the scaffold table is not a second copy of the layout table.
        # One row per reference document, and one document per row: the clean
        # half of the routing-table rule, which is what keeps it from being too
        # broad to survive.
        "SKILL.md": "| Task in front of you | Load | Do not load |\n"
                    "| --- | --- | --- |\n"
                    "| Read the first document | `references/one.md` | nothing |\n"
                    "| Read the second document | `references/two.md` | nothing |\n"
                    "| Read what was verified | `references/verification-status.md` | nothing |\n"
                    "| Read the timings | `references/runtime-comparison.md` | nothing |\n\n"
                    "| Copy a scaffold | `templates/c/` |\n\n"
                    "The other two are `templates/a/` and `templates/b/`.\n\n"
                    "- The GPU path is unverified in Natron.\n\n"
                    "Read `references/one.md` and `references/verification-status.md`.\n",
        # Reached only from the reference that owns the subject, not from an entry
        # document: a routed document all the same.
        "references/one.md": "# one\n\nDetails in references/two.md.\n\n"
                             "The run is in evidence/lonely.log.\n",
        ".github/workflows/w.yml":
            "name: w\njobs:\n  a:\n    runs-on: x\n    steps:\n"
            "      - run: templates/a/build.sh && templates/b/build.sh "
            "&& templates/c/build.sh\n",
        # A workflow may leave one out if it says so in the file; the clean tree
        # carries the marker so the exemption itself is exercised.
        ".github/workflows/v.yml":
            "name: v\n# not built here: templates/c - no device on this runner\njobs:\n"
            "  a:\n    runs-on: x\n    steps:\n"
            "      - run: templates/a/build.sh && templates/b/build.sh\n",
        # One template only: a dedicated job, not a claim that it covers the set.
        ".github/workflows/s.yml":
            "name: s\njobs:\n  a:\n    runs-on: x\n    steps:\n"
            "      - run: templates/a/build.sh\n",
        "references/runtime-comparison.md":
            "# Runtime comparison\n\n## 1. The whole suite, timed\n\n"
            "Every number comes from [`../evidence/timing/suite-timings.log`]"
            "(../evidence/timing/suite-timings.log).\n\n"
            "| Suite | Wall clock | Assertions |\n|---|---|---|\n"
            "| docs: `check-docs.py` | 1.0 s | 0 |\n\n## 2. Next\n\nprose\n",
    })
    expected = (
        ("README.md", "does not name templates/b/"),
        ("AGENTS.md", "does not name templates/a/"),
        ("SKILL.md", "no table row in SKILL.md or README.md offers templates/b/"),
        ("SKILL.md", "names references/missing.md, which does not exist"),
        ("references/two.md", "is named by no document"),
        (".github/workflows/w.yml", "not templates/c/"),
        ("SKILL.md", "a gpu path unverified in a host"),
        ("evidence/lonely.log", "no tracked text names this file"),
        ("templates/manifest.json", "a has no pixel_formats"),
        ("templates/manifest.json", "does not list templates/c"),
        ("README.md", "says 2 workflows"),
        ("README.md", "says 5 single-subject documents"),
        ("testkit/README.md", "says three controls"),
        ("testkit/run-negative-controls.sh", "says three controls"),
        ("testkit/run-negative-controls.bat", "says three controls"),
        ("SKILL.md", "names 'tools/no-such-generator.py', which does not exist"),
        ("SKILL.md", "references/two.md is named by no row of the routing table"),
        ("SKILL.md", "references/one.md is named by 2 rows"),
        ("SKILL.md", "names references/gone.md, which is not in the tree"),
        ("references/one.md", "anchor templates/a/CMakeLists.txt:2 points at"),
        ("references/one.md", "says 3 OfxFakeSuiteV1 functions"),
        ("references/runtime-comparison.md", "where evidence/timing/suite-timings.log recorded 1 s"),
    )
    failures = []
    with tempfile.TemporaryDirectory() as directory:
        for label, content, wanted in (("broken", broken, expected),
                                       ("clean", clean, ())):
            base = build(os.path.join(directory, label), content)
            files = markdown_files(base)
            texts = {path: read(os.path.join(base, path)) for path in files}
            report = Report()
            check_template_inventory(base, files, texts, report)
            check_template_selection(base, files, texts, report)
            check_reference_paths(base, files, texts, report)
            check_ci_template_coverage(base, files, texts, report)
            check_host_run_claims(base, files, texts, report)
            check_evidence_citations(base, files, texts, report)
            check_anchors(base, files, texts, report)
            check_tree_counts(base, files, texts, report)
            check_runtime_section(base, texts, report)
            check_doc_paths(base, files, texts, report)
            check_suite_members(base, files, texts, report)
            check_routing_table(base, files, texts, report)
            check_template_manifest(base, files, texts, report)
            problems = report.problems
            for path, text in wanted:
                if not any(path == problem[0] and text.lower() in problem[2].lower()
                           for problem in problems):
                    failures.append("%s: expected %r in %s, got %r"
                                    % (label, text, path,
                                       [p[2] for p in problems if p[0] == path]))
            if not wanted and problems:
                failures.append("%s: a clean tree was rejected: %r"
                                % (label, problems[:3]))
    for failure in failures:
        print("selftest: " + failure, file=sys.stderr)
    if failures:
        return 1
    print(f"selftest: {len(expected)} faults reported, the clean tree accepted")
    return 0


LLMS_TXT = "llms.txt"


def title_of(path):
    """The document's first H1, without the `# `."""
    for line in read(path).splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return os.path.basename(path)


def llms_txt_text(root):
    """The router in the form an agent tool reads.

    Generated rather than written: `SKILL.md` already carries this index in
    prose, and a second hand-kept copy drifts the way every second copy here has
    (see the count checks above). The order is the reading order - router, then
    the reference documents, then what can be built and run.
    """
    out = [
        "# OFX Plugin Developer",
        "",
        "> A plan library and six buildable OpenFX plug-ins: a minimal filter, a",
        "> generator, an OpenCL effect, a CUDA template, a Vulkan template and an",
        "> ONNX inference template, with the evidence for every claim they make",
        "> about a host.",
        "",
        "## Start here",
        "",
    ]
    for name in ("README.md", "AGENTS.md", "SKILL.md"):
        out.append(f"- [{title_of(os.path.join(root, name))}]({name})")
    out += ["", "## Reference documents", ""]
    references = sorted(
        os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
        for dirpath, _, names in os.walk(os.path.join(root, "references"))
        for name in names if name.endswith(".md"))
    for rel in references:
        out.append(f"- [{title_of(os.path.join(root, rel))}]({rel})")
    out += ["", "## Templates", ""]
    for name in sorted(os.listdir(os.path.join(root, "templates"))):
        if os.path.isdir(os.path.join(root, "templates", name)):
            out.append(f"- `templates/{name}/`")
    out += ["", "## Optional", ""]
    for name in sorted(os.listdir(os.path.join(root, "tools"))):
        if name.endswith((".py", ".sh", ".bat")):
            out.append(f"- `tools/{name}`")
    return "\n".join(out) + "\n"


def check_llms_txt(root, report):
    """The generated router, committed and compared - not described twice.

    `llms.txt` is the same index `SKILL.md` keeps in prose, in the form an agent
    tool reads. Hand-maintaining it would be a second source of truth, so the
    check regenerates it and fails when the committed file differs; `--write-llms`
    is the one command that updates it.
    """
    path = os.path.join(root, LLMS_TXT)
    expected = llms_txt_text(root).splitlines()
    if not os.path.exists(path):
        report.error(LLMS_TXT, 1,
                     "missing: it is generated from the tree - run `python3 tools/check-docs.py --write-llms`")
        return
    actual = read(path).splitlines()
    if actual != expected:
        first = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                     min(len(actual), len(expected)))
        report.error(LLMS_TXT, first + 1,
                     "out of date with the tree (regenerate: `python3 tools/check-docs.py --write-llms`)")


SPLITS_TSV = "tools/doc-splits/splits.tsv"
SPLIT_RULE_DOC = "references/maintaining-this-skill.md"


def check_document_splits(root, files, texts, report):
    """A registered split stays a move: the hub links each part, and the registry is real.

    `references/maintaining-this-skill.md` §2 step 6 says a restructure that moves
    text registers the split and shows the frozen copy it came from. The line-by-line
    comparison is `tools/check-splits.py`, which runs in `run-tests.sh`; this is the
    part the documentation gate can hold on its own, and it fails on the three shapes
    a split decays into:

    * the page no longer says where a split is registered, so the next pass has no
      instruction to follow and the registry silently becomes optional;
    * a hub that links no part: the text moved and the reader never arrives;
    * a registry row naming a file that is not in the tree, which is a split that
      was claimed and then undone by a rename or a delete.
    """
    rule_text = texts.get(SPLIT_RULE_DOC, "")
    for token in ("tools/check-splits.py", "doc-splits/splits.tsv"):
        if token not in rule_text:
            report.error(SPLIT_RULE_DOC, 1,
                         f"no longer names {token}; the instruction that makes a split "
                         f"registered is the one this rule enforces")
    path = os.path.join(root, SPLITS_TSV)
    if not os.path.exists(path):
        report.error(SPLITS_TSV, 1,
                     "missing; it is the record of which sections moved where")
        return
    for number, line in enumerate(read(path).splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split("	")]
        if len(fields) != 4:
            report.error(SPLITS_TSV, number,
                         f"{len(fields)} column(s), expected 4 (hub, sections, parts, snapshot)")
            continue
        hub, _, parts, snapshot = fields
        for named in [hub, snapshot] + [part.strip() for part in parts.split(",") if part.strip()]:
            if not os.path.exists(os.path.join(root, named)):
                report.error(SPLITS_TSV, number, f"names {named}, which is not in the tree")
        hub_text = texts.get(hub, "")
        if hub and hub_text:
            for part in parts.split(","):
                base = os.path.basename(part.strip())
                if base and f"]({base})" not in hub_text:
                    report.error(hub, 1,
                                 f"links no part named {base}; the section moved and the "
                                 f"reader never arrives at it")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--selftest", action="store_true",
                        help="check the inventory checks against two synthetic trees")
    parser.add_argument("--write-llms", action="store_true",
                        help="regenerate llms.txt from the tree and exit")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.write_llms:
        # CRLF, like every text file here; the comparison is by line, so a
        # checkout that normalises line endings still passes.
        with open(os.path.join(os.path.abspath(args.root), LLMS_TXT), "w",
                  encoding="utf-8", newline="\r\n") as handle:
            handle.write(llms_txt_text(os.path.abspath(args.root)))
        print("llms.txt written")
        return 0

    root = os.path.abspath(args.root)
    # Three rules below list templates/ to count it; a root without the directory
    # raised a FileNotFoundError and the reader got a traceback naming a Windows
    # path. A root that is not this tree is a named error, the way
    # check-splits.py refuses a missing registry (exit 2, nothing checked).
    if not os.path.isdir(os.path.join(root, "templates")):
        print(f"check-docs: no templates/ under {root}; that directory is part of "
              "the tree this reads", file=sys.stderr)
        return 2

    files = markdown_files(root)
    texts = {path: read(os.path.join(root, path)) for path in files}

    report = Report()
    check_links(root, files, texts, report)
    check_duplicate_anchors(root, files, texts, report)
    check_routing_table(root, files, texts, report)
    check_skill_contract(root, files, texts, report)
    check_knowledge_ledger(root, files, texts, report)
    check_plugin_patterns(root, files, texts, report)
    check_staging_runs_always(root, files, texts, report)
    check_document_splits(root, files, texts, report)
    check_empty_tables(root, files, texts, report)
    check_link_numbers(root, files, texts, report)
    check_absence_claims(root, files, texts, report)
    check_host_run_claims(root, files, texts, report)
    check_section_numbering(root, files, texts, report)
    check_section_refs(root, files, texts, report)
    check_counts(root, files, texts, report)
    check_suite_totals(root, files, texts, report)
    check_measurements(root, files, texts, report)
    check_labels(root, files, texts, report)
    check_anchors(root, files, texts, report)
    check_link_shape(root, files, texts, report)
    check_text_hygiene(root, files, texts, report)
    check_bare_sections(root, files, texts, report)
    check_heading_manifest(root, files, texts, report)
    check_code_section_refs(root, files, texts, report)
    check_template_inventory(root, files, texts, report)
    check_template_selection(root, files, texts, report)
    check_reference_paths(root, files, texts, report)
    check_ci_template_coverage(root, files, texts, report)
    check_evidence_citations(root, files, texts, report)
    check_tree_counts(root, files, texts, report)
    check_runtime_section(root, texts, report)
    check_doc_paths(root, files, texts, report)
    check_suite_members(root, files, texts, report)
    check_tool_inventory(root, files, texts, report)
    check_template_manifest(root, files, texts, report)
    check_ort_pin(root, files, texts, report)
    check_llms_txt(root, report)
    check_agents(root, report)

    status = report.show()
    if status == 0:
        print(f"check-docs: {len(files)} documents, 0 problems")
    else:
        print(f"check-docs: {len(report.problems)} problem(s) in {len(files)} documents")
    return status


if __name__ == "__main__":
    sys.exit(main())
