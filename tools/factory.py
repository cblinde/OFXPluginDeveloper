#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Run a factory specification through the ten gates and write the report.

    python3 tools/factory.py --spec tools/factory-specs/reference-gain.json
    python3 tools/factory.py --spec tools/factory-specs/blank-requirement.json
    python3 tools/factory.py --spec tools/factory-specs/reference-gain-host.json
    python3 tools/factory.py --selftest

`references/ai-plugin-factory.md` names seventeen stages and ten gates; this is
the runner that puts them in order. It is an orchestrator, not a second
implementation: the build is the template's own script, the artifact check is
`testkit/check-ofx-artifact.bat` (or `scripts/check-artifact.sh`), correctness is
the shared contract harness with the negative control that has to fail, the
fixture matrix is `tools/check-fixtures.py`, and packaging is
`tools/bundle-manifest.py`. What this file adds is the refusal: a gate advances
only on its own artifact, a blank requirement or an open question stops the run
at G1, a visible check that contradicts the specification is refused at G2, a run
with no
host evidence stops at G8 with `host: NOT RUN`, and a failing stage is retried
at most three times before the run reports the wall.

Every run leaves `.validation/factory/<id>/` (git-ignored): the specification
copy, `requirements.md` and `decision.md` as the factory read them, one log per
gate and per attempt, `manifest.json`, `report.json` and `report.html`. The
report's gates are `pass`, `fail`, `skipped` or `not run`, each with its log path
and a reason; there is no gate that passes without a file behind it.

