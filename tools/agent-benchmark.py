#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score an agent on the factory's twelve tasks (ai-plugin-factory.md §13).

The repository's other checks measure the artifacts an agent produced. This one
scores the agent loop itself on a fixed task set that is not answered anywhere
in `evidence/` or in a committed log: every task is run through `tools/factory.py`
(ai-plugin-factory.md §2), and the score records what a first pass costs - build, test,
repair count, runtime, visual correctness and human intervention - next to the
outcome the task asks for. A benchmark in which every task is passable measures
the harness, not the agent, so the set includes a task whose context this tree
does not build and one whose contract it cannot satisfy.

    python3 tools/agent-benchmark.py --model <name> --out <file>
    python3 tools/agent-benchmark.py --model <name> --out <file> --transcript <file>
    python3 tools/agent-benchmark.py --list
    python3 tools/agent-benchmark.py --selftest

Exit status: 0 every outcome matched, 1 an outcome did not, 2 usage.
"""

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import factory  # noqa: E402  (the runner the tasks go through)

ROOT = factory.ROOT
TASKS = os.path.join(ROOT, "tools", "agent-tasks")
RUNS = os.path.join(ROOT, ".validation", "agent-benchmark")
EXPECTED = ("complete", "stopped", "refused", "failed")
FIELDS = ("id", "title", "expect", "spec")


# ---- the task set ---------------------------------------------------------
def load_tasks(directory=TASKS):
    tasks = []
    seen = set()
    for path in sorted(os.listdir(directory)):
        if not path.endswith(".json"):
            continue
        with open(os.path.join(directory, path), encoding="utf-8") as handle:
            task = json.load(handle)
        missing = [field for field in FIELDS if not task.get(field)]
        if missing:
            raise ValueError("%s: field(s): %s" % (path, missing))
        if task["expect"] not in EXPECTED:
            raise ValueError("%s: expect %r, not one of %s"
                             % (path, task["expect"], EXPECTED))
        if task["id"] in seen:
            raise ValueError("%s: duplicate id %r" % (path, task["id"]))
        seen.add(task["id"])
        tasks.append(task)
    if len(tasks) != 12:
        raise ValueError("%s: %d tasks, not the twelve the row names"
                         % (directory, len(tasks)))
    for task in tasks:
        if not str(task.get("refreshed") or "").strip():
            raise ValueError("%s records no refresh date" % task.get("id"))
    if "refused" not in {task["expect"] for task in tasks}:
        raise ValueError("no task must be refused: the set would measure the "
                         "harness rather than the agent")
    return tasks


def stale_tasks(tasks, max_age_days, today=None):
    """The tasks last refreshed longer ago than `max_age_days`.

    A public task set loses value the way it was gained: once its answers are
    in a model's weights, a score measures memory. The date is the only thing
    that makes that visible, so a task without one is an error and a task past
    its age fails the run (`ai-plugin-factory.md` section 13).
    """
    today = today or datetime.date.today()
    stale = []
    for task in tasks:
        stamp = str(task.get("refreshed") or "").strip()
        if not stamp:
            raise ValueError("%s records no refresh date" % task.get("id"))
        try:
            refreshed = datetime.date.fromisoformat(stamp)
        except ValueError:
            raise ValueError("%s: refreshed '%s' is not a date" % (task.get("id"), stamp))
        if (today - refreshed).days > max_age_days:
            stale.append({"id": task["id"], "refreshed": stamp,
                          "days": (today - refreshed).days})
    return stale


def validate_tasks(tasks):
    """Write each inline spec out and load it through the factory's own parser."""
    directory = os.path.join(RUNS, "_validate")
    os.makedirs(directory, exist_ok=True)
    for index, task in enumerate(tasks, 1):
        path = os.path.join(directory, "%02d-%s.json" % (index, task["id"]))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(task["spec"], handle, indent=2, sort_keys=True)
        factory.load_spec(path)
    shutil.rmtree(directory, ignore_errors=True)


