#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Write one real ONNX model whose weights fill a chosen share of the card.

    python3 tools/make-vram-model.py --out build/onnx-vram --mib 2048
    python3 tools/make-vram-model.py --out build/onnx-vram --mib 2048 --json
    python3 tools/make-vram-model.py --selftest

`references/onnx-and-tensorrt.md` section 5 needs a model that is not the
611-byte fixture: `tools/sweep-vram.sh` never reached an allocation failure on
the shipped model (`no OOM up to core 128`), because a model that small leaves
nothing to exhaust. This writes one that does, out of weights rather than out of
a fake input.

The graph is real arithmetic, not a placeholder, and every node is one the CUDA
execution provider implements (Conv, GlobalAveragePool, Add):

    input [1,3,H,W]
      -> Conv 3x3, pad 1                      main      (tile-exact, halo 1)
      -> Conv 3x3 pad 1 -> Conv 1x1            ramp      (the tile memory)
    input -> GlobalAveragePool -> [1,3,1,1]
      -> Conv 1x1 -> [1,heavy,1,1]             the weights, one pixel per
      -> Conv 1x1                             channel: `heavy` is sized so
                                              that these two tensors are the
                                              `--mib` asked for
    output = main + ramp + heavy + pooled       shape-preserving, 3 channels,
                                              which is what ModelRunner
                                              requires of a model it can run

Why the weights sit on a 1x1 frame instead of the full tile: a convolution
whose weights are gigabytes has millions of output channels, and running that
over a full frame would need the same gigabytes again for the activations. Here
the heavy pair sees a 1x1 frame, so its activations are megabytes while its
weights are the model's size: a real model that loads into a real card and
whose tile memory then grows with the frame (`--ramp` channels times H times
W times 4 bytes), which is what makes the sweep's ramp reach the card's limit.

`--mib` is the size of the two heavy tensors, in mebibytes of float32. The
default is 2048; size it against `nvidia-smi --query-gpu=memory.free` on the
machine that will run it, because a desktop holds what is left of a 12288 MiB
card.

The weights are deterministic: chunk `c` of a tensor is
`((i * 2654435761) % 1009) / 1009` for element `i`, so two runs of this tool
write the same bytes and `--json` can name the SHA-256 of each file. Nothing
here downloads anything: the model is generated, and it is real in the sense
that it is a valid ONNX file with real float32 tensors that the runtime
executes. It is not a trained network, and no pixel of it means anything.

`--selftest` needs onnxruntime: it writes a two-mebibyte model, runs it on the
CPU provider at 16x16, checks the output shape, then renames the external data
file and requires the load to fail - a check that cannot fail is not a check.

Exit status: 0 written (and verified, in the self-test), 1 the self-test
failed, 2 a dependency is missing or the arguments are wrong.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

try:
    import numpy as np
    import onnx
    from onnx import TensorProto, helper
    from onnx.external_data_helper import set_external_data
except ImportError:  # pragma: no cover - the message is the point
    sys.stderr.write(
        "error: this tool needs onnx and numpy: pip install onnx numpy\n"
    )
    raise SystemExit(2)

OPSET = 13
# ONNX Runtime 1.20, the oldest root the template builds against, reads IR <= 10.
IR_VERSION = 8
DATA_FILE = "weights.bin"
# Elements per write: the files are gigabytes, and a single array that size is
# a second copy of the model in memory.
CHUNK = 1 << 22


def _fill(array, start=0):
    """Deterministic float32 values for `array`, as if it were element `start` on."""
    index = np.arange(start, start + array.size, dtype=np.int64)
    array[:] = (((index * 2654435761) % 1009) / 1009.0).astype(np.float32)


class Writer:
    """Appends tensors to the external data file, one chunk at a time."""

    def __init__(self, path):
        self.path = path
        self.handle = open(path, "wb")
        self.offset = 0

    def tensor(self, name, dims):
        """A float32 initializer with `dims`, written to the data file."""
        elements = 1
        for dim in dims:
            elements *= dim
        tensor = onnx.TensorProto()
        tensor.name = name
        tensor.data_type = TensorProto.FLOAT
        tensor.dims.extend(dims)
        # set_external_data replaces raw_data with the file reference, and it
        # refuses a tensor that has no raw_data field at all (the data would be
        # missing rather than somewhere else).
        tensor.raw_data = b""
        start = self.offset
        remaining = elements
        written = 0
        while remaining:
            count = min(CHUNK, remaining)
            chunk = np.empty(count, dtype=np.float32)
            _fill(chunk, written)
            self.handle.write(chunk.tobytes())
            written += count
            remaining -= count
        self.offset += elements * 4
        set_external_data(tensor, location=DATA_FILE, offset=start,
                          length=elements * 4)
        return tensor

    def close(self):
        self.handle.close()


