# SPDX-License-Identifier: BSD-3-Clause
"""One frame through Resolve, end to end: the milestone, as a runnable script.

The workflow is the one in `references/resolve-automation.md` section 9: validate
the bundle, install it, launch Resolve (the UI start on Windows; `-nogui` is
opt-in there and the default on POSIX), connect through the scripting API, open
a prepared project, render one frame, decode it, check the pixels, quit, write a
report.

Three modes, and the difference matters:

* `--plan` runs **everything that needs no host**: it validates the paths,
  inspects the bundle layout, asks which decoder is available and prints the step
  table with `ready` / `not-run`. It writes the same JSON report as a real run, so
  a machine without Resolve still produces a record of what it could and could
  not check.
* `--build-project` performs the real sequence with a project the **host** makes:
  one still image imported, a timeline, the OFX effect applied through
  `AddEffect`, then one PNG frame. This is the mode that needs no `.drp`.
* `--project some.drp` loads a prepared project instead, and needs the plug-in to
  be applied in it already. A project exported here cannot carry the effect, so
  that file is a GUI artefact; see references/resolve-automation.md §5 for what
  the export and the two loading calls were measured to do.
* `--import-project some.drp` is the same idea for a project this host exported
  itself and now refuses by path: `ImportProject` takes the file, the project
  lands under the file's base name, and `LoadProject(<base name>)` opens it. The
  route exists because a `.drp` is the only way an effect arrives with a value
  nobody can set through the API.

A started Resolve is not a pass, and a `Complete` render job is not a pass: the
pass condition is a decoded file whose size and pixels survive `checks.py`.
"""

import argparse
import json
import os
import shutil
import threading
import time
import re
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

import checks
import decode
import resolve_api

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "reports"

# The steps, in the order a run reports them, as one table.
#
# They used to exist twice - as string literals where the run reports them and as
# a tuple of names in the `--plan` branch - which is how the plan table drifted:
# `gpu` was added to the run path and to the plan list but to neither the shared
# name tuple nor the other way round, and nothing noticed because the two were
# only ever compared by a reader. Every name `step()` accepts comes from here,
# `--plan` prints this table, and a name reported out of this order raises.
#
# `plan` says whether `--plan` shows the step at all; `status` and `detail` are
# what it prints for it. The steps that are not shown are the ones `--plan`
# either runs for real (`validate`) or cannot know about (`path` needs
# `--path-log`, `error` needs a failure).
Step = namedtuple("Step", "name plan status detail")

STEPS = (
    Step("validate", False, "", ""),
    Step("install", True, "not-run", "needs a Resolve host; --plan stops here"),
    Step("launch", True, "not-run", "needs a Resolve host; --plan stops here"),
    Step("connect", True, "not-run", "needs a Resolve host; --plan stops here"),
    # `gpu` belongs between connect and build: it reads the host's own compute-API
    # line out of the log of the session that just connected, so it needs a
    # running host but no effect yet.
    Step("gpu", True, "not-run",
         "needs a running host; reads its compute-API line from the log"),
    Step("build", True, "not-run",
         "needs a Resolve host; --plan stops here (only with --build-project)"),
    Step("load", True, "not-run", "needs a Resolve host; --plan stops here"),
    Step("render", True, "not-run", "needs a Resolve host; --plan stops here"),
    Step("check", True, "ready", "decoder present; would run after the render"),
    Step("path", False, "", ""),
    # The record the render says it did (references/performance-model.md §7): read back from
    # $MCOFX_RENDER_LOG the way the contract harness reads it. After `path`
    # because it cross-checks the path that step read; hidden from --plan
    # because it needs a finished render, and a step of its own so a run that
    # asks for the record cannot pass without it.
    Step("render-log", False, "", ""),
    Step("error", False, "", ""),
    Step("quit", True, "not-run", "needs a Resolve host; --plan stops here"),
)
ORDER = {entry.name: index for index, entry in enumerate(STEPS)}
# What every successful run has to report. `build` and `load` are alternatives -
# one project mode or the other, never both - so they are checked as a group.
ALWAYS = ("validate", "install", "launch", "connect", "gpu", "render", "check", "quit")
ALTERNATIVES = (("build", "load"),)
_reported = []


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def call_with_deadline(function, seconds, what):
    """Run one blocking host call; a host that stops answering is a failure.

    A dead host can leave a socket call waiting on a timeout nobody set, which is
    the difference between a harness that fails and a harness that hangs. The
    call therefore runs in a daemon thread and the wait is bounded here; the
    thread is deliberately not joined on the way out, because the process must be
    able to exit while it is stuck.
    """
    answer = {}

    def target():
        try:
            answer["value"] = function()
        except BaseException as error:      # reported below, not swallowed
            answer["error"] = error

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f"{what} did not answer within {seconds}s")
    if "error" in answer:
        raise answer["error"]
    return answer["value"]


