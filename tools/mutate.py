#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Measure whether a template's tests would notice a changed line.

    python3 tools/mutate.py
    python3 tools/mutate.py --template minimal-ofx --min-score 1.0
    python3 tools/mutate.py --selftest

Coverage says a line ran; a mutation score says the tests would complain if the
line were wrong. The template's suites assert exact values against a golden, so
the question this answers is how much of the plug-in's behaviour those values
actually constrain (`ai-plugin-factory.md` section 3, G6).

Each target in `tools/mutation-targets.json` is one textual change to one file
of one template. For each target the runner makes a detached worktree of HEAD,
applies the change and commits it there - a factory build refuses a dirty tree,
so the mutation has to be a commit - then runs the factory on the reference
specification inside that worktree. The verdict comes from the factory's own
gates, so a surviving mutant is a change every gate accepted:

- **killed** - a gate failed after the build, so the tests noticed;
- **build failed** - the change does not compile, which is not a test noticing
  and is left out of the score;
- **survived** - the run completed, so no gate noticed the change.

The score is `killed / (killed + survived)`. `--min-score` is 0 by default, so the
run reports the number rather than gating on it: a suite that cannot see a changed
line cannot be used to call a change correct, but a new gate needs a history of the
number first (`ai-plugin-factory.md` section 3).

Exit status: 0 the score met the floor, 1 it did not, 2 a usage error.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGETS = os.path.join("tools", "mutation-targets.json")
SPEC = os.path.join("tools", "factory-specs", "reference-gain.json")


def load_targets(root, template=None):
    path = os.path.join(root, TARGETS)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as error:
        raise SystemExit("mutate: cannot read %s: %s" % (path, error))
    except ValueError as error:
        raise SystemExit("mutate: %s is not JSON: %s" % (path, error))
    selected = []
    for name, targets in data.items():
        if template and name != template:
            continue
        for target in targets:
            selected.append((name, target))
    return selected


def apply_mutation(text, find, replace):
    """The changed text, or a named reason the target cannot be applied."""
    count = text.count(find)
    if count == 0:
        return None, "the text to mutate is not in the file"
    if count > 1:
        return None, "the text to mutate appears %d times, not once" % count
    return text.replace(find, replace), None


def verdict(result, failed_gates):
    """killed, survived or build failed, from what the factory reported."""
    if result == "complete":
        return "survived"
    if result == "failed" and failed_gates == ["G3"]:
        return "build failed"
    return "killed"


def score(verdicts):
    killed = verdicts.count("killed")
    survived = verdicts.count("survived")
    decided = killed + survived
    return {"killed": killed, "survived": survived, "build_failed": verdicts.count("build failed"),
            "total": len(verdicts),
            "score": round(killed / decided, 3) if decided else 1.0}


def git(repository, arguments):
    return subprocess.run(["git", "-C", repository] + arguments, capture_output=True,
                          text=True)


def run_target(root, template, target, out_dir, env):
    directory = tempfile.mkdtemp(prefix="mutate-")
    tree = os.path.join(directory, "tree")
    added = git(root, ["worktree", "add", "--detach", tree, "HEAD"])
    if added.returncode != 0:
        shutil.rmtree(directory, ignore_errors=True)
        raise SystemExit("mutate: git worktree add failed: %s" % added.stderr.strip())
    try:
        path = os.path.join(tree, "templates", template, target["file"])
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError as error:
            return "build failed", "cannot read %s: %s" % (target["file"], error)
        changed, reason = apply_mutation(text, target["find"], target["replace"])
        if changed is None:
            return "build failed", reason
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(changed)
        committed = git(tree, ["-c", "user.email=mutate@example.invalid",
                               "-c", "user.name=mutate", "commit", "-qam",
                               "mutation: %s" % target["name"]])
        if committed.returncode != 0:
            return "build failed", "the mutation could not be committed"
        out = os.path.join(out_dir, target["name"])
        run = subprocess.run([sys.executable, os.path.join(tree, "tools", "factory.py"),
                              "--spec", os.path.join(tree, SPEC), "--out", out],
                             capture_output=True, text=True, cwd=tree, env=env)
        path = os.path.join(out, "report.json")
        if not os.path.exists(path):
            return "build failed", "the factory wrote no report (exit %d)" % run.returncode
        with open(path, encoding="utf-8") as handle:
            report = json.load(handle)
        failed = [gate["gate"] for gate in report["gates"] if gate["status"] == "fail"]
        return verdict(report["run"]["result"], failed), report["run"]["result"]
    finally:
        git(root, ["worktree", "remove", "--force", tree])
        shutil.rmtree(directory, ignore_errors=True)


def environment():
    env = dict(os.environ)
    headers = os.path.join(ROOT, ".ofx-ref")
    if os.path.isdir(headers) and "OFX_SOURCE_DIR" not in env:
        env["OFX_SOURCE_DIR"] = headers
    return env


# ---- self-test ------------------------------------------------------------
def selftest():
    checks = [
        (apply_mutation("a = b * c;\n", "b * c", "b / c"),
         ("a = b / c;\n", None), "a present line is replaced once"),
        (apply_mutation("a = 1;\n", "b * c", "b / c"),
         (None, "the text to mutate is not in the file"),
         "text that is not there is reported, not applied"),
        (apply_mutation("x\nx\n", "x", "y"),
         (None, "the text to mutate appears 2 times, not once"),
         "text that appears twice is ambiguous and refused"),
        (verdict("complete", []), "survived", "a completed run survives the mutation"),
        (verdict("failed", ["G6"]), "killed", "a failed check kills the mutation"),
        (verdict("failed", ["G3"]), "build failed",
         "a build failure is not a test noticing and is left out"),
        (verdict("stopped", ["G1"]), "killed", "a stopped run still counts as killed"),
        (score(["killed", "killed", "survived", "build failed"]),
         {"killed": 2, "survived": 1, "build_failed": 1, "total": 4, "score": 0.667},
         "the score counts kills over the mutants that built"),
        (score(["killed", "build failed"])["score"], 1.0,
         "a mutant that cannot build does not lower the score"),
    ]
    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
        if got != want:
            print("        got %r, wanted %r" % (got, want))
    print("mutate: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--template", help="only this template")
    parser.add_argument("--min-score", type=float, default=0.0,
                        help="the floor the score must reach; 0 by default, because a "
                             "gate needs a history of the number first")
    parser.add_argument("--keep", help="keep the run directories under this path")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    targets = load_targets(ROOT, args.template)
    if not targets:
        parser.error("no mutation target selected")
    out_dir = args.keep or tempfile.mkdtemp(prefix="mutants-")
    env = environment()
    verdicts = []
    print("mutate: %d target(s)" % len(targets))
    for template, target in targets:
        outcome, detail = run_target(ROOT, template, target, out_dir, env)
        verdicts.append(outcome)
        print("  %-10s %-24s %s" % (outcome, target["name"], detail))
    summary = score(verdicts)
    print("mutate: %d mutant(s), %d killed, %d survived, %d build failed, score %.3f"
          % (summary["total"], summary["killed"], summary["survived"],
             summary["build_failed"], summary["score"]))
    if not args.keep:
        shutil.rmtree(out_dir, ignore_errors=True)
    return 0 if summary["score"] >= args.min_score else 1


if __name__ == "__main__":
    sys.exit(main())
