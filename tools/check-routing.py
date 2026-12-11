#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Score SKILL.md's routing table against twenty questions.

The table is the skill's interface: a question is answered by whichever document
its row names, and an agent that lands on the wrong document fails before it
reads a line. Nothing tested that (`references/improvement-backlog.md` row 152).

This is a keyword router over the table's own rows - the same thing an agent
does before it opens a document, reduced to the part that can be scored: token
overlap between the question and the row's "task in front of you" cell. A row
that stops naming the document a question needs, or a question whose words the
table no longer carries, costs a hit.

What it does not prove: that an agent given the table routes the same way, and
that a question worded outside the table's vocabulary lands anywhere sensible.
Both are stated in `references/testing-layers.md` section 13.

    python3 tools/check-routing.py
    python3 tools/check-routing.py --verbose
    python3 tools/check-routing.py --selftest
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "SKILL.md")
CASES = os.path.join(ROOT, "tools", "routing-cases.json")
FLOOR = 18  # of 20: two misses are a table that still speaks to a reader.

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "is", "it", "my", "i",
    "how", "what", "which", "when", "where", "does", "do", "with", "for", "that",
    "this", "there", "are", "be", "can", "should", "would", "why", "not", "no",
    "if", "at", "by", "as", "so", "from", "into", "out", "up", "one", "any",
    "before", "after", "get", "got", "use", "using", "make", "made", "need",
    "want", "have", "has", "about", "inside", "own", "instead", "same", "here",
}


def tokens(text):
    """Lower-case words worth matching: three letters or more, no stopwords."""
    found = re.findall(r"[a-z][a-z0-9_.-]{2,}", text.lower())
    return [word.strip(".") for word in found if word.strip(".") not in STOP]


def table_rows(path=SKILL):
    """The routing table: (task cell, load cell), in the order SKILL.md prints them."""
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    rows, inside = [], False
    for line in lines:
        if line.startswith("| Task in front of you |"):
            inside = True
            continue
        if inside:
            if not line.startswith("|"):
                break
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) < 4 or set(cells[1]) <= set("-: "):
                continue
            rows.append((cells[1], cells[2]))
    return rows


def route(question, rows=None):
    """The Load cell of the row that shares the most words with the question."""
    rows = rows if rows is not None else table_rows()
    wanted = set(tokens(question))
    best, best_score = None, 0
    for task, load in rows:
        score = len(wanted & set(tokens(task)))
        if score > best_score:
            best, best_score = load, score
    return best or ""


def load_cases(path=CASES):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)["cases"]


def score(cases, rows=None):
    """(hits, total, misses): a hit is the expected document named in the row's Load."""
    hits, misses = 0, []
    for case in cases:
        routed = route(case["question"], rows)
        hit = case["expect"] in routed
        hits += 1 if hit else 0
        if not hit:
            misses.append((case["question"], case["expect"], routed or "<no row>"))
    return hits, len(cases), misses


def selftest():
    checks, failures = 0, []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    rows = table_rows()
    check(len(rows) >= 20, "the table has the rows this tool reads")
    check(route("rowBytes stride padded rows", rows).startswith(
        "`references/pixel-formats-and-pitch.md`"),
        "a question made of one row's words lands on that row")
    check(route("zzyzx qwfp vlorp", rows) == "",
          "a question that shares no word with a row routes nowhere, rather than to row one")
    cases = load_cases()
    check(len(cases) == 20, "there are twenty cases")
    hits, _total, _misses = score(cases, rows)
    check(hits >= FLOOR, "the table as written clears the floor")
    broken = [(task, "`references/no-such-document.md`") for task, _load in rows]
    _hits, _total, _misses = score(
        [{"question": "rowBytes stride padded rows",
          "expect": "references/pixel-formats-and-pitch.md"}], broken)
    check(_hits == 0, "a row pointing at the wrong document loses the hit")
    print("check-routing: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: %s" % failure, file=sys.stderr)
    return 0 if not failures else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--verbose", action="store_true", help="name every miss")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    cases = load_cases()
    hits, total, misses = score(cases)
    if args.verbose:
        for question, expect, routed in misses:
            print("  MISS %-58s wanted %s, routed to %s" % (question[:58], expect, routed[:48]))
    print("check-routing: hit@1 %d/%d, floor %d" % (hits, total, FLOOR))
    return 0 if hits >= FLOOR else 1


if __name__ == "__main__":
    sys.exit(main())
