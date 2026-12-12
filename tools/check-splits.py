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
  * a content line of the moved sections that is not in exactly one place across
    the parts and the hub: dropped, duplicated or left behind in the hub;
  * a content line in a part that the snapshot does not have: invented or
    mangled text, which is how a "move" becomes a rewrite;
  * a moved heading that no part carries, or that the hub kept;
  * a part with no `# ` title, or two;
  * a part the hub does not link, which is a file no reader arrives at.

Headings are compared by their words, not by their marker or number: the split
renumbers each new document from 1, and a `###` that becomes a `##` keeps its
text. Every other line is compared character for character.

Usage:
    tools/check-splits.py [--root DIR]

Exit status: 0 every registered split is lossless, 1 it is not, 2 the registry is
missing.
"""

import argparse
import os
import re
import sys

REGISTRY = "tools/doc-splits/splits.tsv"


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


def content_lines(text):
    """Non-blank lines, with their line numbers, trailing whitespace removed."""
    return [(number, line.rstrip()) for number, line in enumerate(text.splitlines(), 1)
            if line.strip()]


def main(argv):
    parser = argparse.ArgumentParser(prog="check-splits.py")
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    arguments = parser.parse_args(argv)
    root = arguments.root

    registry_path = os.path.join(root, REGISTRY)
    if not os.path.exists(registry_path):
        print(f"{REGISTRY}: missing; it is the record of what each split moved",
              file=sys.stderr)
        return 2

    rows = []
    for number, line in enumerate(read(registry_path).splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split("\t")]
        if len(fields) != 4:
            print(f"{REGISTRY}:{number}: {len(fields)} column(s), expected 4 "
                  f"(hub, sections moved, parts, snapshot)")
            rows.append(None)
            continue
        hub, sections, parts, snapshot = fields
        rows.append((number, hub, sections, parts, snapshot))

    problems = 0
    if any(row is None for row in rows):
        problems = 1

    for row in rows:
        if row is None:
            continue
        number, hub, sections, parts, snapshot = row
        where = f"{REGISTRY}:{number}"
        paths = [hub, snapshot] + [part.strip() for part in parts.split(",") if part.strip()]
        missing = [path for path in paths if not os.path.exists(os.path.join(root, path))]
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
        part_names = [part.strip() for part in parts.split(",") if part.strip()]
        part_texts = {name: read(os.path.join(root, name)) for name in part_names}

        bodies = split_sections(source)
        absent = [str(value) for value in wanted if value not in bodies]
        if absent:
            print(f"{where}: the snapshot has no §{', §'.join(absent)} to move")
            problems += 1
            continue

        # What the move should have carried: every content line of those sections,
        # headings keyed by their words and everything else by its characters.
        moved, moved_headings = [], []
        for value in wanted:
            for line_number, line in bodies[value]:
                if line.startswith("#"):
                    moved_headings.append((line_number, heading_key(line)))
                else:
                    moved.append((line_number, line))

        def count(text, line):
            if line.startswith("#"):
                return sum(1 for _, candidate in content_lines(text) if candidate.startswith("#")
                           and heading_key(candidate) == heading_key(line))
            return sum(1 for _, candidate in content_lines(text) if candidate == line)

        # A fence and a horizontal rule are punctuation, not a sentence: the same
        # three characters legitimately close twenty blocks. Every other line is
        # compared as an exact multiset; these two count as present or absent.
        def structural(line):
            stripped = line.strip()
            return stripped.startswith("```") or stripped in {"---", "***", "___"}

        for line_number, line in moved:
            total = sum(count(text, line) for text in part_texts.values()) + count(hub_text, line)
            if total == 0:
                print(f"{hub}: the snapshot's line {line_number} ({line.strip()[:72]!r}) "
                      f"is in neither the hub nor a part: the split dropped it")
                problems += 1
            elif total > 1 and not structural(line):
                print(f"{hub}: the snapshot's line {line_number} ({line.strip()[:72]!r}) "
                      f"appears {total} times across the hub and its parts: a move that "
                      f"copied instead of moving")
                problems += 1

        for line_number, key in moved_headings:
            held = [name for name, text in part_texts.items()
                    if any(candidate.startswith("#") and heading_key(candidate) == key
                           for _, candidate in content_lines(text))]
            in_hub = any(candidate.startswith("#") and heading_key(candidate) == key
                         for _, candidate in content_lines(hub_text))
            if not held:
                print(f"{hub}: the moved heading '{key}' (snapshot line {line_number}) is "
                      f"in no part; the section went with it or lost its title")
                problems += 1
            elif len(held) > 1:
                print(f"{where}: the heading '{key}' is carried by {len(held)} parts "
                      f"({', '.join(held)}); one section, one home")
                problems += 1
            if in_hub:
                print(f"{hub}: the hub still carries the heading '{key}', so the section "
                      f"was copied rather than moved")
                problems += 1

        # Nothing in a part that the snapshot did not have, apart from the part's
        # own title.
        known = {line for _, line in moved} | {key for _, key in moved_headings}
        for name, text in part_texts.items():
            titles = 0
            for line_number, line in content_lines(text):
                if line.startswith("# "):
                    titles += 1
                    continue
                if line.startswith("#"):
                    if heading_key(line) in known:
                        continue
                elif line in known or structural(line):
                    continue
                print(f"{name}:{line_number}: '{line.strip()[:72]}' is not in the moved "
                      f"sections of {snapshot}; a split may move text, not write it")
                problems += 1
            if titles != 1:
                print(f"{name}:1: carries {titles} '# ' title(s); a reference document "
                      f"has exactly one")
                problems += 1

        # The hub has to lead to every part.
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
    print(f"check-splits: {len(rows)} split(s), every moved line in one place")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
