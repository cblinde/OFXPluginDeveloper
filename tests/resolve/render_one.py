# SPDX-License-Identifier: BSD-3-Clause
"""Render one frame through Resolve, with no copied harness script.

This is the small reusable form of `poc.py --build-project`: install a bundle,
start Resolve with its UI, build a project from one clip, apply one effect,
render one PNG at the chosen timeline frame, check the decoded image, close and
delete the project, quit, and remove the installed bundle. The teardown order
lives in `resolve_api.finish()`.

    python tests/resolve/render_one.py --bundle build/bundle/Name.ofx.bundle \
        --source build/resolve/source.png --effect "Reference Gain" \
        --out build/resolve/frames --frame 1 --resolve <Resolve.exe>

`--frame` is the timeline frame number passed as `MarkIn`/`MarkOut`; the PNG
name carries the timeline frame number the host chooses. `--plan` validates the
paths without a host, and `--selftest` exercises the host-free paths with fakes.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import checks
import decode
import resolve_api

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "reports"


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_ofx_dir():
    return Path("C:/Program Files/Common Files/OFX/Plugins")


def bundle_ofx(bundle):
    return sorted(Path(bundle).glob("Contents/*/*.ofx"))


def validate(args):
    """Everything that can be checked without Resolve; returns (problems, facts)."""
    problems = []
    facts = {}
    bundle = Path(args.bundle)
    if not bundle.is_dir():
        problems.append(f"no bundle directory at {bundle}")
    else:
        found = bundle_ofx(bundle)
        facts["ofx"] = [str(path) for path in found]
        if not found:
            problems.append(f"{bundle} has no Contents/<arch>/*.ofx")
    source = Path(args.source)
    if not source.is_file():
        problems.append(f"no clip to build the timeline from at {source}")
    if not args.effect:
        problems.append("--effect is required: it is the effect's menu name")
    if args.frame is None or args.frame < 0:
        problems.append("--frame must be a non-negative timeline frame number")
    resolve = Path(args.resolve) if args.resolve else (
        Path(os.environ["RESOLVE_EXE"]) if os.environ.get("RESOLVE_EXE") else None)
    if resolve is None:
        problems.append("no Resolve executable: pass --resolve or set RESOLVE_EXE")
    else:
        facts["resolve"] = str(resolve)
        if not resolve.is_file():
            problems.append(f"no Resolve executable at {resolve}")
    facts["ofx_dir"] = str(Path(args.ofx_dir) if args.ofx_dir else default_ofx_dir())
    return problems, facts


def step(report, name, status, detail="", seconds=None):
    entry = {"name": name, "status": status, "detail": detail}
    if seconds is not None:
        entry["seconds"] = seconds
    report["steps"].append(entry)
    print(f"  {name:<10} {status:<8} {detail}".rstrip(), flush=True)
    return entry


def run(args, report):
    """Install, render one frame, check it, and always run the teardown."""
    problems, facts = validate(args)
    report["facts"] = facts
    if problems:
        step(report, "validate", "fail", "; ".join(problems))
        report["result"] = "fail"
        return 2
    step(report, "validate", "pass", f"{len(facts['ofx'])} .ofx")
    if args.plan:
        step(report, "plan", "not-run", "needs a running Resolve host")
        report["result"] = "not-run"
        return 0

    process = resolve = effect = installed = manager = project = None
    project_name = args.project_name
    outcome = 1
    try:
        installed = Path(facts["ofx_dir"]) / Path(args.bundle).name
        if installed.exists():
            shutil.rmtree(installed)
        installed.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(Path(args.bundle), installed)
        step(report, "install", "pass", str(installed))

        # The UI start is the helper's default; resolve_api.launch also defaults
        # to it on Windows, and this says so explicitly for every platform.
        process = resolve_api.launch(facts["resolve"], nogui=False)
        step(report, "launch", "pass", f"pid {process.pid}")

        started = time.monotonic()
        resolve = resolve_api.connect(timeout=args.timeout,
                                      executable=facts["resolve"],
                                      process=process,
                                      require_project=False)
        step(report, "connect", "pass",
             f"{resolve.GetProductName()} {resolve.GetVersionString()}",
             round(time.monotonic() - started, 1))

        manager, project = resolve_api.new_project(resolve, project_name)
        source_width, source_height = decode.image_size(str(Path(args.source)))
        resolve_api.set_timeline_size(project, source_width, source_height)
        effect_id = resolve_api.find_effect(resolve, args.effect)
        timeline, item, effect = resolve_api.build_timeline(
            project, Path(args.source), effect_id, project_name)
        step(report, "build", "pass",
             f"{project.GetName()}: {effect_id} on {item.GetName()}")

        out = resolve_api.set_png_output(project, args.out, "frame",
                                         mark=args.frame,
                                         size=(source_width, source_height))
        rendered = resolve_api.render_one_frame(project, out, "frame",
                                                args.timeout, process=process)
        frame = Path(rendered["file"])
        decoded = decode.read_image(str(frame))
        found = checks.check_image(decoded, {"width": source_width,
                                             "height": source_height})
        report["frame"] = {"file": str(frame), "width": decoded.width,
                           "height": decoded.height,
                           "timeline_frame": args.frame}
        if found:
            step(report, "check", "fail", "; ".join(found))
            report["result"] = "fail"
            outcome = 1
        else:
            step(report, "check", "pass",
                 f"{frame.name} {decoded.width}x{decoded.height} at timeline frame {args.frame}")
            report["result"] = "pass"
            outcome = 0
    except Exception as error:                             # noqa: BLE001
        step(report, "error", "fail", f"{type(error).__name__}: {error}")
        report["result"] = "fail"
        outcome = 1
    finally:
        errors = resolve_api.finish(resolve=resolve, process=process,
                                    manager=manager, project=project,
                                    name=project_name, installed=installed,
                                    keep_installed=args.keep)
        report["teardown"] = errors
        kept = "bundle kept" if args.keep else "bundle removed"
        step(report, "finish", "pass" if not errors else "fail",
             "; ".join(f"{key}: {value}" for key, value in errors.items())
             or f"project closed and deleted, host quit, {kept}")
        if errors:
            report["result"] = "fail"
            outcome = 1
    return outcome


def selftest():
    """Prove the host-free paths and the teardown order with fakes."""
    module = sys.modules[__name__]
    cases = []

    def case(name, body):
        try:
            ok, detail = body()
        except Exception as error:                         # noqa: BLE001
            ok, detail = False, f"raised {type(error).__name__}: {error}"
        cases.append((name, ok, detail))

    def options(**overrides):
        base = dict(bundle="", source="", effect="Reference Gain", out="frames",
                    frame=1, resolve="", ofx_dir=None, timeout=30,
                    project_name="render-one", plan=False, keep=False)
        base.update(overrides)
        return SimpleNamespace(**base)

    def missing_paths_are_reported():
        with tempfile.TemporaryDirectory() as tmp:
            args = options(bundle=str(Path(tmp) / "missing.bundle"),
                           source=str(Path(tmp) / "missing.png"),
                           resolve=str(Path(tmp) / "Resolve.exe"))
            problems, _facts = validate(args)
        named = all(any(word in text for text in problems)
                    for word in ("no bundle", "no clip", "no Resolve"))
        return named, f"problems: {problems}"

    def finish_closes_deletes_then_quits():
        order = []

        class Manager:
            def CloseProject(self, project):
                order.append(("close", project.name))
                return True

            def DeleteProject(self, name):
                order.append(("delete", name))
                return True

        class Resolve:
            def Quit(self):
                order.append(("quit", None))

        with tempfile.TemporaryDirectory() as tmp:
            installed = Path(tmp) / "Bundle.ofx.bundle"
            installed.mkdir()
            (installed / "Contents").mkdir()
            errors = resolve_api.finish(
                resolve=Resolve(), process=None, manager=Manager(),
                project=SimpleNamespace(name="render-one"), name="render-one",
                installed=installed)
            gone = not installed.exists()
        ok = (errors == {} and gone
              and order == [("close", "render-one"), ("delete", "render-one"),
                            ("quit", None)])
        return ok, f"order {order}, errors {errors}, installed removed {gone}"

    def run_with_fakes(finish_errors=None, keep=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "Test.ofx.bundle"
            (bundle / "Contents" / "Win64").mkdir(parents=True)
            (bundle / "Contents" / "Win64" / "Test.ofx").write_bytes(b"x")
            source = root / "clip.png"
            source.write_bytes(b"x")
            resolve_exe = root / "Resolve.exe"
            resolve_exe.write_bytes(b"x")
            out = root / "frames"

            original = (module.resolve_api, module.decode, module.checks)
            calls = []

            class FakeProcess:
                pid = 4321

                def poll(self):
                    return None

            class FakeManager:
                def CloseProject(self, project):
                    calls.append("close_project")
                    return True

                def DeleteProject(self, name):
                    calls.append("delete_project")
                    return True

            class FakeProject:
                def GetName(self):
                    return "render-one"

            class FakeResolve:
                def GetProductName(self):
                    return "DaVinci Resolve Studio"

                def GetVersionString(self):
                    return "21.2.2.9"

                def Quit(self):
                    calls.append("quit")

            class FakeApi:
                NotRun = resolve_api.NotRun

                def launch(self, executable, nogui=None, environment=None):
                    calls.append(("launch", nogui))
                    return FakeProcess()

                def connect(self, **kwargs):
                    calls.append(("connect", kwargs.get("require_project")))
                    return FakeResolve()

                def new_project(self, resolve, name):
                    calls.append(("new_project", name))
                    return FakeManager(), FakeProject()

                def set_timeline_size(self, project, width, height):
                    calls.append(("timeline_size", width, height))

                def find_effect(self, resolve, effect):
                    calls.append(("find_effect", effect))
                    return "Open FX/Test"

                def build_timeline(self, project, source, effect_id, name):
                    calls.append(("build_timeline", str(source), effect_id))
                    return (SimpleNamespace(GetName=lambda: "render-one"),
                            SimpleNamespace(GetName=lambda: "clip"),
                            object())

                def set_png_output(self, project, out, custom_name, mark=None,
                                   size=None):
                    calls.append(("png_output", custom_name, mark, size))
                    Path(out).mkdir(parents=True, exist_ok=True)
                    return Path(out)

                def render_one_frame(self, project, out, custom_name, timeout,
                                     process=None):
                    calls.append(("render_one_frame", custom_name))
                    (Path(out) / "frame00000001.png").write_bytes(b"png")
                    return {"file": str(Path(out) / "frame00000001.png")}

                def finish(self, **kwargs):
                    calls.append(("finish", kwargs["name"],
                                  kwargs["installed"] is not None,
                                  kwargs.get("keep_installed")))
                    if (not kwargs.get("keep_installed")
                            and kwargs["installed"] is not None):
                        shutil.rmtree(kwargs["installed"], ignore_errors=True)
                    return dict(finish_errors or {})

            class FakeDecode:
                @staticmethod
                def image_size(path):
                    return 64, 48

                @staticmethod
                def read_image(path):
                    return SimpleNamespace(width=64, height=48)

            class FakeChecks:
                @staticmethod
                def check_image(image, expect=None):
                    return []

            module.resolve_api = FakeApi()
            module.decode = FakeDecode()
            module.checks = FakeChecks()
            args = options(bundle=str(bundle), source=str(source),
                           effect="Reference Gain", out=str(out), frame=7,
                           resolve=str(resolve_exe), ofx_dir=str(root / "ofx"),
                           keep=keep)
            report = {"steps": []}
            try:
                result = module.run(args, report)
            finally:
                module.resolve_api, module.decode, module.checks = original
            install_left = not (root / "ofx" / bundle.name).exists()
        return result, report, calls, install_left

    def run_uses_ui_start_frame_and_finish():
        result, report, calls, install_left = run_with_fakes()
        ok = (result == 0 and report.get("result") == "pass"
              and ("launch", False) in calls
              and ("png_output", "frame", 7, (64, 48)) in calls
              and ("finish", "render-one", True, False) in calls
              and install_left)
        return ok, f"result {result}, calls {calls}, install removed {install_left}"

    def teardown_error_fails_the_run():
        result, report, _calls, _left = run_with_fakes(
            finish_errors={"close": "the host refused to close/delete render-one"})
        finish = [entry for entry in report["steps"] if entry["name"] == "finish"]
        ok = (result == 1 and report.get("result") == "fail" and finish
              and finish[-1]["status"] == "fail"
              and "refused to close" in finish[-1]["detail"])
        return ok, f"result {result}, state {report.get('result')}, finish {finish}"

    def keep_leaves_the_bundle_and_says_so():
        result, report, calls, _left = run_with_fakes(keep=True)
        finish = [entry for entry in report["steps"] if entry["name"] == "finish"]
        ok = (result == 0 and ("finish", "render-one", True, True) in calls
              and finish and "bundle kept" in finish[-1]["detail"])
        return ok, f"result {result}, finish {finish}"

    case("missing paths are validation problems", missing_paths_are_reported)
    case("finish closes and deletes the project before quitting",
         finish_closes_deletes_then_quits)
    case("run uses the UI start, the requested frame and finish",
         run_uses_ui_start_frame_and_finish)
    case("a teardown error fails the run", teardown_error_fails_the_run)
    case("--keep leaves the bundle and says so", keep_leaves_the_bundle_and_says_so)

    failed = 0
    for index, (name, ok, detail) in enumerate(cases, 1):
        print(f"case {index}: {name} ... {'ok' if ok else 'FAILED'} ({detail})")
        failed += 0 if ok else 1
    print(f"render-one test: {failed} case(s) failed")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="install a bundle, render one frame through Resolve, clean up")
    parser.add_argument("--bundle", help="the .ofx.bundle to install")
    parser.add_argument("--source", help="a clip (still or video) to build the timeline from")
    parser.add_argument("--effect", help="the OFX menu name to apply")
    parser.add_argument("--out", default=str(REPORTS / "render-one"),
                        help="render target directory")
    parser.add_argument("--frame", type=int, default=1,
                        help="timeline frame number (MarkIn/MarkOut)")
    parser.add_argument("--resolve", help="path to Resolve.exe (default: $RESOLVE_EXE)")
    parser.add_argument("--ofx-dir", help="where the host scans for plug-ins")
    parser.add_argument("--project-name", default="render-one",
                        help="the project to create and delete")
    parser.add_argument("--timeout", type=int, default=600,
                        help="startup and render time-out, seconds")
    parser.add_argument("--plan", action="store_true", help="validate paths only")
    parser.add_argument("--keep", action="store_true",
                        help="leave the installed bundle in place")
    parser.add_argument("--json", help="write the report here as well")
    parser.add_argument("--selftest", action="store_true",
                        help="run the host-free self-test and exit")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.bundle or not args.source:
        parser.error("--bundle and --source are required (or use --selftest)")
    report = {"started": stamp(), "steps": []}
    result = run(args, report)
    path = REPORTS / f"render-one-{report['started'].replace(':', '-')}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {path}")
    except OSError as error:
        print(f"report not written: {error}")
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {target}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
