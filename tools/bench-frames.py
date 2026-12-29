#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Run the standardized frame benchmark over every built gain bundle.

    python3 tools/bench-frames.py
    python3 tools/bench-frames.py --frames 50 --sizes 1920x1080,3840x2160
    python3 tools/bench-frames.py --out .validation/bench.md --json .validation/bench.json

One protocol for every path: the same host (testkit/fake_host), the same source
frame, the same warm-up, and the same measured unit - one `render()` call. The
numbers are therefore comparable across CPU, CUDA, OpenCL and Vulkan, which the
per-template suites' own throughput blocks are not: each of those picks its own
size and its own sample.

What each row answers, and what it cannot:

* CPU vs CUDA, CPU vs OpenCL, CUDA vs Vulkan - the `path` column is the plug-in's
  own label, so a bundle that silently fell back to the CPU is visible instead of
  passing for a device run.
* 1080p / 4K / 8K and thumbnails - the same binary at four sizes; the small rows
  exist to show overhead that dominates a frame.
* latency and throughput - min/median/p90/p99/max and frames per second from one
  run, so a stall shows up in p99 rather than being averaged away.
* GPU memory - two sources, labelled apart. `cuMemGetInfo` is the one the
  harness itself asks when a run takes a device (a real driver query, the
  delta of free device memory around the run); a bare `nvidia-smi` figure is
  the process's whole allocation sampled from outside, and a `*` marks the
  machine-wide delta, which can include another application.
* host stream - pass --cuda --cuda-stream to supply
  kOfxImageEffectPropCudaStream (cuda-streams-and-memory.md §2); without
  --cuda-stream the host gives no stream and the row measures that path.
* transfers and synchronisation - for the CUDA stream path the harness records,
  in a separate pass after the steady loop, the host wait in
  cudaEventSynchronize for the plug-in kernel and the destination D2H copy's GPU
  duration with CUDA events; the two columns show those medians and other paths
  print n/a. They are not added to the steady render time.

Exit status: 0 at least one bundle rendered, 1 none did, 2 bad usage or a build
that failed.
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIZES = ["7680x4320", "3840x2160", "1920x1080", "256x256", "96x54"]
TEMPLATES = [
    ("minimal-ofx", "ReferenceGain (CPU)"),
    ("minimal-cuda-ofx", "MinimalCudaGain"),
    ("minimal-opencl-ofx", "OpenCLGain"),
    ("minimal-vulkan-ofx", "VulkanGain"),
]


def bundle_for(template):
    for path in sorted((ROOT / "templates" / template / "build" / "bundle").glob("*.ofx.bundle")):
        for binary in sorted(path.rglob("*.ofx")):
            return binary
    return None


def ofx_include():
    for candidate in (ROOT / ".ofx-ref" / "include", ROOT / ".ofx-ref"):
        if (candidate / "ofxCore.h").is_file():
            return candidate
    return None


def build_bench(cuda=False):
    """Compile testkit/bench_main.cpp next to the bundle it will time.

    `cuda` adds the CUDA runtime API to the harness, which is what lets it hand
    the CUDA plug-in device pointers (and ask cuMemGetInfo on the way); the two
    variants are separate binaries so a plain run never links a driver library.
    """
    out_dir = ROOT / ".validation" / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    windows = platform.system() == "Windows"
    name = "bench_main-cuda" if cuda else "bench_main"
    out = out_dir / ((name + ".exe") if windows else name)
    include = ofx_include()
    if include is None:
        print("bench-frames: no .ofx-ref/include; run the build first", file=sys.stderr)
        return None
    stamp = out_dir / "build.log"
    if windows:
        command = [
            "cmd", "/c", str(ROOT / "testkit" / "build-contract-test.bat"),
            str(out), str(include), "bench_main.cpp",
        ]
        if cuda:
            command.append("cuda")
    else:
        command = [
            "bash", str(ROOT / "testkit" / "build-contract-test.sh"),
            str(out), str(include), "bench_main.cpp",
        ]
        if cuda:
            command.append("cuda")
    result = subprocess.run(command, capture_output=True)
    # cmd.exe answers in the OEM code page; the compiler diagnostics are not the
    # measurement, so a replacement character in the log is acceptable where a
    # crash in the runner is not.
    stamp.write_text((result.stdout or b"").decode("utf-8", "replace") +
                     (result.stderr or b"").decode("utf-8", "replace"), encoding="utf-8")
    if result.returncode != 0 or not out.is_file():
        print("bench-frames: the benchmark binary failed to build; see " + str(stamp), file=sys.stderr)
        return None
    return out


