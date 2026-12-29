#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Isolated Resolve host adapter for backlog row 166.

Verbs: discover, version, install, prepare_project, insert, render, collect,
cleanup. Every write stays under the isolation root (default
``.validation/resolve-adapter``) and inside one run directory. The adapter never
accepts a user project, plug-in folder or preferences folder as a write target,
and it snapshots every protected path it is given before the run and compares
the snapshot before cleanup.

The adapter labels a run ``host-rendered`` only in ``collect``, after at least
one rendered frame was read and compared with a reference. Discovery, version,
install and a render with no comparison do not upgrade the label. Host calls go
through an injected host object (see ``FakeHost`` in ``test_adapter.py``), so
all paths except the real Resolve API calls are testable without a host.
"""

import argparse
import hashlib
import json
import os
import platform as platform_module
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_ISOLATION_ROOT = ROOT / ".validation" / "resolve-adapter"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
REFERENCE_SUFFIXES = (".frame", ".ppm", ".pgm")


class AdapterError(RuntimeError):
    """A host verb could not complete."""


class IsolationError(AdapterError):
    """A path left the run staging directory or crossed a protected path."""


def stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _real(path):
    return Path(path).resolve(strict=False)


def _within(path, base):
    try:
        _real(path).relative_to(_real(base))
        return True
    except ValueError:
        return False


def _guard(path, base, what):
    candidate = Path(path)
    if not _within(candidate, base):
        raise IsolationError("%s %s is outside %s" % (what, candidate, _real(base)))
    return _real(candidate)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot_tree(paths):
    """Digest the protected files under each path; missing paths are recorded."""
    snapshot = {}
    for raw in paths or []:
        path = Path(raw)
        if not path.exists():
            snapshot[str(path)] = {"exists": False}
            continue
        if path.is_file():
            snapshot[str(path)] = {"exists": True, "type": "file",
                                   "sha256": _sha256_file(path)}
            continue
        entries = {}
        for child in sorted(path.rglob("*")):
            if child.is_file():
                entries[str(child.relative_to(path))] = _sha256_file(child)
            elif child.is_dir():
                entries[str(child.relative_to(path)) + "/"] = "dir"
        snapshot[str(path)] = {"exists": True, "type": "directory", "entries": entries}
    return snapshot


def compare_snapshots(before, after):
    changed = []
    for path in sorted(set(before) | set(after)):
        if before.get(path) != after.get(path):
            changed.append(path)
    return changed


def discover(executable=None, env=None, platform_name=None):
    """Find a Resolve executable and host paths without launching the host."""
    env = os.environ if env is None else env
    platform_name = platform_name or platform_module.system().lower()
    candidates = []
    chosen = executable or env.get("RESOLVE_EXE")
    if chosen:
        candidates.append(Path(chosen))
    if platform_name.startswith("win"):
        candidates.append(Path("C:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe"))
    elif platform_name == "darwin":
        candidates.append(Path("/Applications/DaVinci Resolve/DaVinci Resolve.app/"
                               "Contents/MacOS/Resolve"))
    else:
        candidates.append(Path("/opt/resolve/bin/resolve"))
    found = next((path for path in candidates if path.is_file()), None)
    result = {"step": "discover", "status": "pass" if found else "not-run",
              "found": found is not None,
              "executable": str(found) if found else None,
              "searched": [str(path) for path in candidates]}
    try:
        sys.path.insert(0, str(HERE))
        import resolve_api
        result["scripting_api"] = str(resolve_api.scripting_api_dir())
        try:
            result["host_log"] = str(resolve_api.default_host_log())
        except Exception:
            result["host_log"] = None
    except Exception as error:
        result["scripting_api"] = None
        result["discover_note"] = "resolve_api unavailable: %s" % error
    if not found:
        result["reason"] = "no Resolve executable found; pass --executable or set RESOLVE_EXE"
    return result


def version(host=None, version_string=None, product=None):
    """Report the host version from a connected host or a recorded string."""
    if version_string:
        return {"step": "version", "status": "pass", "version": version_string,
                "product": product, "source": "recorded"}
    if host is not None and hasattr(host, "get_version"):
        try:
            answer = host.get_version()
        except Exception as error:
            return {"step": "version", "status": "fail", "reason": str(error)}
        if isinstance(answer, dict):
            return {"step": "version", "status": "pass",
                    "version": answer.get("version"), "product": answer.get("product"),
                    "source": "host"}
        return {"step": "version", "status": "pass", "version": str(answer),
                "product": product, "source": "host"}
    return {"step": "version", "status": "not-run", "version": None, "product": product,
            "source": "none",
            "reason": "no host connection and no recorded version string"}


def _read_frame_pair(frame, reference):
    """Read two frames; returns (ok, info) or (False, reason)."""
    frame = Path(frame)
    reference = Path(reference)
    if not frame.is_file():
        return False, {"reason": "missing rendered frame: %s" % frame}
    if not reference.is_file():
        return False, {"reason": "missing reference frame: %s" % reference}
    sys.path.insert(0, str(HERE))
    if frame.suffix.lower() in REFERENCE_SUFFIXES and reference.suffix.lower() in REFERENCE_SUFFIXES:
        import parity
        try:
            left = parity.read_frame(frame)
            right = parity.read_frame(reference)
        except Exception as error:
            return False, {"reason": "cannot read frame: %s" % error}
        if (left.width, left.height, left.channels) != (right.width, right.height, right.channels):
            return False, {"reason": "shape %dx%dx%d != reference %dx%dx%d" % (
                left.width, left.height, left.channels,
                right.width, right.height, right.channels)}
        if len(left.values) != len(right.values):
            return False, {"reason": "sample count differs"}
        worst = 0.0
        total = 0.0
        for a, b in zip(left.values, right.values):
            delta = abs(a - b)
            total += delta
            if delta > worst:
                worst = delta
        count = len(left.values) or 1
        return True, {"width": left.width, "height": left.height, "channels": left.channels,
                      "mae": round(total / count, 9), "max_pixel": round(worst, 9),
                      "samples": len(left.values), "decoder": "parity"}
    import decode
    import checks
    try:
        left = decode.read_image(frame)
        right = decode.read_image(reference)
    except Exception as error:
        return False, {"reason": "cannot decode frame: %s" % error}
    problems, stats = checks.compare_to_reference(left, right)
    if problems and not stats:
        return False, {"reason": "; ".join(problems)}
    return True, {"width": left.width, "height": left.height, "channels": left.channels,
                  "mae": stats.get("mae"), "max_pixel": stats.get("max_pixel"),
                  "samples": stats.get("compared_bytes"), "decoder": left.decoder}


class Adapter:
    """One adapter run with its own staging directory and report."""

    def __init__(self, run_id="run", isolation_root=None, protected_paths=None,
                 host=None):
        # An injected host is kept for host-enabled calls that pass no per-call
        # host; offline runs leave it None and never claim a host step.
        self.host = host
        if not RUN_ID_RE.match(str(run_id)):
            raise IsolationError("run id %r is not a safe directory name" % (run_id,))
        self.isolation_root = _real(isolation_root or DEFAULT_ISOLATION_ROOT)
        if not _within(self.isolation_root, ROOT):
            raise IsolationError("isolation root %s is outside the project root"
                                 % self.isolation_root)
        self.run_id = str(run_id)
        self.run_dir = _guard(self.isolation_root / self.run_id,
                              self.isolation_root, "run directory")
        if self.run_dir == self.isolation_root:
            raise IsolationError("run directory must be below the isolation root")
        self.staging = self.run_dir / "stage"
        self.plugin_dir = self.staging / "ofx"
        self.project_dir = self.staging / "project"
        self.frame_dir = self.staging / "frames"
        self.report_path = self.run_dir / "report.json"
        self.protected_paths = [Path(path) for path in (protected_paths or [])]
        for path in self.protected_paths:
            if _within(path, self.run_dir) or _within(self.run_dir, path):
                raise IsolationError("protected path %s overlaps staging %s"
                                     % (_real(path), self.run_dir))
        self.protected_before = snapshot_tree(self.protected_paths)
        self.steps = []
        self.comparisons = []
        self.label = "not-run"
        self.started = stamp()
        self.install_manifest = []
        self.rendered = []
        self.project = None
        self.version_info = None
        self.discovery = None

    # ---- report helpers -------------------------------------------------
    def _step(self, name, status, detail="", **extra):
        entry = {"step": name, "status": status, "detail": detail}
        entry.update(extra)
        self.steps.append(entry)
        return entry

    def protected_check(self):
        after = snapshot_tree(self.protected_paths)
        changed = compare_snapshots(self.protected_before, after)
        return {"paths": [str(path) for path in self.protected_paths],
                "unchanged": not changed, "changed": changed}

    def report(self):
        failed = any(entry["status"] == "fail" for entry in self.steps)
        protected = self.protected_check()
        if failed or not protected["unchanged"]:
            result = "fail"
        elif self.label == "host-rendered":
            result = "pass"
        else:
            result = "not-run"
        return {"run_id": self.run_id, "started": self.started, "finished": stamp(),
                "isolation_root": str(self.isolation_root), "staging": str(self.run_dir),
                "discover": self.discovery, "version": self.version_info,
                "steps": self.steps, "install_manifest": self.install_manifest,
                "project": str(self.project) if self.project else None,
                "rendered": self.rendered, "comparisons": self.comparisons,
                "frames_compared": bool(self.comparisons) and all(
                    item.get("status") == "pass" for item in self.comparisons),
                "label": self.label if protected["unchanged"] and not failed else "failed",
                "protected": protected, "result": result}

    def write_report(self):
        _guard(self.report_path, self.run_dir, "report path")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with open(self.report_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(self.report(), handle, indent=2)
            handle.write("\n")
        return self.report_path

    # ---- verbs ----------------------------------------------------------
    def discover_host(self, executable=None):
        self.discovery = discover(executable=executable)
        self._step("discover", self.discovery["status"],
                   self.discovery.get("executable") or self.discovery.get("reason", ""))
        return self.discovery

    def read_version(self, host=None, version_string=None, product=None):
        self.version_info = version(host=host, version_string=version_string, product=product)
        self._step("version", self.version_info["status"],
                   self.version_info.get("version") or self.version_info.get("reason", ""))
        return self.version_info

    def install(self, bundle, replace=False):
        source = Path(bundle)
        if not source.is_dir():
            raise AdapterError("bundle directory does not exist: %s" % source)
        if not source.name.endswith(".ofx.bundle"):
            raise AdapterError("%s is not a .ofx.bundle directory" % source.name)
        modules = sorted(source.glob("Contents/*/*.ofx"))
        if not modules:
            raise AdapterError("%s has no Contents/<arch>/*.ofx module" % source)
        destination = _guard(self.plugin_dir / source.name, self.staging,
                             "installed plugin")
        self.plugin_dir.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if not replace:
                raise IsolationError("staging plugin already exists: %s (pass replace)"
                                     % destination)
            shutil.rmtree(destination)
        before = {str(path.relative_to(source)): _sha256_file(path)
                  for path in sorted(source.rglob("*")) if path.is_file()}
        shutil.copytree(source, destination)
        manifest = []
        for rel, digest in before.items():
            target = destination / rel
            if not target.is_file() or _sha256_file(target) != digest:
                raise AdapterError("installed copy does not match source: %s" % rel)
            manifest.append({"path": rel, "bytes": target.stat().st_size,
                             "sha256": digest})
        self.install_manifest = manifest
        self._step("install", "pass",
                   "copied %s into isolated staging" % source.name,
                   source=str(_real(source)), target=str(destination),
                   files=len(manifest))
        return destination

    def prepare_project(self, name, host=None):
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", str(name)):
            raise AdapterError("project name %r is not a safe name" % (name,))
        project = _guard(self.project_dir / str(name), self.staging, "project directory")
        project.mkdir(parents=True, exist_ok=True)
        if host is None:
            self._step("prepare_project", "not-run",
                       "no host connection; project was not prepared")
            return None
        try:
            answer = host.prepare_project(project, str(name))
        except Exception as error:
            self._step("prepare_project", "fail", str(error))
            raise AdapterError("prepare_project failed: %s" % error)
        if answer is False:
            self._step("prepare_project", "fail", "host refused project preparation")
            raise AdapterError("host refused project preparation")
        self.project = project
        self._step("prepare_project", "pass", "isolated project prepared at %s" % project,
                   project=str(project))
        return project

    def insert(self, identifier, parameters=None, host=None):
        if host is None:
            self._step("insert", "not-run", "no host connection; effect was not inserted")
            return None
        if self.project is None:
            raise AdapterError("prepare_project must run before insert")
        if not identifier or not isinstance(identifier, str):
            raise AdapterError("a plug-in identifier is required")
        try:
            answer = host.insert_effect(self.project, identifier, parameters or {})
        except Exception as error:
            self._step("insert", "fail", str(error))
            raise AdapterError("insert failed: %s" % error)
        if answer is False:
            self._step("insert", "fail", "host did not find or apply %s" % identifier)
            raise AdapterError("host did not apply %s" % identifier)
        self._step("insert", "pass", "effect %s applied in isolated project" % identifier,
                   identifier=identifier, parameters=parameters or {})
        return answer

    def render(self, frames=1, host=None):
        if host is None:
            self._step("render", "not-run", "no host connection; no frame was rendered")
            return []
        if self.project is None:
            raise AdapterError("prepare_project must run before render")
        self.frame_dir.mkdir(parents=True, exist_ok=True)
        try:
            produced = host.render(self.project, self.frame_dir, frames)
        except Exception as error:
            self._step("render", "fail", str(error))
            raise AdapterError("render failed: %s" % error)
        produced = [Path(path) for path in (produced or [])]
        if not produced:
            self._step("render", "fail", "host reported no frame")
            raise AdapterError("host reported no rendered frame")
        for path in produced:
            if not _within(path, self.frame_dir):
                self._step("render", "fail",
                           "host reported a frame outside staging: %s" % path)
                raise IsolationError("host reported a frame outside staging: %s" % path)
        records = []
        for path in produced:
            if not path.is_file():
                raise AdapterError("host reported a missing frame: %s" % path)
            records.append({"path": str(_real(path)), "bytes": path.stat().st_size,
                            "sha256": _sha256_file(path)})
        self.rendered = records
        # A frame file is not yet a comparison: keep the claim below host-rendered.
        self.label = "pending-frame-comparison"
        self._step("render", "pass", "%d frame(s) written in isolated staging" % len(records),
                   frames=records)
        return [Path(record["path"]) for record in records]

    def collect(self, references, tolerance=None, frames=None):
        tolerance = tolerance or {"max_mae": 0.0, "max_pixel": 0.0}
        rendered = [Path(path) for path in (frames if frames is not None else
                                            [record["path"] for record in self.rendered])]
        if not rendered:
            self._step("collect", "not-run",
                       "no rendered frames; a frame comparison cannot be claimed")
            self.label = "not-run"
            return self.comparisons
        references = [Path(path) for path in references]
        if len(rendered) != len(references):
            self._step("collect", "fail",
                       "%d rendered frame(s) but %d reference frame(s)"
                       % (len(rendered), len(references)))
            self.comparisons = []
            self.label = "failed"
            return self.comparisons
        comparisons = []
        for frame, reference in zip(rendered, references):
            if not _within(frame, self.frame_dir):
                raise IsolationError("compared frame is outside staging: %s" % frame)
            ok, info = _read_frame_pair(frame, reference)
            entry = {"frame": str(_real(frame)), "reference": str(_real(reference)),
                     "tolerance": tolerance}
            if not ok:
                entry.update({"status": "fail", "reason": info.get("reason")})
            else:
                entry.update(info)
                entry["status"] = ("pass"
                                   if info["mae"] <= tolerance["max_mae"]
                                   and info["max_pixel"] <= tolerance["max_pixel"]
                                   else "fail")
                if entry["status"] == "fail":
                    entry["reason"] = ("mae %.6g vs %.6g, max pixel %.6g vs %.6g"
                                       % (info["mae"], tolerance["max_mae"],
                                          info["max_pixel"], tolerance["max_pixel"]))
            comparisons.append(entry)
        self.comparisons = comparisons
        passed = [item for item in comparisons if item["status"] == "pass"]
        if len(passed) == len(comparisons) and self.protected_check()["unchanged"]:
            self.label = "host-rendered"
            self._step("collect", "pass",
                       "%d frame(s) compared with reference and matched" % len(passed))
        else:
            self.label = "failed"
            self._step("collect", "fail",
                       "%d of %d frame(s) failed comparison"
                       % (len(comparisons) - len(passed), len(comparisons)))
        return comparisons

    def cleanup(self, host=None, remove=True):
        if host is not None and hasattr(host, "cleanup"):
            try:
                host.cleanup()
            except Exception as error:
                self._step("cleanup", "fail", "host cleanup failed: %s" % error)
                return {"status": "fail", "reason": str(error),
                        "protected": self.protected_check()}
        protected = self.protected_check()
        if not protected["unchanged"]:
            self._step("cleanup", "fail",
                       "protected paths changed: %s" % ", ".join(protected["changed"]))
            return {"status": "fail", "protected": protected,
                    "reason": "protected paths changed; staging kept for inspection"}
        if remove:
            if not _within(self.run_dir, self.isolation_root) or self.run_dir == self.isolation_root:
                raise IsolationError("refusing to remove %s" % self.run_dir)
            if self.run_dir.exists():
                _guard(self.run_dir, self.isolation_root, "run directory")
                shutil.rmtree(self.run_dir)
        self._step("cleanup", "pass",
                   "removed staging" if remove else "kept staging")
        return {"status": "pass", "removed": str(self.run_dir) if remove else None,
                "protected": protected, "steps": list(self.steps)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("verb", choices=("discover", "version", "install",
                                         "prepare-project", "insert", "render",
                                         "collect", "cleanup"), nargs="?")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--run-id", default="cli")
    parser.add_argument("--isolation-root", default=None)
    parser.add_argument("--executable", default=None)
    parser.add_argument("--version-string", default=None)
    parser.add_argument("--bundle", default=None)
    parser.add_argument("--project-name", default="adapter-project")
    parser.add_argument("--identifier", default=None)
    parser.add_argument("--frames", nargs="*", default=None)
    parser.add_argument("--references", nargs="*", default=None)
    parser.add_argument("--max-mae", type=float, default=0.0)
    parser.add_argument("--max-pixel", type=float, default=0.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "test_adapter", str(HERE / "test_adapter.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.main()
    if not args.verb:
        parser.error("pass a verb or --selftest")
    root = Path(args.isolation_root) if args.isolation_root else DEFAULT_ISOLATION_ROOT
    try:
        if args.verb == "discover":
            answer = discover(executable=args.executable)
            print(json.dumps(answer, indent=2) if args.json else answer.get("executable")
                  or answer.get("reason"))
            return 0 if answer["found"] else 1
        if args.verb == "version":
            answer = version(version_string=args.version_string)
            print(json.dumps(answer, indent=2) if args.json else
                  (answer.get("version") or answer.get("reason")))
            return 0 if answer["status"] == "pass" else 1
        adapter = Adapter(run_id=args.run_id, isolation_root=root)
        if args.verb == "install":
            if not args.bundle:
                parser.error("install needs --bundle")
            target = adapter.install(args.bundle)
            adapter.write_report()
            answer = {"status": "pass", "target": str(target),
                      "report": str(adapter.report_path)}
            print(json.dumps(answer, indent=2) if args.json else target)
            return 0
        if args.verb in ("prepare-project", "insert", "render"):
            # This CLI has no host connection. It must say so instead of faking
            # a host step; the Adapter class takes an injected host for a run.
            answer = {"step": args.verb, "status": "not-run",
                      "reason": "no Resolve host connection in this CLI; this verb is "
                                "offline-only and returns not-run. For a host-enabled "
                                "run, construct Adapter(host=<host>, ...) in Python "
                                "with an injected host."}
            adapter._step(args.verb, "not-run", answer["reason"])
            adapter.write_report()
            print(json.dumps(answer, indent=2) if args.json else answer["reason"])
            return 1
        if args.verb == "collect":
            if not args.frames or not args.references:
                parser.error("collect needs --frames and --references")
            adapter.collect([Path(item) for item in args.references],
                            {"max_mae": args.max_mae, "max_pixel": args.max_pixel},
                            frames=[Path(item) for item in args.frames])
            report = adapter.report()
            adapter.write_report()
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print("label: %s; comparisons: %d" % (report["label"],
                                                      len(report["comparisons"])))
            return 0 if report["label"] == "host-rendered" else 1
        if args.verb == "cleanup":
            answer = adapter.cleanup()
            print(json.dumps(answer, indent=2) if args.json else answer["status"])
            return 0 if answer["status"] == "pass" else 1
    except AdapterError as error:
        print("adapter: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
