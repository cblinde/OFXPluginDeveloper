#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Hold the host-property table, the fake-host profiles and the host documents together.

Row 148 of the improvement backlog: host quirks lived in prose, in three forms that
could differ - a C++ table the harness renders from, a sentence in a host document,
and nothing at all for hosts this repository has never run. A person cannot tell
which of the three is the truth, and a new quirk had no place to go.

`references/hosts-properties.tsv` is that place: one row per (host, property) with
the value, the date it was written, where the evidence is, and the document that
must state it. This tool refuses four drifts:

  schema     a row without the six columns, an empty value, a date that is not
             YYYY-MM-DD, or the same (host, property) twice
  evidence   an evidence path that is not in the tree
  profile    a fake-host profile whose api_version, tiles, multi-resolution,
             temporal access or background flag differs from its row - or a
             profile field with no row and a row for a profile that is gone
  document   a row whose document does not name the host, and a [B] row whose
             document does not carry the property's own token (for example
             `AlwaysUsesVRAM`), so the table cannot claim a quirk the prose never
             states

Usage:
    tools/check-hosts.py [--table PATH] [--references DIR] [--selftest]

Exit status: 0 pass, 1 a problem, 2 usage.
"""

import argparse
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLUMNS = ("host", "property", "value", "date", "evidence", "document")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHAPE = re.compile(
    r'\{"(?P<key>[a-z]+)",\s*"(?P<label>[^"]*)",\s*(?P<major>\d+),\s*(?P<minor>\d+),\s*'
    r'(?P<tiles>true|false),\s*(?P<multi>true|false),\s*(?P<temporal>true|false),\s*'
    r'(?P<background>true|false)\}')
PROFILE_COLUMNS = ("api_version", "supports_tiles", "supports_multi_resolution",
                   "temporal_clip_access", "is_background")


class Problems:
    def __init__(self):
        self.items = []

    def add(self, where, message):
        self.items.append("%s: %s" % (where, message))


def read_rows(path):
    with open(path, "r", encoding="utf-8") as handle:
        lines = [line.rstrip("\n").rstrip("\r") for line in handle]
    lines = [line for line in lines if line.strip()]
    if not lines:
        return [], ["the table is empty"]
    header = lines[0].split("\t")
    if tuple(header) != COLUMNS:
        return [], ["the header is %r, not %r" % (tuple(header), COLUMNS)]
    rows = []
    problems = []
    for number, line in enumerate(lines[1:], 2):
        cells = line.split("\t")
        if len(cells) != len(COLUMNS):
            problems.append("line %d has %d cells, not %d" % (number, len(cells), len(COLUMNS)))
            continue
        rows.append(dict(zip(COLUMNS, cells)))
    return rows, problems


def shapes_of(path):
    """The fake-host profiles, read from the C++ table that renders them."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    return {match.group("key"): match.groupdict() for match in SHAPE.finditer(text)}


def profile_values(shape):
    return {
        "api_version": "%s.%s" % (shape["major"], shape["minor"]),
        "supports_tiles": shape["tiles"],
        "supports_multi_resolution": shape["multi"],
        "temporal_clip_access": shape["temporal"],
        "is_background": shape["background"],
    }


def token_of(value):
    """The word a document must carry for a [B] row: a property name, not prose."""
    for token in re.findall(r"[A-Za-z][A-Za-z0-9_]{6,}", value):
        return token
    return value.split()[0]


def check(table, references, problems, fake_host=None):
    rows, header_problems = read_rows(table)
    for message in header_problems:
        problems.add(table, message)

    seen = set()
    for row in rows:
        where = "%s:%s/%s" % (table, row["host"], row["property"])
        for column in COLUMNS:
            if not row[column].strip():
                problems.add(where, "%s is empty" % column)
        if row["host"] and row["property"]:
            key = (row["host"].lower(), row["property"].lower())
            if key in seen:
                problems.add(where, "a second row for the same host and property")
            seen.add(key)
        if row["date"] and not DATE.match(row["date"]):
            problems.add(where, "date %r is not YYYY-MM-DD" % row["date"])
        evidence = row["evidence"]
        if evidence and not evidence.startswith("[B]"):
            candidate = evidence if os.path.isabs(evidence) else os.path.join(ROOT, evidence)
            if not os.path.exists(candidate):
                problems.add(where, "evidence %r is not in the tree" % evidence)
        document = row["document"]
        if document:
            path = document if os.path.isabs(document) else os.path.join(references, os.path.basename(document))
            if not os.path.isfile(path):
                problems.add(where, "document %r does not exist" % document)
            else:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
                if row["host"].lower() not in text.lower():
                    problems.add(where, "document %r never names %s" % (document, row["host"]))
                elif evidence.startswith("[B]"):
                    token = token_of(row["value"])
                    if token not in text:
                        problems.add(where, "document %r does not carry %r, so the table "
                                            "claims a quirk the prose never states"
                                            % (document, token))

    fake_host = fake_host or os.path.join(ROOT, "testkit", "fake_host.cpp")
    if not os.path.isfile(fake_host):
        problems.add(fake_host, "the fake host is missing, so no profile can be checked")
        return
    shapes = shapes_of(fake_host)
    if not shapes:
        problems.add(fake_host, "no profile row was found; the parse is stale")
        return
    table_values = {(row["host"].lower(), row["property"].lower()): row["value"].strip().lower()
                    for row in rows}
    for key, shape in shapes.items():
        for column, value in profile_values(shape).items():
            cell = table_values.get((key, column))
            if cell is None:
                if column in PROFILE_COLUMNS:
                    problems.add(table, "%s profile: no row for %s" % (key, column))
            elif cell != value.lower():
                problems.add(table, "%s profile says %s=%s, the table says %r"
                                    % (key, column, value, cell))
    profile_rows = {(host, column) for host, column in table_values if column in PROFILE_COLUMNS}
    for host, column in sorted(profile_rows):
        if host not in shapes:
            problems.add(table, "%s/%s names a fake-host profile that no longer exists"
                         % (host, column))


