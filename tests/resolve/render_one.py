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
paths without a host. `test_render_one.py` exercises the host-free paths with
fakes.
"""

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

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
    args = parser.parse_args(argv)
    if not args.bundle or not args.source:
        parser.error("--bundle and --source are required")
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
