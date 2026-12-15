#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Regenerate fixtures/onnx-golden.exr: the inference template's model on source.exr.

The inference template applies models/test_conv.onnx to the RGB channels and
copies alpha. This script runs that same committed model on the committed
source EXR with the CPU ONNX Runtime and writes the expected frame in the
format openfx-runner produces.

    python3 tests/openfx-runner/make-onnx-golden.py
"""

import os
from pathlib import Path

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")

import cv2
import numpy as np
import onnxruntime as ort

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MODEL = ROOT / "templates" / "onnx-inference-ofx" / "models" / "test_conv.onnx"


def main():
    source = cv2.imread(str(HERE / "fixtures" / "source.exr"), cv2.IMREAD_UNCHANGED)
    if source is None or source.ndim != 3 or source.shape[2] != 4:
        raise SystemExit("cannot read fixtures/source.exr as RGBA")
    rgb = source[:, :, [2, 1, 0]].astype(np.float32)
    tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None, ...])
    session = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    output = session.run(None, {"input": tensor})[0][0].transpose(1, 2, 0)
    rgba = np.concatenate(
        [output, source[:, :, 3:4].astype(np.float32)], axis=2
    ).astype(np.float32)
    bgra = rgba[:, :, [2, 1, 0, 3]]
    target = HERE / "fixtures" / "onnx-golden.exr"
    if not cv2.imwrite(str(target), bgra):
        raise SystemExit(f"cannot write {target}")
    print(f"wrote {target} ({source.shape[1]}x{source.shape[0]})")


if __name__ == "__main__":
    main()
