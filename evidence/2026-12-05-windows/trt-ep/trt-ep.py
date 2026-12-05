# SPDX-License-Identifier: BSD-3-Clause

"""Row 62: the repo's model through ORT's TensorRT EP, against the CUDA EP.

Cold run builds the engine, warm run reuses it from the cache directory, and
the CUDA EP renders the same frame at the same size for the parity diff. One
JSON line per step, plus a final summary object, so the transcript and the
machine-readable copy are the same run.
"""

import json
import os
import platform
import subprocess
import sys
import time

import numpy as np
import onnxruntime as ort

WIDTH, HEIGHT = 1920, 1080


def stamp(step, **fields):
    print(json.dumps({"step": step, **fields}, sort_keys=True), flush=True)


def timing(session, data):
    feed = {session.get_inputs()[0].name: data}
    started = time.perf_counter()
    result = session.run(None, feed)[0]
    return time.perf_counter() - started, result


def machine_record():
    record = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "onnxruntime": ort.__version__,
    }
    try:
        smi = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        record["nvidia_smi"] = smi.stdout.strip()
    except OSError as error:
        record["nvidia_smi"] = f"not available: {error}"
    return record


def main():
    model, cache_dir, log_path = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(cache_dir, exist_ok=True)
    rng = np.random.default_rng(62)
    data = rng.random((1, 3, HEIGHT, WIDTH), dtype=np.float32)

    record = machine_record()
    stamp("runtime", available_providers=ort.get_available_providers(), **record)

    options = {
        "trt_engine_cache_enable": "True",
        "trt_engine_cache_path": cache_dir,
        "trt_timing_cache_enable": "True",
        "trt_max_workspace_size": "1073741824",
        "device_id": "0",
    }
    summary = {"model": model, "size": [WIDTH, HEIGHT], "cache": cache_dir}

    stamp("cache_before", entries=sorted(os.listdir(cache_dir)))
    try:
        cold = ort.InferenceSession(
            model,
            providers=[("TensorrtExecutionProvider", options),
                       ("CUDAExecutionProvider", {"use_tf32": "0"}),
                       ("CPUExecutionProvider", {})],
        )
    except Exception as error:  # noqa: BLE001 - the failure itself is evidence
        stamp("trt_session_failed", error=f"{type(error).__name__}: {error}")
        return 1
    stamp("trt_session", providers=cold.get_providers())
    cold_seconds, cold_result = timing(cold, data)
    stamp("cold_run", seconds=round(cold_seconds, 4))
    entries = sorted(os.listdir(cache_dir))
    stamp("cache_after_cold", entries=entries,
          sizes={name: os.path.getsize(os.path.join(cache_dir, name))
                 for name in entries})
    summary["cold_seconds"] = round(cold_seconds, 4)

    warm = ort.InferenceSession(
        model,
        providers=[("TensorrtExecutionProvider", options),
                   ("CUDAExecutionProvider", {"use_tf32": "0"}),
                   ("CPUExecutionProvider", {})],
    )
    warm_seconds, warm_result = timing(warm, data)
    stamp("warm_run", seconds=round(warm_seconds, 4))
    summary["warm_seconds"] = round(warm_seconds, 4)

    cuda = ort.InferenceSession(
        model,
        providers=[("CUDAExecutionProvider", {"use_tf32": "0"}),
                   ("CPUExecutionProvider", {})],
    )
    stamp("cuda_session", providers=cuda.get_providers())
    cuda_seconds, cuda_result = timing(cuda, data)
    stamp("cuda_run", seconds=round(cuda_seconds, 4))
    summary["cuda_seconds"] = round(cuda_seconds, 4)

    summary["parity_warm"] = float(np.max(np.abs(warm_result - cuda_result)))
    summary["parity_cold"] = float(np.max(np.abs(cold_result - cuda_result)))
    stamp("parity", **{k: summary[k] for k in
                       ("parity_warm", "parity_cold", "cold_seconds",
                        "warm_seconds", "cuda_seconds")})

    with open(log_path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps({"step": "summary", **summary}, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