def kill_host(process, report):
    """Kill the host on purpose: the failure path, tested like the success path."""
    if process is None or process.poll() is not None:
        return
    process.kill()
    report["killed"] = {"pid": process.pid, "at": stamp()}
    print(f"  kill      sent     pid {process.pid} with the render in flight", flush=True)


def start_host(args, facts, environment, report):
    """Launch the host and connect, retrying one start the host itself kills.

    A `-nogui` start can accept the scripting connection and then terminate its
    script server in the client's socket handshake before the client attaches
    (`RemoteApp::Connect ... ioctlsocket(block) err 1`, then `Script Server
    Terminated`), and the same bundle answers on the next start: on 2026-12-05
    the provider bundle timed out at 300 s on the 14:58 start and connected and
    rendered at 15:09, with nothing rebuilt between the two. One retry, then,
    is the harness's and not the plug-in's: the first start is killed with its
    helpers before the second, so the retry cannot attach to a corpse, and the
    first start stays in the report's `first_start`, because a measurement that
    needed two starts says so.

    `--gui` is not a preference: on this machine the `-nogui` start reached a
    live scripting API on some sessions and timed out at 300 s on others
    (2026-11-27), while the same binary with its UI connected in 23 s. A
    measurement that only ran on the second kind of start says so. And
    `--build-project` creates a project, so `connect` does not care whether the
    host had one open; without it, a host with no last project answers nothing
    while it waits on the project manager.
    """
    def start():
        # The UI start is the default on Windows; --nogui opts back in to the
        # headless start the host sometimes drops in its handshake.
        if getattr(args, "nogui", False):
            nogui = True
        elif getattr(args, "gui", False):
            nogui = False
        else:
            nogui = None
        return resolve_api.launch(facts["resolve"], nogui=nogui,
                                   environment=environment)

    def connect(process):
        return resolve_api.connect(timeout=args.timeout,
                                    executable=facts["resolve"],
                                    host_log=host_log_path(),
                                    process=process,
                                    require_project=bool(args.build_project))

    process = start()
    step(report, "launch", "pass", f"pid {process.pid}")
    started = time.monotonic()
    try:
        resolve = connect(process)
    except TimeoutError as error:
        report["first_start"] = {"error": str(error), "at": stamp()}
        print(f"  connect   retry    {error}", flush=True)
        resolve_api.kill_tree(process)
        process = start()
        report["first_start"]["retry"] = {"pid": process.pid, "at": stamp()}
        started = time.monotonic()
        resolve = connect(process)
    detail = f"{resolve.GetProductName()} {resolve.GetVersionString()}"
    if "first_start" in report:
        detail += ", second start"
    step(report, "connect", "pass", detail, time.monotonic() - started)
    return resolve, process


def default_ofx_dir():
    # RUN: this is the directory Resolve 21.2 scans for third-party OFX, confirmed
    # against the bundle paths in its own OFXPluginCacheV2.xml. `--ofx-dir` still
    # wins, because the host may be configured differently.
    return Path("C:/Program Files/Common Files/OFX/Plugins")


def bundle_ofx(bundle):
    """The `.ofx` files inside a bundle."""
    return sorted(Path(bundle).glob("Contents/*/*.ofx"))


