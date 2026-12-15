#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Prove a document split lost nothing (row 156).

`references/maintaining-this-skill.md` says a page is split, never shortened by
deletion. A split and a cut look the same in a diff once the move is a thousand
lines long, so every split is registered in `tools/doc-splits/splits.tsv` against
a frozen copy of the document it came from, and this reads both sides:

    hub file <TAB> section numbers moved <TAB> parts <TAB> snapshot

For each registered row it refuses:

  * a section number the snapshot does not have - the registry and the frozen
    copy disagree about what moved, and nothing is proved either way;
  * a content line of the moved sections whose number of copies across the parts
    differs from the number in the snapshot: dropped, duplicated or mangled;
  * a moved heading, or a moved sentence of any length, that is still in the hub:
    the section was copied rather than moved;
  * a part whose first line is not a `# ` title;
  * a part the hub does not link, which is a file no reader arrives at.

A part is an owner document after the move, so it may grow: a line the snapshot
does not have is allowed. A snapshot line that a later edit intentionally
replaced or removed is retired in `tools/doc-splits/amendments.tsv` (hub, the
SHA-256 of the normalised line, and the reason). Without that row a missing
snapshot line still fails as a dropped line, so a deletion cannot hide behind
normal editing; with it, the edit stays visible and the rest of the snapshot
remains checked. Each amendment must name a line that really moved in that hub.

Two normalisations keep the comparison about the words. A heading is compared by
its text without its marker or number, because the split renumbers each new
document from 1. A body line is compared with its citation targets flattened -
`[`x.md`](x.md) §4` and `[`y.md`](y.md) §1` both read `DOC §N` - because a split
is also the moment every citation into the moved text is retargeted, and that
edit is not a lost sentence. Every other character is compared.

Usage:
    tools/check-splits.py [--root DIR]

Exit status: 0 every registered split is lossless, 1 it is not, 2 the registry is
missing.
"""

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
from collections import Counter

REGISTRY = "tools/doc-splits/splits.tsv"
AMENDMENTS = "tools/doc-splits/amendments.tsv"
DOC_REFERENCE = re.compile(r"[A-Za-z0-9_./-]+\.md")
SECTION_MARK = re.compile(r"§\s*\d+(?:\.\d+)*")
STRUCTURAL = {"---", "***", "___"}


def read(path):
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as handle:
        return handle.read().replace("\r\n", "\n").replace("\r", "\n")


def split_sections(text):
    """`{number: [(line number, line), ...]}`, numbered from `## N.` headings."""
    sections, current = {}, None
    for line_number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^## (\d+)\.\s", line)
        if match:
            current = int(match.group(1))
            sections[current] = []
        if current is not None and line.strip():
            sections[current].append((line_number, line.rstrip()))
    return sections


def heading_key(line):
    """A heading line's identity: its words, without markers or a leading number."""
    text = re.sub(r"^#{1,6}\s+", "", line.strip())
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"^\s*(L?\d+(?:\.\d+)*)[.)]?\s+", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def normalised(line):
    """The comparison key: citations flattened, headings reduced to their words."""
    if line.startswith("#"):
        return "H:" + heading_key(line)
    line = DOC_REFERENCE.sub("DOC", line.strip())
    line = SECTION_MARK.sub("§N", line)
    return "B:" + line


def structural(line):
    """A fence or a rule: punctuation, whose copies carry no text of their own."""
    stripped = line.strip()
    return stripped.startswith("```") or stripped in STRUCTURAL


def content_lines(text):
    return [(number, line.rstrip()) for number, line in enumerate(text.splitlines(), 1)
            if line.strip() and not structural(line)]


