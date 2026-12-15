# SPDX-License-Identifier: BSD-3-Clause
"""The reference plug-in through openfx-runner, a third-party host.

`testkit/fake_host.cpp` is this repository's own host, and
`tests/resolve/` needs a Resolve seat. This is neither: it is
[`openfx-runner`](https://github.com/nweston/openfx-runner) - a Rust,
scriptable, headless host - at a pinned commit, driven by the JSON command file
the upstream README documents. It loads a bundle, creates a Filter instance,
sets `gain`, renders an EXR and exits.

The host was not runnable as checked in, and `host.patch` is the difference
(recorded here instead of silently editing a checkout):

* `openfx-rs` and `openfx-sys` are not on crates.io, so the patch forwards
  both to their git repositories;
* an optional OFX 1.4 `MessageSuite` v2 made the host assert instead of
  answering null;
* `propGetDimension` answered `ErrUnknown` for a property that is not there,
  where the OFX property suite says the dimension is zero - every
  `addSupportedContext` then failed;
* the memory and multi-thread suites were declared and panicked
  ("Not implemented!"); they are now a real allocator and a single-threaded
  call, which is the host's documented limitation;
* an image did not carry `kOfxImagePropUniqueIdentifier`, which the C++
  support library reads unconditionally.

Two fixes are on this side, not the host's: the reference template answers
`GetRegionOfDefinition` (the host asks before a render) and its bundle carries
`Contents/Info.plist` (the host reads `CFBundleExecutable` from it).

The golden is the source times two in RGB with alpha copied. It was generated
once from `fixtures/source.exr` at float precision and committed, so this test
does not grade the host against its own output.

    python3 tests/openfx-runner/run.py \\
        --runner build/openfx-runner/target/release/openfx-runner \\
        --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \\
        --json evidence/2026-12-05-windows/openfx-runner-report.json

## The suites

`--suite` picks which questions the command file asks. Every case renders an
EXR and compares it with the same golden, so a case that fails is a case whose
pixels differ; what changes between them is one host-side arrangement.

* `base` - 64x64, full window, no padding, origin 0, one frame, one thread.
* `layout` - the arithmetic cases `openfx-runner`'s own snapshot tests cover
  (`render_rowbytes`, `render_layout`, `render_use_roi`): a padded input row, a
  padded output row, an input whose first pixel is not (0,0), a render window
  smaller than the project, and that window with `crop_inputs_to_roi`. The
  frames of a window are compared with the same rect of the golden, in the order
  the host writes them.
* `sequence` - frames 0..8 on one thread and on four, each compared with the
  golden; and the same range through the message probe, whose log names the
  `kOfxPropTime` the host passed (the templates ignore time).
* `timers` - `EnableTimers`/`FinishTimers`, so the host reports what each action
  cost beside the run's wall clock.
* `gpu` - the CUDA template through the host's GPU path (`"processing": "Gpu"`,
  which is a `--features cuda` build of the host), with `$MCOFX_PATH_LOG` naming
  the path and the stream the host did or did not supply.
* `messages` - the message probe answering a host that was configured to say OK
  and one configured to say Failed, so the branch where a host refuses is run.

`--selftest` proves the comparator, the window arithmetic and the timer parser
without a host or a decoder.
"""

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FIXTURES = HERE / "fixtures"
PROBE_SOURCE = HERE / "probe"
PLUGIN_ID = "com.ofxplugindeveloper.referencegain"
CUDA_PLUGIN_ID = "com.ofxplugindeveloper.minimalcudagain"
PROBE_PLUGIN_ID = "com.ofxplugindeveloper.messageprobe"
SUITES = ["base", "layout", "sequence", "timers", "gpu", "messages"]
FULL = (0, 0, 64, 64)


class NotRun(RuntimeError):
    """The host or the decoder is not here; the report says so by name."""


_OPENCV = None