def validate(args):
    """Everything that can be wrong without Resolve. Returns (problems, facts)."""
    problems = []
    facts = {}

    bundle = Path(args.bundle)
    if not bundle.exists():
        problems.append(f"no bundle at {bundle}")
    elif not bundle.is_dir():
        problems.append(f"{bundle} is not a directory")
    else:
        found = bundle_ofx(bundle)
        facts["ofx"] = [str(path) for path in found]
        if not found:
            problems.append(f"{bundle} has no Contents/<arch>/*.ofx")

    if args.build_project:
        source = Path(args.source)
        facts["source"] = str(source)
        facts["effect"] = args.effect
        facts["upstream_effect"] = args.upstream_effect
        if not source.is_file():
            problems.append(f"no clip to build the timeline from at {source}")
        if not args.effect:
            problems.append("--effect is required with --build-project")
        if args.upstream_effect and not args.effect:
            problems.append("--upstream-effect needs --effect: the effect under test")
    elif args.upstream_effect:
        problems.append("--upstream-effect needs --build-project")
    elif args.project or args.import_project:
        project = Path(args.project or args.import_project)
        facts["project"] = str(project)
        facts["import"] = bool(args.import_project)
        if not project.is_file():
            problems.append(f"no project at {project}")
        elif project.suffix.lower() != ".drp":
            problems.append(f"{project} is not a .drp")

    if args.project and args.import_project:
        problems.append("--project and --import-project are alternatives: the "
                        "first refuses a .drp by path on 21.2.0.5")

    facts["decoders"] = decode.available_decoders()
    if not facts["decoders"]:
        problems.append("no decoder: install OpenImageIO or put ffmpeg and ffprobe on PATH")

    facts["ofx_dir"] = str(Path(args.ofx_dir) if args.ofx_dir else default_ofx_dir())

    if args.reference:
        reference = Path(args.reference)
        facts["reference"] = str(reference)
        if not reference.is_file():
            problems.append(f"no reference at {reference}")
    if args.expect_gain is not None and not args.reference:
        problems.append("--expect-gain needs --reference to scale")

    # `run` reads facts["resolve"] unconditionally. Setting it only when --resolve
    # was passed made every other run - the --project mode included - die with a
    # KeyError after the bundle was already installed; RESOLVE_EXE is the
    # documented fallback, and a missing value is a validation problem people can
    # read rather than a key that is not there.
    executable = Path(args.resolve) if args.resolve else (
        Path(os.environ["RESOLVE_EXE"]) if os.environ.get("RESOLVE_EXE") else None)
    if executable is not None:
        facts["resolve"] = str(executable)
        if not executable.is_file():
            problems.append(f"no Resolve executable at {executable}")
    else:
        problems.append("no Resolve executable: pass --resolve or set RESOLVE_EXE")

    return problems, facts


def install(bundle, ofx_dir):
    """Copy the bundle into the host's OFX directory and return the target."""
    target = Path(ofx_dir) / Path(bundle).name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(bundle, target)
    return target


def parse_expect(text):
    if not text:
        return {}
    width, _, height = text.partition("x")
    if not width.isdigit() or not height.isdigit():
        raise SystemExit(f"--expect wants WxH, got {text!r}")
    return {"width": int(width), "height": int(height)}


def step(report, name, status, detail="", seconds=None):
    """Record one step, refusing a name the table lacks and an order it contradicts."""
    if name not in ORDER:
        raise AssertionError(
            f"step {name!r} is not in poc.STEPS: --plan would never show it and the "
            f"report would carry a step the table does not know")
    if _reported and ORDER[name] < ORDER[_reported[-1]]:
        raise AssertionError(
            f"step {name!r} reported after {_reported[-1]!r}, but poc.STEPS orders "
            f"them the other way")
    _reported.append(name)
    entry = {"name": name, "status": status, "detail": detail}
    if seconds is not None:
        entry["seconds"] = round(seconds, 2)
    report["steps"].append(entry)
    # Flushed, because a redirected run that is interrupted must not lose the
    # steps it already paid for: block buffering did exactly that once.
    print(f"  {name:<9} {status:<8} {detail}".rstrip(), flush=True)
    return entry


def unreported():
    """Steps a successful run still owes; `build` and `load` count as one."""
    missing = [name for name in ALWAYS if name not in _reported]
    missing += [" or ".join(group) for group in ALTERNATIVES
                if not any(name in _reported for name in group)]
    return missing


RECORD_FIELDS = ("passes", "srcCopied", "dstCopied", "uploaded", "tiles",
                 "overlap", "allocs")


