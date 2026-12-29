#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Time a model on each execution provider this machine can offer.

    python3 tools/bench_ep.py model.onnx
    python3 tools/bench_ep.py model.onnx --provider CUDAExecutionProvider --iterations 50
    python3 tools/bench_ep.py model.onnx --provider TensorrtExecutionProvider         --provider-option trt_engine_cache_enable=True         --provider-option trt_engine_cache_path=build/trt-cache

One row per provider: the median and p90 of the run, frames per second, and the
providers the session actually ended up with — the last column is the honest one,
because a provider that silently falls back still answers `run()` with numbers
that look fine. A provider that is not installed is reported as skipped, not
timed.

`references/onnx-template.md` §1 asks for CUDA first with a CPU fallback and a
provider the user can see. This is the measurement behind that: the same file,
the same input, one row per provider, on the machine that will run it. Nothing
here is a quality check — use the template's own render for that — and a timing
taken on a machine without a GPU proves only the CPU row.

Warm-up runs are separated from the measured ones: the first CUDA run pays for
context creation and kernel loading, which is tens of milliseconds that belong
to setup, not to a frame.

Exit status: 0 measured at least one provider, 1 none ran, 2 bad usage or a
missing dependency.
"""

import argparse
import ctypes
import ctypes.util
import json
import os
import statistics
import sys
import time
from pathlib import Path

from _ort_common import first_line, make_input, ort, parse_size, session_options


def percentile(sorted_values, fraction):
    """Nearest-rank on a list that is already sorted; it is never empty here,
    because a run that fails returns an error row instead of times."""
    index = min(len(sorted_values) - 1, int(round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


def probe_cuda_copy(size, channels, iterations):
    """Measure one ONNX-sized frame copy and its synchronisation separately.

    Loads the CUDA runtime at run time so a CPU-only machine still times CPU
    providers. The probe uses pinned host memory and CUDA events: pageable H2D
    copy wall time, D2H copy GPU time from events, and host wall time blocked in
    cudaEventSynchronize for the D2H copy (which overlaps that transfer). It is a
    standalone frame-copy probe, not a split of session.run()'s internal copies.
    Returns None when no CUDA runtime or allocation is available.
    """
    width, height = size
    names = ["cudart64_13.dll", "cudart64_12.dll", "cudart64_11.dll"]
    if sys.platform != "win32":
        names = ["libcudart.so.13", "libcudart.so.12", "libcudart.so.11",
                 "libcudart.so"]
    library = None
    search = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip('"')
        if entry:
            search.append(entry)
    for variable in ("CUDA_PATH", "CUDA_PATH_V13_0", "CUDA_PATH_V12_9", "CUDA_PATH_V12_4"):
        if os.environ.get(variable):
            search.append(os.path.join(os.environ[variable], "bin"))
    for name in names:
        candidates = [os.path.join(directory, name) for directory in search]
        candidates.append(name)
        for candidate in candidates:
            if os.sep in candidate and not os.path.isfile(candidate):
                continue
            try:
                # Windows Python 3.8+ does not search PATH by name; use a found file.
                library = ctypes.CDLL(candidate)
                break
            except OSError:
                continue
        if library is not None:
            break
    if library is None and sys.platform != "win32":
        found = ctypes.util.find_library("cudart")
        if found:
            try:
                library = ctypes.CDLL(found)
            except OSError:
                library = None
    if library is None:
        return None
    ptr = ctypes.c_void_p
    size_t = ctypes.c_size_t
    try:
        library.cudaMalloc.argtypes = [ctypes.POINTER(ptr), size_t]
        library.cudaMalloc.restype = ctypes.c_int
        library.cudaFree.argtypes = [ptr]
        library.cudaFree.restype = ctypes.c_int
        library.cudaMallocHost.argtypes = [ctypes.POINTER(ptr), size_t]
        library.cudaMallocHost.restype = ctypes.c_int
        library.cudaFreeHost.argtypes = [ptr]
        library.cudaFreeHost.restype = ctypes.c_int
        library.cudaMemcpy.argtypes = [ptr, ptr, size_t, ctypes.c_int]
        library.cudaMemcpy.restype = ctypes.c_int
        library.cudaMemcpyAsync.argtypes = [ptr, ptr, size_t, ctypes.c_int, ptr]
        library.cudaMemcpyAsync.restype = ctypes.c_int
        library.cudaStreamCreate.argtypes = [ctypes.POINTER(ptr)]
        library.cudaStreamCreate.restype = ctypes.c_int
        library.cudaStreamDestroy.argtypes = [ptr]
        library.cudaStreamDestroy.restype = ctypes.c_int
        library.cudaEventCreate.argtypes = [ctypes.POINTER(ptr)]
        library.cudaEventCreate.restype = ctypes.c_int
        library.cudaEventDestroy.argtypes = [ptr]
        library.cudaEventDestroy.restype = ctypes.c_int
        library.cudaEventRecord.argtypes = [ptr, ptr]
        library.cudaEventRecord.restype = ctypes.c_int
        library.cudaEventSynchronize.argtypes = [ptr]
        library.cudaEventSynchronize.restype = ctypes.c_int
        library.cudaEventElapsedTime.argtypes = [ctypes.POINTER(ctypes.c_float), ptr, ptr]
        library.cudaEventElapsedTime.restype = ctypes.c_int
    except AttributeError:
        return None

    bytes_ = width * height * channels * 4
    host = ptr()
    device = ptr()
    stream = ptr()
    start_event = ptr()
    end_event = ptr()
    allocated = []
    try:
        if library.cudaMallocHost(ctypes.byref(host), bytes_) != 0:
            return None
        allocated.append(("host", host))
        if library.cudaMalloc(ctypes.byref(device), bytes_) != 0:
            return None
        allocated.append(("device", device))
        if library.cudaStreamCreate(ctypes.byref(stream)) != 0:
            return None
        allocated.append(("stream", stream))
        if library.cudaEventCreate(ctypes.byref(start_event)) != 0:
            return None
        allocated.append(("event", start_event))
        if library.cudaEventCreate(ctypes.byref(end_event)) != 0:
            return None
        allocated.append(("event", end_event))
        ctypes.memset(host, 0, bytes_)
        for _ in range(2):
            library.cudaMemcpy(device, host, bytes_, 1)  # H2D
            library.cudaMemcpyAsync(host, device, bytes_, 2, stream)  # D2H
            library.cudaEventRecord(end_event, stream)
            library.cudaEventSynchronize(end_event)
        h2d_ms, d2h_ms, wait_ms = [], [], []
        for _ in range(iterations):
            started = time.perf_counter()
            library.cudaMemcpy(device, host, bytes_, 1)
            h2d_ms.append((time.perf_counter() - started) * 1000.0)
            library.cudaEventRecord(start_event, stream)
            library.cudaMemcpyAsync(host, device, bytes_, 2, stream)
            library.cudaEventRecord(end_event, stream)
            wait_started = time.perf_counter()
            library.cudaEventSynchronize(end_event)
            wait_ms.append((time.perf_counter() - wait_started) * 1000.0)
            elapsed = ctypes.c_float(0.0)
            if library.cudaEventElapsedTime(ctypes.byref(elapsed), start_event, end_event) == 0:
                d2h_ms.append(float(elapsed.value))
        if not d2h_ms:
            return None
        h2d = statistics.median(h2d_ms)
        d2h = statistics.median(d2h_ms)
        return {
            "transfer_ms": round(h2d + d2h, 3),
            "transfer_h2d_ms": round(h2d, 3),
            "transfer_d2h_ms": round(d2h, 3),
            "sync_ms": round(statistics.median(wait_ms), 3),
            "stage_method": "standalone CUDA frame-copy probe at this size (pinned host): "
                            "pageable H2D wall + D2H GPU event; sync is host wait in "
                            "cudaEventSynchronize for the D2H copy (overlaps transfer); "
                            "not a split of session.run internals",
        }
    finally:
        for kind, handle in reversed(allocated):
            if not handle:
                continue
            if kind == "event":
                library.cudaEventDestroy(handle)
            elif kind == "stream":
                library.cudaStreamDestroy(handle)
            elif kind == "device":
                library.cudaFree(handle)
            else:
                library.cudaFreeHost(handle)


def bench(path, provider, size, channels, iterations, warmup, options=None):
    """Return a result row. A provider that cannot run the model is an error row."""
    row = {"provider": provider, "error": None, "model_load_ms": None,
           "first_frame_ms": None}
    started = time.perf_counter()
    try:
        # The named provider with its options, or the bare name when none were
        # given: a key/value pair the provider does not know is refused by the
        # runtime at session creation, which is the row's error to show rather
        # than a silently dropped option.
        entry = (provider, options) if options else provider
        session = ort.InferenceSession(
            str(path), sess_options=session_options(), providers=[entry]
        )
    except Exception as exc:  # noqa: BLE001 - the message is the result
        row["error"] = first_line(exc)
        return row
    # Session creation is the model-load stage (graph optimisation and provider
    # setup); it belongs to cold start, not to a frame.
    row["model_load_ms"] = round((time.perf_counter() - started) * 1000.0, 3)

    feed = {session.get_inputs()[0].name: make_input(size, channels)}
    for index in range(warmup):
        try:
            started = time.perf_counter()
            session.run(None, feed)
        except Exception as exc:  # noqa: BLE001 - the message is the result
            row["error"] = first_line(exc)
            return row
        if index == 0:
            # A provider's first run pays for context, kernel or library loading;
            # keep it separate from the timed steady runs.
            row["first_frame_ms"] = round((time.perf_counter() - started) * 1000.0, 3)

    times = []
    for _ in range(iterations):
        started = time.perf_counter()
        try:
            session.run(None, feed)
        except Exception as exc:  # noqa: BLE001 - the message is the result
            row["error"] = first_line(exc)
            return row
        times.append(time.perf_counter() - started)

    times.sort()
    median = percentile(times, 0.5)
    row.update(
        {
            # The providers the session really used: a silent fallback is a fact
            # the reader has to see next to the timing, not a failure.
            "session_providers": session.get_providers(),
            "iterations": len(times),
            "median_ms": round(median * 1000.0, 3),
            "p90_ms": round(percentile(times, 0.9) * 1000.0, 3),
            "fps": round(1.0 / median, 2),
        }
    )
    if ("CUDA" in provider or "Tensorrt" in provider) and provider in row["session_providers"]:
        stage = probe_cuda_copy(size, channels, iterations)
        if stage is not None:
            row.update(stage)
    return row


def main():
    parser = argparse.ArgumentParser(
        description="Time one model per execution provider, with the providers the "
        "session actually used."
    )
    parser.add_argument("model", help="path to a .onnx file")
    parser.add_argument("--size", default="64x64", help="frame size (default: 64x64)")
    parser.add_argument(
        "--channels",
        type=int,
        default=3,
        help="channel count when the model leaves that dimension dynamic "
        "(default: 3)",
    )
    parser.add_argument(
        "--iterations", type=int, default=20, help="timed runs per provider (default: 20)"
    )
    parser.add_argument(
        "--warmup", type=int, default=3, help="untimed runs per provider (default: 3)"
    )
    parser.add_argument(
        "--provider",
        action="append",
        default=None,
        help="restrict to this provider (repeatable); default: every available one",
    )
    parser.add_argument(
        "--provider-option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="provider option for the one named provider (repeatable); a "
        "boolean is the runtime's own True or False, not 1 or 0",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    path = Path(args.model)
    if not path.is_file():
        sys.stderr.write("error: no such file: {}\n".format(path))
        return 2
    if args.iterations <= 0:
        sys.stderr.write("error: --iterations wants a positive number\n")
        return 2
    if args.warmup < 0:
        sys.stderr.write("error: --warmup wants zero or more runs\n")
        return 2
    if args.channels <= 0:
        sys.stderr.write("error: --channels wants a positive number\n")
        return 2

    # Options belong to one provider by name: two providers cannot share a key
    # list, and the pair with a provider that is not named would be a silent
    # drop.
    options = None
    if args.provider_option:
        if len(args.provider) != 1:
            sys.stderr.write(
                "error: --provider-option needs exactly one --provider\n"
            )
            return 2
        options = {}
        for pair in args.provider_option:
            key, separator, value = pair.partition("=")
            if not separator or not key:
                sys.stderr.write(
                    "error: --provider-option wants KEY=VALUE, got {!r}\n".format(pair)
                )
                return 2
            options[key] = value

    size = parse_size(args.size)
    available = ort.get_available_providers()
    # Azure answers every run by falling back to the CPU unless it was
    # configured with an endpoint, so timing it by default measures the CPU
    # twice. Ask for it by name to see its row.
    wanted = args.provider or [p for p in available if p != "AzureExecutionProvider"]

    rows = []
    for provider in wanted:
        if provider not in available:
            rows.append({"provider": provider, "error": "not installed"})
            continue
        rows.append(
            bench(
                path, provider, size, args.channels, args.iterations, args.warmup, options
            )
        )

    summary = {
        "model": str(path),
        "size": {"width": size[0], "height": size[1]},
        "channels": args.channels,
        "iterations": args.iterations,
        "warmup": args.warmup,
        "available_providers": available,
        "results": rows,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            "{}  {}x{}  {} channel(s)  {} runs after {} warm-up".format(
                path.name, size[0], size[1], args.channels, args.iterations, args.warmup
            )
        )
        print("")
        print("{:<26} {:>10} {:>10} {:>9}  {}".format(
            "provider", "median ms", "p90 ms", "fps", "session used"
        ))
        for row in rows:
            if row["error"]:
                print("{:<26} {:>10} {:>10} {:>9}  {}".format(
                    row["provider"], "-", "-", "-", row["error"]
                ))
                continue
            used = ", ".join(row["session_providers"])
            if row["session_providers"] != [row["provider"]]:
                used += "  (requested {}, fell back)".format(row["provider"])
            print("{:<26} {:>10.3f} {:>10.3f} {:>9.2f}  {}".format(
                row["provider"], row["median_ms"], row["p90_ms"], row["fps"], used
            ))
        print("")
        print("One frame of this size on the provider above; nothing here measures "
              "image quality. A GPU row is only meaningful on the machine that has "
              "the GPU.")

    measured = [r for r in rows if "median_ms" in r]
    return 0 if measured else 1


if __name__ == "__main__":
    raise SystemExit(main())