def build(out_dir, mib, ramp):
    out_dir.mkdir(parents=True, exist_ok=True)
    weights = Writer(out_dir / DATA_FILE)
    # The two heavy tensors together are `mib`: 3 floats per channel for each
    # 1x1 convolution, so 6 floats per channel. A 3x3 kernel would not fit the
    # 1x1 frame the pooled input gives it, and padding it would change the
    # output size the plug-in's contract requires.
    heavy = max(1, int(mib * (1 << 20)) // (6 * 4))
    tensors = [
        weights.tensor("main.w", [3, 3, 3, 3]),
        weights.tensor("ramp.w", [ramp, 3, 3, 3]),
        weights.tensor("ramp3.w", [3, ramp, 1, 1]),
        weights.tensor("heavy.w", [heavy, 3, 1, 1]),
        weights.tensor("heavy3.w", [3, heavy, 1, 1]),
    ]
    weights.close()
    main_w, ramp_w, ramp3_w, heavy_w, heavy3_w = tensors

    nodes = [
        helper.make_node("Conv", ["input", "main.w"], ["main"],
                         pads=[1, 1, 1, 1], name="main"),
        helper.make_node("Conv", ["input", "ramp.w"], ["ramp"],
                         pads=[1, 1, 1, 1], name="ramp"),
        helper.make_node("Conv", ["ramp", "ramp3.w"], ["ramp3"], name="ramp3"),
        helper.make_node("Add", ["main", "ramp3"], ["mainSum"], name="mainSum"),
        helper.make_node("GlobalAveragePool", ["input"], ["pooled"], name="pooled"),
        helper.make_node("Conv", ["pooled", "heavy.w"], ["heavyOut"], name="heavy"),
        helper.make_node("Conv", ["heavyOut", "heavy3.w"], ["heavy3"], name="heavy3"),
        helper.make_node("Add", ["mainSum", "heavy3"], ["withHeavy"], name="withHeavy"),
        helper.make_node("Add", ["withHeavy", "pooled"], ["output"], name="output"),
    ]
    graph = helper.make_graph(
        nodes,
        "vram-model",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT,
                                       ["batch", 3, "height", "width"])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT,
                                       ["batch", 3, "height", "width"])],
        initializer=[main_w, ramp_w, ramp3_w, heavy_w, heavy3_w],
    )
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid("", OPSET)],
        producer_name="make-vram-model.py",
    )
    model.ir_version = IR_VERSION
    path = out_dir / "model.onnx"
    # Serialize, not onnx.save: save_model rewrites every external tensor into
    # the data file itself, in its own order, and the file beside this model was
    # already written chunk by chunk. The bytes here are the same ones a loader
    # reads; ONNX Runtime validates them by loading the model.
    path.write_bytes(model.SerializeToString())
    return path, heavy, ramp


def digest(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 24), b""):
            hasher.update(block)
    return hasher.hexdigest()


def describe(out_dir, mib, ramp):
    model = out_dir / "model.onnx"
    data = out_dir / DATA_FILE
    return {
        "model": str(model),
        "external_data": str(data),
        "model_bytes": model.stat().st_size,
        "data_bytes": data.stat().st_size,
        "model_sha256": digest(model),
        "data_sha256": digest(data),
        "requested_mib": mib,
        "ramp_channels": ramp,
    }


def selftest():
    failures = []
    try:
        import onnxruntime as ort
    except ImportError:
        sys.stderr.write("error: --selftest needs onnxruntime\n")
        return 2
    import shutil
    import tempfile

    folder = tempfile.mkdtemp(prefix="vram-model-")
    try:
        out = Path(folder)
        _, heavy, ramp = build(out, mib=1, ramp=16)
        if heavy <= 0:
            failures.append("a model of 1 MiB produced %d heavy channels" % heavy)
        data = out / DATA_FILE
        if not data.is_file() or data.stat().st_size == 0:
            failures.append("the external data file was not written")
        quiet = ort.SessionOptions()
        quiet.log_severity_level = 4
        try:
            session = ort.InferenceSession(str(out / "model.onnx"), sess_options=quiet,
                                           providers=["CPUExecutionProvider"])
            feed = {session.get_inputs()[0].name:
                    np.zeros((1, 3, 16, 16), dtype=np.float32)}
            shape = list(session.run(None, feed)[0].shape)
            if shape != [1, 3, 16, 16]:
                failures.append("the self-test model returned %r, not "
                                "[1, 3, 16, 16]" % (shape,))
        except Exception as exc:  # noqa: BLE001 - the message is the result
            failures.append("the self-test model did not run: %s" % exc)
        # The other direction: without the external data the same model must
        # fail to load, or this self-test proves nothing about the file.
        shutil.move(str(data), str(out / (DATA_FILE + ".moved")))
        try:
            ort.InferenceSession(str(out / "model.onnx"), sess_options=quiet,
                                 providers=["CPUExecutionProvider"])
            failures.append("a model without its external data file loaded")
        except Exception:  # noqa: BLE001 - the failure is the expected answer
            pass
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for line in failures:
        print("  FAIL: %s" % line)
    print("self-test: %d failure(s)" % len(failures))
    return 0 if not failures else 1


def main():
    parser = argparse.ArgumentParser(
        description="Write a real ONNX model whose weights fill a share of the GPU."
    )
    parser.add_argument("--out", default="build/onnx-vram",
                        help="directory for model.onnx and its external data")
    parser.add_argument("--mib", type=float, default=2048.0,
                        help="size of the heavy tensors in MiB (default: 2048)")
    parser.add_argument("--ramp", type=int, default=1024,
                        help="channels of the tile-memory path (default: 1024)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--selftest", action="store_true",
                        help="write a tiny model and run it, no GPU")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.mib <= 0:
        parser.error("--mib wants a positive number")
    if args.ramp <= 0:
        parser.error("--ramp wants a positive number")
    out_dir = Path(args.out)
    path, heavy, ramp = build(out_dir, args.mib, args.ramp)
    summary = describe(out_dir, args.mib, args.ramp)
    summary["heavy_channels"] = heavy
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    print("model      {}  ({} B)".format(summary["model"], summary["model_bytes"]))
    print("weights    {}  ({:,} B, {:,} heavy channel(s))".format(
        summary["external_data"], summary["data_bytes"], heavy))
    print("ramp       {} channel(s) in the tile-memory path".format(ramp))
    print("sha256     {}  model.onnx".format(summary["model_sha256"]))
    print("sha256     {}  {}".format(summary["data_sha256"], DATA_FILE))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