def read_render_record(path):
    """The last record the plug-in wrote, as a dict; None when there is none.

    The format is the one `recordDiagnostics` writes in the CUDA template and
    `readLastRenderRecord` reads in the contract harness:
    `CUDA 1920x1080 passes=1 srcCopied=33177600 dstCopied=0 uploaded=0
    tiles=1 overlap=0 allocs=3`. A missing file (or a file with no non-blank
    line) is a plug-in that declared no record; a line that is there and does
    not parse raises, because the two are different answers and only the first
    is a skip.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    fields = lines[-1].split()
    match = re.fullmatch(r"(\d+)x(\d+)", fields[1]) if len(fields) > 1 else None
    if len(fields) < 2 or match is None:
        raise ValueError(f"$MCOFX_RENDER_LOG's last line is not a record: "
                         f"{lines[-1]!r}")
    counters = {}
    for field in fields[2:]:
        key, _, value = field.partition("=")
        try:
            counters[key] = int(value)
        except ValueError:
            raise ValueError(f"$MCOFX_RENDER_LOG has no number for {key!r}: "
                             f"{lines[-1]!r}") from None
    return {"label": fields[0], "width": int(match.group(1)),
            "height": int(match.group(2)), "counters": counters,
            "line": lines[-1]}


def inspect_render_record(record, image, declared):
    """Why a render record does not describe the frame the host asked for.

    The same conditions the contract harness asserts (`inspectRenderRecord` in
    testkit/contract_main.cpp), restated for a host render: the path is the one
    the plug-in also declared, the window is the frame the harness asked for,
    one tile has no overlap, the plug-in stages no copy and no upload, a CUDA
    render enqueues one pass and a CPU render none, and only the analysis pass
    allocates.
    """
    problems = []
    label = record["label"]
    counters = record["counters"]
    if label not in ("CPU", "CUDA"):
        return [f"the record names a path this harness does not know: {record['line']}"]
    if declared:
        expected = declared[-1].split()[0]
        if expected != label:
            problems.append(f"the two records disagree: {expected} in $MCOFX_PATH_LOG, "
                             f"{label} in $MCOFX_RENDER_LOG")
    missing = [key for key in RECORD_FIELDS if key not in counters]
    if missing:
        return problems + [f"the record has no {', '.join(missing)}: {record['line']}"]
    if (record["width"], record["height"]) != (image.width, image.height):
        problems.append(f"the record covers {record['width']}x{record['height']}, "
                        f"the render is {image.width}x{image.height}")
    if counters["tiles"] != 1 or counters["overlap"] != 0:
        problems.append(f"one unresampled window has one tile and no overlap, the "
                        f"record says {counters['tiles']} and {counters['overlap']}: "
                        f"{record['line']}")
    if counters["dstCopied"] != 0 or counters["uploaded"] != 0:
        problems.append(f"the plug-in writes the destination in place and uploads "
                        f"nothing, the record says {counters['dstCopied']} and "
                        f"{counters['uploaded']} bytes: {record['line']}")
    if counters["passes"] != (1 if label == "CUDA" else 0):
        problems.append(f"a {label} render enqueues "
                        f"{1 if label == 'CUDA' else 0} pass(es), the record says "
                        f"{counters['passes']}: {record['line']}")
    if label == "CPU" and counters["allocs"] != 0:
        problems.append(f"the CPU path allocates nothing, the record says "
                        f"{counters['allocs']}: {record['line']}")
    if label == "CUDA" and ((counters["allocs"] > 0)
                            != (counters["srcCopied"] > 0)):
        problems.append(f"the CUDA path allocates only for the analysis copy, the "
                        f"record says {counters['allocs']} allocation(s) and "
                        f"{counters['srcCopied']} copied byte(s): {record['line']}")
    return problems


def host_log_path():
    """Resolve's own log, where it states which compute API it picked."""
    configured = resolve_api.default_host_log()
    if not configured:
        return None
    path = Path(configured)
    return path if path.is_file() else None


def compute_api_lines(since):
    """The host's own statement of the compute API, from lines written since `since`.

    "Compute API set to automatic, defaulting to CUDA" is what an Auto session
    says; an explicit choice logs "Selected compute API: CUDA" without that line.
    The distinction is the point of running two sessions, and no scripting call
    exposes it, so it is read from the log instead of assumed - a report claiming
    "Auto" without this line would be a guess.

    Filtered by the line's own timestamp and not by a file offset: the host
    rotates `davinci_resolve.log` at start-up, so an offset taken before the
    launch can point past the end of the new file, and the first run that used
    one reported `unknown` for a session that had written the line.
    """
    path = host_log_path()
    if path is None:
        return []
    try:
        text = path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return []
    lines = []
    for line in text.splitlines():
        if "Main.GPUConfig" not in line or "ompute API" not in line:
            continue
        stamp = re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3}", line)
        if stamp is not None:
            written = datetime.strptime(stamp.group(1), "%Y-%m-%d %H:%M:%S")
            if written < since:
                continue
        message = line.split("|", 3)[-1].strip() if "|" in line else line.strip()
        lines.append(message)
    return lines


