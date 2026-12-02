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
* host stream vs own stream - NOT measured: the fake host supplies no
  kOfxImageEffectPropCudaStream (backlog row 107).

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


def run_one(bench, bundle, size, frames, warmup, extra, opencl, cuda=False):
    width, height = (int(v) for v in size.split("x"))
    command = [str(bench), str(bundle), "--width", str(width), "--height", str(height),
               "--frames", str(frames), "--warmup", str(warmup), "--json"]
    if opencl:
        command.append("--opencl")
    if cuda:
        command.append("--cuda")
    command += extra
    # [per-process MiB, machine-wide delta MiB, machine-wide max seen]
    # The third slot is the running maximum of the delta; with only two slots the
    # sampler raised IndexError in its thread and the machine-wide fallback never
    # reported a number (row 108).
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


def main():
    parser = argparse.ArgumentParser(description="Standardized frame benchmark over every gain bundle.")
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--sizes", default=",".join(SIZES))
    parser.add_argument("--param", action="append", default=[],
                        help="plug-in parameter, name=value (repeatable)")
    parser.add_argument("--opencl", action="store_true",
                        help="hand the OpenCL template a real device (FakeHost::setOpenCL)")
    parser.add_argument("--cuda", action="store_true",
                        help="hand the CUDA template device pointers (FakeHost::setCuda); "
                             "the binary has to be built with the cuda flag, and the row "
                             "then reports cuMemGetInfo's free-memory delta")
    parser.add_argument("--out", help="write the Markdown table here as well")
    parser.add_argument("--json", help="write the raw results here")
    parser.add_argument("--no-build", action="store_true", help="reuse .validation/bench/bench_main")
    args = parser.parse_args()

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
    for template, label in TEMPLATES:
        bundle = bundle_for(template)
        if bundle is None:
            missing.append((template, "no built bundle"))
            continue
        for size in args.sizes.split(","):
            result = run_one(bench, bundle, size.strip(), args.frames, args.warmup,
                             [arg for value in args.param for arg in ("--param", value)],
                             args.opencl and template == "minimal-opencl-ofx",
                             args.cuda and template == "minimal-cuda-ofx")
            rows.append({"template": template, "label": label, "size": size.strip(), **result})

    lines = ["| Plug-in | Size | Path | Median ms | p90 | p99 | FPS | GB/s | VRAM MiB |",
             "|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        if "error" in row:
            lines.append("| %s | %s | FAILED | %s | - | - | - | - | - |" %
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
        lines.append("| %s | %s | %s | %.3f | %.3f | %.3f | %.1f | %.1f | %s |" % (
            row["label"], row["size"], row["path"], row["median_ms"], row["p90_ms"],
            row["p99_ms"], row["fps"], row["gbps"], vram))
    for template, why in missing:
        lines.append("| %s | - | NOT RUN | %s | - | - | - | - | - |" % (template, why))

    lines.append("")
    lines.append("VRAM: `(driver)` is `cuMemGetInfo`'s free-memory delta around the "
                 "run; a bare number is nvidia-smi's per-process figure; `*` is the "
                 "machine-wide delta, an upper bound that can include another "
                 "application; `n/a` means neither answered.")
    table = "\n".join(lines)
    print(table)
    if args.out:
        Path(args.out).write_text(table + "\n", encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return 0 if any("error" not in row for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
