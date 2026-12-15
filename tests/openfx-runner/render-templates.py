#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Render every built template through openfx-runner and compare its frame.

This is the CI host-render smoke test (testing-layers.md §13). The
individual suites in run.py test the reference plug-in against one golden and
worry about layout, sequence, timers, messages and the CUDA path. This script
takes the other axis: every template in templates/, one filter or generator
instance through the third-party host, with a frame check that fails on a
blank, skipped or wrong render.

The table below is the one place that names each template's bundle, identifier,
context, parameter values and expected frame. A template whose bundle was not
built is a FAIL naming the missing path; it is not skipped silently.
"""

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FIXTURES = HERE / "fixtures"

_spec = importlib.util.spec_from_file_location("ofx_runner", HERE / "run.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

FILTER = "Filter"
GENERATOR = "Generator"
GAIN_PARAMS = [["gain", {"type": "Double", "v": 2.0}]]


def _template_table():
    return [
        {
            "name": "minimal-ofx",
            "bundle": ROOT / "templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.referencegain",
            "context": FILTER,
            "params": GAIN_PARAMS,
            "source": FIXTURES / "source.exr",
            "golden": FIXTURES / "golden.exr",
            "project": (64.0, 64.0),
        },
        {
            "name": "minimal-cuda-ofx",
            "bundle": ROOT / "templates/minimal-cuda-ofx/build/bundle/MinimalCudaGain.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.minimalcudagain",
            "context": FILTER,
            "params": GAIN_PARAMS,
            "source": FIXTURES / "source.exr",
            "golden": FIXTURES / "golden.exr",
            "project": (64.0, 64.0),
        },
        {
            "name": "minimal-opencl-ofx",
            "bundle": ROOT / "templates/minimal-opencl-ofx/build/bundle/OpenCLGain.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.openclgain",
            "context": FILTER,
            "params": GAIN_PARAMS,
            "source": FIXTURES / "source.exr",
            "golden": FIXTURES / "golden.exr",
            "project": (64.0, 64.0),
        },
        {
            "name": "minimal-vulkan-ofx",
            "bundle": ROOT / "templates/minimal-vulkan-ofx/build/bundle/VulkanGain.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.vulkaingain",
            "context": FILTER,
            "params": GAIN_PARAMS,
            "source": FIXTURES / "source.exr",
            "golden": FIXTURES / "golden.exr",
            "project": (64.0, 64.0),
        },
        {
            "name": "minimal-generator-ofx",
            "bundle": ROOT / "templates/minimal-generator-ofx/build/bundle/SolidGradient.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.solidgradient",
            "context": GENERATOR,
            "params": [],
            "source": None,
            "golden": "generator",
            "project": (64.0, 48.0),
        },
        {
            "name": "onnx-inference-ofx",
            "bundle": ROOT / "templates/onnx-inference-ofx/build/bundle/OnnxInference.ofx.bundle",
            "plugin": "com.ofxplugindeveloper.onnxinference",
            "context": FILTER,
            "params": [
                ["tileSize", {"type": "Integer", "v": 32}],
                ["halo", {"type": "Integer", "v": 1}],
            ],
            "source": FIXTURES / "source.exr",
            "golden": FIXTURES / "onnx-golden.exr",
            "project": (64.0, 64.0),
            "env": {
                "ONNX_MODEL_PATH": str(
                    ROOT / "templates/onnx-inference-ofx/models/test_conv.onnx"
                )
            },
            "threshold": 1e-5,
        },
    ]


def _generator_golden():
    """The generator's committed .bin, converted to RGBA top-first for compare.

    test/golden-gradient.bin is planar RGB float32 at 64x48 with row 0 at the
    bottom (the host read-back order). decode_float returns the EXR's rows
    top-first, so reverse the rows and add the opaque alpha the generator owns.
    """
    import struct

    width, height = 64, 48
    raw = (ROOT / "templates/minimal-generator-ofx/test/golden-gradient.bin").read_bytes()
    values = struct.unpack("<%df" % (width * height * 3), raw)
    pixels = []
    for row_top in range(height):
        row_bottom = height - 1 - row_top
        for x in range(width):
            for c in range(3):
                pixels.append(float(values[c * width * height + row_bottom * width + x]))
            pixels.append(1.0)
    return pixels


def render_template(spec, args, out_root):
    name = spec["name"]
    record = {"name": name, "result": "FAIL", "frames": []}
    out = out_root / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    try:
        bundle = Path(spec["bundle"])
        if not bundle.is_dir():
            raise RuntimeError(f"no bundle at {bundle}")
        source = spec["source"]
        if source is not None:
            source = Path(source)
            if not source.is_file():
                raise RuntimeError(f"no source at {source}")
        golden_path = spec["golden"]
        if isinstance(golden_path, Path):
            if not golden_path.is_file():
                raise RuntimeError(f"no golden at {golden_path}")
            _, _, golden = runner.decode_float(golden_path)
        else:
            golden = _generator_golden()

        prepared = runner.prepare_bundle(bundle, out)
        stem = prepared.name[: -len(".ofx.bundle")]
        layout = {"project_dims": list(spec["project"])}
        commands = [
            {
                "type": "CreatePlugin",
                "bundle_name": str(prepared.parent / stem),
                "plugin_name": spec["plugin"],
            },
            {
                "type": "CreateInstance",
                "plugin_name": spec["plugin"],
                "instance_name": name,
                "context": spec["context"],
            },
        ]
        if spec["params"]:
            commands.append(
                {
                    "type": "SetParams",
                    "instance_name": name,
                    "values": spec["params"],
                    "call_instance_changed": False,
                }
            )
        inputs = {}
        if source is not None:
            inputs["Source"] = {"filename": str(source.resolve())}
        commands.extend(
            [
                {
                    "type": "Render",
                    "instance_name": name,
                    "inputs": inputs,
                    "output_directory": str((out / "frames").resolve()),
                    "layout": layout,
                    "frame_range": [0, 1],
                    "processing": {"MultiThread": 1},
                },
                {"type": "DestroyInstance", "instance_name": name},
                {"type": "UnloadPlugin", "plugin_name": spec["plugin"]},
            ]
        )
        (out / "frames").mkdir(parents=True, exist_ok=True)
        command_path = out / "commands.json"
        command_path.write_text(json.dumps(commands, indent=2) + "\n", encoding="utf-8")
        environment = dict(os.environ)
        environment.update(spec.get("env", {}))
        started = time.time()
        result = subprocess.run(
            [str(Path(args.runner).resolve()), "--errors", str(out / "errors.log"),
             "run", str(command_path)],
            capture_output=True,
            text=True,
            env=environment,
        )
        record["seconds"] = round(time.time() - started, 3)
        record["exit_code"] = result.returncode
        record["stdout"] = result.stdout[-4000:]
        record["stderr"] = result.stderr[-4000:]
        if result.returncode != 0:
            raise RuntimeError(
                f"the host exited {result.returncode}: "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
        frame = out / "frames" / "0.exr"
        if not frame.is_file():
            raise RuntimeError("the host wrote no 0.exr")
        width, height, rendered = runner.decode_float(frame)
        expected_width = int(spec["project"][0])
        expected_height = int(spec["project"][1])
        if (width, height) != (expected_width, expected_height):
            raise RuntimeError(
                f"rendered {width}x{height}, expected {expected_width}x{expected_height}"
            )
        if len(golden) != len(rendered):
            raise RuntimeError(
                f"rendered {len(rendered)} values, expected {len(golden)}"
            )
        mae, worst, alpha_mae, alpha_worst = runner.compare(golden, rendered)
        threshold = spec.get("threshold", args.threshold)
        record["frames"].append(
            {
                "file": "0.exr",
                "values": len(rendered),
                "mae": mae,
                "max": worst,
                "alpha_mae": alpha_mae,
                "alpha_max": alpha_worst,
                "result": "PASS"
                if worst <= threshold and alpha_worst <= threshold
                else "FAIL",
            }
        )
        record["mae"] = mae
        record["max"] = worst
        record["alpha_max"] = alpha_worst
        record["result"] = (
            "PASS" if worst <= threshold and alpha_worst <= threshold else "FAIL"
        )
        if record["result"] != "PASS":
            raise RuntimeError(
                f"frame over threshold {threshold:g}: max {worst:.6g}, "
                f"alpha max {alpha_worst:.6g}"
            )
    except Exception as error:
        record["result"] = "FAIL"
        record["error"] = f"{type(error).__name__}: {error}"
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner", required=True, help="the openfx-runner binary")
    parser.add_argument("--out", default=str(HERE / "frames" / "templates"))
    parser.add_argument("--json", help="write the report here")
    parser.add_argument("--threshold", type=float, default=runner.default_threshold())
    parser.add_argument("--only", help="comma list of template names to render")
    args = parser.parse_args(argv)

    table = _template_table()
    if args.only:
        wanted = [part.strip() for part in args.only.split(",") if part.strip()]
        unknown = [name for name in wanted if name not in {t["name"] for t in table}]
        if unknown:
            parser.error(f"unknown template(s): {', '.join(unknown)}")
        table = [spec for spec in table if spec["name"] in wanted]
    if not Path(args.runner).is_file():
        parser.error(f"no runner binary at {args.runner}")

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    report = {
        "host": "openfx-runner",
        "runner": str(args.runner),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "cases": [],
    }
    for spec in table:
        record = render_template(spec, args, out_root)
        report["cases"].append(record)
        if record["result"] == "PASS":
            print(
                f"  {record['name']:<24} PASS  1 frame  "
                f"mae {record['mae']:.3g}, max {record['max']:.3g}, "
                f"alpha max {record['alpha_max']:.3g}"
            )
        else:
            print(f"  {record['name']:<24} FAIL  {record.get('error', '')}")
    report["result"] = runner.overall_result(report["cases"])
    print(f"  {len(report['cases'])} template(s), {report['result'].lower()}")
    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"report: {path}")
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