def run(args, report):
    _reported.clear()
    started = time.monotonic()
    problems, facts = validate(args)
    report["facts"] = facts
    if problems:
        step(report, "validate", "fail", "; ".join(problems), time.monotonic() - started)
        report["result"] = "fail"
        return 2
    step(report, "validate", "pass",
         f"{len(facts['ofx'])} .ofx, decoders {facts['decoders']}", time.monotonic() - started)

    if args.plan:
        # Printed from the same table the run path reports into, in its order.
        for entry in STEPS:
            if entry.plan:
                step(report, entry.name, entry.status, entry.detail)
        report["result"] = "not-run"
        return 0

    process = None
    resolve = None
    effect = None
    installed = None
    manager = None
    project = None
    project_name = None
    render_size = None
    try:
        started = time.monotonic()
        installed = install(args.bundle, facts["ofx_dir"])
        step(report, "install", "pass", str(installed), time.monotonic() - started)

        started = time.monotonic()
        # The declaration file is the harness's own channel: the host passes its
        # environment to the plug-in, and nothing else can. Cleared first, so a
        # line from a previous run cannot answer this one.
        environment = None
        if args.path_log or args.analysis_log or args.render_log:
            environment = dict(os.environ)
            if args.path_log:
                declared_path = Path(args.path_log)
                declared_path.parent.mkdir(parents=True, exist_ok=True)
                if declared_path.exists():
                    declared_path.unlink()
                environment["MCOFX_PATH_LOG"] = str(declared_path.resolve())
            if args.analysis_log:
                analysis_path = Path(args.analysis_log)
                analysis_path.parent.mkdir(parents=True, exist_ok=True)
                if analysis_path.exists():
                    analysis_path.unlink()
                environment["MCOFX_ANALYSIS_LOG"] = str(analysis_path.resolve())
            if args.render_log:
                render_path = Path(args.render_log)
                render_path.parent.mkdir(parents=True, exist_ok=True)
                if render_path.exists():
                    render_path.unlink()
                environment["MCOFX_RENDER_LOG"] = str(render_path.resolve())
        log_mark = datetime.now() - timedelta(seconds=5)
        resolve, process = start_host(args, facts, environment, report)

        started = time.monotonic()
        api_lines = compute_api_lines(log_mark)
        report["gpu"] = {"compute_api_automatic": any("automatic" in line
                                                      for line in api_lines),
                         "lines": api_lines}
        step(report, "gpu", "pass" if api_lines else "unknown",
             "; ".join(api_lines) or "the host logged no compute API line",
             time.monotonic() - started)

        render_size = None
        if args.build_project:
            started = time.monotonic()
            project_name = args.timeline_name
            manager, project = resolve_api.new_project(resolve, project_name)
            width, height = decode.image_size(args.source)
            render_size = (width, height)
            resolve_api.set_timeline_size(project, width, height)
            effect_id = resolve_api.find_effect(resolve, args.effect)
            upstream_id = None
            if args.upstream_effect:
                upstream_id = (effect_id if args.upstream_effect == args.effect
                               else resolve_api.find_effect(resolve, args.upstream_effect))
            timeline, item, effect = resolve_api.build_timeline(
                project, Path(args.source), effect_id, args.timeline_name, upstream_id)
            placed = effect.GetInfo() or {}
            report["effect"] = {"id": effect_id, "applied": placed.get("name"),
                                "upstream": args.upstream_effect,
                                "on_item": len(item.GetEffects("ofx")),
                                "timeline": timeline.GetName()}
            step(report, "build", "pass",
                 f"{project.GetName()}: {placed.get('name')} on {item.GetName()}",
                 time.monotonic() - started)
        elif args.project or args.import_project:
            started = time.monotonic()
            if args.import_project:
                project, imported = resolve_api.import_project(resolve, args.import_project)
                report["import"] = {"file": str(Path(args.import_project).resolve()),
                                   "imported": bool(imported)}
                opened = Path(args.import_project).name
                if not imported:
                    # False is "skipped, the name is already there", not "refused".
                    opened += " (already in the library, import skipped)"
            else:
                project = resolve_api.load_project(resolve, args.project)
                opened = Path(args.project).name
            # The size comes from the project, not from a still this run read. When
            # the host will not state it, `size` stays None and the render uses the
            # project's own format - the alternative, an undefined name, is what
            # this branch would have hit the first time it ran at all.
            try:
                timeline = project.GetCurrentTimeline()
                width = int(timeline.GetSetting("timelineFrameWidth"))
                height = int(timeline.GetSetting("timelineFrameHeight"))
                render_size = (width, height) if width and height else None
            except Exception:                       # noqa: BLE001
                render_size = None
            step(report, "load", "pass",
                 f"{opened} {render_size or 'project format'}",
                 time.monotonic() - started)

        started = time.monotonic()
        resolve_api.set_png_output(project, args.out, "poc", mark=1, size=render_size)
        def killer(seconds_in_flight):
            """Called from the render loop, so the job is in flight by definition."""
            if (args.kill_render_after is not None
                    and seconds_in_flight >= args.kill_render_after):
                kill_host(process, report)

        rendered = call_with_deadline(
            lambda: resolve_api.render_one_frame(project, args.out, "poc",
                                                 args.timeout, process=process,
                                                 on_poll=killer),
            args.timeout + 30, "the render")
        step(report, "render", "pass", Path(rendered["file"]).name,
             time.monotonic() - started)

        started = time.monotonic()
        image = decode.read_image(rendered["file"])
        found = checks.check_image(image, parse_expect(args.expect))
        stats = {}
        if args.reference:
            reference = decode.read_image(args.reference)
            if args.expect_gain is None:
                problems, stats = checks.compare_to_reference(image, reference)
            else:
                # A non-default gain is the only host-side proof that this
                # plug-in's pixel path ran: at gain 1.0 the host may skip
                # `render()` and the frame is legitimately identical.
                problems, stats = checks.compare_scaled(image, reference,
                                                        args.expect_gain)
            found = found + problems
        report["image"] = {"width": image.width, "height": image.height,
                           "channels": image.channels, "decoder": image.decoder,
                           "source_format": image.source_format, **stats}
        if found:
            step(report, "check", "fail", "; ".join(found), time.monotonic() - started)
            report["result"] = "fail"
            return 1
        detail = f"{image.width}x{image.height} via {image.decoder}"
        if args.expect_gain is not None:
            detail += (f", x{args.expect_gain:g} mae {stats.get('mae')} "
                       f"max {stats.get('max_pixel')}")
        step(report, "check", "pass", detail, time.monotonic() - started)
        if args.path_log and Path(args.path_log).is_file():
            declared = [line.strip() for line
                        in Path(args.path_log).read_text(encoding="utf-8").splitlines()
                        if line.strip()]
            report["declared_paths"] = declared
            step(report, "path", "pass" if declared else "unknown",
                 "; ".join(declared) or "the plug-in declared no pixel path")
        if args.render_log:
            started = time.monotonic()
            try:
                record = read_render_record(args.render_log)
            except ValueError as error:
                step(report, "render-log", "fail", str(error),
                     time.monotonic() - started)
                report["result"] = "fail"
                return 1
            report["render_log"] = {"file": str(Path(args.render_log).resolve()),
                                    "record": record}
            if record is None:
                # A missing file is the contract harness's skip: the other
                # templates write no record, and asserting one that does not
                # exist is a check that can never fail.
                step(report, "render-log", "skip",
                     "render diagnostics: the plug-in declared no record "
                     "($MCOFX_RENDER_LOG)", time.monotonic() - started)
            else:
                problems = inspect_render_record(record, image,
                                                 report.get("declared_paths", []))
                if problems:
                    step(report, "render-log", "fail", "; ".join(problems),
                         time.monotonic() - started)
                    report["result"] = "fail"
                    return 1
                step(report, "render-log", "pass",
                     f"{record['label']} {record['width']}x{record['height']}, "
                     f"passes {record['counters']['passes']}, "
                     f"tiles {record['counters']['tiles']}, "
                     f"allocs {record['counters']['allocs']}",
                     time.monotonic() - started)
    except Exception as error:
        step(report, "error", "fail", f"{type(error).__name__}: {error}")
        report["result"] = "fail"
        return 1
    finally:
        started = time.monotonic()
        # Every one of these talks to the host, and the host may be the thing that
        # just died: each call is bounded, so cleanup cannot become the hang.
        if project is not None and manager is not None and project_name:
            try:
                call_with_deadline(
                    lambda: resolve_api.close_project(manager, project, project_name),
                    20, "closing the project")
            except Exception as error:
                report["close_error"] = f"{type(error).__name__}: {error}"
        try:
            call_with_deadline(lambda: resolve_api.quit_resolve(resolve, process), 45,
                               "quitting the host")
            quit_detail = "API quit, then the recorded PID"
        except Exception as error:
            quit_detail = f"{type(error).__name__}: {error}"
            report["quit_error"] = quit_detail
        if installed is not None and not args.keep:
            shutil.rmtree(installed, ignore_errors=True)
        step(report, "quit", "pass", quit_detail,
             time.monotonic() - started)

    # A step that the table knows and the run never reported is the drift this
    # table exists to prevent, so a successful exit is not enough to call it done.
    # Written here rather than through `step()`: `quit` has already been reported
    # by the `finally` block, and `error` sits before it in the table.
    missing = unreported()
    if missing:
        detail = (f"never reported: {', '.join(missing)} - the run and poc.STEPS "
                  f"have drifted apart")
        report["steps"].append({"name": "error", "status": "fail", "detail": detail})
        print(f"  error     fail     {detail}", flush=True)
        report["result"] = "fail"
        return 1

    report["result"] = "pass"
    return 0