def decode_float(path):
    """The EXR's pixels as (width, height, RGBA floats), through OpenEXR.

    Not ffmpeg. The ffmpeg build measured here (7.1) decodes a *tiled* EXR - and
    the `exr` crate writes every frame tiled, 64x64 - to the wrong samples: a
    64x64 frame holding one white pixel at (0,0) comes back with that pixel
    repeated at rows 0, 16, 32 and 48, and a constant frame comes back black.
    Two files that decode the same still compare equal, so the earlier form of
    this test passed on frames whose samples it had not actually read - and the
    replication means a difference the decoder drops would pass too. OpenCV's
    OpenEXR reader returns the samples the file holds.

    OpenCV is not the codec on every platform: the Linux wheels of
    `opencv-python-headless` carry no OpenEXR support, so `cv2.imread` answers
    None there for a file the Windows wheel reads. The `OpenEXR` module is the
    codec itself, so it is the fallback - and the decoder a CI runner installs.
    """
    global _OPENCV
    if _OPENCV is None:
        # OpenCV disables the codec unless this is set before the import.
        os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
        try:
            import cv2
        except ImportError:
            _OPENCV = False
        else:
            _OPENCV = cv2
    if _OPENCV is not False:
        image = _OPENCV.imread(str(path), _OPENCV.IMREAD_UNCHANGED)
        if image is not None:
            if image.ndim != 3 or image.shape[2] != 4:
                raise RuntimeError(f"{path} is {image.shape}, not RGBA")
            height, width, _ = image.shape
            # OpenCV reads BGRA; these comparisons name R, G, B and A.
            pixels = image[:, :, [2, 1, 0, 3]].astype("float32").reshape(-1)
            return width, height, pixels.tolist()
    decoded = _decode_openexr(path)
    if decoded is None:
        if _OPENCV is False:
            raise NotRun("no EXR decoder; pip install opencv-python-headless "
                         "or OpenEXR")
        raise RuntimeError(f"OpenEXR could not read {path}")
    return decoded


def _decode_openexr(path):
    """The same frame read by the OpenEXR module, or None when it is absent.

    The modern binding groups a file's R, G, B and A channels into one entry
    whose `pixels` is (height, width, 4) in RGBA order, which is the order this
    comparison names. A file with no alpha is extended with 1.0, the same value
    the host writes when an input has no alpha.
    """
    try:
        import numpy
        import OpenEXR
    except ImportError:
        return None
    try:
        groups = OpenEXR.File(str(path)).channels()
    except Exception as error:                # the module, not the file, is old
        raise RuntimeError(f"OpenEXR could not read {path} ({error})")
    for group in groups.values():
        planes = numpy.asarray(group.pixels, dtype="float32")
        if planes.ndim != 3 or planes.shape[2] not in (3, 4):
            continue
        height, width = planes.shape[:2]
        if planes.shape[2] == 3:
            alpha = numpy.ones((height, width, 1), dtype="float32")
            planes = numpy.concatenate([planes, alpha], axis=2)
        return width, height, planes.reshape(-1).tolist()
    raise RuntimeError(
        f"{path} has no RGB or RGBA channels ({sorted(groups)} in the file)")


def compare(reference, rendered):
    """(mae, max, alpha_mae, alpha_max) over RGBA."""
    if len(reference) != len(rendered):
        raise RuntimeError(
            f"{len(rendered)} values rendered, {len(reference)} expected")
    if len(reference) % 4:
        raise RuntimeError(f"{len(reference)} values is not RGBA")
    total = 0.0
    worst = 0.0
    alpha_total = 0.0
    alpha_worst = 0.0
    for index in range(0, len(reference), 4):
        for component in range(3):
            delta = abs(reference[index + component] - rendered[index + component])
            total += delta
            worst = max(worst, delta)
        delta = abs(reference[index + 3] - rendered[index + 3])
        alpha_total += delta
        alpha_worst = max(alpha_worst, delta)
    pixels = len(reference) // 4
    return total / (pixels * 3), worst, alpha_total / pixels, alpha_worst


