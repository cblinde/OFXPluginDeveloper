#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Write the gradient reference the generator contract run compares against.

The image is planar RGB float32 at 64x48, the sample size every template's
contract run uses, and it is composed exactly the way the plug-in composes it:

  * the frame is built top-down, row 0 is the top;
  * the host reports its own read-back bottom-up from `bounds.y1`, so row 0 of
    this file is the BOTTOM of the picture;
  * the colour is `top + (bottom - top) * r / (h - 1)`, where `r` counts from
    the top.

That is the whole point of the file: a plug-in that writes its top-down row 0
at `y1` renders the exact upside-down image, and the comparison fails on the
first pixel instead of passing a coverage check.

    python3 test/make_golden.py                     # writes test/golden-gradient.bin
    python3 test/make_golden.py --flip out.bin      # the upside-down image, for the control
"""

import argparse
import struct
import sys

WIDTH, HEIGHT = 64, 48
TOP = (0.10, 0.20, 0.40)          # space::kParamTopColor default in src/Plugin.cpp
BOTTOM = (0.85, 0.55, 0.15)       # space::kParamBottomColor default in src/Plugin.cpp


def frame(flip: bool):
    """Planar RGB, row 0 = bottom (the host's read-back order)."""
    rows = []
    for row in range(HEIGHT):
        top_down = HEIGHT - 1 - row          # row 0 of the file is the bottom
        t = top_down / (HEIGHT - 1) if HEIGHT > 1 else 0.0
        rows.append([TOP[c] + (BOTTOM[c] - TOP[c]) * t for c in range(3)])
    if flip:
        rows.reverse()
    planar = []
    for c in range(3):
        for row in rows:
            planar.extend([row[c]] * WIDTH)
    return planar


def write(path: str, values) -> None:
    with open(path, "wb") as handle:
        handle.write(struct.pack("<%df" % len(values), *values))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="test/golden-gradient.bin")
    parser.add_argument("--flip", metavar="PATH",
                        help="write the upside-down image here instead of the reference")
    args = parser.parse_args()
    if args.flip:
        write(args.flip, frame(flip=True))
        print("wrote the upside-down control to %s" % args.flip)
        return 0
    write(args.out, frame(flip=False))
    print("wrote %s (%dx%d planar RGB float32)" % (args.out, WIDTH, HEIGHT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
