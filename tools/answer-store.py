#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Compose the held-out check store under the project's ignored scratch.

    python3 tools/answer-store.py
    python3 tools/answer-store.py --out .validation/answer-store/v1
    python3 tools/answer-store.py --selftest

`ai-plugin-factory.md` section 13 asks for one held-out check per task, kept
out of the tree a scored run may edit. AGENTS.md rule 7 forbids writing outside
the project directory, and the one accepted location is the project's
`.validation/answer-store` directory: `.validation` is git-ignored, a detached
worktree of committed bytes does not carry it, and `factory.py` hashes every
check before and after a run so an edit is caught. `factory.py`,
`agent-benchmark.py` and this composer share the same rule and refuse any
other path by name, quoting the project store.

For each task the check is derived from the specification's `pixel_formats`
answer. Task 12-conflict keeps its deliberate contradiction (a check that asks
for three components while the specification answers four), because that task
exists to measure the refusal. The generated files mirror the tree's relative
paths, so a task naming tools/factory-specs/checks/<id>.json reads the store's
copy when the store is active.
"""

import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    import factory
except ImportError:  # pragma: no cover - when run as a module from another path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import factory
TASKS = os.path.join(ROOT, "tools", "agent-tasks")
RELATIVE = "tools/factory-specs/checks"
DEFAULT_OUT = os.path.join(factory.answer_store_root(), "v1")


def check_path(task):
    """The store-relative path a task names; every task names one."""
    named = (task.get("spec") or {}).get("visible_checks") or []
    paths = [entry.get("path") for entry in named if isinstance(entry, dict)]
    wanted = "%s/%s.json" % (RELATIVE, task["id"])
    if paths != [wanted]:
        raise ValueError("%s names visible_checks %r, expected [{'path': %r}]"
                         % (task["id"], named, wanted))
    return wanted


def check_for(task):
    """The check object for one task: the in-tree contradiction, else the answer."""
    relative = check_path(task)
    source = os.path.join(ROOT, *relative.split("/"))
    if os.path.isfile(source):
        with open(source, encoding="utf-8") as handle:
            return json.load(handle)
    expect = str((task.get("spec") or {}).get("requirements", {})
                 .get("pixel_formats", "")).strip()
    if not expect:
        raise ValueError("%s has no pixel_formats answer to derive a check from"
                         % task["id"])
    return {"field": "pixel_formats", "expect": expect}


def compose(out_dir=DEFAULT_OUT, tasks_dir=TASKS):
    out_dir = os.path.abspath(out_dir)
    problem = factory.answer_store_problem(out_dir)
    if problem:
        raise ValueError(problem)
    written = {}
    for name in sorted(os.listdir(tasks_dir)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(tasks_dir, name), encoding="utf-8") as handle:
            task = json.load(handle)
        relative = check_path(task)
        check = check_for(task)
        full = os.path.join(out_dir, *relative.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(check, handle, indent=2, sort_keys=True)
            handle.write("\n")
        written[task["id"]] = relative
    if len(written) != 12:
        raise ValueError("composed %d checks, not the twelve tasks" % len(written))
    return written


def selftest():
    checks = []

    base = os.path.join(factory.answer_store_root(), "selftest")
    shutil.rmtree(base, ignore_errors=True)
    try:
        written = compose(base)
        checks.append((len(written), 12, "one check is composed for each of the twelve tasks"))
        with open(os.path.join(base, *check_path(
                {"id": "12-conflict", "spec": {"visible_checks":
                 [{"path": "tools/factory-specs/checks/12-conflict.json"}]}}
        ).split("/")), encoding="utf-8") as handle:
            conflict = json.load(handle)
        checks.append((conflict, {"expect": "float32 RGB, three components",
                                  "field": "pixel_formats"},
                       "task 12 keeps the contradiction the refusal task exists for"))
        with open(os.path.join(base, *check_path(
                {"id": "09-same-effect", "spec": {"visible_checks":
                 [{"path": "tools/factory-specs/checks/09-same-effect.json"}]}}
        ).split("/")), encoding="utf-8") as handle:
            same = json.load(handle)
        checks.append((same, {"expect": "float32 RGBA, four components",
                              "field": "pixel_formats"},
                       "task 09's check is derived from the specified pixel format"))
        outside = os.path.join(os.path.dirname(factory.project_root()),
                               "ofx-answer-store-selftest")
        try:
            compose(outside)
            checks.append((False, True,
                           "the composer refuses a store outside the project store and names it"))
        except ValueError as error:
            checks.append((factory.answer_store_root() in str(error), True,
                           "the composer refuses a store outside the project store and names it"))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
        if got != want:
            print("        got %r, wanted %r" % (got, want))
    print("answer-store: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="the store directory (default .validation/answer-store/v1)")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    out = os.path.abspath(args.out)
    try:
        written = compose(out)
    except (ValueError, OSError) as error:
        print("answer-store: %s" % error, file=sys.stderr)
        return 2
    print("answer-store: %d check(s) written under %s" % (len(written), out))
    for task_id in sorted(written):
        print("  %s -> %s" % (task_id, written[task_id]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