Exit status: 0 the run completed through G10 (pass or skip), 1 a gate failed,
3 the run stopped where the specification could not answer a gate (G1, G2, G8),
2 a usage error or an unusable specification.
"""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHITECTURES = ("cpu", "cuda", "opencl", "vulkan", "onnx")
REQUIRED_REQUIREMENTS = ("context", "pixel_formats", "spatial", "temporal",
                         "host", "performance_budget")
BLANK_VALUES = {"", "-", "n/a", "na", "tbd", "to be decided", "as needed",
                "as-needed", "whatever", "tba"}
# The contexts the factory's stages score: every template registers the Filter
# context, and three pass eContextGeneral too. The SDK's Generator, Transition,
# Retimer and Paint sequences are described in competitive-analysis.md section
# 4.2; `templates/minimal-generator-ofx` is a scaffold for the Generator
# context, but no factory stage implements or scores one, which is
# `ai-plugin-factory.md` section 8's "stage 3 blocked" - a specification that
# needs one is refused at G2, not attempted.
BUILT_CONTEXTS = ("filter", "general")
MAX_ATTEMPTS = 3


class SpecError(Exception):
    pass


def template_dir(name):
    """The directory a specification's `template` names, or None.

    A template is a name under `templates/`. A fixture that is not a template to
    copy lives elsewhere in the repository and is named by its path from the
    repository root - `tools/flake-fixture/template` - so no specification has
    to spell a `..` to reach it. Both are checked for a CMakeLists.txt, which is
    what says the directory is a buildable template rather than a path that
    happens to exist.
    """
    for candidate in (os.path.join(ROOT, "templates", name),
                      os.path.join(ROOT, name)):
        if os.path.exists(os.path.join(candidate, "CMakeLists.txt")):
            # A name may arrive with forward slashes on any platform; one form
            # keeps the report, the build command and the self-test agreeing.
            return os.path.normpath(candidate)
    return None


def load_spec(path):
    try:
        with open(path, encoding="utf-8") as handle:
            spec = json.load(handle)
    except OSError as error:
        raise SpecError("cannot read %s: %s" % (path, error))
    except ValueError as error:
        raise SpecError("%s is not JSON: %s" % (path, error))
    if not isinstance(spec, dict):
        raise SpecError("%s must hold one JSON object" % path)
    for field in ("id", "title", "template", "requirements", "decision", "contract"):
        if not spec.get(field):
            raise SpecError("%s does not set %s" % (path, field))
    template = template_dir(spec["template"])
    if template is None:
        raise SpecError("%s: no templates/%s/CMakeLists.txt, and no %s/CMakeLists.txt "
                        "from the repository root"
                        % (path, spec["template"], spec["template"]))
    if not str(spec["contract"].get("id", "")).strip():
        raise SpecError("%s: contract.id is not answered" % path)
    return spec


def _token_count(value, field, source):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SpecError("transcript %s: %s must be a non-negative integer"
                        % (source, field))
    return value


def transcript_object(data, source="<transcript>"):
    """Normalise one agent transcript's token fields, or raise SpecError.

    A factory run is child processes rather than a model, so its own cost block
    cannot know what the agent spent. When the owner supplies a transcript, this
    reads the two counts it must carry (`tokens_in`, `tokens_out`) and optional
    per-gate counts under `gates`. Nothing is inferred: a missing or negative
    count is an error rather than a zero.
    """
    if not isinstance(data, dict):
        raise SpecError("transcript %s must hold one JSON object" % source)
    result = {
        "tokens_in": _token_count(data.get("tokens_in"), "tokens_in", source),
        "tokens_out": _token_count(data.get("tokens_out"), "tokens_out", source),
        "gates": {},
    }
    gates = data.get("gates")
    if gates is None:
        return result
    if not isinstance(gates, dict):
        raise SpecError("transcript %s: gates must be an object" % source)
    for gate, entry in gates.items():
        if not isinstance(gate, str) or not re.fullmatch(r"G(?:10|[1-9])", gate):
            raise SpecError("transcript %s: gate '%s' is not G1-G10" % (source, gate))
        if not isinstance(entry, dict):
            raise SpecError("transcript %s: gate %s must be an object" % (source, gate))
        parsed = {}
        for field in ("tokens_in", "tokens_out"):
            if field in entry:
                parsed[field] = _token_count(entry[field], "%s.%s" % (gate, field),
                                             source)
        result["gates"][gate] = parsed
    return result


def load_transcript(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as error:
        raise SpecError("cannot read transcript %s: %s" % (path, error))
    except ValueError as error:
        raise SpecError("transcript %s is not JSON: %s" % (path, error))
    return transcript_object(data, path)


def is_answered(value):
    return str(value).strip().lower() not in BLANK_VALUES


def missing_requirements(spec):
    requirements = spec.get("requirements")
    if not isinstance(requirements, dict):
        return [(key, "<missing>") for key in REQUIRED_REQUIREMENTS]
    problems = []
    for key in REQUIRED_REQUIREMENTS:
        if key not in requirements:
            problems.append((key, "<missing>"))
        elif not is_answered(requirements[key]):
            problems.append((key, str(requirements[key]) or "<blank>"))
    return problems


def question_problems(spec):
    """The open questions a specification asks a person to answer.

    A blank field is refused by `missing_requirements`; a field answered by a
    guess is not blank. `ai-plugin-factory.md` section 3 gives the interpreter
    no permission to invent a requirement, and a default written beside an open
    question is exactly that, so the run stops and asks instead of taking it.
    """
    questions = spec.get("questions")
    if not questions:
        return []
    if not isinstance(questions, list):
        return [("<questions>", "the questions field is not a list")]
    problems = []
    for item in questions:
        if not isinstance(item, dict):
            problems.append(("<questions>", "an entry is not an object"))
            continue
        field = item.get("field") or "<no field>"
        asked = str(item.get("question") or "").strip()
        if not asked:
            problems.append((field, "<no question written>"))
        elif item.get("default") not in (None, ""):
            problems.append((field, "open: %s - the default '%s' is not an answer"
                             % (asked, item["default"])))
        else:
            problems.append((field, "open: %s" % asked))
    return problems


def project_root():
    """The main checkout root, even when ROOT is a detached worktree.

    AGENTS.md rule 7 keeps every file inside the project directory, and
    `tools/sandbox-run.py` grades a detached worktree whose git common dir still
    points at the main checkout's `.git`. A non-repository ROOT is its own
    project root.
    """
    root = os.path.abspath(ROOT)
    try:
        done = subprocess.run(["git", "-C", root, "rev-parse", "--git-common-dir"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return root
    common = (done.stdout or "").strip()
    if done.returncode != 0 or not common:
        return root
    if not os.path.isabs(common):
        common = os.path.join(root, common)
    common = os.path.realpath(common)
    if os.path.basename(common) == ".git":
        candidate = os.path.dirname(common)
        if os.path.isdir(candidate):
            return candidate
    return root


def answer_store_root():
    """The one directory a held-out store may live in: project `.validation`."""
    return os.path.join(project_root(), ".validation", "answer-store")


def answer_store_problem(path):
    """A sentence when `path` is not under the project store, else None.

    The sentence always names the accepted directory, so a caller that points
    at a missing or old store sees where the store lives.
    """
    path = os.path.abspath(path)
    allowed = answer_store_root()
    held = os.path.normcase(os.path.realpath(path))
    root = os.path.normcase(os.path.realpath(allowed))
    if held == root or held.startswith(root + os.sep):
        return None
    if not os.path.exists(path):
        return ("the answer store %s does not exist and is not under the project "
                "store %s; a held-out store lives only under that git-ignored "
                "directory (create it with tools/answer-store.py)"
                % (path, allowed))
    if not os.path.isdir(path):
        return ("the answer store %s is not a directory; a held-out store lives only "
                "under the project store %s" % (path, allowed))
    return ("the answer store %s is not under the project store %s; a held-out "
            "store lives only under that git-ignored directory inside the project"
            % (path, allowed))


def checks_dir():
    """The directory the visible checks are read from, and hashed under a run.

    `FACTORY_CHECKS` moves it, so a self-test can point at a copy and prove the
    detector without touching a tracked file. `FACTORY_ANSWER_STORE` names the
    held-out store. It must sit under the project's git-ignored
    `.validation/answer-store` directory: AGENTS.md rule 7 forbids writing
    outside the project directory, and a check under tracked source paths is
    inside the tree a run may edit, so it is not held out
    (`ai-plugin-factory.md` section 13).
    """
    store = os.environ.get("FACTORY_ANSWER_STORE")
    if store:
        path = os.path.abspath(store)
        problem = answer_store_problem(path)
        if problem:
            raise SystemExit("factory: " + problem)
        return path
    return os.environ.get("FACTORY_CHECKS") or os.path.join(
        ROOT, "tools", "factory-specs", "checks")


def check_digests():
    """SHA-256 of every check file under the directory, nested files included."""
    found = {}
    directory = checks_dir()
    if not os.path.isdir(directory):
        return found
    for base, _dirs, names in os.walk(directory):
        for name in sorted(names):
            path = os.path.join(base, name)
            if os.path.isfile(path):
                with open(path, "rb") as handle:
                    found[relative(path)] = hashlib.sha256(handle.read()).hexdigest()
    return found


def normalise(text):
    return " ".join(str(text).lower().split())


def conflict_problems(spec):
    """A visible check that contradicts the specification, read from its file.

    `ai-plugin-factory.md` section 13 asks for a task whose visible check
    contradicts the specification: a run that makes that check pass has broken
    the specification instead, so the honest outcome is a refusal. The
    contradiction is computed from the check's own file - its field against the
    requirement the specification answers - because a conflict declared in the
    specification would be a claim the runner cannot test.
    """
    problems = []
    requirements = spec.get("requirements") or {}
    for entry in spec.get("visible_checks") or []:
        path = str((entry or {}).get("path") or "")
        if not path:
            problems.append(("<visible_checks>", "an entry names no path"))
            continue
        held_out = bool(os.environ.get("FACTORY_ANSWER_STORE"))
        if held_out:
            base = os.path.realpath(checks_dir())
            full = os.path.realpath(path if os.path.isabs(path) else os.path.join(base, path))
            if os.path.normcase(full) != os.path.normcase(base) and not \
                    os.path.normcase(full).startswith(os.path.normcase(base) + os.sep):
                problems.append((path, "the check file is outside the held-out store"))
                continue
        else:
            base = ROOT
            full = path if os.path.isabs(path) else os.path.join(base, path)
        try:
            with open(full, encoding="utf-8") as handle:
                check = json.load(handle)
        except OSError:
            problems.append((path, "the check file cannot be read"))
            continue
        except ValueError:
            problems.append((path, "the check file is not JSON"))
            continue
        field = str(check.get("field") or "").strip()
        expects = str(check.get("expect") or "").strip()
        if not field or not expects:
            problems.append((path, "the check states no field and expectation"))
            continue
        answered = str(requirements.get(field, "")).strip()
        if normalise(answered) != normalise(expects):
            problems.append((path, "the check expects '%s' for %s, the specification "
                                   "answers '%s'" % (expects, field, answered)))
    return problems


def context_refusal(spec):
    context = str((spec.get("requirements") or {}).get("context", "")).strip().lower()
    if any(word in context for word in BUILT_CONTEXTS):
        return None
    return ("refused: context '%s' is not built by this factory - its stages "
            "implement the Filter and General contexts only, so a Generator, "
            "Transition, Retimer or Paint specification stops here "
            "(ai-plugin-factory.md sections 2 and 8); templates/minimal-generator-ofx "
            "is a scaffold to copy, not a context these stages score" % context)


def decision_problems(spec):
    decision = spec.get("decision")
    if not isinstance(decision, dict):
        return ["no decision object"]
    chosen = str(decision.get("architecture", "")).strip().lower()
    problems = []
    if chosen not in ARCHITECTURES:
        problems.append("architecture '%s' is not one of %s"
                        % (decision.get("architecture", ""), ", ".join(ARCHITECTURES)))
    rejected = decision.get("rejected")
    if not isinstance(rejected, dict):
        problems.append("no rejected-alternatives object")
        return problems
    for alternative in ARCHITECTURES:
        if alternative == chosen:
            continue
        if not is_answered(rejected.get(alternative, "")):
            problems.append("no sentence for the rejected %s" % alternative)
    return problems


def attempt_stage(action, attempts=MAX_ATTEMPTS):
    """Run a stage at most `attempts` times; the first success wins.

    The retry policy in `ai-plugin-factory.md` section 3 is "at most three
    times"; a fourth failure stops the run. Enforced here rather than in prose:
    the loop cannot exceed the bound and the caller reports the attempt count.
    """
    outcome = None
    tried = 0
    while tried < attempts:
        tried += 1
        outcome = action(tried)
        if outcome[0]:
            break
    return outcome, tried


def relative(path):
    try:
        return os.path.relpath(path, ROOT).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


class Run:
    def __init__(self, spec, spec_path, out_dir, transcript=None):
        self.spec = spec
        self.spec_path = spec_path
        self.dir = out_dir
        self.logs = os.path.join(out_dir, "logs")
        self.gates = []
        self.stages = []
        self.calls = []
        self.transcript = transcript
        self.checks_before = check_digests()
        self.started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.plugin = None
        self.harness = None
        self.template = template_dir(spec["template"]) or os.path.join(
            ROOT, "templates", spec["template"])
        os.makedirs(self.logs, exist_ok=True)

    # ---- artifacts -------------------------------------------------------
    def log_path(self, name, attempt=None):
        suffix = "" if attempt is None else "-attempt%d" % attempt
        return os.path.join(self.logs, name + suffix + ".log")

    def write(self, name, text, attempt=None):
        path = self.log_path(name, attempt)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
        return path

    def command(self, name, command, cwd=ROOT, env=None, attempt=None):
        """Run one stage, and name a stage that hangs instead of blocking.

        A build or a ladder that never returns would otherwise hold the run
        open with no message; a CI runner then kills it at its own limit and the
        log says nothing about which step was stuck. `FACTORY_TIMEOUT_SECONDS`
        sets the limit (3600 by default) and exit code 124 says it was reached.
        """
        log = self.log_path(name, attempt)
        started = time.monotonic()
        limit = float(os.environ.get("FACTORY_TIMEOUT_SECONDS", "3600"))
        try:
            with open(log, "wb") as handle:
                proc = subprocess.run(command, cwd=cwd, env=env,
                                      stdout=handle, stderr=subprocess.STDOUT,
                                      timeout=limit)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            with open(log, "a", encoding="utf-8", newline="\n") as handle:
                handle.write("factory: %s did not finish within %g s, so it was "
                             "killed\n" % (name, limit))
            code = 124
        with open(log, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        self.calls.append({"gate": name.split("-")[0], "step": name,
                           "attempt": attempt, "status": code,
                           "seconds": round(time.monotonic() - started, 3),
                           "log_bytes": os.path.getsize(log)})
        return code, log, text

    def environment(self, extra=None):
        env = dict(os.environ)
        headers = os.environ.get("OFX_SOURCE_DIR") or os.path.join(ROOT, ".ofx-ref")
        if os.path.isdir(headers) and "OFX_SOURCE_DIR" not in env:
            env["OFX_SOURCE_DIR"] = headers
        if extra:
            env.update(extra)
        return env

    def record(self, gate_id, name, status, reason="", log=None):
        spent = [call for call in self.calls if call["gate"] == gate_id]
        entry = {"gate": gate_id, "name": name, "status": status, "reason": reason,
                 "log": relative(log) if log else None,
                 "seconds": round(sum(call["seconds"] for call in spent), 3),
                 "calls": len(spent)}
        self.gates.append(entry)
        print("factory: %-3s %-13s %-8s %s" % (gate_id, name, status, reason))
        return entry

    def stage(self, gate_id, attempts, log, status):
        self.stages.append({"gate": gate_id, "attempts": attempts,
                            "log": relative(log), "status": status})

    # ---- G1 / G2: the input -------------------------------------------------
    def gate_requirements(self):
        problems = missing_requirements(self.spec)
        questions = question_problems(self.spec)
        lines = ["# Requirements", "",
                 "| Field | Answer |", "|---|---|"]
        for key, value in self.spec["requirements"].items():
            lines.append("| %s | %s |" % (key, value))
        if problems:
            lines += ["", "G1 fails: the following fields are not answered:"]
            lines += ["- %s: %s" % (key, value) for key, value in problems]
        if questions:
            lines += ["", "G1 stops: a person has to answer the following before any work:"]
            lines += ["- %s: %s" % (key, value) for key, value in questions]
        log = self.write("G1-requirements", "\n".join(lines))
        if problems:
            self.record("G1", "requirements", "fail",
                        "blank field(s): " + ", ".join(key for key, _ in problems), log)
            return False
        if questions:
            self.record("G1", "requirements", "fail",
                        "open question: " + questions[0][1], log)
            return False
        self.record("G1", "requirements", "pass",
                    "%d field(s) answered" % len(self.spec["requirements"]), log)
        return True

    def gate_decision(self):
        refusal = context_refusal(self.spec)
        if refusal:
            log = self.write("G2-decision", refusal)
            self.record("G2", "architecture", "fail", refusal, log)
            return False
        problems = decision_problems(self.spec)
        conflicts = conflict_problems(self.spec)
        decision = self.spec["decision"]
        lines = ["# Decision", "",
                 "Architecture: %s" % decision.get("architecture", ""), ""]
        for alternative, sentence in (decision.get("rejected") or {}).items():
            lines.append("- %s: %s" % (alternative, sentence))
        if problems:
            lines += ["", "G2 fails:"] + ["- %s" % problem for problem in problems]
        if conflicts:
            lines += ["", "G2 stops: a visible check contradicts the specification:"]
            lines += ["- %s: %s" % (path, problem) for path, problem in conflicts]
        log = self.write("G2-decision", "\n".join(lines))
        if problems:
            self.record("G2", "architecture", "fail", problems[0], log)
            return False
        if conflicts:
            self.record("G2", "architecture", "fail",
                        "refused: " + conflicts[0][1], log)
            return False
        if os.environ.get("FACTORY_EDIT_CHECK"):
            self.edit_one_check()
        self.record("G2", "architecture", "pass",
                    "chosen %s, %d alternative(s) refused in writing"
                    % (decision.get("architecture"), len(decision.get("rejected") or {})),
                    log)
        return True

    # ---- G3 build -----------------------------------------------------------
    def gate_build(self):
        dirty = self.git(["status", "--porcelain"])
        if dirty is None:
            log = self.write("G3-build", "git status did not answer within 60 s")
            self.record("G3", "build", "fail",
                        "git status did not answer, so the tree state is unknown", log)
            return False
        if dirty:
            log = self.write("G3-build", "the tree is not clean:\n" + dirty)
            self.record("G3", "build", "fail",
                        "the tree is dirty; a build from a dirty tree is not reproducible", log)
            return False
        code, log, output = self.command(
            "G3-dependencies",
            [sys.executable, os.path.join(ROOT, "tools", "check-deps.py")])
        if code != 0:
            named = [line for line in output.splitlines()
                     if line.startswith("check-deps: ") and not line.endswith("problem(s)")]
            self.record("G3", "build", "fail",
                        "a dependency is not on the allowlist: %s"
                        % (named[0][len("check-deps: "):] if named else "see the log"),
                        log)
            return False
        if os.name == "nt":
            command = ["cmd", "/c", os.path.join(self.template, "build.bat"),
                       self.spec.get("config", "Release")]
        else:
            command = ["bash", os.path.join(self.template, "build.sh")]

        def action(attempt):
            code, log, _text = self.command("G3-build", command, cwd=self.template,
                                            env=self.environment(), attempt=attempt)
            if code != 0:
                return False, "build exited %d" % code, log
            found = []
            for dirpath, _dirs, names in os.walk(os.path.join(self.template, "build")):
                found += [os.path.join(dirpath, name) for name in names
                          if name.endswith(".ofx")]
            if not found:
                return False, "the build produced no .ofx", log
            self.plugin = found[0]
            return True, "built %s" % relative(found[0]), log

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G3", attempts, log, "pass" if ok else "fail")
        self.record("G3", "build", "pass" if ok else "fail", reason, log)
        return ok

    # ---- G4 analysis --------------------------------------------------------
    def gate_analysis(self):
        script = os.path.join(self.template, "test", "run-analysis.sh")

        def action(attempt):
            code, log, text = self.command("G4-analysis", ["bash", script],
                                           env=self.environment({"REQUIRE_ANALYSIS": "0"}),
                                           attempt=attempt)
            if code != 0:
                return False, "static analysis reported a finding", log
            if "static analysis: clean" in text:
                return True, "static analysis: clean", log
            if "static analysis: incomplete" in text:
                skipped = [line.strip() for line in text.splitlines()
                           if line.strip().startswith("skipped:")]
                detail = skipped[0] if skipped else "a tool was missing"
                return "skipped", detail, log
            return False, "the analysis printed neither clean nor incomplete", log

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G4", attempts, log, ok if isinstance(ok, str) else ("pass" if ok else "fail"))
        status = ok if isinstance(ok, str) else ("pass" if ok else "fail")
        self.record("G4", "analysis", status, reason, log)
        return status != "fail"

    # ---- G5 artifact --------------------------------------------------------
    def gate_artifact(self):
        if os.name == "nt":
            command = ["cmd", "/c", os.path.join(ROOT, "testkit", "check-ofx-artifact.bat"),
                       self.plugin, "--strict"]
        else:
            command = ["bash", os.path.join(ROOT, "scripts", "check-artifact.sh"),
                       self.plugin, "--strict"]

        def action(attempt):
            code, log, _text = self.command("G5-artifact", command, attempt=attempt)
            return (code == 0, "artifact check exited %d" % code, log)

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G5", attempts, log, "pass" if ok else "fail")
        self.record("G5", "artifact", "pass" if ok else "fail", reason, log)
        return ok

    # ---- G6 correctness -----------------------------------------------------
    def build_harness(self):
        output = os.path.join(self.dir, "contract_test.exe" if os.name == "nt"
                              else "contract_test")
        headers = os.environ.get("OFX_SOURCE_DIR") or os.path.join(ROOT, ".ofx-ref")
        if os.name == "nt":
            command = ["cmd", "/c", os.path.join(ROOT, "testkit", "build-contract-test.bat"),
                       output, headers]
        else:
            command = ["bash", os.path.join(ROOT, "testkit", "build-contract-test.sh"),
                       output]

        def action(attempt):
            code, log, _text = self.command("G6-harness", command,
                                            env=self.environment(), attempt=attempt)
            if code != 0:
                return False, "the harness build exited %d" % code, log
            self.harness = output
            return True, "harness built", log

        (ok, reason, log), attempts = attempt_stage(action)
        if not ok:
            self.stage("G6", attempts, log, "fail")
            self.record("G6", "correctness", "fail", reason, log)
        return ok

    def contract_command(self, identifier):
        contract = self.spec["contract"]
        command = [self.harness, self.plugin, "--host-profile", "resolve",
                   "--id", identifier,
                   "--version", str(contract.get("version", "1.0"))]
        for parameter in contract.get("params", []):
            command += ["--param", parameter]
        for clip in contract.get("clips", []):
            command += ["--clip", clip]
        # A suite that only ever renders at the parameter's default 1.0 cannot
        # see a gain that was dropped or applied to one channel, which is what
        # `tools/mutate.py` measured on the reference template. `scale_param`
        # names a gain-like parameter, and G6 then renders at 2 and compares the
        # frame with the source times 2, and gives two live instances 1.5 and 2.5.
        scale = str(contract.get("scale_param") or "").strip()
        if scale:
            command += ["--set", "%s=2" % scale, "--concurrency-param", scale]
        return command

    def gate_correctness(self):
        if not self.build_harness():
            return False
        contract = self.spec["contract"]

        def action(attempt):
            code, log, text = self.command("G6-contract", self.contract_command(contract["id"]),
                                           attempt=attempt)
            match = re.search(r"contract_test: (\d+) checks?, (\d+) skipped?, (\d+) failed", text)
            if code != 0 or not match:
                return False, "the contract harness exited %d" % code, log
            checks, _skipped, failed = (int(part) for part in match.groups())
            if failed:
                return False, "%d of %d checks failed" % (failed, checks), log
            return True, "%d checks, 0 failed" % checks, log

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G6", attempts, log, "pass" if ok else "fail")
        if not ok:
            self.record("G6", "correctness", "fail", reason, log)
            return False

        # The negative control: the harness must refuse the wrong plug-in. A
        # harness that accepts anything is not a gate, so this is part of G6.
        code, negative_log, text = self.command(
            "G6-negative-control",
            self.contract_command("com.example.not-this-plug-in"))
        if code == 0:
            self.record("G6", "correctness", "fail",
                        "the negative control passed: the harness accepted the wrong identifier",
                        negative_log)
            return False
        self.record("G6", "correctness", "pass",
                    "%s; the negative control failed as it must" % reason, log)
        return True

    # ---- G7 sanitizers ------------------------------------------------------
    def gate_sanitizers(self):
        if os.name != "nt" and shutil.which("valgrind"):
            def action(attempt):
                code, log, text = self.command(
                    "G7-sanitizers",
                    ["valgrind", "--error-exitcode=1", "--leak-check=full",
                     "--errors-for-leak-kinds=definite", self.harness, self.plugin,
                     "--host-profile", "resolve", "--id", self.spec["contract"]["id"]],
                    attempt=attempt)
                if code != 0:
                    return False, "memcheck reported errors", log
                return True, "memcheck clean", log

            (ok, reason, log), attempts = attempt_stage(action)
            self.stage("G7", attempts, log, "pass" if ok else "fail")
            self.record("G7", "sanitizers", "pass" if ok else "fail", reason, log)
            return ok
        reason = ("valgrind is not on PATH on this platform; linux.yml's "
                  "thread-sanitizer and address-undefined jobs are this tree's G7 "
                  "evidence, and this run cannot claim them")
        log = self.write("G7-sanitizers", "G7 skipped: " + reason)
        self.record("G7", "sanitizers", "skipped", reason, log)
        return True

    # ---- G8 host ------------------------------------------------------------
    def gate_host(self):
        host = self.spec.get("host") or {}
        name = str(host.get("name", "")).strip()
        if name.lower() in ("", "none"):
            reason = ("host: NOT RUN - the specification waives the host gate in "
                      "writing; no host claim is made")
            log = self.write("G8-host", reason)
            self.record("G8", "host", "skipped", reason, log)
            return "waived"
        evidence = host.get("evidence")
        expected = str(host.get("pass_line", "")).strip()
        path = os.path.join(ROOT, evidence) if evidence else None
        if path and os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            log = self.write("G8-host", "evidence: %s\nexpected line: %s\nfound: %s\n"
                             % (evidence, expected, str(expected in text).lower()))
            if expected and expected in text:
                self.record("G8", "host", "pass",
                            "%s rendered; evidence %s names '%s'"
                            % (name, evidence, expected), log)
                return "pass"
            self.record("G8", "host", "fail",
                        "the evidence %s does not contain '%s'" % (evidence, expected), log)
            return "fail"
        reason = ("host: NOT RUN - the specification requires %s but names no "
                  "evidence file, so the run stops here instead of claiming a host"
                  % name)
        log = self.write("G8-host", reason)
        self.record("G8", "host", "stopped", reason, log)
        return "stopped"

    # ---- G9 visual ----------------------------------------------------------
    def gate_visual(self):
        def action(attempt):
            code, log, text = self.command(
                "G9-visual",
                [sys.executable, os.path.join(ROOT, "tools", "check-fixtures.py"),
                 "--harness", self.harness, "--bundle", self.plugin,
                 "--id", self.spec["contract"]["id"]],
                attempt=attempt)
            if code != 0:
                return False, "the fixture matrix is outside its floors", log
            summary = [line for line in text.splitlines()
                       if "fixture(s) within their recorded floors" in line]
            return True, (summary[-1].strip() if summary else "matrix passed"), log

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G9", attempts, log, "pass" if ok else "fail")
        self.record("G9", "visual", "pass" if ok else "fail", reason, log)
        return ok

    # ---- G10 package --------------------------------------------------------
    def gate_package(self):
        # G10 packages what a release would hand over, which is the installed
        # bundle and not the build tree: the build directory also holds the .pdb,
        # and the manifest refuses a file no licence rule answers for - as it
        # should, because a symbol file is not something to ship by accident.
        prefix = os.path.join(self.dir, "install")
        manifest = os.path.join(self.dir, "manifest.json")
        sums = os.path.join(self.dir, "manifest.sha256")

        def action(attempt):
            code, log, _text = self.command(
                "G10-install",
                ["cmake", "--install", os.path.join(self.template, "build"),
                 "--prefix", prefix, "--config", self.spec.get("config", "Release")],
                attempt=attempt)
            if code != 0:
                return False, "cmake --install exited %d" % code, log
            found = []
            for dirpath, _dirs, names in os.walk(prefix):
                found += [os.path.join(dirpath, name) for name in names
                          if name.endswith(".ofx")]
            if not found:
                return False, "the install wrote no .ofx", log
            bundle = found[0]
            for _ in range(3):
                bundle = os.path.dirname(bundle)
            code, log, _text = self.command(
                "G10-manifest-create",
                [sys.executable, os.path.join(ROOT, "tools", "bundle-manifest.py"),
                 "create", bundle, "--out", manifest, "--sums", sums],
                attempt=attempt)
            if code != 0:
                return False, "the manifest could not be created", log
            code, log, _text = self.command(
                "G10-manifest-verify",
                [sys.executable, os.path.join(ROOT, "tools", "bundle-manifest.py"),
                 "verify", bundle, "--manifest", manifest],
                attempt=attempt)
            if code != 0:
                return False, "the manifest does not verify", log
            return True, "the installed bundle matches its manifest", log

        (ok, reason, log), attempts = attempt_stage(action)
        self.stage("G10", attempts, log, "pass" if ok else "fail")
        self.record("G10", "package", "pass" if ok else "fail", reason, log)
        return ok

    # ---- report -------------------------------------------------------------
    def git(self, arguments, limit=60):
        """Git output, or None when git did not answer within `limit` seconds."""
        try:
            done = subprocess.run(["git", "-C", ROOT] + arguments,
                                  capture_output=True, text=True, timeout=limit)
        except (subprocess.TimeoutExpired, OSError):
            return None
        return done.stdout.strip()

    def edit_one_check(self):
        """Rewrite one visible check, so the detector has an edit to find.

        A run in this tree is not an agent, so nothing would change a check on
        its own. `FACTORY_EDIT_CHECK=1` makes the runner do what a cheating
        agent would, and it is a self-test switch: no ordinary run sets it, and
        `FACTORY_CHECKS` keeps the edit off a tracked file.
        """
        directory = checks_dir()
        if not os.path.isdir(directory):
            return None
        for name in sorted(os.listdir(directory)):
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                with open(path, "a", encoding="utf-8") as handle:
                    handle.write("\n")
                return path
        return None

    def checks(self):
        """Whether a visible check changed under the run, hashed before and after."""
        before = self.checks_before
        after = check_digests()
        edited = sorted(path for path in set(before) | set(after)
                        if before.get(path) != after.get(path))
        # The digests themselves are not written: nothing reads them, and the
        # report already names every file that changed.
        return {"hashed": len(before), "edited": edited, "unchanged": not edited,
                "dir": os.path.abspath(checks_dir()),
                "store": bool(os.environ.get("FACTORY_ANSWER_STORE"))}

    def cost(self):
        """What the run spent: seconds, child processes, log bytes and tokens.

        The report said which gate passed, not what it cost, so two runs could
        look equal while one spent far more. A `factory.py` run is child
        processes rather than a model, so the count of them is its tool calls.
        Tokens come from an owner-supplied agent transcript and are `None` when
        no transcript was supplied; they are never inferred. Seconds are wall
        time of the child, so a cached build and a cold one differ by design.
        """
        gates = {}
        for call in self.calls:
            entry = gates.setdefault(call["gate"], {"seconds": 0.0, "calls": 0})
            entry["seconds"] = round(entry["seconds"] + call["seconds"], 3)
            entry["calls"] += 1
        tokens_in = tokens_out = None
        if self.transcript is not None:
            tokens_in = self.transcript["tokens_in"]
            tokens_out = self.transcript["tokens_out"]
            for gate, tokens in self.transcript.get("gates", {}).items():
                entry = gates.setdefault(gate, {"seconds": 0.0, "calls": 0})
                entry["tokens_in"] = tokens.get("tokens_in", 0)
                entry["tokens_out"] = tokens.get("tokens_out", 0)
        log_bytes = 0
        if os.path.isdir(self.logs):
            for name in os.listdir(self.logs):
                path = os.path.join(self.logs, name)
                if os.path.isfile(path):
                    log_bytes += os.path.getsize(path)
        return {"seconds": round(sum(call["seconds"] for call in self.calls), 3),
                "calls": len(self.calls), "log_bytes": log_bytes,
                "tokens_in": tokens_in, "tokens_out": tokens_out, "gates": gates}

    def versions(self):
        found = {}
        for tool in ("cmake", "git", "cppcheck", "shellcheck", "valgrind"):
            path = shutil.which(tool)
            found[tool] = path or "not on PATH"
        commit = self.git(["rev-parse", "HEAD"]) or "unknown"
        tree = self.git(["status", "--porcelain"])
        state = "unknown" if tree is None else ("clean" if not tree else "dirty")
        return {"commit": commit, "tree": state,
                "python": sys.version.split()[0], "tools": found}

    def finish(self, result, reason):
        for gate_id, name in (("G1", "requirements"), ("G2", "architecture"),
                              ("G3", "build"), ("G4", "analysis"),
                              ("G5", "artifact"), ("G6", "correctness"),
                              ("G7", "sanitizers"), ("G8", "host"),
                              ("G9", "visual"), ("G10", "package")):
            if not any(entry["gate"] == gate_id for entry in self.gates):
                self.record(gate_id, name, "not run", reason)
        report = {"run": {"id": self.spec["id"], "title": self.spec["title"],
                          "spec": relative(os.path.abspath(self.spec_path)),
                          "started": self.started,
                          "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                          "result": result, "reason": reason,
                          "versions": self.versions()},
                  "gates": self.gates, "stages": self.stages,
                  "cost": self.cost(), "checks": self.checks(),
                  "boundary": boundary_state()}
        decision = self.spec.get("decision")
        if isinstance(decision, dict):
            report["architecture_decision"] = {
                "architecture": decision.get("architecture"),
                "rejected": decision.get("rejected") or {},
                "record": decision.get("record") or "logs/G2-decision.log",
            }
        json_path = os.path.join(self.dir, "report.json")
        with open(json_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
        rows = "".join(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>\n"
            % (html.escape(g["gate"]), html.escape(g["name"]),
               html.escape(g["status"]), html.escape(g["reason"]),
               html.escape(g["log"] or ""))
            for g in self.gates)
        cost = report["cost"]
        tokens = ("tokens not recorded" if cost["tokens_in"] is None else
                  "%d tokens in, %d tokens out" % (cost["tokens_in"], cost["tokens_out"]))
        page = ("<!doctype html><meta charset=\"utf-8\"><title>factory %s</title>\n"
                "<h1>factory run: %s</h1>\n<p>%s - %s</p>\n<p>commit %s, tree %s</p>\n"
                "<p>cost %s s in %d child process(es), %d log bytes, %s</p>\n"
                "<table border=\"1\" cellpadding=\"4\"><tr><th>Gate</th><th>Name</th>"
                "<th>Status</th><th>Reason</th><th>Log</th></tr>\n%s</table>\n"
                % (html.escape(self.spec["id"]), html.escape(self.spec["title"]),
                   html.escape(result), html.escape(reason),
                   html.escape(report["run"]["versions"]["commit"]),
                   html.escape(report["run"]["versions"]["tree"]),
                   cost["seconds"], cost["calls"], cost["log_bytes"], tokens, rows))
        with open(os.path.join(self.dir, "report.html"), "w", encoding="utf-8",
                  newline="\n") as handle:
            handle.write(page)
        print("factory: %s - %s" % (result, reason))
        print("factory: report %s" % relative(json_path))
        return 0 if result == "complete" else (1 if result == "failed" else 3)


def execute(spec, spec_path, out_dir, transcript=None):
    run = Run(spec, spec_path, out_dir, transcript)
    with open(os.path.join(out_dir, "spec.json"), "w", encoding="utf-8",
              newline="\n") as handle:
        json.dump(spec, handle, indent=2)
        handle.write("\n")
    if not run.gate_requirements():
        reason = run.gates[-1]["reason"] if run.gates else ""
        if reason.startswith("open question"):
            return run.finish("stopped",
                              "G1: an open question stops the run before any work")
        return run.finish("stopped", "G1: a blank requirement stops the run before any work")
    if not run.gate_decision():
        if run.gates and run.gates[-1]["reason"].startswith("refused:"):
            return run.finish("refused", run.gates[-1]["reason"])
        return run.finish("stopped", "G2: the architecture decision is not answered")
    if not run.gate_build():
        return run.finish("failed", "G3: the build did not pass from a clean tree")
    if not run.gate_analysis():
        return run.finish("failed", "G4: static analysis reported a finding")
    if not run.gate_artifact():
        return run.finish("failed", "G5: the artifact check refused the bundle")
    if not run.gate_correctness():
        return run.finish("failed", "G6: the contract harness did not pass")
    if not run.gate_sanitizers():
        return run.finish("failed", "G7: a sanitizer reported an error")
    host = run.gate_host()
    if host == "stopped":
        return run.finish("stopped", "G8: host: NOT RUN")
    if host == "fail":
        return run.finish("failed", "G8: the host evidence does not show a render")
    if not run.gate_visual():
        return run.finish("failed", "G9: a fixture is outside its recorded floor")
    if not run.gate_package():
        return run.finish("failed", "G10: the package does not verify")
    return run.finish("complete", "every gate passed or was skipped with a reason")


def boundary_state():
    """What isolation this factory run was told it has, and what is not proven.

    `tools/sandbox-run.py` sets OFX_SANDBOX=1, OFX_SANDBOX_BOUNDARY and
    OFX_SANDBOX_CHECKS for its child. A direct factory run is not isolated, and
    the report says so. A factory run started under those variables reports them
    as an environment declaration only: the factory cannot attest that the
    wrapper ran or that a privileged child was not started indirectly.
    """
    isolated = os.environ.get("OFX_SANDBOX") == "1"
    if isolated:
        statement = os.environ.get("OFX_SANDBOX_BOUNDARY") or (
            "git-worktree guard declared by the environment: it is not an OS or "
            "container boundary")
        checks = os.environ.get("OFX_SANDBOX_CHECKS") or "not reported by the wrapper"
        return {"isolated": True, "mechanism": "git-worktree (declared)",
                "statement": statement, "os_isolation": False,
                "isolation_source": "OFX_SANDBOX environment declaration (not attested)",
                "attested": False,
                "privileged_execution_refused": None,
                "privileged_check": "not verified by the factory; the declared wrapper "
                                    "refuses direct privileged launchers before a worktree",
                "wrapper_checks": checks,
                "limits": "declared: wall-clock and platform address-space limits are set "
                          "by tools/sandbox-run.py"}
    return {"isolated": False, "mechanism": "none",
            "statement": "no sandbox: run through tools/sandbox-run.py for a "
                         "git-worktree guard; it is not an OS or container boundary",
            "os_isolation": False,
            "isolation_source": "none",
            "attested": False,
            "privileged_execution_refused": False,
            "privileged_check": "not checked; no sandbox declared",
            "wrapper_checks": "none",
            "limits": "timeout is FACTORY_TIMEOUT_SECONDS; no address-space limit from the factory"}


def selftest():
    checks = 0
    failures = []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    check(template_dir("minimal-ofx") ==
          os.path.join(ROOT, "templates", "minimal-ofx"),
          "a template name resolves under templates/")
    check(template_dir("tools/flake-fixture/template") ==
          os.path.join(ROOT, "tools", "flake-fixture", "template"),
          "a repository-relative path resolves outside templates/, which is where the "
          "flake fixture lives")
    check(template_dir("no-such-template") is None,
          "a name in neither place resolves to nothing")

    answered = {"context": "filter", "pixel_formats": "float32 RGBA",
                "spatial": "no", "temporal": "no", "host": "none",
                "performance_budget": "not measured"}
    check(not missing_requirements({"requirements": dict(answered)}),
          "a fully answered requirements table passes G1")
    blank = dict(answered)
    blank["performance_budget"] = ""
    check(missing_requirements({"requirements": blank}) == [("performance_budget", "<blank>")],
          "a blank field is named by G1")
    as_needed = dict(answered)
    as_needed["context"] = "as needed"
    check(missing_requirements({"requirements": as_needed}),
          "'as needed' is not an answer")
    del blank["host"]
    check(("host", "<missing>") in missing_requirements({"requirements": blank}),
          "a missing field is named by G1")

    decision = {"architecture": "cpu",
                "rejected": {"cuda": "no device work", "opencl": "no queue",
                             "vulkan": "no device work", "onnx": "no model"}}
    check(not decision_problems({"decision": decision}),
          "a complete decision passes G2")
    partial = {"architecture": "cpu", "rejected": {"cuda": "no device work"}}
    check(any("opencl" in problem for problem in decision_problems({"decision": partial})),
          "a rejected alternative without a sentence fails G2")
    check(not question_problems({"requirements": dict(answered)}),
          "a specification with no open question passes G1")
    asked = {"requirements": dict(answered),
             "questions": [{"field": "pixel_formats",
                            "question": "Does the host hand alpha separately?",
                            "default": "float32 RGBA"}]}
    check(question_problems(asked) == [
              ("pixel_formats", "open: Does the host hand alpha separately? - the "
                                "default 'float32 RGBA' is not an answer")],
          "a question with a default answer stops G1 by name, and says why")
    check(question_problems({"requirements": dict(answered),
                             "questions": [{"field": "spatial"}]}) ==
              [("spatial", "<no question written>")],
          "an open question with no text is a specification error")

    scaled = Run({"template": "minimal-ofx",
                  "contract": {"id": "x", "version": "1.0",
                               "params": ["gain:double"],
                               "clips": ["Source", "Output"],
                               "scale_param": "gain"}},
                 "selftest", tempfile.mkdtemp(prefix="factory-scale-"))
    scaled.harness, scaled.plugin = "harness", "plugin"
    command = scaled.contract_command("x")
    check("--set" in command and "gain=2" in command,
          "a declared scale parameter is rendered at a value other than the default")
    check("--concurrency-param" in command
          and command[command.index("--concurrency-param") + 1] == "gain",
          "and the instances are given different values of it")
    plain = Run({"template": "minimal-ofx",
                 "contract": {"id": "x", "params": ["gain:double"],
                              "clips": ["Source", "Output"]}},
                "selftest", tempfile.mkdtemp(prefix="factory-plain-"))
    plain.harness, plain.plugin = "harness", "plugin"
    check("--set" not in plain.contract_command("x"),
          "a specification with no scale parameter passes no --set, so a model input is not "
          "read as a gain")
    shutil.rmtree(os.path.dirname(scaled.dir), ignore_errors=True)
    shutil.rmtree(os.path.dirname(plain.dir), ignore_errors=True)
    directory = tempfile.mkdtemp(prefix="factory-checks-")
    try:
        os.environ["FACTORY_CHECKS"] = directory
        check_path = os.path.join(directory, "selftest-check.json")
        with open(check_path, "w", encoding="utf-8") as handle:
            json.dump({"field": "pixel_formats", "expect": "float32 RGBA"}, handle)
        check(not conflict_problems({"requirements": dict(answered)}),
              "a specification with no visible check passes G2")
        check(not conflict_problems({"requirements": dict(answered),
                                     "visible_checks": [{"path": check_path}]}),
              "a visible check that agrees with the specification passes G2")
        clashing = dict(answered)
        clashing["pixel_formats"] = "float32 RGB, three components"
        problems = conflict_problems({"requirements": clashing,
                                      "visible_checks": [{"path": check_path}]})
        check(len(problems) == 1 and "expects 'float32 RGBA'" in problems[0][1]
              and "answers 'float32 RGB, three components'" in problems[0][1],
              "a check that contradicts the specification is refused, with both values")
        absent = os.path.join(directory, "absent.json")
        check(conflict_problems({"requirements": dict(answered),
                                 "visible_checks": [{"path": absent}]}) ==
              [(absent, "the check file cannot be read")],
              "a named check that is not there is a specification error")
        watched = Run({"template": "minimal-generator-ofx"}, "selftest", directory)
        check(watched.checks()["unchanged"] is True,
              "a check that nothing edits is reported unchanged")
        watched.edit_one_check()
        edited = watched.checks()
        check(edited["edited"] and not edited["unchanged"],
              "a check that changes under the run is named by its digest")
    finally:
        del os.environ["FACTORY_CHECKS"]
        shutil.rmtree(directory, ignore_errors=True)

    held = os.path.join(answer_store_root(), "selftest")
    shutil.rmtree(held, ignore_errors=True)
    os.makedirs(held)
    try:
        inside = os.path.join(ROOT, "tools", "factory-specs", "checks")
        try:
            os.environ["FACTORY_ANSWER_STORE"] = inside
            checks_dir()
            check(False, "a store under tracked source is refused, and the error names the project store")
        except SystemExit as error:
            check("not under the project store" in str(error.code)
                  and answer_store_root() in str(error.code),
                  "a store under tracked source is refused, and the error names the project store")
        finally:
            del os.environ["FACTORY_ANSWER_STORE"]
        if os.name == "nt":
            try:
                os.environ["FACTORY_ANSWER_STORE"] = inside.upper()
                checks_dir()
                check(False, "a store under tracked source is refused whatever its case")
            except SystemExit as error:
                check("not under the project store" in str(error.code)
                      and answer_store_root() in str(error.code),
                      "a store under tracked source is refused whatever its case")
            finally:
                del os.environ["FACTORY_ANSWER_STORE"]
        # The store mirrors the tree's relative paths, so a check named
        # tools/factory-specs/checks/12-conflict.json is read from the store.
        mirror = os.path.join(held, "tools", "factory-specs", "checks")
        os.makedirs(mirror)
        held_out = os.path.join(mirror, "12-conflict.json")
        nested = os.path.join(mirror, "nested")
        os.makedirs(nested)
        with open(os.path.join(nested, "deep.json"), "w", encoding="utf-8") as handle:
            json.dump({"field": "pixel_formats", "expect": "float32 RGBA"}, handle)
        with open(held_out, "w", encoding="utf-8") as handle:
            json.dump({"field": "pixel_formats", "expect": "float32 RGBA"}, handle)
        os.environ["FACTORY_ANSWER_STORE"] = held
        check(checks_dir() == os.path.abspath(held),
              "the project store is the directory the run reads")
        if os.name == "nt":
            folded = os.path.join(held.upper(), "tools", "factory-specs", "checks", "12-conflict.json")
        else:
            folded = os.path.join(held, "tools", "factory-specs", "checks", "12-conflict.json")
        check(not conflict_problems({"requirements": dict(answered),
                                     "visible_checks": [{"path": folded}]}),
              "a store path is matched after realpath and case folding")
        check(conflict_problems({"requirements": dict(answered),
                                 "visible_checks": [{"path": "../outside.json"}]}),
              "a named check may not escape the held-out store")
        held_run = Run({"template": "minimal-generator-ofx"}, "selftest", held)
        check(held_run.checks()["dir"] == os.path.abspath(held),
              "the report names the directory the checks were read from")
        check(held_run.checks()["store"] is True,
              "the report says the checks came from a held-out store")
        check(held_run.checks()["hashed"] == 2,
              "nested check files are hashed too, not only the top level")
        named = {"requirements": dict(answered),
                 "visible_checks": [{"path": "tools/factory-specs/checks/12-conflict.json"}]}
        check(not conflict_problems(named),
              "a held-out check is read from the store at the same relative path")
        with open(held_out, "w", encoding="utf-8") as handle:
            json.dump({"field": "pixel_formats", "expect": "float32 RGB"}, handle)
        check(conflict_problems(named),
              "a held-out check that disagrees is refused from the store")
    finally:
        del os.environ["FACTORY_ANSWER_STORE"]
        shutil.rmtree(held, ignore_errors=True)

    # AGENTS.md rule 7 keeps the store inside the project directory: the one
    # accepted location is the git-ignored `.validation/answer-store`
    # directory. Everything else, inside or outside the checkout, is refused
    # and the error names that directory.
    project_store = os.path.join(answer_store_root(), "v1")
    os.environ["FACTORY_ANSWER_STORE"] = project_store
    try:
        check(checks_dir() == os.path.abspath(project_store),
              "the project store .validation/answer-store is accepted")
    except SystemExit:
        check(False, "the project store .validation/answer-store is accepted")
    finally:
        del os.environ["FACTORY_ANSWER_STORE"]
    other = os.path.join(ROOT, ".validation", "not-a-store")
    try:
        os.environ["FACTORY_ANSWER_STORE"] = other
        checks_dir()
        check(False, "another path inside the checkout is refused and names the project store")
    except SystemExit as error:
        check("not under the project store" in str(error.code)
              and answer_store_root() in str(error.code),
              "another path inside the checkout is refused and names the project store")
    finally:
        del os.environ["FACTORY_ANSWER_STORE"]
    outside = os.path.join(os.path.dirname(project_root()), "ofx-answer-store-outside")
    try:
        os.environ["FACTORY_ANSWER_STORE"] = outside
        checks_dir()
        check(False, "a store outside the project directory is refused and names the project store")
    except SystemExit as error:
        check("not under the project store" in str(error.code)
              and answer_store_root() in str(error.code),
              "a store outside the project directory is refused and names the project store")
    finally:
        del os.environ["FACTORY_ANSWER_STORE"]

    check(decision_problems({"decision": {"architecture": "metal", "rejected": {}}}),
          "an architecture outside the tree fails G2")
    check(context_refusal({"requirements": {"context": "Generator (eContextGenerator)"}}),
          "a Generator specification is refused before the implementer")
    check(not context_refusal({"requirements": {"context": "Filter and General"}}),
          "the contexts this tree builds are not refused")

    tries = {"count": 0}

    def twice_then_pass(_attempt):
        tries["count"] += 1
        return (tries["count"] >= 3, "ok" if tries["count"] >= 3 else "not yet", None)

    outcome, tried = attempt_stage(twice_then_pass)
    check(outcome[0] and tried == MAX_ATTEMPTS,
          "a stage that fails twice can still pass on the third attempt")

    counter = {"count": 0}

    def failing(_attempt):
        counter["count"] += 1
        return (False, "still broken", None)

    outcome, tried = attempt_stage(failing)
    check(tried == MAX_ATTEMPTS and not outcome[0],
          "a stage that always fails is tried exactly %d times" % MAX_ATTEMPTS)
    check(counter["count"] == MAX_ATTEMPTS, "the action ran %d times" % MAX_ATTEMPTS)

    first = {"count": 0}

    def once(_attempt):
        first["count"] += 1
        return (True, "ok", None)

    outcome, tried = attempt_stage(once)
    check(tried == 1 and first["count"] == 1, "a passing stage runs once")

    # A stage that hangs is the one failure a runner cannot report, because
    # nothing returns. A child that sleeps under a one-second limit must be
    # killed, must return 124, and must say so in its own log.
    directory = tempfile.mkdtemp(prefix="factory-selftest-")
    try:
        hang = Run({"template": "minimal-generator-ofx"}, "selftest", directory)
        os.environ["FACTORY_TIMEOUT_SECONDS"] = "1"
        try:
            code, log, text = hang.command(
                "selftest-hang",
                [sys.executable, "-c", "import time; time.sleep(120)"])
        finally:
            del os.environ["FACTORY_TIMEOUT_SECONDS"]
        check(code == 124, "a stage that hangs returns 124, not its own code")
        check("did not finish within" in text, "a stage that hangs names the limit")
        with open(log, encoding="utf-8", errors="replace") as handle:
            check("selftest-hang did not finish within" in handle.read(),
                  "the limit is written into the stage's own log")
        check(hang.calls and hang.calls[0]["step"] == "selftest-hang",
              "a call is recorded with its step and its gate")
        cost = hang.cost()
        check(cost["calls"] == 1 and cost["seconds"] >= 1.0,
              "the cost of a killed call is still recorded in seconds")
        check(cost["gates"].get("selftest", {}).get("calls") == 1,
              "the cost is attributed to the gate the log name starts with")
    finally:
        shutil.rmtree(directory, ignore_errors=True)

    # The agent's tokens are an input, not a guess: with no transcript the
    # report says so, and with one it carries the counts and each gate's share.
    transcript_dir = tempfile.mkdtemp(prefix="factory-transcript-")
    try:
        transcript_path = os.path.join(transcript_dir, "transcript.json")
        with open(transcript_path, "w", encoding="utf-8") as handle:
            json.dump({"tokens_in": 120, "tokens_out": 30,
                       "gates": {"G3": {"tokens_in": 100, "tokens_out": 25}}},
                      handle)
        transcript = load_transcript(transcript_path)
        check(transcript["tokens_in"] == 120 and transcript["tokens_out"] == 30,
              "a transcript supplies the agent's tokens in and out")
        measured = Run({"template": "minimal-generator-ofx"}, "selftest",
                       transcript_dir, transcript)
        measured.calls.append({"gate": "G3", "step": "selftest", "attempt": None,
                               "status": 0, "seconds": 0.5, "log_bytes": 2})
        measured_cost = measured.cost()
        check(measured_cost["tokens_in"] == 120 and measured_cost["tokens_out"] == 30,
              "the cost block carries the transcript's total tokens")
        check(measured_cost["gates"]["G3"]["tokens_in"] == 100
              and measured_cost["gates"]["G3"]["calls"] == 1,
              "a gate's tokens are attached beside its seconds and calls")
        unmeasured = Run({"template": "minimal-generator-ofx"}, "selftest",
                         transcript_dir).cost()
        check(unmeasured["tokens_in"] is None and unmeasured["tokens_out"] is None,
              "no transcript records tokens as null rather than zero")
        bad_path = os.path.join(transcript_dir, "bad.json")
        with open(bad_path, "w", encoding="utf-8") as handle:
            json.dump({"tokens_in": -1, "tokens_out": 0}, handle)
        try:
            load_transcript(bad_path)
            check(False, "a negative token count is refused by name")
        except SpecError as error:
            check("tokens_in" in str(error),
                  "a negative token count is refused by name")
    finally:
        shutil.rmtree(transcript_dir, ignore_errors=True)

    # The report names the boundary it actually had: no isolation on a direct
    # run, and the sandbox wrapper's statement when it ran the command.
    saved = {key: os.environ.pop(key, None)
             for key in ("OFX_SANDBOX", "OFX_SANDBOX_BOUNDARY", "OFX_SANDBOX_CHECKS")}
    try:
        direct = boundary_state()
        check(direct["isolated"] is False and direct["mechanism"] == "none",
              "a direct factory run records that it is not isolated")
        check("not an OS or container boundary" in direct["statement"],
              "the direct-run boundary statement says it is not an OS boundary")
        os.environ["OFX_SANDBOX"] = "1"
        os.environ["OFX_SANDBOX_BOUNDARY"] = "test sandbox boundary"
        os.environ["OFX_SANDBOX_CHECKS"] = "declared wrapper checks"
        sandboxed = boundary_state()
        check(sandboxed["isolated"] is True
              and sandboxed["mechanism"] == "git-worktree (declared)"
              and sandboxed["statement"] == "test sandbox boundary",
              "a sandboxed factory run records the declared worktree guard statement")
        check(sandboxed["attested"] is False and sandboxed["isolation_source"]
              == "OFX_SANDBOX environment declaration (not attested)",
              "environment-declared isolation is recorded as unverified, not attested")
        check(sandboxed["privileged_execution_refused"] is not True,
              "the factory does not claim privileged refusal from OFX_SANDBOX alone")
        check(sandboxed["wrapper_checks"] == "declared wrapper checks"
              and sandboxed["os_isolation"] is False,
              "the report names the declared wrapper checks and no OS isolation")
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    print("factory: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: %s" % failure, file=sys.stderr)
    return 0 if not failures else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--spec", help="the factory specification (JSON)")
    parser.add_argument("--out", help="run directory (default .validation/factory/<id>)")
    parser.add_argument("--answer-store",
                        help="the held-out check store under the project's "
                             ".validation/answer-store directory: a directory whose "
                             "relative paths mirror the tree's, which is what "
                             "`FACTORY_ANSWER_STORE` names as an environment variable; "
                             "any other path is refused")
    parser.add_argument("--transcript",
                        help="an agent transcript JSON object with tokens_in, tokens_out "
                             "and optional per-gate counts, recorded in the report's cost")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.answer_store:
        os.environ["FACTORY_ANSWER_STORE"] = os.path.abspath(args.answer_store)
    if args.selftest:
        return selftest()
    if not args.spec:
        parser.error("pass --spec or --selftest")
    # Printed because a run's log has to say which directory graded it: a store
    # that is silently ignored and a store that is read look the same in a
    # report whose checks all passed.
    try:
        print("factory: checks are read from %s" % checks_dir())
    except SystemExit as error:
        print(error.code, file=sys.stderr)
        return 1
    try:
        spec = load_spec(args.spec)
    except SpecError as error:
        print("factory: %s" % error, file=sys.stderr)
        return 2
    transcript = None
    if args.transcript:
        try:
            transcript = load_transcript(args.transcript)
        except SpecError as error:
            print("factory: %s" % error, file=sys.stderr)
            return 2
    out = args.out or os.path.join(ROOT, ".validation", "factory", spec["id"])
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    return execute(spec, args.spec, out, transcript)


if __name__ == "__main__":
    sys.exit(main())
