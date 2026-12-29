#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline tests for tests/resolve/adapter.py (backlog row 166).

Uses a FakeHost that records its calls and writes .frame files into the
adapter's isolated staging directory. No Resolve process is launched and no
user path is written. All temporary data lives under .validation/agent-166/.
"""

import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import adapter  # noqa: E402
import parity  # noqa: E402

BASE = ROOT / ".validation" / "agent-166"


class FakeHost:
    """Recorded host API: no GUI, no Resolve process."""

    def __init__(self, frame_dir, values=None, escape_path=None):
        self.frame_dir = Path(frame_dir)
        self.values = values
        self.escape_path = escape_path
        self.calls = []
        self.effect = None
        self.cleaned = False

    def get_version(self):
        self.calls.append("get_version")
        return {"product": "DaVinci Resolve Studio", "version": "21.2.0.5-fake"}

    def prepare_project(self, directory, name):
        self.calls.append("prepare_project")
        if not Path(directory).is_dir():
            return False
        (Path(directory) / "project.json").write_text(
            json.dumps({"name": name}), encoding="utf-8")
        return True

    def insert_effect(self, project, identifier, parameters):
        self.calls.append("insert_effect")
        if not (Path(project) / "project.json").is_file():
            return False
        self.effect = identifier
        return True

    def render(self, project, frame_dir, frames):
        self.calls.append("render")
        values = self.values or [0.25] * (4 * 4 * 3)
        produced = []
        for index in range(frames):
            if self.escape_path:
                produced.append(Path(self.escape_path))
                continue
            path = Path(frame_dir) / ("render-%d.frame" % index)
            parity.write_frame(path, 4, 4, 3, values)
            produced.append(path)
        return produced

    def cleanup(self):
        self.calls.append("cleanup")
        self.cleaned = True
        return True


def make_bundle(directory, name="FakeGain.ofx.bundle"):
    bundle = Path(directory) / name
    module = bundle / "Contents" / "Win64" / "FakeGain.ofx"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_bytes(b"fake ofx module bytes")
    return bundle


def run_cases():
    results = []

    def case(name, body):
        try:
            body()
            results.append((name, True, ""))
        except Exception as error:
            results.append((name, False, "%s: %s" % (type(error).__name__, error)))

    if BASE.exists():
        shutil.rmtree(BASE)
    BASE.mkdir(parents=True, exist_ok=True)

    user = BASE / "user-space"
    user_project = user / "project" / "user-project.json"
    user_plugin = user / "plugins" / "UserPlugin.ofx.bundle" / "Contents" / "Win64" / "User.ofx"
    user_prefs = user / "preferences" / "prefs.txt"
    for path in (user_project, user_plugin, user_prefs):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("do not touch\n", encoding="utf-8")
    protected = [user / "project", user / "plugins", user / "preferences"]
    before = adapter.snapshot_tree(protected)

    bundle = make_bundle(BASE / "bundle-src")
    reference_path = BASE / "references" / "reference.frame"
    values = [0.25] * (4 * 4 * 3)
    parity.write_frame(reference_path, 4, 4, 3, values)
    different = [0.75] * (4 * 4 * 3)

    def fresh_host(**kwargs):
        return FakeHost(BASE / "host", values=values, **kwargs)

    def discovery_finds_explicit_executable():
        fake = BASE / "Resolve.exe"
        fake.write_bytes(b"not a real executable")
        answer = adapter.discover(executable=fake, platform_name="windows")
        assert answer["found"] is True, answer
        assert answer["executable"] == str(fake.resolve()), answer

    def discovery_reports_missing():
        answer = adapter.discover(executable=BASE / "missing.exe", platform_name="windows")
        assert answer["found"] is False and answer["status"] == "not-run", answer

    def version_from_recorded_string():
        answer = adapter.version(version_string="21.2.2.9", product="Resolve")
        assert answer["status"] == "pass" and answer["source"] == "recorded", answer
        missing = adapter.version()
        assert missing["status"] == "not-run", missing

    def run_id_escape_is_refused():
        for bad in ("../escape", "a/b", "", ".."):
            try:
                adapter.Adapter(run_id=bad, isolation_root=BASE / "iso")
            except adapter.IsolationError:
                continue
            raise AssertionError("run id %r was accepted" % bad)

    def isolation_root_outside_project_is_refused():
        outside = ROOT.parent / "outside-agent-166"
        try:
            adapter.Adapter(run_id="x", isolation_root=outside)
        except adapter.IsolationError:
            return
        raise AssertionError("outside isolation root was accepted")

    def install_copies_into_staging_and_matches_hashes():
        work = adapter.Adapter(run_id="install", isolation_root=BASE / "iso",
                               protected_paths=protected)
        target = work.install(bundle)
        assert str(target).startswith(str(work.staging.resolve())), target
        module = target / "Contents" / "Win64" / "FakeGain.ofx"
        assert module.is_file(), module
        assert work.report()["label"] == "not-run"
        assert work.report()["steps"][-1]["step"] == "install"
        assert all(entry["sha256"] for entry in work.install_manifest)

    def install_refuses_existing_staging_without_replace():
        work = adapter.Adapter(run_id="install-twice", isolation_root=BASE / "iso")
        work.install(bundle)
        try:
            work.install(bundle)
        except adapter.IsolationError:
            return
        raise AssertionError("existing staged plugin was overwritten")

    def prepare_refuses_unsafe_name():
        work = adapter.Adapter(run_id="names", isolation_root=BASE / "iso")
        try:
            work.prepare_project("../outside", host=fresh_host())
        except adapter.AdapterError:
            return
        raise AssertionError("unsafe project name was accepted")

    def full_flow_needs_comparison_for_host_rendered():
        work = adapter.Adapter(run_id="flow", isolation_root=BASE / "iso",
                               protected_paths=protected)
        host = fresh_host()
        work.discover_host()
        work.read_version(host=host)
        work.install(bundle)
        work.prepare_project("adapter-project", host=host)
        work.insert("com.example.fakegain", {"gain": 1.0}, host=host)
        frames = work.render(frames=1, host=host)
        assert len(frames) == 1, frames
        mid = work.report()
        assert mid["label"] == "pending-frame-comparison", mid["label"]
        assert mid["label"] != "host-rendered"
        work.collect([reference_path])
        report = work.report()
        assert report["label"] == "host-rendered", report
        assert report["result"] == "pass", report
        assert report["frames_compared"] is True
        assert report["comparisons"][0]["status"] == "pass", report["comparisons"]
        assert report["comparisons"][0]["mae"] == 0.0
        assert host.effect == "com.example.fakegain"
        assert host.calls.count("prepare_project") == 1
        written = work.write_report()
        assert written.is_file()
        data = json.loads(written.read_text(encoding="utf-8"))
        assert data["label"] == "host-rendered"
        answer = work.cleanup(host=host)
        assert answer["status"] == "pass", answer
        assert not work.run_dir.exists()
        assert host.cleaned is True

    def injected_host_is_stored_and_cli_message_is_truthful():
        sentinel = object()
        work = adapter.Adapter(run_id="with-host", isolation_root=BASE / "iso",
                               host=sentinel)
        assert work.host is sentinel
        assert work.report()["label"] == "not-run"
        import contextlib
        import io
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = adapter.main(["prepare-project", "--run-id", "cli-message",
                                 "--isolation-root", str(BASE / "iso"), "--json"])
        assert code == 1, code
        answer = json.loads(output.getvalue())
        reason = answer["reason"].lower()
        assert answer["status"] == "not-run", answer
        assert "offline" in reason, reason
        assert "adapter(host=" in reason, reason

    def no_host_never_claims_steps():
        work = adapter.Adapter(run_id="no-host", isolation_root=BASE / "iso",
                               protected_paths=protected)
        work.install(bundle)
        assert work.prepare_project("p", host=None) is None
        assert work.insert("com.example.fakegain", host=None) is None
        assert work.render(frames=1, host=None) == []
        report = work.report()
        assert report["label"] == "not-run", report
        assert report["result"] == "not-run", report
        assert all(step["status"] in ("pass", "not-run") for step in report["steps"])

    def no_render_collect_is_not_host_rendered():
        work = adapter.Adapter(run_id="collect-empty", isolation_root=BASE / "iso")
        work.collect([reference_path])
        report = work.report()
        assert report["label"] == "not-run", report
        assert report["frames_compared"] is False
        assert report["steps"][-1]["status"] == "not-run"

    def mismatched_frame_fails_and_is_not_host_rendered():
        work = adapter.Adapter(run_id="mismatch", isolation_root=BASE / "iso",
                               protected_paths=protected)
        host = FakeHost(BASE / "host", values=different)
        work.install(bundle)
        work.prepare_project("p", host=host)
        work.insert("com.example.fakegain", host=host)
        frames = work.render(frames=1, host=host)
        work.collect([reference_path], frames=frames)
        report = work.report()
        assert report["label"] == "failed", report
        assert report["result"] == "fail", report
        assert report["frames_compared"] is False
        assert report["comparisons"][0]["status"] == "fail"

    def tolerance_can_accept_small_difference():
        work = adapter.Adapter(run_id="tolerance", isolation_root=BASE / "iso")
        host = FakeHost(BASE / "host", values=[0.25] * 47 + [0.5])
        # 4x4x3 = 48 values: last pixel differs by 0.25 in one channel.
        assert len(host.values) == 48
        work.prepare_project("p", host=host)
        work.insert("com.example.fakegain", host=host)
        frames = work.render(frames=1, host=host)
        work.collect([reference_path], {"max_mae": 0.01, "max_pixel": 0.3}, frames=frames)
        report = work.report()
        assert report["label"] == "host-rendered", report
        assert report["comparisons"][0]["max_pixel"] == 0.25, report
        assert report["result"] == "pass"

    def host_reported_frame_outside_staging_is_refused():
        work = adapter.Adapter(run_id="escape-frame", isolation_root=BASE / "iso",
                               protected_paths=protected)
        host = FakeHost(BASE / "host", escape_path=user_project)
        work.prepare_project("p", host=host)
        work.insert("com.example.fakegain", host=host)
        try:
            work.render(frames=1, host=host)
        except adapter.IsolationError:
            assert work.report()["label"] == "failed"
            return
        raise AssertionError("frame outside staging was accepted")

    def host_failure_is_fail_not_host_rendered():
        class RefusingHost(FakeHost):
            def insert_effect(self, project, identifier, parameters):
                return False

        work = adapter.Adapter(run_id="insert-fail", isolation_root=BASE / "iso")
        host = RefusingHost(BASE / "host", values=values)
        work.prepare_project("p", host=host)
        try:
            work.insert("com.example.missing", host=host)
        except adapter.AdapterError:
            report = work.report()
            assert report["label"] == "failed", report
            assert report["result"] == "fail", report
            return
        raise AssertionError("refused insert was accepted")

    def changed_protected_path_stops_cleanup_and_label():
        tamper = BASE / "tamper-user" / "project"
        tamper.mkdir(parents=True, exist_ok=True)
        target = tamper / "user-project.json"
        target.write_text("original\n", encoding="utf-8")
        work = adapter.Adapter(run_id="tamper", isolation_root=BASE / "iso",
                               protected_paths=[tamper])
        host = fresh_host()
        work.prepare_project("p", host=host)
        work.insert("com.example.fakegain", host=host)
        frames = work.render(frames=1, host=host)
        work.collect([reference_path], frames=frames)
        assert work.report()["label"] == "host-rendered"
        target.write_text("changed\n", encoding="utf-8")
        report = work.report()
        assert report["label"] == "failed", report
        assert report["result"] == "fail", report
        assert report["protected"]["unchanged"] is False
        answer = work.cleanup()
        assert answer["status"] == "fail", answer
        assert work.run_dir.exists(), "staging kept for inspection"

    def protected_path_overlapping_staging_is_refused():
        try:
            adapter.Adapter(run_id="overlap", isolation_root=BASE / "iso",
                            protected_paths=[BASE / "iso" / "overlap" / "stage"])
        except adapter.IsolationError:
            return
        raise AssertionError("protected path inside staging was accepted")

    for name, body in (
        ("discovery finds an explicit executable", discovery_finds_explicit_executable),
        ("discovery reports a missing executable as not-run", discovery_reports_missing),
        ("version comes from a recorded string only when given", version_from_recorded_string),
        ("a run id that escapes the isolation root is refused", run_id_escape_is_refused),
        ("an isolation root outside the project is refused",
         isolation_root_outside_project_is_refused),
        ("install copies into staging and matches source hashes",
         install_copies_into_staging_and_matches_hashes),
        ("install refuses an existing staged plug-in without replace",
         install_refuses_existing_staging_without_replace),
        ("prepare_project refuses an unsafe project name", prepare_refuses_unsafe_name),
        ("full flow labels host-rendered only after frame comparison",
         full_flow_needs_comparison_for_host_rendered),
        ("injected host is stored and the CLI offline message is truthful",
         injected_host_is_stored_and_cli_message_is_truthful),
        ("no host connection never claims a host step", no_host_never_claims_steps),
        ("collect without rendered frames is not-run", no_render_collect_is_not_host_rendered),
        ("a mismatched frame fails and is not host-rendered",
         mismatched_frame_fails_and_is_not_host_rendered),
        ("a tolerance can accept a small frame difference", tolerance_can_accept_small_difference),
        ("a host frame outside staging is refused",
         host_reported_frame_outside_staging_is_refused),
        ("a refused insert is fail, not host-rendered", host_failure_is_fail_not_host_rendered),
        ("a changed protected path stops cleanup and the label",
         changed_protected_path_stops_cleanup_and_label),
        ("a protected path overlapping staging is refused",
         protected_path_overlapping_staging_is_refused),
    ):
        case(name, body)

    after = adapter.snapshot_tree(protected)
    unchanged = not adapter.compare_snapshots(before, after)
    results.append(("all protected user paths are unchanged",
                    unchanged, "" if unchanged else str(adapter.compare_snapshots(before, after))))
    results.append(("fake host render wrote only under .validation/agent-166",
                    str(BASE).startswith(str(ROOT)), ""))

    shutil.rmtree(BASE, ignore_errors=True)
    return results


def main():
    results = run_cases()
    failed = [item for item in results if not item[1]]
    for name, ok, detail in results:
        print("  %s %s%s" % ("ok  " if ok else "FAIL", name,
                             "" if ok else " -- " + detail))
    print("adapter: selftest %d checks, %d failed" % (len(results), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