def line_digest(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def read_amendments(path):
    """`{hub: {digest: reason}}`, plus malformed-row problems."""
    retired, problems = {}, []
    if not os.path.exists(path):
        return retired, problems
    for number, line in enumerate(read(path).splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split("\t")]
        if len(fields) != 3:
            problems.append((number, f"{len(fields)} column(s), expected 3 "
                                     f"(hub, sha256 of the normalised line, reason)"))
            continue
        hub, digest, reason = fields
        if not hub or not reason or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            problems.append((number, "needs a hub, a 64-hex SHA-256 and a non-empty reason"))
            continue
        digest = digest.lower()
        entries = retired.setdefault(hub, {})
        if digest in entries:
            problems.append((number, f"retires {digest} for {hub} a second time"))
            continue
        entries[digest] = reason
    return retired, problems


def main(argv):
    parser = argparse.ArgumentParser(prog="check-splits.py")
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--selftest", action="store_true",
                        help="prove the heading rules refuse a swapped and a misplaced heading")
    arguments = parser.parse_args(argv)
    if arguments.selftest:
        return selftest()
    root = arguments.root

    registry_path = os.path.join(root, REGISTRY)
    if not os.path.exists(registry_path):
        print(f"{REGISTRY}: missing; it is the record of what each split moved",
              file=sys.stderr)
        return 2

    problems = 0
    rows = 0
    retired, amendment_problems = read_amendments(os.path.join(root, AMENDMENTS))
    for number, why in amendment_problems:
        print(f"{AMENDMENTS}:{number}: {why}")
        problems += 1
    for number, line in enumerate(read(registry_path).splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        rows += 1
        where = f"{REGISTRY}:{number}"
        fields = [field.strip() for field in line.split("\t")]
        if len(fields) != 4:
            print(f"{where}: {len(fields)} column(s), expected 4 "
                  f"(hub, sections moved, parts, snapshot)")
            problems += 1
            continue
        hub, sections, parts, snapshot = fields
        part_names = [part.strip() for part in parts.split(",") if part.strip()]
        missing = [path for path in [hub, snapshot] + part_names
                   if not os.path.exists(os.path.join(root, path))]
        if missing:
            print(f"{where}: names {', '.join(missing)}, which is not in the tree")
            problems += 1
            continue
        try:
            wanted = [int(value) for value in sections.replace(",", " ").split()]
        except ValueError:
            print(f"{where}: the sections column is {sections!r}, not numbers")
            problems += 1
            continue

        source = read(os.path.join(root, snapshot))
        hub_text = read(os.path.join(root, hub))
        part_texts = {name: read(os.path.join(root, name)) for name in part_names}

        bodies = split_sections(source)
        absent = [str(value) for value in wanted if value not in bodies]
        if absent:
            print(f"{where}: the snapshot has no §{', §'.join(absent)} to move")
            problems += 1
            continue

        moved = [(line_number, line) for value in wanted for line_number, line in bodies[value]
                 if not structural(line)]
        wanted_counts = Counter(normalised(line) for _, line in moved)
        moved_digests = {line_digest(key) for key in wanted_counts}
        for digest, reason in sorted(retired.get(hub, {}).items()):
            if digest not in moved_digests:
                print(f"{AMENDMENTS}: {hub} retires {digest}, which is not a line of "
                      f"§{sections} in {snapshot}: {reason}")
                problems += 1

        part_lines = {}
        for name, text in part_texts.items():
            lines = content_lines(text)
            # The first line is the part's own title, which the snapshot cannot have.
            if lines and lines[0][1].startswith("# "):
                lines = lines[1:]
            part_lines[name] = lines
        moved_counts = Counter(normalised(line) for _, line in
                               [entry for lines in part_lines.values() for entry in lines])

        for key, wanted_number in sorted(wanted_counts.items()):
            found = moved_counts.get(key, 0)
            if found == wanted_number:
                continue
            example = next((line for _, line in moved if normalised(line) == key), key)
            digest = line_digest(key)
            if found == 0 and digest in retired.get(hub, {}):
                continue
            if found == 0:
                print(f"{hub}: '{example.strip()[:72]}' is in the snapshot but in no part: "
                      f"the split dropped it (if this edit retired the line, add "
                      f"`{hub}\t{digest}\t<reason>` to {AMENDMENTS})")
            elif found < wanted_number:
                print(f"{hub}: '{example.strip()[:72]}' appears {found} time(s) in the parts, "
                      f"{wanted_number} in the snapshot: the split lost a copy")
            else:
                print(f"{hub}: '{example.strip()[:72]}' appears {found} time(s) in the parts, "
                      f"{wanted_number} in the snapshot: a move that copied instead of moving")
            problems += 1

        for name, lines in part_lines.items():
            text = part_texts[name]
            first = next((line for _, line in content_lines(text) if line.strip()), "")
            if not first.startswith("# "):
                print(f"{name}:1: does not start with a '# ' title; a reference document "
                      f"has exactly one")
                problems += 1

        # A heading's part is part of the move. The parts, read in the order the
        # registry lists them, must carry the snapshot's headings in the snapshot's
        # order and at the snapshot's nesting level: a heading that drifted into
        # the next part, or two that swapped, read as a section that was rewritten
        # rather than moved, and the pointer in the hub then sends the reader to
        # the wrong page.
        levels = []
        for line_number, line in moved:
            if line.startswith("#"):
                levels.append((line_number, len(re.match(r"^#+", line).group(0)), heading_key(line)))
        remaining = list(levels)
        for name in part_names:
            carried = [(line_number, len(re.match(r"^#+", line).group(0)), heading_key(line))
                       for line_number, line in part_lines.get(name, [])
                       if line.startswith("#")]
            for line_number, level, key in carried:
                if not remaining:
                    continue  # a heading a later edit added to the owner document
                if remaining[0][2] == key:
                    expected = remaining.pop(0)
                    if level != expected[1]:
                        print(f"{name}:{line_number}: the heading '{key}' is level {level} here "
                              f"and level {expected[1]} in the snapshot; the nesting "
                              f"changed in the move")
                        problems += 1
                    continue
                later = next((i for i, entry in enumerate(remaining) if entry[2] == key), None)
                if later is not None:
                    print(f"{name}:{line_number}: carries the heading '{key}' before the "
                          f"snapshot's '{remaining[0][2]}'; a moved heading changed part or order")
                    remaining.pop(later)
                    problems += 1
                # Otherwise it is a heading added after the split, which is allowed.
        for line_number, _, key in remaining:
            print(f"{hub}: the snapshot's heading '{key}' (line {line_number}) is in no "
                  f"part at its position; a part stops before it")
            problems += 1

        # The hub keeps the slot but not the text: a moved heading or a moved
        # sentence still there is a copy, and the reader cannot tell which is the
        # one to edit.
        hub_lines = [(number2, line) for number2, line in content_lines(hub_text)]
        hub_count = Counter(normalised(line) for _, line in hub_lines)
        for key, wanted_number in wanted_counts.items():
            if not hub_count.get(key):
                continue
            example = next(line for _, line in moved if normalised(line) == key)
            if key.startswith("H:") or len(example.strip()) >= 30:
                print(f"{hub}: the hub still carries '{example.strip()[:72]}', which moved; "
                      f"a section that moved is not also kept")
                problems += 1

        linked = set(re.findall(r"\]\(([^)#\s]+)", hub_text))
        for name in part_names:
            base = os.path.basename(name)
            if not any(link.split("/")[-1] == base for link in linked):
                print(f"{hub}: links no part named {base}; a reader of the hub never "
                      f"arrives at it")
                problems += 1

    if problems:
        print(f"check-splits: {problems} problem(s)")
        return 1
    print(f"check-splits: {rows} split(s), every moved line in one place")
    return 0


SELF_SNAPSHOT = """# Doc

## 1. One

alpha, the first sentence.

### Sub a

beta, a sentence under the first section.

## 2. Two

gamma, the second section.

### Sub b

delta, a sentence under the second section.
"""

SELF_HUB = """# Hub

## 1. Where it went

The text is [`p1.md`](p1.md) and [`p2.md`](p2.md).
"""


def selftest_tree(scratch, *, swapped=False, misplaced=False, grown=False,
                  retired=False, dropped=False):
    os.makedirs(os.path.join(scratch, "tools", "doc-splits"))
    registry = "hub.md\t1,2\tp1.md,p2.md\ttools/doc-splits/before.txt\n"
    amendments = ""
    files = {
        "hub.md": SELF_HUB,
        "tools/doc-splits/before.txt": SELF_SNAPSHOT,
    }
    first = ("# P1\n\n## 1. One\n\nalpha, the first sentence.\n\n### Sub a\n\nbeta, a sentence under the first section.\n\n"
             "## 2. Two\n\ngamma, the second section.\n\n")
    second = "# P2\n\n### Sub b\n\ndelta, a sentence under the second section.\n"
    if swapped:
        first = ("# P1\n\n## 2. Two\n\ngamma, the second section.\n\n## 1. One\n\nalpha, the first sentence.\n\n"
                  "### Sub a\n\nbeta, a sentence under the first section.\n\n")
    if misplaced:
        first = "# P1\n\n## 1. One\n\nalpha, the first sentence.\n\n"
        second = ("# P2\n\n## 2. Two\n\ngamma, the second section.\n\n### Sub a\n\n"
                  "beta, a sentence under the first section.\n\n### Sub b\n\n"
                  "delta, a sentence under the second section.\n")
    if grown:
        second += "\n## 3. Three\n\nepsilon, a section added after the split.\n"
    if retired or dropped:
        first = first.replace("alpha, the first sentence.\n", "")
    if retired:
        key = normalised("alpha, the first sentence.")
        amendments = "hub.md\t%s\tthe sentence was replaced by an owner edit\n" % line_digest(key)
    files["p1.md"] = first
    files["p2.md"] = second
    for name, text in files.items():
        path = os.path.join(scratch, name)
        os.makedirs(os.path.dirname(path) or scratch, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    with open(os.path.join(scratch, "tools", "doc-splits", "splits.tsv"), "w",
              encoding="utf-8") as handle:
        handle.write(registry)
    if amendments:
        with open(os.path.join(scratch, "tools", "doc-splits", "amendments.tsv"), "w",
                  encoding="utf-8") as handle:
            handle.write(amendments)


def selftest():
    """A clean split passes; later growth and retirement are handled; loss is refused.

    The cases run on a synthetic tree in the system temp folder, so the rule is
    shown passing and failing without touching the repository.
    """
    scratch = tempfile.mkdtemp(prefix="check-splits-")
    failures = 0
    try:
        for index, (label, flags, wanted) in enumerate(
                [("a clean split passes", {}, 0),
                 ("two moved headings swapped are refused", {"swapped": True}, 1),
                 ("a heading moved to the later part is refused", {"misplaced": True}, 1),
                 ("a part may grow after the split", {"grown": True}, 0),
                 ("a line retired in the amendments file may be gone", {"retired": True}, 0),
                 ("a dropped line without an amendment is refused", {"dropped": True}, 1)], 1):
            shutil.rmtree(scratch, ignore_errors=True)
            os.makedirs(scratch)
            selftest_tree(scratch, **flags)
            status = main(["--root", scratch])
            ok = status == wanted
            failures += 0 if ok else 1
            print(f"selftest case {index}: {label} ... {'ok' if ok else 'FAILED'} "
                  f"(exit {status}, expected {wanted})")
        return 1 if failures else 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
