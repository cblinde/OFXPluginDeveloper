# SPDX-License-Identifier: BSD-3-Clause
"""One retry: a start the host kills, and the start that answers.

This is the check `poc.start_host` would otherwise only have on a machine with
a host whose script server races its own start (2026-12-05). It stands in for
launch and connect with fakes and claims nothing about the host.

    python tests/resolve/test_start_retry.py

Exits 0 when every case behaves, 1 when one does not.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import poc


class FakeProcess:
    """A start that is still running, so kill_tree has something to kill."""

    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return None


class FakeHost:
    """Stands in for `resolve_api`: times out on the starts it is told to."""

    def __init__(self, timeouts):
        self.remaining = timeouts
        self.starts = 0
        self.connects = 0
        self.killed = []

    def launch(self, executable, nogui=True, environment=None):
        self.starts += 1
        return FakeProcess(1000 + self.starts)

    def connect(self, **kwargs):
        self.connects += 1
        if self.remaining > 0:
            self.remaining -= 1
            raise TimeoutError("no Resolve after 300s (last error: None)")
        return SimpleNamespace(GetProductName=lambda: "DaVinci Resolve Studio",
                               GetVersionString=lambda: "21.2.1.7")

    def kill_tree(self, process, grace=60):
        self.killed.append(process.pid)

    def default_host_log(self):
        return None


def call_start(fake):
    """Run `start_host` against the fake host; return (report, error)."""
    original = poc.resolve_api
    poc.resolve_api = fake
    poc._reported.clear()
    report = {"steps": []}
    args = SimpleNamespace(gui=True, timeout=120, build_project=True)
    error = None
    try:
        poc.start_host(args, {"resolve": "Resolve.exe"}, None, report)
    except TimeoutError as caught:
        error = caught
    finally:
        poc.resolve_api = original
    return report, error


def run_cases():
    results = []

    def case(name, body):
        """`body` returns (ok, detail); an exception is a failed case."""
        try:
            ok, detail = body()
        except Exception as error:                    # noqa: BLE001
            ok, detail = False, f"raised {type(error).__name__}: {error}"
        results.append((name, ok, detail))

    def a_start_it_answers_needs_no_retry():
        fake = FakeHost(timeouts=0)
        report, error = call_start(fake)
        steps = [step["name"] for step in report["steps"]]
        ok = (error is None and fake.starts == 1 and fake.connects == 1
              and fake.killed == [] and "first_start" not in report
              and steps == ["launch", "connect"]
              and report["steps"][-1]["detail"] == "DaVinci Resolve Studio 21.2.1.7")
        return ok, f"starts {fake.starts}, connects {fake.connects}, steps {steps}"

    def a_start_it_kills_is_retried_once():
        fake = FakeHost(timeouts=1)
        report, error = call_start(fake)
        first = report.get("first_start", {})
        ok = (error is None and fake.starts == 2 and fake.connects == 2
              and fake.killed == [1001]
              and "no Resolve" in first.get("error", "")
              and first.get("retry", {}).get("pid") == 1002
              and report["steps"][-1]["detail"].endswith(", second start"))
        return ok, f"starts {fake.starts}, killed {fake.killed}, {first.get('error')}"

    def two_starts_it_kills_still_fail():
        fake = FakeHost(timeouts=2)
        report, error = call_start(fake)
        steps = [step["name"] for step in report["steps"]]
        ok = (isinstance(error, TimeoutError)
              and fake.starts == 2                   # one retry, never a third
              and fake.connects == 2
              and fake.killed == [1001]
              and "retry" in report.get("first_start", {})
              and "connect" not in steps)
        return ok, f"error {type(error).__name__}, starts {fake.starts}, steps {steps}"

    case("a start the host answers needs no retry", a_start_it_answers_needs_no_retry)
    case("a start the host kills is retried once", a_start_it_kills_is_retried_once)
    case("two starts it kills still fail", two_starts_it_kills_still_fail)

    return results


def main():
    results = run_cases()
    failed = 0
    for index, (name, ok, detail) in enumerate(results, 1):
        print(f"case {index}: {name} ... {'ok' if ok else 'FAILED'} ({detail})")
        failed += 0 if ok else 1
    print(f"start-retry test: {failed} case(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
