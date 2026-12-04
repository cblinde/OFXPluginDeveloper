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

    python3 tests/openfx-runner/run.py \
        --runner build/openfx-runner/target/release/openfx-runner \
        --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
        --json evidence/2026-12-05-windows/openfx-runner-report.json

`--selftest` proves the comparator can fail without a host or a decoder.
"""

import argparse
import json
import plistlib
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
PLUGIN_ID = "com.ofxplugindeveloper.referencegain"


class NotRun(RuntimeError):
    """The host or the decoder is not here; the report says so by name."""


def decode_float(path):
    """The EXR's pixels as gbrapf32le floats, through ffmpeg."""
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
         "-f", "rawvideo", "-pix_fmt", "gbrapf32le", "-"],
        capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg could not decode {path}: "
            f"{result.stderr.decode('utf-8', 'replace').strip()}")
    if not result.stdout:
        raise RuntimeError(f"ffmpeg decoded no pixels from {path}")
    return struct.unpack(f"<{len(result.stdout) // 4}f", result.stdout)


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


def command_file(bundle, source, output):
    """The JSON the runner's README documents, for this bundle and source."""
    bundle = Path(bundle).resolve()
    if bundle.suffix != ".bundle" or not bundle.name.endswith(".ofx.bundle"):
        raise SystemExit(f"--bundle wants a .ofx.bundle, got {bundle}")
    stem = bundle.name[: -len(".ofx.bundle")]
    parent = bundle.parent
    return [
        {"type": "CreatePlugin",
         "bundle_name": str(parent / stem),
         "plugin_name": PLUGIN_ID},
        {"type": "CreateInstance", "plugin_name": PLUGIN_ID,
         "instance_name": "gain", "context": "Filter"},
        {"type": "SetParams", "instance_name": "gain",
         "values": [["gain", {"type": "Double", "v": 2.0}]],
         "call_instance_changed": False},
        {"type": "Render", "instance_name": "gain",
         "inputs": {"Source": {"filename": str(Path(source).resolve())}},
         "output_directory": str(Path(output).resolve()),
         "layout": {"project_dims": [64.0, 64.0]},
         "frame_range": [0, 1], "processing": {"MultiThread": 1}},
        {"type": "DestroyInstance", "instance_name": "gain"},
        {"type": "UnloadPlugin", "plugin_name": PLUGIN_ID},
    ]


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


def newest_exr(directory, before):
    """The frame this run wrote: an EXR that is new or changed."""
    fresh = []
    for path in Path(directory).glob("*.exr"):
        stat = path.stat()
        if before.get(path.name) != (stat.st_mtime_ns, stat.st_size):
            fresh.append(path)
    if not fresh:
        raise RuntimeError(f"the host wrote no new EXR in {directory}")
    return max(fresh, key=lambda path: path.stat().st_mtime_ns)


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
    parser = argparse.ArgumentParser(description="reference gain through openfx-runner")
    parser.add_argument("--runner", required=False,
                        help="the openfx-runner binary")
    parser.add_argument("--bundle", required=False,
                        help="the .ofx.bundle to load")
    parser.add_argument("--source", default=str(FIXTURES / "source.exr"),
                        help="the EXR the runner reads")
    parser.add_argument("--golden", default=str(FIXTURES / "golden.exr"),
                        help="the expected frame: source x 2 in every channel")
    parser.add_argument("--out", default=str(HERE / "frames"),
                        help="where the runner writes its frame")
    parser.add_argument("--threshold", type=float, default=1e-6,
                        help="the largest absolute difference per channel")
    parser.add_argument("--json", help="write the report here")
    parser.add_argument("--selftest", action="store_true",
                        help="check the comparator without a host")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.runner or not args.bundle:
        parser.error("--runner and --bundle are required unless --selftest")

    runner = Path(args.runner)
    built = Path(args.bundle)
    bundle = built
    report = {"host": "openfx-runner", "bundle": str(built),
              "source": str(args.source), "golden": str(args.golden),
              "threshold": args.threshold, "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        if not runner.is_file():
            raise NotRun(f"no runner binary at {runner}; run build-runner.sh")
        if not built.is_dir():
            raise NotRun(f"no bundle at {built}")
        if not Path(args.source).is_file():
            raise NotRun(f"no source at {args.source}")
        if not Path(args.golden).is_file():
            raise NotRun(f"no golden at {args.golden}")

        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        bundle = prepare_bundle(built, out)
        report["bundle"] = str(bundle)
        before = {path.name: (path.stat().st_mtime_ns, path.stat().st_size)
                  for path in out.glob("*.exr")}
        commands = command_file(bundle, args.source, out)
        command_path = out / "commands.json"
        command_path.write_text(json.dumps(commands, indent=2) + "\n", encoding="utf-8")
        errors = out / "errors.log"
        result = subprocess.run(
            [str(runner), "--errors", str(errors), "run", str(command_path)],
            capture_output=True, text=True)
        report["commands"] = commands
        report["exit_code"] = result.returncode
        report["stdout"] = result.stdout[-4000:]
        report["stderr"] = result.stderr[-4000:]
        if result.returncode != 0:
            raise RuntimeError(
                f"the host exited {result.returncode}: "
                f"{result.stderr.strip() or result.stdout.strip()}")

        frame = newest_exr(out, before)
        expected = decode_float(args.golden)
        rendered = decode_float(frame)
        mae, worst, alpha_mae, alpha_worst = compare(expected, rendered)
        report.update({"file": str(frame), "values": len(rendered),
                       "mae": mae, "max": worst,
                       "alpha_mae": alpha_mae, "alpha_max": alpha_worst,
                       "result": "PASS" if worst <= args.threshold
                       and alpha_worst <= args.threshold else "FAIL"})
        print(f"  render    pass     {frame.name}")
        print(f"  compare   {report['result'].lower():<8} mae {mae:.3g}, max {worst:.3g}, "
              f"alpha max {alpha_worst:.3g} (threshold {args.threshold:g})")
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
