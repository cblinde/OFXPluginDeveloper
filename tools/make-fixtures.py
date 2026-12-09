#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Generate the committed visual-regression fixtures (testing-layers.md §6).

Ten content classes, each a planar RGB float32 image the contract harness
already reads:  the same format `--src` and `--golden` take, so a fixture is a
source and its own reference without a converter in between.

The pattern to copy is the inference template's model fixture: the generator is
committed, the fixtures are committed, and a test reads the files and needs no
Python.  `--check` re-generates into a temporary directory and compares the
bytes with the committed ones, so a fixture cannot drift from its generator.

Why ten classes and not one gradient:  the harness's metrics have to be shown to
discriminate.  An 8-bit round trip and a 3x3 blur cost a smooth gradient very
little PSNR and a high-frequency texture a lot, so one threshold for every
fixture would either pass a real regression on one class or fail a plausible
render on another.  `competitive-analysis.md` section 9 rejects the single
universal threshold for that reason.

What a fixture cannot carry:  alpha.  The comparator's reference is planar RGB
(`compareGolden` reads width*height*3 floats), so transparency and
premultiplication are expressed as the colour a compositor would hand over -
premultiplied values - rather than as a fourth channel.  The `transparent` and
`premultiplied` classes say so in their descriptions instead of pretending the
reference has an alpha plane.

Usage:
    python tools/make-fixtures.py            # write tests/fixtures/
    python tools/make-fixtures.py --check    # compare with what is committed
    python tools/make-fixtures.py --out DIR  # somewhere else
    python tools/make-fixtures.py --degraded DIR --manifest FILE
                                            # the lossy references the
                                            # thresholds are measured on