def crop(values, width, height, rect, origin=(0, 0)):
    """The golden's pixels for one render window, in the order the host writes.

    The host flips y when it reads an EXR and back when it writes one
    (`lib.rs`, `read_exr_rgba` and `write_exr`), so a written EXR holds its top
    row first, while `rect` is in OFX coordinates, where y grows upwards and an
    input may start at an origin other than (0,0). `origin` is the source's
    `kOfxImagePropBounds` origin: the window pixel (x, y) is the source's pixel
    (x-sx, y-sy), which is decoded golden row `height-1-(y-sy)`. Written top
    first, the window's rows are `height-y2+sy .. height-1-y1+sy`.
    """
    x1, y1, x2, y2 = rect
    sx, sy = origin
    if x2 <= x1 or y2 <= y1:
        raise RuntimeError(f"render window {rect} is empty")
    column = x1 - sx
    first_row = height - y2 + sy
    last_row = height - 1 - y1 + sy
    if column < 0 or first_row < 0 or column + (x2 - x1) > width \
            or last_row >= height:
        raise RuntimeError(
            f"render window {rect} at origin {origin} is not inside "
            f"{width}x{height}")
    pixels = []
    for row in range(first_row, last_row + 1):
        start = (row * width + column) * 4
        pixels.extend(values[start:start + (x2 - x1) * 4])
    return pixels


def command_file(bundle, source, output, *, plugin_id=PLUGIN_ID,
                 instance_name="gain", gain=2.0, project=(64.0, 64.0),
                 window=None, output_rowbytes=None, input_rowbytes=None,
                 input_origin=(0, 0), crop_inputs=False, frames=(0, 1),
                 threads=1, processing="MultiThread", timers=None,
                 message_responses=None):
    """The JSON the runner's README documents, for one arrangement."""
    bundle = Path(bundle).resolve()
    if bundle.suffix != ".bundle" or not bundle.name.endswith(".ofx.bundle"):
        raise SystemExit(f"--bundle wants a .ofx.bundle, got {bundle}")
    stem = bundle.name[: -len(".ofx.bundle")]
    source_input = {"filename": str(Path(source).resolve())}
    if input_rowbytes is not None:
        source_input["rowbytes"] = input_rowbytes
    if tuple(input_origin) != (0, 0):
        source_input["origin"] = list(input_origin)
    layout = {"project_dims": list(project)}
    if window is not None:
        layout["render_window"] = list(window)
    if output_rowbytes is not None:
        layout["rowbytes"] = output_rowbytes
    if crop_inputs:
        layout["crop_inputs_to_roi"] = True

    commands = []
    if timers:
        commands.append({"type": "EnableTimers", "name": timers})
    commands.append({"type": "CreatePlugin",
                     "bundle_name": str(bundle.parent / stem),
                     "plugin_name": plugin_id})
    commands.append({"type": "CreateInstance", "plugin_name": plugin_id,
                     "instance_name": instance_name, "context": "Filter"})
    commands.append({"type": "SetParams", "instance_name": instance_name,
                     "values": [["gain", {"type": "Double", "v": gain}]],
                     "call_instance_changed": False})
    if message_responses is not None:
        commands.append({"type": "ConfigureMessageSuiteResponses",
                         "instance_name": instance_name,
                         "responses": list(message_responses)})
    commands.append({"type": "Render", "instance_name": instance_name,
                     "inputs": {"Source": source_input},
                     "output_directory": str(Path(output).resolve()),
                     "layout": layout,
                     "frame_range": list(frames),
                     "processing": processing if processing == "Gpu"
                     else {"MultiThread": threads}})
    commands.append({"type": "DestroyInstance", "instance_name": instance_name})
    commands.append({"type": "UnloadPlugin", "plugin_name": plugin_id})
    if timers:
        commands.append({"type": "FinishTimers"})
    return commands