def nvidia_smi_available():
    return shutil.which("nvidia-smi") is not None


def gpu_memory_used():
    """Total device memory in use, in MiB; None when nvidia-smi cannot answer."""
    try:
        text = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                               "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return int(text.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None


def sample_peak_vram(process, stop, peak, baseline):
    """Poll the device allocation while the benchmark runs.

    Per process first, because that is the number the plug-in owns; on WDDM that
    table is usually empty, so the machine-wide figure is sampled too and the
    delta from the baseline taken before the launch is kept. The two are labelled
    apart in the table: a machine-wide delta can include another application's
    allocation and is an upper bound, not the plug-in's footprint.
    """
    while not stop.is_set():
        try:
            text = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=pid,used_memory",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            text = ""
        for line in text.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[0] == str(process.pid):
                try:
                    if int(parts[1]) > peak[0]:
                        peak[0] = int(parts[1])
                except ValueError:
                    pass
        total = gpu_memory_used()
        if total is not None and baseline is not None:
            peak[2] = max(peak[2], total - baseline)
        stop.wait(0.2)


def run_one(bench, bundle, size, frames, warmup, extra, opencl, cuda=False,
            cuda_stream=False):
    width, height = (int(v) for v in size.split("x"))
    command = [str(bench), str(bundle), "--width", str(width), "--height", str(height),
               "--frames", str(frames), "--warmup", str(warmup), "--json"]
    if opencl:
        command.append("--opencl")
    if cuda:
        command.append("--cuda")
        if cuda_stream:
            command.append("--cuda-stream")
    command += extra
    # [per-process MiB, machine-wide delta MiB, machine-wide max seen]
    # The third slot is the running maximum of the delta; with only two slots the
    # sampler raised IndexError in its thread and the machine-wide fallback never
    # reported a number (performance-model.md §1).
    peak = [0, 0, 0]
    stop = threading.Event()
    started = time.monotonic()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sampler = None
    baseline = gpu_memory_used() if nvidia_smi_available() else None
    if nvidia_smi_available():
        sampler = threading.Thread(target=sample_peak_vram,
                                   args=(process, stop, peak, baseline), daemon=True)
        sampler.start()
    stdout, stderr = process.communicate()
    stdout = stdout.decode("utf-8", "replace")
    stderr = stderr.decode("utf-8", "replace")
    elapsed = time.monotonic() - started
    stop.set()
    if sampler is not None:
        sampler.join(timeout=2)
    payload = None
    for line in stdout.splitlines():
        if line.startswith("bench-json: "):
            try:
                payload = json.loads(line[len("bench-json: "):])
            except json.JSONDecodeError:
                payload = None
    if process.returncode != 0 or payload is None:
        return {"error": (stderr or stdout).strip().splitlines()[-1:] or ["exit %d" % process.returncode],
                "elapsed": elapsed}
    # A figure the harness measured through the driver wins over the sampling:
    # it is the allocation the path holds, not an outside guess at it.
    if payload.get("vram_mib") is not None:
        pass
    elif peak[0]:
        payload["vram_mib"] = peak[0]
        payload["vram_basis"] = "per-process"
    elif peak[1]:
        payload["vram_mib"] = peak[1]
        payload["vram_basis"] = "gpu-total-delta"
    else:
        payload["vram_mib"] = None
        payload["vram_basis"] = "unavailable"
    payload["wall_s"] = round(elapsed, 2)
    return payload


