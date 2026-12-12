#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Hold the generator's two ladders to one stage list (row 137).

`templates/minimal-generator-ofx/test/run-tests.bat` and `run-tests.sh` each carry
the same nine stages, written twice, one per platform. They have diverged once
already: the top-origin control lived only in the `.sh` while the `.bat` printed
"both controls are refused" after running one, and nothing failed, because the
platform that ran was the platform with the gap.

This reads both files and refuses:

  * a ladder whose stages are not numbered 1..N in order, or that carries a
    different number of them - a stage that exists on one platform only;
  * a stage whose text differs between the ladders, compared after lowercasing,
    removing Windows `^` escapes and dropping a trailing parenthetical. The
    parenthetical is the one legitimate difference: the `.sh` says which
    sanitizer it compiled the harness with, and the `.bat` has none.

The comparison is of the text the ladder prints, because that text is the stage
name in the run log: two ladders that print different names are two ladders a
reader cannot compare, and the count says nothing when one of them lies.

Usage:
    tools/check-generator-stages.py [--bat PATH] [--sh PATH]

Exit status: 0 the ladders agree, 1 they do not, 2 a file is missing.
"""

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST = os.path.join(ROOT, "templates", "minimal-generator-ofx", "test")
DEFAULT_BAT = os.path.join(TEST, "run-tests.bat")
DEFAULT_SH = os.path.join(TEST, "run-tests.sh")

# `[4/9] the frame in the two legal image layouts`, with the Windows caret escapes
# ("^(and verifying the artifact^)") taken out before the text is compared.
STAGE = re.compile(r"\[(\d+)/(\d+)\]\s*(.+)$")


def stages(path):
    """The (number, total, text) triples a ladder prints, with line numbers."""
    found = []
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as handle:
        for line_number, line in enumerate(handle, 1):
            if "echo" not in line.lower():
                continue
            match = STAGE.search(line.rstrip("\r\n"))
            if not match:
                continue
            text = match.group(3).replace("^", "")
            # The closing quote of a shell echo, and the trailing parenthesis some
            # bat lines carry, are syntax rather than text.
            text = text.rstrip('"').strip()
            found.append((int(match.group(1)), int(match.group(2)), text, line_number))
    return found


def normalise(text):
    """What is left of a stage name when the platform's own wording is removed."""
    text = text.strip().lower()
    text = re.sub(r"\s*\(sanitizer:[^)]*\)", "", text)
    text = re.sub(r"\s*\(.*\)$", "", text)
    text = re.sub(r"[`'*]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .,:;")


def compare(name, mine, other_name, other):
    problems = []
    if not mine:
        problems.append((name, 1, "carries no stage label at all"))
        return problems
    if not other:
        problems.append((other_name, 1, "carries no stage label at all"))
        return problems
    for label, found in ((name, mine), (other_name, other)):
        numbers = [stage[0] for stage in found]
        if numbers != list(range(1, len(numbers) + 1)):
            problems.append((label, found[0][3],
                             f"stages run {numbers}, not 1..{len(numbers)} in order"))
        totals = {stage[1] for stage in found}
        if len(totals) != 1 or totals.pop() != len(found):
            problems.append((label, found[0][3],
                             f"{len(found)} stage(s) carry a different total in the "
                             f"[n/N] label"))
    mine_by_number = {stage[0]: stage for stage in mine}
    other_by_number = {stage[0]: stage for stage in other}
    for number in sorted(set(mine_by_number) | set(other_by_number)):
        left = mine_by_number.get(number)
        right = other_by_number.get(number)
        if left is None:
            problems.append((other_name, right[3],
                             f"stage {number} ({right[2]!r}) exists on one platform only"))
            continue
        if right is None:
            problems.append((name, left[3],
                             f"stage {number} ({left[2]!r}) exists on one platform only"))
            continue
        if normalise(left[2]) != normalise(right[2]):
            problems.append((name, left[3],
                             f"stage {number} is {left[2]!r} here and {right[2]!r} in "
                             f"{other_name}; the run logs cannot be compared"))
    return problems


def main(argv):
    parser = argparse.ArgumentParser(prog="check-generator-stages.py")
    parser.add_argument("--bat", default=DEFAULT_BAT)
    parser.add_argument("--sh", default=DEFAULT_SH)
    arguments = parser.parse_args(argv)

    for path in (arguments.bat, arguments.sh):
        if not os.path.isfile(path):
            print(f"check-generator-stages: {path} does not exist", file=sys.stderr)
            return 2

    bat = stages(arguments.bat)
    sh = stages(arguments.sh)
    problems = compare(arguments.bat, bat, arguments.sh, sh)
    if problems:
        for path, line, text in problems:
            print(f"{path}:{line}: {text}")
        print(f"check-generator-stages: {len(problems)} problem(s)")
        return 1
    print(f"check-generator-stages: {len(bat)} stage(s), the two ladders agree")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