def prepare_bundle(bundle, output):
    """A copy the host can read.

    The host reads `Contents/Info.plist` before the binary, and a Win64-only
    bundle deliberately has none - `testkit/check-ofx-artifact.bat` refuses one
    for an architecture that is not macOS. The test therefore copies the built
    bundle and adds the plist to the copy, leaving the template's artifact the
    one its own gate accepts.
    """
    bundle = Path(bundle).resolve()
    if bundle.suffix != ".bundle" or not bundle.name.endswith(".ofx.bundle"):
        raise SystemExit(f"--bundle wants a .ofx.bundle, got {bundle}")
    executables = list(bundle.rglob("*.ofx"))
    if len(executables) != 1:
        raise RuntimeError(
            f"{bundle} holds {len(executables)} .ofx files, expected one")
    prepared = Path(output).resolve() / "bundle" / bundle.name
    if prepared.exists():
        shutil.rmtree(prepared)
    prepared.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(bundle, prepared)
    info = {
        "CFBundleDevelopmentRegion": "English",
        "CFBundleExecutable": executables[0].name,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "BNDL",
        "CFBundleSignature": "????",
        "CFBundleVersion": "1.0",
    }
    (prepared / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    return prepared


def default_threshold():
    """The bound committed beside the fixtures, or 1e-6 if it is unreadable."""
    try:
        return float(json.loads((HERE / "thresholds.json").read_text(encoding="utf-8"))
                     ["max_abs"])
    except (OSError, ValueError, KeyError, TypeError):
        return 1e-6


def parse_timers(stdout):
    """The host's per-action table, or None.

    `FinishTimers` prints one JSON object per `output!` line:
    `{"timer": NAME, "durations": {ACTION: {"secs": S, "nanos": N}}}`, which is
    `timer::Timer` serialized. Seconds are summed, because a reader wants the
    cost of "describe", not two integers.
    """
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            report = json.loads(line)
        except ValueError:
            continue
        if "timer" not in report or "durations" not in report:
            continue
        return {action: duration["secs"] + duration["nanos"] / 1e9
                for action, duration in report["durations"].items()}
    return None


def parse_probe_log(path):
    """The message probe's lines, as dicts of the fields it wrote."""
    lines = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        fields = {}
        for word in line.split():
            key, _, value = word.partition("=")
            fields[key] = value
        lines.append(fields)
    return lines


def case(name, bundle, plugin_id=PLUGIN_ID, rect=FULL, frames=(0, 1), render=None,
         **meta):
    """One command file, one output directory, and what its frames must be."""
    digits = len(str(frames[1]))
    origin = tuple((render or {}).get("input_origin", (0, 0)))
    expects = [{"file": f"{frame:0{digits}d}.exr", "rect": rect, "origin": origin}
               for frame in range(frames[0], frames[1])]
    return {"name": name, "bundle": bundle, "plugin_id": plugin_id,
            "frames": frames, "expects": expects, "render": render or {},
            "meta": meta}


def layout_cases(args):
    """Row 138: the arithmetic `openfx-runner`'s own snapshot tests cover."""
    return [
        case("base", args.bundle),
        # 4 bytes of padding in the input row and 8 in the output row: a host
        # and a plug-in that both assume stride == width disagree from row 1.
        case("rowbytes", args.bundle,
             render={"input_rowbytes": 64 * 16 + 4, "output_rowbytes": 64 * 16 + 8}),
        # The input's first pixel is at (-8,-8) and the project is the 56x56 the
        # input still covers, so the window is fully inside it and the expected
        # frame is the golden's bottom-left 56x56.
        case("origin", args.bundle, rect=(0, 0, 56, 56),
             render={"input_origin": (-8, -8), "project": (56.0, 56.0),
                     "window": (0, 0, 56, 56)}),
        # A render window smaller than the project, with and without the host
        # cropping the input to the region it asked about.
        case("window", args.bundle, rect=(8, 8, 24, 24),
             render={"window": (8, 8, 24, 24)}),
        case("roi", args.bundle, rect=(8, 8, 24, 24),
             render={"window": (8, 8, 24, 24), "crop_inputs": True}),
    ]


def sequence_cases(args):
    """Row 139: a frame range, more than one thread, and the time by name."""
    frames = (0, 9)
    return [
        case("sequence-1", args.bundle, frames=frames,
             render={"threads": 1}),
        case("sequence-4", args.bundle, frames=frames,
             render={"threads": 4}),
        # The templates ignore kOfxPropTime, so the host's own value is the
        # probe's to record: nine lines naming the time of each frame.
        case("sequence-time", args.probe, plugin_id=PROBE_PLUGIN_ID, frames=frames,
             render={"threads": 1, "window": FULL}, probe=True,
             expect_times=[float(frame) for frame in range(*frames)]),
    ]


def timer_cases(args):
    """Row 140: one accumulator per action, printed beside the frame time."""
    return [case("timers", args.bundle, render={"timers": "gain"})]


def gpu_cases(args):
    """Row 137: a device buffer from a host that is not ours."""
    return [case("gpu", args.cuda_bundle, plugin_id=CUDA_PLUGIN_ID,
                 render={"processing": "Gpu", "window": FULL},
                 runner="cuda", path_log=True)]


def message_cases(args):
    """Row 141: a host that refuses, and a control that passes only on OK."""
    return [
        case("message-ok", args.probe, plugin_id=PROBE_PLUGIN_ID,
             render={"window": FULL, "message_responses": ["OK"]},
             probe=True, message_status="ok", message_code=0),
        case("message-failed", args.probe, plugin_id=PROBE_PLUGIN_ID,
             render={"window": FULL, "message_responses": ["Failed"]},
             probe=True, message_status="failed", message_code=1),
    ]


def build_cases(args, suites):
    """Every case the named suites hold, in one fixed order."""
    built = []
    for suite in suites:
        if suite == "base":
            built.append(case("base", args.bundle))
        elif suite == "layout":
            built.extend(layout_cases(args))
        elif suite == "sequence":
            built.extend(sequence_cases(args))
        elif suite == "timers":
            built.extend(timer_cases(args))
        elif suite == "gpu":
            built.extend(gpu_cases(args))
        elif suite == "messages":
            built.extend(message_cases(args))
    seen = {}
    for spec in built:
        seen.setdefault(spec["name"], spec)
    return list(seen.values())


def build_probe(args):
    """Compile the message probe into the bundle the host loads.

    Built on demand, because it is a test artefact and not a shipped bundle:
    CMake writes an ignored `build/openfx-runner-probe`, the same way
    `tests/resolve/host-dump` is built. `--probe-bundle` names a build instead.
    """
    if args.probe_bundle:
        bundle = Path(args.probe_bundle)
        if not bundle.is_dir():
            raise NotRun(f"no probe bundle at {bundle}")
        return bundle
    ofx = Path(args.ofx_source)
    if not (ofx / "include" / "ofxImageEffect.h").is_file():
        raise NotRun(f"no OFX SDK at {ofx}; pass --ofx-source")
    build = Path(os.environ.get("OPENFX_RUNNER_PROBE_DIR",
                                ROOT / "build" / "openfx-runner-probe"))
    for command in (["cmake", "-S", str(PROBE_SOURCE), "-B", str(build),
                     f"-DOFX_SOURCE_DIR={ofx}"],
                    ["cmake", "--build", str(build), "--config", "Release"]):
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise NotRun(f"{' '.join(command[:3])} exited {result.returncode}: "
                         f"{(result.stderr or result.stdout).strip()[-400:]}")
    return build / "bundle" / "MessageProbe.ofx.bundle"


def run_case(spec, args, root, golden):
    """Write the command file, run the host, and compare what it wrote."""
    name = spec["name"]
    meta = spec["meta"]
    out = root / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    record = {"name": name, "result": "FAIL", "frames": []}
    try:
        runner = Path(args.cuda_runner if meta.get("runner") == "cuda" else args.runner)
        if not runner.is_file():
            raise NotRun(f"no runner binary at {runner}; run build-runner.sh"
                         + (" --features cuda" if meta.get("runner") == "cuda" else ""))
        if not Path(spec["bundle"]).is_dir():
            raise NotRun(f"no bundle at {spec['bundle']}")
        bundle = prepare_bundle(spec["bundle"], out)
        commands = command_file(bundle, args.source, out,
                                plugin_id=spec["plugin_id"],
                                frames=spec["frames"], **spec["render"])
        command_path = out / "commands.json"
        command_path.write_text(json.dumps(commands, indent=2) + "\n",
                                encoding="utf-8")
        environment = dict(os.environ)
        if meta.get("probe"):
            environment["MCOFX_PROBE_LOG"] = str(out / "probe.log")
        if meta.get("message_status"):
            environment["MCOFX_PROBE_MESSAGE"] = "1"
        if meta.get("path_log"):
            environment["MCOFX_PATH_LOG"] = str(out / "path.log")
        started = time.time()
        result = subprocess.run(
            [str(runner), "--errors", str(out / "errors.log"),
             "run", str(command_path)],
            capture_output=True, text=True, env=environment)
        record["seconds"] = round(time.time() - started, 3)
        record["exit_code"] = result.returncode
        record["stdout"] = result.stdout[-4000:]
        record["stderr"] = result.stderr[-4000:]
        record["commands"] = commands
        if result.returncode != 0:
            raise RuntimeError(
                f"the host exited {result.returncode}: "
                f"{result.stderr.strip() or result.stdout.strip()}")

        for expect in spec["expects"]:
            frame = out / expect["file"]
            if not frame.is_file():
                raise RuntimeError(f"the host wrote no {frame.name}")
            expected = crop(golden, 64, 64, expect["rect"], expect["origin"])
            _, _, rendered = decode_float(frame)
            mae, worst, alpha_mae, alpha_worst = compare(expected, rendered)
            record["frames"].append(
                {"file": frame.name, "window": list(expect["rect"]),
                 "origin": list(expect["origin"]),
                 "values": len(rendered), "mae": mae, "max": worst,
                 "alpha_mae": alpha_mae, "alpha_max": alpha_worst,
                 "result": "PASS" if worst <= args.threshold
                 and alpha_worst <= args.threshold else "FAIL"})
        record["mae"] = max(frame["mae"] for frame in record["frames"])
        record["max"] = max(frame["max"] for frame in record["frames"])
        record["alpha_max"] = max(frame["alpha_max"] for frame in record["frames"])

        if meta.get("path_log"):
            path_log = out / "path.log"
            if not path_log.is_file():
                raise RuntimeError("the plug-in wrote no $MCOFX_PATH_LOG")
            lines = path_log.read_text(encoding="utf-8").splitlines()
            record["path_log"] = lines
            if not lines[0].startswith("CUDA "):
                raise RuntimeError(f"the render declared '{lines[0]}', not CUDA")
            if "stream=none" not in lines[0]:
                raise RuntimeError(
                    f"the host supplied a stream: '{lines[0]}' - the GPU case "
                    "exists to render the no-stream branch")

        if meta.get("probe"):
            probe_log = out / "probe.log"
            if not probe_log.is_file():
                raise RuntimeError("the probe wrote no $MCOFX_PROBE_LOG")
            lines = parse_probe_log(probe_log)
            record["probe"] = probe_log.read_text(encoding="utf-8").splitlines()

        if meta.get("message_status"):
            messages = [line for line in lines if "message" in line]
            if len(messages) != 1:
                raise RuntimeError(
                    f"the probe logged {len(messages)} render(s), expected one")
            got = messages[0]["message"]
            code = int(messages[0]["status"])
            if got != meta["message_status"] or code != meta["message_code"]:
                raise RuntimeError(
                    f"the host answered '{got}' ({code}) where the command file "
                    f"asked for '{meta['message_status']}' "
                    f"({meta['message_code']})")

        if meta.get("expect_times") is not None:
            times = sorted(float(line["time"]) for line in lines if "time" in line)
            if times != meta["expect_times"]:
                raise RuntimeError(
                    f"the host passed times {times}, expected {meta['expect_times']}")
            record["times"] = times

        if spec["render"].get("timers"):
            record["actions"] = parse_timers(result.stdout)
            if not record["actions"]:
                raise RuntimeError("FinishTimers printed no table")
            # The host times every action it calls, keyed by the OFX action
            # string, so the descriptor and the render are separate rows.
            for action in ("OfxActionDescribe", "OfxImageEffectActionRender"):
                if action not in record["actions"]:
                    raise RuntimeError(f"the table names no {action}")
            if not record["actions"]["OfxImageEffectActionRender"] > 0:
                raise RuntimeError("the render action is timed at zero")

        failed = [frame for frame in record["frames"] if frame["result"] != "PASS"]
        record["result"] = "PASS" if not failed else "FAIL"
        if failed:
            raise RuntimeError(
                f"{len(failed)} frame(s) over threshold {args.threshold:g}")
    except NotRun as error:
        record["result"] = "NOT RUN"
        record["reason"] = str(error)
    except Exception as error:
        record["result"] = "FAIL"
        record["error"] = f"{type(error).__name__}: {error}"
    return record


def overall_result(records):
    """PASS only when every case rendered and compared; NOT RUN is not a pass."""
    return "PASS" if records and all(record["result"] == "PASS" for record in records) else "FAIL"


def summarise(record):
    """One line per case: what it compared, not only whether it passed."""
    if record["result"] == "NOT RUN":
        return f"NOT RUN  {record['reason']}"
    if record.get("error"):
        return f"FAIL     {record['error']}"
    count = len(record["frames"])
    detail = (f"{count} frame(s)  mae {record['mae']:.3g}, max {record['max']:.3g}, "
              f"alpha max {record['alpha_max']:.3g}")
    if record.get("times"):
        detail += f", times {record['times'][0]:g}..{record['times'][-1]:g}"
    return f"{record['result']:<8} {detail}"


def selftest():
    cases = []

    def case(name, run, want):
        cases.append((name, run, want))

    case("identical frames pass",
         lambda: compare([0.0] * 8, [0.0] * 8)[1], 0.0)
    case("a doubled frame fails",
         lambda: compare([0.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0])[1], 1.0)
    case("alpha is compared too",
         lambda: compare([0.0, 0.0, 0.0, 1.0], [0.0, 0.0, 0.0, 0.5])[3], 0.5)
    case("a size mismatch raises",
         lambda: compare([0.0] * 8, [0.0] * 4), None)

    # The window arithmetic. A 2x2 frame whose rows are distinguishable says
    # whether `crop` selects the bottom-left pixel and whether the full window
    # is the identity, which are the two facts every layout case rests on.
    frame = [float(index) for index in range(16)]
    case("the full window is the frame itself",
         lambda: crop(frame, 2, 2, (0, 0, 2, 2)), frame)
    case("a one-pixel window is the bottom-left pixel",
         lambda: crop(frame, 2, 2, (0, 0, 1, 1)), [8.0, 9.0, 10.0, 11.0])
    # A source whose bounds start at (-1,0): the window's (0,0) is the source's
    # (1,0), the top-right pixel of a 2x2 frame.
    case("a window is addressed from the input's origin",
         lambda: crop(frame, 2, 2, (0, 0, 1, 1), (-1, 0)), [12.0, 13.0, 14.0, 15.0])
    case("a window outside the frame raises",
         lambda: crop(frame, 2, 2, (0, 0, 3, 2)), None)

    # The timer parser: two integers become seconds, and a line that is not a
    # timer object is not the table.
    timer = json.dumps({"timer": "gain",
                        "durations": {"OfxActionRender": {"secs": 1,
                                                          "nanos": 500000000}}})
    case("nanos are seconds",
         lambda: parse_timers(timer)["OfxActionRender"], 1.5)
    case("a log line is not a timer table",
         lambda: parse_timers('{"message_type": "OfxMessageLog"}') is None, True)
    case("a run with only NOT RUN cases is not a pass",
         lambda: overall_result([{"result": "NOT RUN", "reason": "no runner"}]), "FAIL")
    case("a run with one passing case is a pass",
         lambda: overall_result([{"result": "PASS"}]), "PASS")

    failed = 0
    for index, (name, run, want) in enumerate(cases, 1):
        try:
            got = run()
            ok = got == want if want is not None else False
            detail = f"{got!r}"
        except Exception as error:  # a check that raises is a failed check
            ok, detail = (want is None), f"raised {type(error).__name__}: {error}"
        print(f"case {index}: {name} ... {'ok' if ok else 'FAILED'} ({detail})")
        failed += 0 if ok else 1
    print(f"self-test: {failed} case(s) failed")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="the reference gain through openfx-runner")
    parser.add_argument("--runner", help="the openfx-runner binary")
    parser.add_argument("--bundle", help="the .ofx.bundle to load")
    parser.add_argument("--cuda-runner",
                        help="the host built with --features cuda (suite gpu)")
    parser.add_argument("--cuda-bundle",
                        default=str(ROOT / "templates" / "minimal-cuda-ofx" / "build"
                                    / "bundle" / "MinimalCudaGain.ofx.bundle"),
                        help="the CUDA template's bundle (suite gpu)")
    parser.add_argument("--probe-bundle",
                        help="a built MessageProbe.ofx.bundle instead of building one")
    parser.add_argument("--ofx-source",
                        default=os.environ.get("OFX_SOURCE_DIR", str(ROOT / ".ofx-ref")),
                        help="the openfx checkout the probe is built against")
    parser.add_argument("--source", default=str(FIXTURES / "source.exr"),
                        help="the EXR the runner reads")
    parser.add_argument("--golden", default=str(FIXTURES / "golden.exr"),
                        help="the expected frame: source x 2 in every channel")
    parser.add_argument("--out", default=str(HERE / "frames"),
                        help="where each case writes its frame")
    parser.add_argument("--threshold", type=float, default=default_threshold(),
                        help="the largest absolute difference per channel "
                             "(default: max_abs in thresholds.json)")
    parser.add_argument("--suite", default="base",
                        help="comma list of " + ", ".join(SUITES) + ", or all")
    parser.add_argument("--json", help="write the report here")
    parser.add_argument("--selftest", action="store_true",
                        help="check the comparator without a host")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.runner or not args.bundle:
        parser.error("--runner and --bundle are required unless --selftest")

    suites = [part.strip() for part in args.suite.split(",") if part.strip()]
    if "all" in suites:
        suites = list(SUITES)
    unknown = [suite for suite in suites if suite not in SUITES]
    if unknown:
        parser.error(f"unknown suite(s): {', '.join(unknown)}")

    report = {"host": "openfx-runner", "runner": str(args.runner),
              "bundle": str(args.bundle),
              "source": str(args.source), "golden": str(args.golden),
              "threshold": args.threshold, "suites": suites,
              "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        if not Path(args.source).is_file():
            raise NotRun(f"no source at {args.source}")
        if not Path(args.golden).is_file():
            raise NotRun(f"no golden at {args.golden}")

        if "sequence" in suites or "messages" in suites:
            args.probe = build_probe(args)
        root = Path(args.out)
        root.mkdir(parents=True, exist_ok=True)
        _, _, golden = decode_float(args.golden)

        records = []
        for spec in build_cases(args, suites):
            record = run_case(spec, args, root, golden)
            records.append(record)
            print(f"  {record['name']:<14}{summarise(record)}")
        report["cases"] = records
        report["result"] = overall_result(records)
        base = next((record for record in records
                     if record["name"] == "base" and record["result"] == "PASS"), None)
        if base:
            report.update({"file": str(root / "base" / base["frames"][0]["file"]),
                           "mae": base["mae"], "max": base["max"],
                           "alpha_mae": base["frames"][0]["alpha_mae"],
                           "alpha_max": base["alpha_max"]})
        print(f"  {len(records)} case(s), {report['result'].lower()}")
    except Exception as error:
        report["result"] = "FAIL"
        report["error"] = f"{type(error).__name__}: {error}"
        print(f"  error     fail     {report['error']}")

    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {path}")
    return 0 if report.get("result") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
