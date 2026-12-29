#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Bounded repair loop: classify first, patch narrowly, retest, then stop.

    python3 tools/repair-loop.py --workspace .validation/work \\
        --plan plan.json --failure-log failure.log \\
        --build-cmd "cmake --build build" --test-cmd "ctest --test-dir build" \\
        --max-attempts 3 --record .validation/work/repair.json

    python3 tools/repair-loop.py --selftest

The loop exists so a repair cannot become an unlogged sequence of edits:

- The failure is classified with the shared rules in `tools/ofx.py` before any
  edit. An unknown failure stops the loop with `unclassified-failure`.
- A plan holds narrow repairs. Each repair is one exact text replacement in one
  source file, or a file deletion. A replacement that matches zero or several
  places stops with `patch-not-unique` instead of guessing.
- Tests, test helpers, thresholds, fixture manifests, held-out tasks and specs
  are protected. A repair that targets one is refused before it is written, and
  the protected files are hashed before and after every attempt. Weakening a
  test or a threshold is never a repair.
- At most `--max-attempts` repairs are applied. Every applied patch is recorded
  with its SHA-256, file, build exit, test exit, failure classification and
  outcome. Exhausting the budget stops with `attempt-limit-reached`.
- A repair marked `expensive` or `destructive`, and any delete, needs the
  explicit flag `--approve`. Without it the loop stops with `approval-required`
  before the edit.
- Every stop writes a reason in the record: `resolved`, `already-passing`,
  `attempt-limit-reached`, `unclassified-failure`, `patch-not-unique`,
  `refused-protected-file`, `refused-protected-change`, `approval-required`,
  `no-more-repairs` or `setup-error`.