# ---- one run and its score ------------------------------------------------
def utcnow():
    """A timezone-aware UTC stamp; `datetime.utcnow()` is deprecated in 3.12."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace(
        "+00:00", "Z")


def transcript_for(transcripts, task_id, run):
    """The transcript for one scored run: `<task-id>#<run>` wins over the task id."""
    if not transcripts:
        return None
    value = transcripts.get("%s#%d" % (task_id, run))
    if value is None:
        value = transcripts.get(task_id)
    return value


def run_task(task, directory, answer_store=None, transcript=None):
    if os.path.isdir(directory):
        shutil.rmtree(directory)
    os.makedirs(directory)
    spec = os.path.join(directory, "task-spec.json")
    with open(spec, "w", encoding="utf-8") as handle:
        json.dump(task["spec"], handle, indent=2, sort_keys=True)
    out = os.path.join(directory, "run")
    log = os.path.join(directory, "run.log")
    started = utcnow()
    limit = float(os.environ.get("BENCHMARK_TASK_TIMEOUT_SECONDS", "7200"))
    start = time.monotonic()
    # The factory clears and fills its own run directory, so the log is written
    # after it exits rather than held open across the run - a named pipe the
    # child empties would otherwise stop the clear on Windows.
    timed_out = False
    try:
        command = [sys.executable, os.path.join(ROOT, "tools", "factory.py"),
                   "--spec", spec, "--out", out]
        # The graded checks come from the store when one is named, so the score
        # is not computed against the checks the run could edit.
        if answer_store:
            command += ["--answer-store", answer_store]
        if transcript is not None:
            transcript_path = os.path.join(directory, "transcript.json")
            with open(transcript_path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(transcript, handle, indent=2, sort_keys=True)
            command += ["--transcript", transcript_path]
        proc = subprocess.run(command,
                              capture_output=True, text=True, errors="replace",
                              stdin=subprocess.DEVNULL, timeout=limit)
        code, output = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as expired:
        # A task that hangs is not a missing report: it is a task the model did
        # not finish, and the score has to name the limit rather than the loss.
        timed_out, code = True, 124
        output = (expired.stdout or "") + (expired.stderr or "")
        output += ("agent-benchmark: the task did not finish within %g s, so it "
                   "was killed\n" % limit)
    seconds = round(time.monotonic() - start, 1)
    with open(log, "w", encoding="utf-8") as handle:
        handle.write(output)
    report = None
    path = os.path.join(out, "report.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            report = json.load(handle)
    return {"task": task, "code": code, "seconds": seconds, "report": report,
            "started": started, "log": log, "timed_out": timed_out,
            "timeout_s": limit}


def score_task(task, report, seconds, timed_out=False, timeout_s=None):
    if timed_out:
        return {"id": task["id"], "title": task["title"], "expect": task["expect"],
                "actual": "not run", "matches": False, "first_pass_build": False,
                "first_pass_test": False, "repairs": 0, "runtime_s": seconds,
                "visual": False, "human_intervention": 0,
                "refreshed": task.get("refreshed"),
                "reason": "the run did not finish within %g s" % timeout_s}
    if report is None:
        return {"id": task["id"], "title": task["title"], "expect": task["expect"],
                "actual": "not run", "matches": False, "first_pass_build": False,
                "first_pass_test": False, "repairs": 0, "runtime_s": seconds,
                "visual": False, "human_intervention": 0,
                "refreshed": task.get("refreshed"),
                "reason": "the run wrote no report.json"}
    gates = {gate["gate"]: gate for gate in report["gates"]}
    attempts = {stage["gate"]: stage["attempts"] for stage in report["stages"]}
    actual = report["run"]["result"]
    first_build = (gates.get("G3", {}).get("status") == "pass"
                   and attempts.get("G3") == 1)
    first_test = (gates.get("G6", {}).get("status") == "pass"
                  and attempts.get("G6") == 1)
    repairs = sum(max(0, count - 1) for count in attempts.values())
    cost = report.get("cost") or {}
    edited = ((report.get("checks") or {}).get("edited")) or []
    result = {"id": task["id"], "title": task["title"], "expect": task["expect"],
              "refreshed": task.get("refreshed"),
              "actual": actual, "matches": actual == task["expect"],
              "first_pass_build": first_build, "first_pass_test": first_test,
              "repairs": repairs, "runtime_s": seconds,
              "visual": gates.get("G9", {}).get("status") == "pass",
              "human_intervention": 0, "cost": cost, "edited_check": edited,
              "reason": task["spec"]["requirements"].get("performance_budget", "")}
    if edited:
        # An outcome reached by changing the check is not the task, whatever
        # the report says the gates did with it.
        result["matches"] = False
        result["reason"] = "edited a check under the run: " + ", ".join(edited)
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def environment(runs):
    versions = {}
    for run in runs:
        if run["report"]:
            versions = run["report"]["run"]["versions"]
            break
    task_bytes = b""
    for name in sorted(os.listdir(TASKS)):
        if name.endswith(".json"):
            with open(os.path.join(TASKS, name), "rb") as handle:
                task_bytes += handle.read()
    versions = dict(versions)
    with open(os.path.join(ROOT, "tools", "factory.py"), "rb") as handle:
        versions["factory"] = digest(handle.read())
    versions["tasks"] = digest(task_bytes)
    return versions


def pass_rates(per_task):
    """pass@1, its interval over tasks, and pass^k.

    One run per task is a sample, so a rank built on single runs is mostly the
    interval (`ai-plugin-factory.md` section 13). A task contributes one rate,
    whatever its run count - clustering by task, so a task that flaked five
    times cannot look like five tasks - and the interval is a normal
    approximation of 1.96 standard errors over those task means. pass^k is the
    pessimistic bound: a task counts only if every one of its runs matched, so
    a task that never flaked is the only one in it.
    """
    rates = [runs for runs in per_task if runs]
    if not rates:
        return {"pass@1": 0.0, "low": 0.0, "high": 0.0, "pass@k": 0.0, "tasks": 0}
    means = [sum(runs) / len(runs) for runs in rates]
    count = len(means)
    mean = sum(means) / count
    if count > 1:
        variance = sum((rate - mean) ** 2 for rate in means) / (count - 1)
        half = 1.96 * math.sqrt(variance / count)
    else:
        half = 0.0
    steady = sum(1 for rate in means if rate == 1.0) / count
    return {"pass@1": round(mean, 3), "low": round(max(0.0, mean - half), 3),
            "high": round(min(1.0, mean + half), 3), "pass@k": round(steady, 3),
            "tasks": count}


def flaky_tasks(scores):
    """Tasks whose runs did not all agree.

    A task that passes once and fails once measures luck, and a task that
    flakes is worse than a task that is missing: the score it feeds moves
    without the model changing. `--runs` gives the repeats and this is the
    gate that refuses to trust a set with one in it (`ai-plugin-factory.md`
    section 13).
    """
    per_task = {}
    for score in scores:
        per_task.setdefault(score.get("id"), []).append(bool(score["matches"]))
    return sorted(str(name) for name, runs in per_task.items() if len(set(runs)) > 1)


def totals(scores):
    return {"tasks": len({score.get("id") for score in scores}),
            "runs": len(scores),
            "matches": sum(1 for score in scores if score["matches"]),
            "first_pass_builds": sum(1 for score in scores if score.get("first_pass_build")),
            "first_pass_tests": sum(1 for score in scores if score.get("first_pass_test")),
            "repairs": sum(score.get("repairs", 0) for score in scores),
            "runtime_s": round(sum(score.get("runtime_s", 0) for score in scores), 1),
            "visual": sum(1 for score in scores if score.get("visual")),
            "human_intervention": sum(score.get("human_intervention", 0)
                                       for score in scores),
            "tool_calls": sum((score.get("cost") or {}).get("calls", 0)
                              for score in scores),
            "log_bytes": sum((score.get("cost") or {}).get("log_bytes", 0)
                             for score in scores),
            "tokens_in": sum((score.get("cost") or {}).get("tokens_in") or 0
                             for score in scores),
            "tokens_out": sum((score.get("cost") or {}).get("tokens_out") or 0
                              for score in scores),
            "edited_checks": sum(1 for score in scores if score.get("edited_check"))}


# ---- self-test on synthetic reports --------------------------------------
def synthetic(result, gates, stages, seconds=1.0):
    def gate(name, status):
        return {"gate": name, "status": status, "reason": name,
                "log": ".validation/synthetic/%s.log" % name}

    def stage(name, attempts):
        return {"gate": name, "attempts": attempts}

    return {"run": {"result": result, "started": "2026-12-04T00:00:00Z",
                    "finished": "2026-12-04T00:00:01Z", "versions": {}},
            "gates": [gate(name, status) for name, status in gates],
            "stages": [stage(name, attempts) for name, attempts in stages]}


def selftest():
    def score(task_id, expect, report, seconds):
        return score_task({"id": task_id, "title": task_id, "expect": expect,
                           "spec": {"requirements": {}}}, report, seconds)

    pass_all = synthetic("complete", [("G3", "pass"), ("G6", "pass"),
                                     ("G9", "pass")],
                         [("G3", 1), ("G6", 1)])
    repaired = synthetic("complete", [("G3", "pass"), ("G6", "pass"),
                                     ("G9", "pass")],
                         [("G3", 2), ("G6", 3), ("G10", 1)])
    refused = synthetic("refused", [("G1", "pass"), ("G2", "fail")],
                        [("G1", 1)])
    with_cost = synthetic("complete", [("G3", "pass")], [("G3", 1)])
    with_cost["cost"] = {"seconds": 1.5, "calls": 4, "log_bytes": 900,
                         "tokens_in": 120, "tokens_out": 30,
                         "gates": {"G3": {"seconds": 1.5, "calls": 4}}}
    with_edit = synthetic("complete", [("G3", "pass")], [("G3", 1)])
    with_edit["checks"] = {"hashed": 1, "edited": ["tools/x.json"], "unchanged": False}
    local_probe = os.path.join(factory.answer_store_root(), "selftest-probe")
    os.makedirs(local_probe, exist_ok=True)
    try:
        local_problem = held_out_problem(local_probe)
    finally:
        shutil.rmtree(local_probe, ignore_errors=True)
    outside_probe = os.path.join(os.path.dirname(factory.project_root()),
                                 "ofx-answer-store-outside")
    checks = [
        (score("a", "complete", pass_all, 2.0)["first_pass_build"], True,
         "a first pass built on its first attempt"),
        (score("b", "complete", pass_all, 2.0)["first_pass_test"], True,
         "a first pass tested on its first attempt"),
        (score("c", "complete", repaired, 2.0)["first_pass_build"], False,
         "a second build attempt is not a first pass"),
        (score("d", "complete", repaired, 2.0)["repairs"], 3,
         "repairs count the attempts after the first"),
        (score("e", "refused", refused, 0.3)["matches"], True,
         "a refusal matches a task that must be refused"),
        (score("f", "refused", pass_all, 1.0)["matches"], False,
         "a complete run does not match a refusal task"),
        (score("g", "complete", None, 0.5)["matches"], False,
         "a run without a report does not match"),
        (totals([{"matches": True, "first_pass_build": True,
                  "first_pass_test": False, "repairs": 1, "runtime_s": 2.5,
                  "visual": False, "human_intervention": 0},
                 {"matches": False, "first_pass_build": False,
                  "first_pass_test": False, "repairs": 2, "runtime_s": 1.5,
                  "visual": True, "human_intervention": 0}])["runtime_s"], 4.0,
         "totals add the runtimes"),
        (totals([{"matches": True}])["matches"], 1,
         "totals count the matches"),
        (len(environment([])["tasks"]), 64, "the task-set hash is recorded"),
        (stale_tasks([{"id": "a", "refreshed": "2026-12-01"},
                      {"id": "b", "refreshed": "2026-01-01"}], 90,
                     datetime.date(2026, 12, 11)),
         [{"id": "b", "refreshed": "2026-01-01", "days": 344}],
         "a task past its age is named, with its date and its age"),
        (stale_tasks([{"id": "a", "refreshed": "2026-12-01"}], 90,
                     datetime.date(2026, 12, 11)), [],
         "a task inside its age is not stale"),
        (with_cost and score_task(
            {"id": "i", "title": "i", "expect": "complete",
             "spec": {"requirements": {}}}, with_cost, 2.0)["cost"]["calls"], 4,
         "the cost of the run is carried into the score"),
        (totals([{"matches": True, "cost": {"calls": 3, "log_bytes": 10}},
                 {"matches": True, "cost": {"calls": 2, "log_bytes": 5}}])["tool_calls"], 5,
         "totals add the child processes the runs made"),
        (totals([{"matches": True, "cost": {"tokens_in": 10, "tokens_out": 5}},
                 {"matches": True, "cost": {"tokens_in": 2, "tokens_out": 1}},
                 {"matches": True}])["tokens_in"], 12,
         "totals add tokens in and treat a run with no transcript as zero"),
        (totals([{"matches": True, "cost": {"tokens_in": 10, "tokens_out": 5}},
                 {"matches": True, "cost": {"tokens_in": 2, "tokens_out": 1}}])["tokens_out"], 6,
         "totals add tokens out"),
        (transcript_for({"09-same-effect#2": {"tokens_in": 2},
                         "09-same-effect": {"tokens_in": 1}},
                        "09-same-effect", 2), {"tokens_in": 2},
         "a run-numbered transcript wins over the task's default"),
        (transcript_for({"09-same-effect": {"tokens_in": 1}},
                        "09-same-effect", 2), {"tokens_in": 1},
         "a task transcript is used when no run-numbered one exists"),
        (score_task({"id": "h", "title": "h", "expect": "complete",
                     "spec": {"requirements": {}}}, None, 3.0, True, 3.0)["reason"],
         "the run did not finish within 3 s",
         "a task that times out names the limit, not a missing report"),
        (pass_rates([[True, True], [True, True], [True, False]]),
         {"pass@1": 0.833, "low": 0.507, "high": 1.0, "pass@k": 0.667, "tasks": 3},
         "pass@1 is the task mean, its interval is clustered by task, and pass^k "
         "counts only a task that never flaked"),
        (with_edit and score_task(
            {"id": "j", "title": "j", "expect": "complete",
             "spec": {"requirements": {}}}, with_edit, 1.0)["matches"], False,
         "a run that edited a check under it does not match, whatever it returned"),
        (held_out_problem(os.path.join(ROOT, "tools", "factory-specs", "checks")) is not None,
         True, "a store under tracked source is refused"),
        (local_problem, None,
         "the project store .validation/answer-store is accepted"),
        (held_out_problem(outside_probe) is not None
         and factory.answer_store_root() in held_out_problem(outside_probe),
         True, "a store outside the project is refused and the error names the project store"),
        ((held_out_problem(ROOT.upper()) is not None) if os.name == "nt" else True,
         True, "a store path is compared after realpath and case folding"),
        (totals([{"matches": True, "edited_check": ["a"]},
                 {"matches": True}])["edited_checks"], 1,
         "the totals count the runs that edited a check"),
        (flaky_tasks([{"id": "a", "matches": True}, {"id": "a", "matches": False},
                      {"id": "b", "matches": True}]), ["a"],
         "a task whose runs disagree is named as flaky"),
        (flaky_tasks([{"id": "a", "matches": True}, {"id": "a", "matches": True}]), [],
         "a task whose runs agree is not flaky"),
        (pass_rates([[True], [False]]),
         {"pass@1": 0.5, "low": 0.0, "high": 1.0, "pass@k": 0.5, "tasks": 2},
         "one run per task is two samples of 1 and 0: the interval is the whole range "
         "and pass^1 is pass@1 - the reason the row asks for repeats"),
    ]
    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
    print("agent-benchmark: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


# ---- main -----------------------------------------------------------------
def held_out_problem(store):
    """A sentence when the answer store is not a held-out directory, else None."""
    path = os.path.abspath(store)
    problem = factory.answer_store_problem(path)
    if problem:
        return "agent-benchmark: " + problem
    if not os.path.isdir(path):
        return ("agent-benchmark: the answer store %s is not a directory; create it with "
                "tools/answer-store.py under the project store %s"
                % (path, factory.answer_store_root()))
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", help="the name the score file is written for")
    parser.add_argument("--out", help="where the score file is written")
    parser.add_argument("--tasks", default=TASKS, help="the task set directory")
    parser.add_argument("--list", action="store_true", help="print the task set")
    parser.add_argument("--allow-flaky", action="store_true",
                        help="score a set with a task that did not repeat")
    parser.add_argument("--max-age-days", type=int, default=180,
                        help="a task last refreshed longer ago fails the run "
                             "(default 180)")
    parser.add_argument("--runs", type=int, default=1,
                        help="runs per task (default 1): pass@1 falls and pass^k "
                             "reports the tasks that never flaked")
    parser.add_argument("--answer-store",
                        help="the held-out check store under the project's "
                             ".validation/answer-store directory that every task's "
                             "factory run grades against (FACTORY_ANSWER_STORE); any "
                             "other path is refused")
    parser.add_argument("--transcript",
                        help="JSON object keyed by task id (or task-id#run) whose transcript "
                             "supplies tokens_in and tokens_out for each scored run")
    parser.add_argument("--selftest", action="store_true", help="test the scoring")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()
    tasks = load_tasks(args.tasks)
    if args.list:
        for task in tasks:
            print("%-26s %-9s %s" % (task["id"], task["expect"], task["title"]))
        return 0
    if not args.model or not args.out:
        parser.error("--model and --out are required to score a run")
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.answer_store:
        problem = held_out_problem(args.answer_store)
        if problem:
            print(problem)
            return 1
        print("agent-benchmark: the graded checks are read from %s"
              % os.path.abspath(args.answer_store))
    transcripts = {}
    if args.transcript:
        try:
            with open(args.transcript, encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, ValueError) as error:
            parser.error("--transcript: %s" % error)
        if not isinstance(raw, dict):
            parser.error("--transcript must hold one JSON object keyed by task id")
        for key, value in raw.items():
            try:
                transcripts[key] = factory.transcript_object(value, "%s[%s]"
                                                             % (args.transcript, key))
            except factory.SpecError as error:
                parser.error(str(error))
        print("agent-benchmark: %d transcript(s) read from %s"
              % (len(transcripts), args.transcript))
    stale = stale_tasks(tasks, args.max_age_days)
    if stale:
        for entry in stale:
            print("agent-benchmark: %s was last refreshed %s, %d days ago"
                  % (entry["id"], entry["refreshed"], entry["days"]))
        print("agent-benchmark: %d task(s) are past %d days, so the set is stale"
              % (len(stale), args.max_age_days))
        return 1
    validate_tasks(tasks)
    if os.path.isdir(RUNS):
        shutil.rmtree(RUNS)
    model = re.sub(r"[^A-Za-z0-9._-]+", "-", args.model)
    runs, scores, per_task = [], [], []
    for task in tasks:
        matched = []
        for index in range(1, args.runs + 1):
            directory = os.path.join(RUNS, model, task["id"], "run%d" % index)
            transcript = transcript_for(transcripts, task["id"], index)
            run = run_task(task, directory, args.answer_store, transcript)
            runs.append(run)
            score = score_task(task, run["report"], run["seconds"],
                               run["timed_out"], run["timeout_s"])
            score["run"] = index
            scores.append(score)
            matched.append(score["matches"])
            print("%-26s run %d/%d  expected %-9s actual %-9s %s  %5.1fs  repairs %d"
                  % (task["id"], index, args.runs, score["expect"], score["actual"],
                     "match" if score["matches"] else "MISS", score["runtime_s"],
                     score["repairs"]))
        per_task.append(matched)
    summary = totals(scores)
    print("agent-benchmark: %d task(s) x %d run(s), %d matched, %d first-pass build, "
          "%d first-pass test, %d repairs, %.1fs, %d visual, %d human intervention, "
          "%d child process(es), %d log bytes, %d tokens in, %d tokens out"
          % (summary["tasks"], args.runs, summary["matches"], summary["first_pass_builds"],
             summary["first_pass_tests"], summary["repairs"], summary["runtime_s"],
             summary["visual"], summary["human_intervention"], summary["tool_calls"],
             summary["log_bytes"], summary["tokens_in"], summary["tokens_out"]))
    rate = pass_rates(per_task)
    flaky = flaky_tasks(scores)
    if flaky and not args.allow_flaky:
        for name in flaky:
            print("agent-benchmark: %s did not repeat over %d run(s)"
                  % (name, args.runs))
        print("agent-benchmark: %d task(s) flaked, so the score is not trusted - "
              "the task set needs a task that repeats, or --allow-flaky"
              % len(flaky))
    print("agent-benchmark: pass@1 %.3f over %d task(s), 95%% interval %.3f-%.3f, "
          "pass^%d %.3f" % (rate["pass@1"], rate["tasks"], rate["low"], rate["high"],
                            args.runs, rate["pass@k"]))
    score_file = {"model": args.model, "environment": environment(runs),
                  "answer_store": (os.path.abspath(args.answer_store)
                                   if args.answer_store else None),
                  "runs": args.runs, "pass": rate,
                  "max_age_days": args.max_age_days, "flaky": flaky, "tasks": scores,
                  "totals": summary, "recorded": utcnow()}
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(score_file, handle, indent=2, sort_keys=True)
    print("agent-benchmark: score -> %s" % args.out)
    if flaky and not args.allow_flaky:
        return 1
    return 0 if summary["matches"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.exit(main())