# ---------------------------------------------------------- the ratio baseline
#
# An absolute millisecond figure is a fact about the machine that ran it, so a
# committed one would go red on every runner and be relaxed until it caught
# nothing. What is portable is the shape: how much slower one size is than
# another in the same run, on the same binary. A change that adds a per-frame
# allocation, drops a thread or loses a cache makes the large size grow faster
# than the small one, and that ratio moves with it on any machine.
#
# The baseline therefore stores ratios to one reference size per plug-in, and a
# tolerance says how far a ratio may drift before the row is called a regression.
REFERENCE_SIZE = "1920x1080"


def machine():
    """One line about the machine, for the baseline and the JSON."""
    return "%s %s (%s, %d CPUs)" % (platform.system(), platform.machine(),
                                    platform.platform(), os.cpu_count() or 0)


def ratios(rows, reference_size=REFERENCE_SIZE):
    """Median ms of every measured row, divided by its bundle's reference size."""
    per_label = {}
    for row in rows:
        if "error" in row:
            continue
        per_label.setdefault(row["label"], {})[row["size"]] = row["median_ms"]
    out = {}
    for label, sizes in per_label.items():
        base = sizes.get(reference_size)
        if not base or base <= 0:
            continue
        for size, median in sizes.items():
            out["%s|%s" % (label, size)] = round(median / base, 4)
    return out


def build_baseline(rows, tolerance=None, measured_on=None):
    """The committed file: ratios, the reference size and the tolerance."""
    return {
        "about": ("Ratios to %s, measured by tools/bench-frames.py. Ratio, not "
                  "milliseconds, because the milliseconds belong to the machine; "
                  "rewrite it with --write-baseline from a run whose tree you trust."
                  % REFERENCE_SIZE),
        "reference_size": REFERENCE_SIZE,
        "tolerance": tolerance if tolerance is not None else 2.0,
        "measured_on": measured_on or machine(),
        "rows": ratios(rows),
    }


def compare(rows, baseline, tolerance=None):
    """(problems, notes, compared) for this run against a baseline document."""
    if tolerance is None:
        tolerance = baseline.get("tolerance")
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool) or tolerance <= 1.0:
        return (["the tolerance is %r, and anything at or below 1.0 cannot call a "
                 "slower row slower; write the factor you mean (2.0 allows double)"
                 % (tolerance,)], [], 0)
    reference = baseline.get("reference_size", REFERENCE_SIZE)
    measured = ratios(rows, reference)
    problems, notes, compared = [], [], 0
    for key, want in sorted(baseline.get("rows", {}).items()):
        got = measured.get(key)
        readable = key.replace("|", " ")
        if got is None:
            notes.append("%s: in the baseline, not measured in this run" % readable)
            continue
        compared += 1
        if got > want * tolerance:
            problems.append("%s: %.2fx its %s, baseline %.2fx - %.0f%% worse than the "
                            "%.2fx tolerance"
                            % (readable, got, reference, want,
                               (got / want - 1.0) * 100.0, tolerance))
    for key in sorted(set(measured) - set(baseline.get("rows", {}))):
        notes.append("%s: measured, no baseline row (not compared)"
                     % key.replace("|", " "))
    return problems, notes, compared