def selftest():
    """A clean fixture is accepted, and each drift is named on a tree that carries it."""
    checks = 0
    failures = []

    def step(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    shapes = (
        "const HostShape kShapes[] = {\n"
        '    {"alpha", "test (alpha)", 1, 2, true, true, true, false},\n'
        '    {"beta", "test (beta)", 1, 4, false, false, false, false},\n'
        "};\n"
    )
    document = ("# Hosts\n\n## Alpha\n\nThe alpha host honours the NegativePitch spelling.\n\n"
                "## Beta\n\nThe beta host is described here too.\n")

    def tree(base, table=None, doc=None):
        os.makedirs(os.path.join(base, "testkit"), exist_ok=True)
        os.makedirs(os.path.join(base, "references"), exist_ok=True)
        with open(os.path.join(base, "testkit", "fake_host.cpp"), "w", encoding="utf-8") as handle:
            handle.write(shapes)
        with open(os.path.join(base, "references", "hosts.md"), "w", encoding="utf-8") as handle:
            handle.write(doc or document)
        with open(os.path.join(base, "references", "hosts-properties.tsv"), "w",
                  encoding="utf-8") as handle:
            handle.write(table if table is not None else good_table())
        return base

    def good_table():
        rows = ["\t".join(COLUMNS)]
        for key, version, tiles, multi, temporal, background in (
                ("alpha", "1.2", "true", "true", "true", "false"),
                ("beta", "1.4", "false", "false", "false", "false")):
            for property_name, value in (
                    ("api_version", version), ("supports_tiles", tiles),
                    ("supports_multi_resolution", multi),
                    ("temporal_clip_access", temporal), ("is_background", background)):
                rows.append("\t".join([key, property_name, value, "2026-12-11",
                                       "testkit/fake_host.cpp", "references/hosts.md"]))
        rows.append("\t".join(["alpha", "negative_pitch", "NegativePitch", "2026-12-11",
                               "[B] the vendor page", "references/hosts.md"]))
        return "\n".join(rows) + "\n"

    with tempfile.TemporaryDirectory() as directory:
        base = tree(os.path.join(directory, "clean"))
        problems = Problems()
        check(os.path.join(base, "references", "hosts-properties.tsv"),
              os.path.join(base, "references"), problems,
              os.path.join(base, "testkit", "fake_host.cpp"))
        step(not problems.items, "clean fixture rejected: %r" % problems.items[:2])

        cases = {
            "duplicate row": good_table() + good_table().splitlines()[1] + "\n",
            "profile drift": good_table().replace("alpha\tapi_version\t1.2", "alpha\tapi_version\t1.3"),
            "missing evidence": good_table().replace("testkit/fake_host.cpp", "testkit/gone.cpp", 1),
            "profile with no row": "\n".join(
                line for line in good_table().splitlines() if not line.startswith("beta\tsupports_tiles")
            ) + "\n",
            "document without the host": good_table(),
            "document without the token": good_table(),
        }
        for label in cases:
            base = tree(os.path.join(directory, label.replace(" ", "-")),
                        table=cases[label],
                        doc=(document.replace("## Beta", "## Nothing")
                             .replace("The beta host is described here too.", "One host is described here."))
                        if label == "document without the host"
                        else (document.replace("NegativePitch", "a property") if label == "document without the token"
                              else None))
            problems = Problems()
            check(os.path.join(base, "references", "hosts-properties.tsv"),
                  os.path.join(base, "references"), problems,
                  os.path.join(base, "testkit", "fake_host.cpp"))
            step(bool(problems.items), "no problem reported for: " + label)

    for failure in failures:
        print("selftest: " + failure, file=sys.stderr)
    if failures:
        return 1
    print("selftest: %d checks, each drift named, the clean tree accepted" % checks)
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="check-hosts.py")
    parser.add_argument("--table", default=os.path.join(ROOT, "references", "hosts-properties.tsv"))
    parser.add_argument("--references", default=os.path.join(ROOT, "references"))
    parser.add_argument("--selftest", action="store_true")
    arguments = parser.parse_args(argv)

    if arguments.selftest:
        return selftest()
    if not os.path.isfile(arguments.table):
        print("check-hosts: %s does not exist" % arguments.table, file=sys.stderr)
        return 2
    problems = Problems()
    check(arguments.table, arguments.references, problems)
    for problem in problems.items:
        print(problem)
    if problems.items:
        print("check-hosts: %d problem(s)" % len(problems.items))
        return 1
    rows, _ = read_rows(arguments.table)
    print("check-hosts: %d row(s), the fake-host profiles and the host documents agree"
          % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