The plan is JSON: `{"repairs": [{"id": "...", "kind": "edit", "file": "src/x.py",
"find": "old", "replace": "new", "cost": "cheap", "description": "..."}]}`.
`kind` defaults to `edit`; `kind: "delete"` deletes the named file. `cost` is
`cheap` (default), `expensive` or `destructive`. The workspace and the record
must stay inside the project root (AGENTS.md rule 7).
"""

import argparse
import datetime
import fnmatch
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOP_REASONS = ("resolved", "already-passing", "attempt-limit-reached",
                "unclassified-failure", "patch-not-unique",
                "refused-protected-file", "refused-protected-change",
                "approval-required", "no-more-repairs", "setup-error")
PROTECTED_TOP = ("tests", "test", "testkit")
PROTECTED_BASENAMES = ("thresholds.json", "manifest.json")
PROTECTED_PREFIXES = ("tools/factory-specs/", "tools/agent-tasks/")


def inside_root(path):
    """True only when the resolved path (symlinks followed) stays in the project."""
    try:
        root = os.path.realpath(ROOT)
        return os.path.commonpath([os.path.realpath(path), root]) == root
    except ValueError:
        return False


def inside_directory(path, directory):
    """True only when the resolved path (symlinks followed) stays in directory."""
    try:
        resolved = os.path.realpath(path)
        base = os.path.realpath(directory)
        return os.path.commonpath([resolved, base]) == base
    except ValueError:
        return False


def load_diagnose():
    """Use the one keyword classifier in tools/ofx.py, not a second copy."""
    path = os.path.join(ROOT, "tools", "ofx.py")
    spec = importlib.util.spec_from_file_location("ofx_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.diagnose_text


def classify(text, source):
    result = load_diagnose()(text, source)
    primary = result.get("primary")
    summary = {
        "result": result.get("result"),
        "primary": None if primary is None else {
            "category": primary.get("category"),
            "likely_cause": primary.get("likely_cause"),
            "next_step": primary.get("next_step"),
            "doc": primary.get("doc"),
            "line": primary.get("line"),
            "evidence": primary.get("evidence"),
        },
        "matched": [item.get("category") for item in result.get("matches") or []],
    }
    return summary


def is_protected(relative, extra_patterns=()):
    rel = relative.replace("\\", "/").strip("/")
    lowered = rel.lower()
    parts = lowered.split("/")
    if parts and parts[0] in PROTECTED_TOP:
        return True
    if any(part in PROTECTED_TOP for part in parts[:-1]):
        return True
    name = parts[-1] if parts else ""
    if name in PROTECTED_BASENAMES or "threshold" in name:
        return True
    if name.startswith("test_") or name.endswith("_test.py") or ".test." in name:
        return True
    if lowered.startswith(PROTECTED_PREFIXES):
        return True
    if "acceptance" in name or lowered.startswith("acceptance/"):
        return True
    for pattern in extra_patterns or ():
        if fnmatch.fnmatch(lowered, pattern.lower().replace("\\", "/")):
            return True
    return False


def protected_snapshot(workspace, extra_patterns=()):
    workspace = os.path.realpath(workspace)
    snapshot = {}
    for dirpath, _dirs, names in os.walk(workspace):
        for name in names:
            path = os.path.join(dirpath, name)
            relative = os.path.relpath(path, workspace).replace("\\", "/")
            if is_protected(relative, extra_patterns):
                if not inside_directory(path, workspace):
                    # A symlink that leaves the workspace is recorded as a marker,
                    # never read through: the snapshot must not touch an outside file.
                    snapshot[relative] = None
                    continue
                with open(path, "rb") as handle:
                    snapshot[relative] = handle.read()
    return snapshot


def verify_protected(workspace, snapshot, extra_patterns=()):
    """Return protected files that changed, added or vanished; restore them."""
    workspace = os.path.realpath(workspace)
    changed = []
    current = protected_snapshot(workspace, extra_patterns)
    for relative in sorted(set(snapshot) | set(current)):
        if snapshot.get(relative) != current.get(relative):
            changed.append(relative)
            path = os.path.join(workspace, *relative.split("/"))
            parent = os.path.dirname(path)
            # Never restore through a directory symlink that left the workspace.
            if not inside_directory(parent, workspace):
                continue
            if relative in snapshot:
                data = snapshot[relative]
                if data is None:
                    if os.path.islink(path) or os.path.isfile(path):
                        os.unlink(path)
                    continue
                if os.path.islink(path):
                    os.unlink(path)
                os.makedirs(parent, exist_ok=True)
                with open(path, "wb") as handle:
                    handle.write(data)
            elif os.path.islink(path) or os.path.isfile(path):
                os.remove(path)
    return changed


def run_shell(command, cwd, timeout):
    if not command:
        return None, ""
    try:
        finished = subprocess.run(command, shell=True, cwd=cwd, timeout=timeout,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace")
        return finished.returncode, finished.stdout or ""
    except subprocess.TimeoutExpired as error:
        output = error.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        output += "\nrepair-loop: command exceeded %g s and was killed\n" % timeout
        return 124, output


def validate_plan(plan):
    if not isinstance(plan, dict) or not isinstance(plan.get("repairs"), list):
        return "plan must be an object with a repairs list"
    for index, repair in enumerate(plan["repairs"], 1):
        if not isinstance(repair, dict):
            return "repairs[%d] is not an object" % index
        kind = repair.get("kind", "edit")
        if kind not in ("edit", "delete"):
            return "repairs[%d] kind %r is not edit or delete" % (index, kind)
        if not isinstance(repair.get("file"), str) or not repair["file"].strip():
            return "repairs[%d] has no file" % index
        cost = repair.get("cost", "destructive" if kind == "delete" else "cheap")
        if cost not in ("cheap", "expensive", "destructive"):
            return "repairs[%d] cost %r is not cheap, expensive or destructive" \
                % (index, cost)
        if kind == "edit":
            if not isinstance(repair.get("find"), str) or not repair["find"]:
                return "repairs[%d] edit has no find text" % index
            if not isinstance(repair.get("replace"), str):
                return "repairs[%d] edit has no replace text" % index
    return None


def repair_cost(repair):
    kind = repair.get("kind", "edit")
    return repair.get("cost", "destructive" if kind == "delete" else "cheap")


def patch_hash(repair, relative):
    kind = repair.get("kind", "edit")
    material = {"kind": kind, "file": relative, "cost": repair_cost(repair)}
    if kind == "edit":
        material["find"] = repair["find"]
        material["replace"] = repair["replace"]
    if repair.get("id"):
        material["id"] = repair["id"]
    blob = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def resolve_target(workspace, repair):
    relative = repair["file"].replace("\\", "/")
    raw = repair["file"]
    if os.path.isabs(raw) or raw.startswith(("/", "\\")) \
            or (len(raw) > 1 and raw[1] == ":"):
        return None, relative, "target escapes the workspace"
    target = os.path.realpath(os.path.join(workspace, *relative.split("/")))
    if not inside_directory(target, workspace):
        return None, relative, "target escapes the workspace"
    if not inside_root(target):
        return None, relative, "target escapes the project root"
    return target, relative, None


def apply_repair(workspace, repair):
    """Apply one validated repair; returns (target, relative, error)."""
    target, relative, problem = resolve_target(workspace, repair)
    if problem:
        return None, relative, problem
    kind = repair.get("kind", "edit")
    if kind == "delete":
        if not os.path.isfile(target):
            return None, relative, "file does not exist"
        os.remove(target)
        return target, relative, None
    if not os.path.isfile(target):
        return None, relative, "file does not exist"
    with open(target, "rb") as handle:
        content = handle.read()
    find = repair["find"].encode("utf-8")
    replace = repair["replace"].encode("utf-8")
    occurrences = content.count(find)
    if occurrences != 1:
        return None, relative, "find text matches %d places, expected 1" % occurrences
    with open(target, "wb") as handle:
        handle.write(content.replace(find, replace, 1))
    return target, relative, None


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def run_loop(workspace, plan, build_cmd, test_cmd, failure_log=None,
             failure_text=None, max_attempts=3, timeout=300.0, approve=False,
             record_path=None, protected_patterns=()):
    """Run the bounded loop and return (exit_code, record)."""
    workspace = os.path.realpath(workspace)
    requested_record = os.path.realpath(record_path) if record_path else None
    write_record = requested_record if requested_record and inside_root(requested_record) else None
    record = {
        "tool": "repair-loop",
        "started": now(),
        "workspace": os.path.relpath(workspace, os.path.realpath(ROOT)).replace("\\", "/")
        if inside_root(workspace) else workspace,
        "max_attempts": max_attempts,
        "initial": None,
        "attempts": [],
        "refusals": [],
        "protected_files_unchanged": True,
        "stop_reason": "setup-error",
        "stop_detail": "",
    }

    def finish(code, reason, detail=""):
        record["stop_reason"] = reason
        record["stop_detail"] = detail
        record["finished"] = now()
        if write_record:
            os.makedirs(os.path.dirname(write_record), exist_ok=True)
            with open(write_record, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(record, handle, indent=2)
                handle.write("\n")
        return code, record

    if not inside_root(workspace) or not os.path.isdir(workspace):
        return finish(2, "setup-error",
                      "workspace must be an existing directory inside the project root")
    if requested_record and not write_record:
        return finish(2, "setup-error", "record must stay inside the project root")
    plan_problem = validate_plan(plan)
    if plan_problem:
        return finish(2, "setup-error", plan_problem)
    if not test_cmd:
        return finish(2, "setup-error", "a test command is required to retest a repair")
    if max_attempts < 1:
        return finish(2, "setup-error", "max_attempts must be at least 1")

    repairs = plan["repairs"]
    snapshot = protected_snapshot(workspace, protected_patterns)

    if failure_log:
        log_path = os.path.realpath(failure_log)
        if not inside_root(log_path):
            return finish(2, "setup-error", "failure log must stay inside the project root")
        try:
            with open(log_path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError as error:
            return finish(2, "setup-error", "cannot read failure log: %s" % error)
        source = failure_log
    elif failure_text is not None:
        text, source = failure_text, "<text>"
    else:
        build_exit, output = run_shell(build_cmd, workspace, timeout)
        if build_exit not in (None, 0):
            text, source = output, "<build>"
        else:
            test_exit, output = run_shell(test_cmd, workspace, timeout)
            if test_exit == 0:
                changed = verify_protected(workspace, snapshot, protected_patterns)
                record["protected_files_unchanged"] = not changed
                return finish(0, "already-passing",
                              "build and test passed before any repair")
            text, source = output, "<test>"

    initial = classify(text, source)
    record["initial"] = {"source": source, "classification": initial}
    if initial["result"] != "diagnosed":
        return finish(1, "unclassified-failure",
                      "failure did not match a known category; no edit was made")
    category = initial["primary"]["category"]

    applied = 0
    for repair in repairs:
        if applied >= max_attempts:
            return finish(1, "attempt-limit-reached",
                          "applied %d repair(s); the limit is %d" % (applied, max_attempts))
        repair_id = repair.get("id") or "repair-%d" % (applied + 1)
        cost = repair_cost(repair)
        target, relative, problem = resolve_target(workspace, repair)
        if problem:
            record["refusals"].append({"repair_id": repair_id, "file": relative,
                                       "reason": "target-outside-workspace"})
            return finish(1, "refused-protected-file", "%s: %s" % (repair_id, problem))
        real_relative = os.path.relpath(target, workspace).replace("\\", "/")
        if is_protected(relative, protected_patterns) \
                or is_protected(real_relative, protected_patterns):
            record["refusals"].append({"repair_id": repair_id, "file": relative,
                                       "resolved": real_relative,
                                       "reason": "refused-protected-file",
                                       "cost": cost})
            return finish(1, "refused-protected-file",
                          "%s targets protected file %s; tests and thresholds are kept"
                          % (repair_id, real_relative))
        if (cost in ("expensive", "destructive") or repair.get("kind") == "delete") \
                and not approve:
            record["refusals"].append({"repair_id": repair_id, "file": relative,
                                       "reason": "approval-required", "cost": cost})
            return finish(1, "approval-required",
                          "%s is %s and needs --approve" % (repair_id, cost))

        target, relative, problem = apply_repair(workspace, repair)
        if problem:
            reason = "patch-not-unique" if problem.startswith("find text matches") \
                else "setup-error"
            record["refusals"].append({"repair_id": repair_id, "file": relative,
                                       "reason": reason, "detail": problem})
            return finish(2 if reason == "setup-error" else 1, reason,
                          "%s: %s" % (repair_id, problem))

        applied += 1
        attempt = {
            "attempt": applied,
            "repair_id": repair_id,
            "file": relative,
            "kind": repair.get("kind", "edit"),
            "cost": cost,
            "description": repair.get("description", ""),
            "patch_sha256": patch_hash(repair, relative),
            "build_exit": None,
            "test_exit": None,
            "classification": None,
            "outcome": "",
        }
        record["attempts"].append(attempt)

        if build_cmd:
            build_exit, output = run_shell(build_cmd, workspace, timeout)
            attempt["build_exit"] = build_exit
            if build_exit != 0:
                attempt["classification"] = classify(output, "<build>")
                attempt["outcome"] = "build-failed"
                protected_changed = verify_protected(workspace, snapshot,
                                                     protected_patterns)
                if protected_changed:
                    record["protected_files_unchanged"] = False
                    return finish(1, "refused-protected-change",
                                  "protected files changed: %s"
                                  % ", ".join(protected_changed))
                if attempt["classification"]["result"] != "diagnosed":
                    return finish(1, "unclassified-failure",
                                  "build failure after %s was not classified" % repair_id)
                continue

        test_exit, output = run_shell(test_cmd, workspace, timeout)
        attempt["test_exit"] = test_exit
        protected_changed = verify_protected(workspace, snapshot, protected_patterns)
        if protected_changed:
            record["protected_files_unchanged"] = False
            return finish(1, "refused-protected-change",
                          "protected files changed: %s" % ", ".join(protected_changed))
        if test_exit == 0:
            attempt["outcome"] = "passed"
            return finish(0, "resolved",
                          "%s fixed category %s; build and test pass"
                          % (repair_id, category))
        attempt["classification"] = classify(output, "<test>")
        attempt["outcome"] = "test-failed"
        if attempt["classification"]["result"] != "diagnosed":
            return finish(1, "unclassified-failure",
                          "test failure after %s was not classified" % repair_id)

    if applied >= max_attempts:
        return finish(1, "attempt-limit-reached",
                      "applied %d repair(s); the limit is %d" % (applied, max_attempts))
    return finish(1, "no-more-repairs",
                  "plan has no repair left after %d attempt(s)" % applied)


# ---- self-test ------------------------------------------------------------
def selftest():
    checks = []

    def check(got, want, why):
        checks.append((got, want, why))

    base = os.path.join(ROOT, ".validation", "repair-loop-selftest")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base)
    py = '"%s"' % sys.executable.replace('"', '')
    build_cmd = py + " build.py"
    test_cmd = py + " test.py"

    def fixture(name, source="def row_bytes(width):\n    return width\n"):
        workspace = os.path.join(base, name)
        os.makedirs(os.path.join(workspace, "src"))
        os.makedirs(os.path.join(workspace, "tests"))
        os.makedirs(os.path.join(workspace, "test"))
        with open(os.path.join(workspace, "src", "effect.py"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write(source)
        with open(os.path.join(workspace, "tests", "thresholds.json"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write('{"max_mae": 0.001}\n')
        with open(os.path.join(workspace, "test", "test_effect.py"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write("# regression test kept by every repair\n")
        with open(os.path.join(workspace, "failure.log"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write("rowBytes 64 expected 256: stride wrong\n")
        with open(os.path.join(workspace, "build.py"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write("import pathlib\n"
                         "source = pathlib.Path('src/effect.py').read_text("
                         "encoding='utf-8')\n"
                         "compile(source, 'src/effect.py', 'exec')\n"
                         "print('BUILD OK')\n")
        with open(os.path.join(workspace, "test.py"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write("import pathlib\n"
                         "ns = {}\n"
                         "exec(pathlib.Path('src/effect.py').read_text("
                         "encoding='utf-8'), ns)\n"
                         "got = ns['row_bytes'](64)\n"
                         "if got != 256:\n"
                         "    print(f'rowBytes {got} expected 256: stride wrong')\n"
                         "    raise SystemExit(1)\n"
                         "print('contract_test: 1 check, 0 failed')\n"
                         "print('all checks passed')\n")
        return workspace

    fix = {
        "repairs": [{
            "id": "fix-stride", "kind": "edit", "file": "src/effect.py",
            "find": "return width\n", "replace": "return width * 4\n",
            "cost": "cheap", "description": "four bytes per pixel",
        }]
    }

    try:
        # 1. Classify, narrow patch, rebuild, retest, resolved with patch hash.
        workspace = fixture("resolve")
        code, record = run_loop(workspace, fix, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"),
                                record_path=os.path.join(workspace, "record.json"))
        check(record["initial"]["classification"]["primary"]["category"],
              "pitch-stride", "the seeded rowBytes/stride failure is classified before any edit")
        check(code, 0, "a clean narrow repair resolves the failure")
        check(record["stop_reason"], "resolved", "the stop reason is resolved")
        check(len(record["attempts"]), 1, "one attempt was made")
        attempt = record["attempts"][0]
        check(len(attempt["patch_sha256"]), 64, "the applied patch has a SHA-256 record")
        check((attempt["build_exit"], attempt["test_exit"]), (0, 0),
              "the loop rebuilt and retested after the patch")
        check(record["protected_files_unchanged"], True,
              "protected tests and thresholds did not change")
        check("width * 4" in open(os.path.join(workspace, "src", "effect.py"),
                                  encoding="utf-8").read(), True,
              "the patched source has the corrected stride")
        check(os.path.isfile(os.path.join(workspace, "record.json")), True,
              "the run record was written")

        # 2. Limit: two wrong repairs, then stop after max_attempts.
        workspace = fixture("limit")
        wrong = {"repairs": [
            {"id": "wrong-2", "file": "src/effect.py", "find": "return width\n",
             "replace": "return width * 2\n", "cost": "cheap"},
            {"id": "wrong-3", "file": "src/effect.py", "find": "return width * 2\n",
             "replace": "return width * 3\n", "cost": "cheap"},
            {"id": "never-tried", "file": "src/effect.py",
             "find": "return width * 3\n", "replace": "return width * 4\n",
             "cost": "cheap"},
        ]}
        code, record = run_loop(workspace, wrong, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"),
                                max_attempts=2)
        check((code, record["stop_reason"]), (1, "attempt-limit-reached"),
              "the loop stops after the attempt limit instead of continuing")
        check(len(record["attempts"]), 2, "exactly max_attempts repairs were applied")
        hashes = {item["patch_sha256"] for item in record["attempts"]}
        check(len(hashes), 2, "each attempted patch is recorded with its own hash")
        check(all(item["test_exit"] == 1 for item in record["attempts"]), True,
              "each wrong repair was rebuilt and retested")
        check(record["attempts"][1]["classification"]["primary"]["category"],
              "pitch-stride", "the remaining failure is classified again after attempt 2")
        check("never-tried" not in [item["repair_id"] for item in record["attempts"]],
              True, "a repair past the limit is not applied")

        # 3. Threshold edit refused and the file is untouched.
        workspace = fixture("threshold")
        weaken = {"repairs": [{
            "id": "loosen-threshold", "file": "tests/thresholds.json",
            "find": "0.001", "replace": "0.5", "cost": "cheap",
        }]}
        code, record = run_loop(workspace, weaken, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"))
        check((code, record["stop_reason"]), (1, "refused-protected-file"),
              "a threshold edit is refused by name")
        check(len(record["attempts"]), 0, "no attempt is counted for a refused edit")
        threshold_text = open(os.path.join(workspace, "tests", "thresholds.json"),
                              encoding="utf-8").read()
        check('"max_mae": 0.001' in threshold_text, True,
              "the threshold file is unchanged after refusal")

        # 4. Test deletion refused and the test still exists.
        workspace = fixture("delete-test")
        removal = {"repairs": [{
            "id": "delete-test", "kind": "delete", "file": "test/test_effect.py",
            "cost": "destructive",
        }]}
        code, record = run_loop(workspace, removal, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"))
        check((code, record["stop_reason"]), (1, "refused-protected-file"),
              "deleting a regression test is refused")
        check(os.path.isfile(os.path.join(workspace, "test", "test_effect.py")), True,
              "the regression test still exists after refusal")

        # 5. Expensive action needs approval, then runs with approval.
        workspace = fixture("approval")
        expensive = {"repairs": [{
            "id": "expensive-fix", "file": "src/effect.py",
            "find": "return width\n", "replace": "return width * 4\n",
            "cost": "expensive",
        }]}
        code, record = run_loop(workspace, expensive, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"))
        check((code, record["stop_reason"]), (1, "approval-required"),
              "an expensive repair is refused without explicit approval")
        check("width * 4" not in open(os.path.join(workspace, "src", "effect.py"),
                                      encoding="utf-8").read(), True,
              "the source is untouched when approval is missing")
        code, record = run_loop(workspace, expensive, build_cmd, test_cmd,
                                failure_log=os.path.join(workspace, "failure.log"),
                                approve=True)
        check((code, record["stop_reason"]), (0, "resolved"),
              "the same repair runs after approval is given")

        # 6. Unknown failure stops before any edit.
        workspace = fixture("unknown")
        code, record = run_loop(workspace, fix, build_cmd, test_cmd,
                                failure_text="all checks passed\n")
        check((code, record["stop_reason"]), (1, "unclassified-failure"),
              "an unclassified failure stops before any edit")
        check(len(record["attempts"]), 0, "no attempt is made for an unknown failure")
        check("width * 4" not in open(os.path.join(workspace, "src", "effect.py"),
                                      encoding="utf-8").read(), True,
              "the source is untouched after an unclassified failure")

        # 7. Symlink escape: a link inside the workspace must not edit a file outside it.
        workspace = fixture("symlink")
        outside = os.path.join(base, "symlink-outside.py")
        with open(outside, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("def row_bytes(width):\n    return width\n")
        link_path = os.path.join(workspace, "src", "linked.py")
        try:
            os.symlink(outside, link_path)
            linked = True
        except (OSError, NotImplementedError) as error:
            linked = False
            print("  skip symlink escape check: cannot create symlink here (%s)" % error)
        if linked:
            escape = {"repairs": [{
                "id": "escape-symlink", "file": "src/linked.py",
                "find": "return width\n", "replace": "return width * 4\n",
                "cost": "cheap",
            }]}
            code, record = run_loop(workspace, escape, build_cmd, test_cmd,
                                    failure_log=os.path.join(workspace, "failure.log"))
            check(code, 1, "a symlink inside the workspace that points outside is refused")
            check(record["stop_reason"], "refused-protected-file",
                  "the symlink escape is refused before any edit")
            check("width * 4" not in open(outside, encoding="utf-8").read(), True,
                  "the outside target is unchanged after the refused symlink edit")
    finally:
        shutil.rmtree(base, ignore_errors=True)

    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
        if got != want:
            print("        got %r, wanted %r" % (got, want))
    print("repair-loop: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", help="working directory inside the project root")
    parser.add_argument("--plan", help="JSON file with the ordered repairs")
    parser.add_argument("--failure-log", help="captured failing build or test log")
    parser.add_argument("--failure-text", help="failing text instead of a log file")
    parser.add_argument("--build-cmd", default="", help="build command (optional)")
    parser.add_argument("--test-cmd", help="test command that must pass after repair")
    parser.add_argument("--max-attempts", type=int, default=3,
                        help="maximum repairs to apply (default 3)")
    parser.add_argument("--timeout-seconds", type=float,
                        default=float(os.environ.get("REPAIR_TIMEOUT_SECONDS", "300")),
                        help="per-command timeout in seconds")
    parser.add_argument("--approve", action="store_true",
                        help="approve expensive and destructive repairs in this plan")
    parser.add_argument("--protected", action="append", default=[],
                        help="extra protected glob pattern (repeatable)")
    parser.add_argument("--record", help="write the run record JSON here")
    parser.add_argument("--json", action="store_true", help="print the run record as JSON")
    parser.add_argument("--selftest", action="store_true", help="run the loop self-test")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.workspace or not args.plan or not args.test_cmd:
        parser.error("pass --workspace, --plan and --test-cmd (or --selftest)")
    plan_path = os.path.realpath(args.plan)
    if not inside_root(plan_path):
        print("repair-loop: plan must stay inside the project root", file=sys.stderr)
        return 2
    try:
        with open(plan_path, encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError) as error:
        print("repair-loop: cannot read plan: %s" % error, file=sys.stderr)
        return 2
    code, record = run_loop(
        args.workspace, plan, args.build_cmd, args.test_cmd,
        failure_log=args.failure_log, failure_text=args.failure_text,
        max_attempts=args.max_attempts, timeout=args.timeout_seconds,
        approve=args.approve, record_path=args.record,
        protected_patterns=args.protected)
    if args.json:
        print(json.dumps(record, indent=2))
    else:
        initial = record["initial"]["classification"] if record.get("initial") else None
        if initial and initial.get("primary"):
            print("repair-loop: initial %s" % initial["primary"]["category"])
        for attempt in record["attempts"]:
            print("repair-loop: attempt %d %s patch %s build %s test %s outcome %s"
                  % (attempt["attempt"], attempt["repair_id"],
                     attempt["patch_sha256"][:12], attempt["build_exit"],
                     attempt["test_exit"], attempt["outcome"]))
        print("repair-loop: stopped with %s%s"
              % (record["stop_reason"],
                 ": " + record["stop_detail"] if record["stop_detail"] else ""))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