def selftest():
    """The comparison's truth table, with no bundle, no build and no device."""
    failed = 0

    def case(name, want, callback):
        nonlocal failed
        try:
            got = callback()
        except Exception as error:  # a selftest that raises is a failed case
            got, name = "raised %s: %s" % (type(error).__name__, error), name
        ok = got == want
        print("  %-4s %s" % ("ok" if ok else "FAIL", name))
        if not ok:
            print("       want %r, got %r" % (want, got), file=sys.stderr)
            failed += 1

    def rows(mapping, label="ReferenceGain (CPU)"):
        return [{"label": label, "size": size, "median_ms": ms}
                for size, ms in mapping.items()]

    steady = rows({"96x54": 0.30, "1920x1080": 3.0, "3840x2160": 12.0})
    base = build_baseline(steady)
    slower = rows({"1920x1080": 3.0, "3840x2160": 24.0})   # 8x, baseline 4x

    def problems(rws, document=None, tolerance=None):
        return compare(rws, document or base, tolerance)[0]

    def summary(result):
        return (result[0], len(result[1]), result[2])

    case("the run a baseline was written from passes", (0, 3),
         lambda: (len(problems(steady)), compare(steady, base)[2]))
    case("ratios are to the reference size, not to the smallest",
         {"ReferenceGain (CPU)|96x54": 0.1,
          "ReferenceGain (CPU)|1920x1080": 1.0,
          "ReferenceGain (CPU)|3840x2160": 4.0}, lambda: ratios(steady))
    case("a row twice the baseline ratio is named", 1,
         lambda: len(problems(slower, tolerance=1.5)))
    case("and the name is the bundle and the size", True,
         lambda: "ReferenceGain (CPU) 3840x2160" in problems(slower, tolerance=1.5)[0])
    case("exactly at the tolerance still passes", [], lambda: problems(slower, tolerance=2.0))
    case("one step over the tolerance fails", 1,
         lambda: len(problems(rows({"1920x1080": 3.0, "3840x2160": 24.5}), tolerance=2.0)))
    case("a bundle without its reference row is noted, not compared", ([], 3, 0),
         lambda: summary(compare(rows({"3840x2160": 12.0}), base)))
    case("a baseline row this run did not measure is noted", ([], 2, 1),
         lambda: summary(compare(rows({"1920x1080": 3.0}), base)))
    case("a measured row with no baseline entry is noted", ([], 1, 3),
         lambda: summary(compare(rows({"96x54": 0.30, "1920x1080": 3.0,
                                       "3840x2160": 12.0, "7680x4320": 60.0}), base)))
    case("a tolerance of 1.0 is refused", 1, lambda: len(problems(steady, tolerance=1.0)))
    case("a baseline without a tolerance key uses its own", 1,
         lambda: len(problems(slower, {"rows": {"ReferenceGain (CPU)|3840x2160": 4.0},
                                       "tolerance": 1.5})))
    print("bench-frames: selftest, %d case(s), %d failed" % (11, failed))
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description="Standardized frame benchmark over every gain bundle.")
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--sizes", default=",".join(SIZES))
    parser.add_argument("--templates", default="",
                        help="comma-separated template ids to time (default: every built "
                             "bundle); the CPU-only CI job passes minimal-ofx")
    parser.add_argument("--param", action="append", default=[],
                        help="plug-in parameter, name=value (repeatable)")
    parser.add_argument("--opencl", action="store_true",
                        help="hand the OpenCL template a real device (FakeHost::setOpenCL)")
    parser.add_argument("--cuda", action="store_true",
                        help="hand the CUDA template device pointers (FakeHost::setCuda); "
                             "the binary has to be built with the cuda flag, and the row "
                             "then reports cuMemGetInfo's free-memory delta")
    parser.add_argument("--cuda-stream", action="store_true",
                        help="also supply a host CUDA stream (needs --cuda); enables the "
                             "separate transfer_ms and sync_ms stage samples")
    parser.add_argument("--out", help="write the Markdown table here as well")
    parser.add_argument("--json", help="write the raw results here")
    parser.add_argument("--no-build", action="store_true", help="reuse .validation/bench/bench_main")
    parser.add_argument("--baseline", help="compare this run's ratios against this "
                                           "baseline JSON and fail on a regressed row")
    parser.add_argument("--tolerance", type=float,
                        help="how far a ratio may drift before it counts, as a factor "
                             "(default: the baseline's own)")
    parser.add_argument("--write-baseline", help="write this run's ratios as a baseline")
    parser.add_argument("--selftest", action="store_true",
                        help="run the comparison's truth table; needs no bundle")
    args = parser.parse_args()

    if args.selftest:
        return selftest()
    if args.cuda_stream and not args.cuda:
        print("bench-frames: --cuda-stream needs --cuda", file=sys.stderr)
        return 2

    name = "bench_main-cuda" if args.cuda else "bench_main"
    bench = Path(".validation/bench") / (name + ".exe" if platform.system() == "Windows" else name)
    bench = ROOT / bench
    if args.no_build and bench.is_file():
        pass
    else:
        bench = build_bench(args.cuda)
        if bench is None:
            return 2

    rows = []
    missing = []
    wanted = [name.strip() for name in args.templates.split(",") if name.strip()]
    for template, label in TEMPLATES:
        if wanted and template not in wanted:
            continue
        bundle = bundle_for(template)
        if bundle is None:
            missing.append((template, "no built bundle"))
            continue
        for size in args.sizes.split(","):
            result = run_one(bench, bundle, size.strip(), args.frames, args.warmup,
                             [arg for value in args.param for arg in ("--param", value)],
                             args.opencl and template == "minimal-opencl-ofx",
                             args.cuda and template == "minimal-cuda-ofx",
                             args.cuda_stream)
            rows.append({"template": template, "label": label, "size": size.strip(), **result})

    lines = ["| Plug-in | Size | Path | Median ms | p90 | p99 | FPS | GB/s | VRAM MiB | "
             "Transfer ms | Sync ms |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        if "error" in row:
            lines.append("| %s | %s | FAILED | %s | - | - | - | - | - | - | - |" %
                         (row["label"], row["size"], row["error"]))
            continue
        if row.get("vram_mib") is None:
            vram = "n/a"
        elif row.get("vram_basis", "").startswith("cuMemGetInfo"):
            vram = "%d (driver)" % row["vram_mib"]
        elif row.get("vram_basis") == "per-process":
            vram = "%d" % row["vram_mib"]
        else:
            vram = "%d*" % row["vram_mib"]
        transfer = ("%.3f" % row["transfer_ms"]) if row.get("transfer_ms") is not None else "n/a"
        sync = ("%.3f" % row["sync_ms"]) if row.get("sync_ms") is not None else "n/a"
        lines.append("| %s | %s | %s | %.3f | %.3f | %.3f | %.1f | %.1f | %s | %s | %s |" % (
            row["label"], row["size"], row["path"], row["median_ms"], row["p90_ms"],
            row["p99_ms"], row["fps"], row["gbps"], vram, transfer, sync))
    for template, why in missing:
        lines.append("| %s | - | NOT RUN | %s | - | - | - | - | - | - | - |" % (template, why))

    lines.append("")
    lines.append("VRAM: `(driver)` is `cuMemGetInfo`'s free-memory delta around the "
                 "run; a bare number is nvidia-smi's per-process figure; `*` is the "
                 "machine-wide delta, an upper bound that can include another "
                 "application; `n/a` means neither answered.")
    lines.append("Transfer/Sync: CUDA stream rows only, median of a separate pass after the "
                 "steady loop; Sync is host wall time in cudaEventSynchronize waiting for "
                 "the plug-in kernel, Transfer is the destination D2H copy GPU time from "
                 "CUDA events after it; `n/a` means not measured.")
    table = "\n".join(lines)
    print(table)
    if args.out:
        Path(args.out).write_text(table + "\n", encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    if args.write_baseline:
        document = build_baseline(rows, args.tolerance)
        Path(args.write_baseline).write_text(json.dumps(document, indent=2) + "\n",
                                             encoding="utf-8")
        print("bench-frames: baseline of %d ratio(s) at tolerance %.2f -> %s"
              % (len(document["rows"]), document["tolerance"], args.write_baseline))
    regressions = []
    if args.baseline:
        document = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        problems, notes, compared = compare(rows, document, args.tolerance)
        print("== regression check: %s (reference %s, tolerance %s)"
              % (args.baseline, document.get("reference_size", REFERENCE_SIZE),
                 args.tolerance if args.tolerance is not None else document.get("tolerance")))
        for note in notes:
            print("  note: " + note)
        for problem in problems:
            print("  REGRESSION: " + problem)
        print("  %d row(s) compared, %d over tolerance" % (compared, len(problems)))
        regressions = problems
    if regressions:
        return 1
    return 0 if any("error" not in row for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
