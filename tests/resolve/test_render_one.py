# SPDX-License-Identifier: BSD-3-Clause
"""Host-free tests for render_one.py: paths, call order and teardown."""

import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import render_one

module = render_one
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
        problems, _facts = module.validate(args)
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
        errors = module.resolve_api.finish(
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
            NotRun = module.resolve_api.NotRun

            def __init__(self):
                self.mark = None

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
                self.mark = mark
                Path(out).mkdir(parents=True, exist_ok=True)
                return Path(out)

            def render_one_frame(self, project, out, custom_name, timeout,
                                 process=None):
                calls.append(("render_one_frame", custom_name))
                name = f"{custom_name}{self.mark:08d}.png"
                (Path(out) / name).write_bytes(b"png")
                return {"file": str(Path(out) / name)}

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
          and report["frame"]["file"].endswith("frame00000007.png")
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
raise SystemExit(1 if failed else 0)