def write_report(report, args):
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"poc-{report['started'].replace(':', '-')}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"report: {path}")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="one frame through Resolve")
    parser.add_argument("--bundle", required=True, help="the .ofx.bundle to install")
    parser.add_argument("--project", help="a prepared .drp to load instead of building one")
    parser.add_argument("--import-project", metavar="DRP",
                        help="a .drp this host exported: ImportProject it, then open "
                             "the project it lands as, then render")
    parser.add_argument("--build-project", action="store_true",
                        help="build the project, timeline and effect through the API")
    parser.add_argument("--source", help="the clip (still or video) --build-project imports")
    parser.add_argument("--effect", help="the OFX menu name --build-project applies")
    parser.add_argument("--upstream-effect",
                        help="an OFX menu name applied first on the same item, so it "
                             "produces the source the effect under test reads")
    parser.add_argument("--timeline-name", default="poc",
                        help="the project and timeline name --build-project creates")
    parser.add_argument("--ofx-dir", help="where the host scans for plug-ins")
    parser.add_argument("--resolve", help="path to Resolve.exe (default: $RESOLVE_EXE)")
    parser.add_argument("--out", default=str(REPORTS / "frames"), help="render target directory")
    parser.add_argument("--reference", help="an image the render must match")
    parser.add_argument("--expect-gain", type=float,
                        help="the reference times this gain, not the reference itself; "
                             "for a bundle built with -DREFERENCE_GAIN_DEFAULT")
    parser.add_argument("--expect", help="WxH the render must have")
    parser.add_argument("--path-log",
                        help="a file the plug-in declares its pixel path in, through "
                             "$MCOFX_PATH_LOG; Resolve's log does not carry what a "
                             "plug-in logs")
    parser.add_argument("--analysis-log",
                        help="a file the plug-in writes its analysis statistics to, "
                             "through $MCOFX_ANALYSIS_LOG")
    parser.add_argument("--render-log",
                        help="a file the plug-in writes its per-render diagnostics "
                             "to, through $MCOFX_RENDER_LOG; the record is asserted "
                             "against the frame the render produced")
    parser.add_argument("--timeout", type=int, default=600, help="startup and render time-out, seconds")
    parser.add_argument("--kill-render-after", type=float, metavar="SECONDS",
                        help="kill the host once the job has been rendering this "
                             "long, to prove the harness fails instead of hanging")
    parser.add_argument("--nogui", action="store_true",
                        help="start the host with -nogui; the default is the UI "
                             "start on Windows, where -nogui can fail its handshake")
    parser.add_argument("--gui", action="store_true",
                        help="deprecated: the UI start is the Windows default; "
                             "kept so existing commands stay valid")
    parser.add_argument("--plan", action="store_true", help="run only what needs no host")
    parser.add_argument("--keep", action="store_true", help="leave the installed bundle in place")
    parser.add_argument("--json", help="write the report here as well")
    args = parser.parse_args(argv)
    if not args.resolve:
        args.resolve = os.environ.get("RESOLVE_EXE")

    report = {"started": stamp(), "mode": "plan" if args.plan else "run", "steps": []}
    print(f"resolve proof of concept ({report['mode']})", flush=True)
    result = run(args, report)
    report["result"] = report.get("result", "fail")
    path = write_report(report, args)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {target}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