"""

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "tests", "fixtures")
MANIFEST = "manifest.json"
VERSION = 1

# (name, class, width, height, description)
FIXTURES = [
    ("gradient", "gradient", 64, 48,
     "a linear ramp in x and y: what an 8-bit round trip costs least"),
    ("edge", "edge", 64, 48,
     "a hard 0/1 edge with one half-value column: a blur moves it most"),
    ("texture", "texture", 64, 48,
     "a 2-pixel checker: high frequency, so the blur averages it away"),
    ("noise", "noise", 64, 48,
     "a fixed integer hash per pixel: no structure for either degradation"),
    ("transparent", "transparent", 64, 48,
     "a soft disc of premultiplied colour on black - alpha is carried as the "
     "colour a compositor hands over, because the reference is RGB"),
    ("premultiplied", "premultiplied", 64, 48,
     "a colour ramp multiplied by a horizontal alpha ramp"),
    ("hdr", "hdr-highlight", 64, 48,
     "an 8.0 highlight on a 0.5 gradient: peak is 8, not 1, so PSNR names it"),
    ("widegamut", "wide-gamut", 64, 48,
     "saturated primaries and secondaries in 8-column blocks"),
    ("extreme", "extreme-value", 37, 23,
     "0, 1, 65504 (the largest finite half), 6e-8 and -1 by position"),
    ("odd", "odd-dimension", 37, 23,
     "37x23, so a block size or a tiling that assumes 64x48 or an even width "
     "shows up here"),
]


def shown(path):
    """A path for a message: relative to the root, or absolute across mounts."""
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:  # a temporary directory on another drive
        return path


def pixel(name, x, y, width, height):
    """The colour at one pixel, as three floats.  Deterministic, no RNG."""
    if name == "gradient":
        r = x / max(1, width - 1)
        g = y / max(1, height - 1)
        return r, g, 0.5 * (r + g)
    if name == "edge":
        v = 0.0 if x < width // 2 else 1.0
        if x == width // 2 and y % 4 == 0:
            v = 0.5
        return v, v, v
    if name == "texture":
        checker = 0.95 if (x // 2 + y // 2) % 2 == 0 else 0.05
        stripe = 0.75 if (x + y) % 7 == 0 else 0.25
        return checker, checker, stripe
    if name == "noise":
        h = (x * 1103515245 + y * 12345 + 7) & 0x7FFFFFFF
        v = (h % 4096) / 4095.0
        h2 = (h * 2654435761) & 0x7FFFFFFF
        return v, (h2 % 4096) / 4095.0, 1.0 - v
    if name == "transparent":
        cx, cy = width / 2.0 - 0.5, height / 2.0 - 0.5
        radius = min(width, height) / 2.0
        distance = math.hypot(x - cx, y - cy)
        a = max(0.0, min(1.0, 1.0 - distance / radius))
        return a * 0.8, a * 0.4, a * 0.2
    if name == "premultiplied":
        a = 1.0 - x / max(1, width - 1)
        r = x / max(1, width - 1)
        g = y / max(1, height - 1)
        return r * a, g * a, 0.5 * (r + g) * a
    if name == "hdr":
        base = 0.5 + 0.25 * (x / max(1, width - 1))
        highlight = 8.0 if abs(x - width // 2) < 3 and abs(y - height // 2) < 3 else base
        return highlight, base * 0.5, base * 0.25
    if name == "widegamut":
        colours = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
                   (0.0, 1.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 0.0)]
        return colours[(x // 8) % len(colours)]
    if name == "extreme":
        values = [0.0, 1.0, 65504.0, 6e-8, -1.0, 0.5]
        return tuple(values[(x + y + c) % len(values)] for c in range(3))
    if name == "odd":
        v = (x + y) / max(1, width + height - 2)
        if x == width // 2:
            v = 0.0
        return v, v * 0.5, 1.0 - v
    raise SystemExit("make-fixtures: unknown fixture class '%s'" % name)


def source_pixels(name, width, height):
    """Planar RGB, the layout `--src` and `--golden` read."""
    r = []
    g = []
    b = []
    for y in range(height):
        for x in range(width):
            pr, pg, pb = pixel(name, x, y, width, height)
            r.append(pr)
            g.append(pg)
            b.append(pb)
    return r + g + b


def write_rgb(path, values):
    with open(path, "wb") as f:
        f.write(struct.pack("<%df" % len(values), *values))


def read_rgb(path):
    with open(path, "rb") as f:
        data = f.read()
    return list(struct.unpack("<%df" % (len(data) // 4), data))


def write_fixtures(out, degraded=None):
    """Writes the matrix into `out`; returns the manifest entries.

    With `degraded`, also writes the two lossy references the thresholds are
    measured on: `quantise8` (clamp to [0,1], round to 8 bits) and `blur3` (a
    3x3 box filter, edges clamped).  Those are not committed: they are derived
    from the sources by this same generator, every time.
    """
    os.makedirs(out, exist_ok=True)
    entries = []
    for name, kind, width, height, description in FIXTURES:
        values = source_pixels(name, width, height)
        path = os.path.join(out, name + ".rgb")
        write_rgb(path, values)
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        entries.append({
            "name": name,
            "class": kind,
            "width": width,
            "height": height,
            "file": os.path.basename(path),
            "bytes": os.path.getsize(path),
            "sha256": digest,
            "description": description,
        })
        if degraded:
            write_rgb(os.path.join(degraded, name + ".q8.rgb"),
                      quantise8(values, width, height))
            write_rgb(os.path.join(degraded, name + ".blur3.rgb"),
                      blur3(values, width, height))
    manifest = {
        "version": VERSION,
        "generator": "tools/make-fixtures.py",
        "format": "planar RGB, float32 little-endian, width*height*3 floats",
        "fixtures": entries,
    }
    return manifest


def quantise8(values, width, height):
    """Clamp to [0,1] and round to 8 bits: what an 8-bit display path does."""
    out = []
    for v in values:
        clamped = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
        out.append(round(clamped * 255.0) / 255.0)
    if len(out) != width * height * 3:
        raise SystemExit("make-fixtures: quantise8 got the wrong size")
    return out


def blur3(values, width, height):
    """A 3x3 box filter run twice per channel, edges clamped.

    Once is not a loss for a smooth gradient (a box on a linear ramp is the
    ramp again in its interior), so the row's "measured" reference is a filter
    the whole matrix can tell apart from an 8-bit round trip.  This is the
    resize path, not the reference encoder's: it is not what a decoder does.
    """
    return box(blur_once(values, width, height), width, height)


def blur_once(values, width, height):
    out = [0.0] * len(values)
    for c in range(3):
        plane = values[c * width * height:(c + 1) * width * height]
        for y in range(height):
            for x in range(width):
                acc = 0.0
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        sy = min(height - 1, max(0, y + dy))
                        sx = min(width - 1, max(0, x + dx))
                        acc += plane[sy * width + sx]
                out[c * width * height + y * width + x] = acc / 9.0
    return out


box = blur_once


def check(out):
    """Regenerate into a temporary directory and compare with the committed bytes."""
    with tempfile.TemporaryDirectory() as temporary:
        manifest = write_fixtures(temporary)
        problem = 0
        for entry in manifest["fixtures"]:
            fresh = os.path.join(temporary, entry["file"])
            committed = os.path.join(out, entry["file"])
            if not os.path.isfile(committed):
                print("make-fixtures: %s is missing" % committed, file=sys.stderr)
                problem = 1
                continue
            with open(committed, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            if digest != entry["sha256"]:
                print("make-fixtures: %s does not match its generator" % committed,
                      file=sys.stderr)
                problem = 1
        manifest_path = os.path.join(out, MANIFEST)
        if not os.path.isfile(manifest_path):
            print("make-fixtures: %s is missing" % manifest_path, file=sys.stderr)
            return 1
        with open(manifest_path, encoding="utf-8") as f:
            committed = json.load(f)
        if committed != manifest:
            print("make-fixtures: %s does not match its generator" % manifest_path,
                  file=sys.stderr)
            problem = 1
        if problem == 0:
            print("make-fixtures: %d fixture(s) match their generator, %s"
                  % (len(manifest["fixtures"]), shown(out)))
        return problem


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=DEFAULT_OUT, help="where to write (default tests/fixtures)")
    parser.add_argument("--check", action="store_true",
                        help="compare the committed fixtures with this generator")
    parser.add_argument("--degraded", help="also write the lossy references here")
    parser.add_argument("--manifest", help="read the matrix from this manifest instead of "
                                         "regenerating it")
    args = parser.parse_args()

    if args.check:
        sys.exit(1 if check(args.out) else 0)

    if args.manifest:
        with open(args.manifest, encoding="utf-8") as f:
            manifest = json.load(f)
        rows = [(entry["name"], entry["class"], entry["width"], entry["height"],
                 entry["file"]) for entry in manifest["fixtures"]]
        if not args.degraded:
            print("make-fixtures: --manifest needs --degraded, the directory for the lossy "
                  "references", file=sys.stderr)
            sys.exit(2)
        os.makedirs(args.degraded, exist_ok=True)
        for name, _kind, width, height, file in rows:
            source = os.path.join(os.path.dirname(args.manifest), file)
            if not os.path.isfile(source):
                source = os.path.join(args.out, file)
            values = read_rgb(source)
            write_rgb(os.path.join(args.degraded, name + ".q8.rgb"),
                      quantise8(values, width, height))
            write_rgb(os.path.join(args.degraded, name + ".blur3.rgb"),
                      blur3(values, width, height))
        print("make-fixtures: %d degraded reference(s) in %s"
              % (len(rows), shown(args.degraded)))
        return

    if args.degraded:
        os.makedirs(args.degraded, exist_ok=True)
    manifest = write_fixtures(args.out, args.degraded)
    with open(os.path.join(args.out, MANIFEST), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print("make-fixtures: %d fixture(s) in %s" % (len(manifest["fixtures"]),
                                                  shown(args.out)))
    if args.degraded:
        print("make-fixtures: %d degraded reference(s) in %s"
              % (len(manifest["fixtures"]) * 2, shown(args.degraded)))


if __name__ == "__main__":
    main()
