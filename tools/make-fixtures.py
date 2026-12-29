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
import array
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


def scratch_root():
    """Scratch under the project root (AGENTS.md rule 7); override for a sub-run."""
    base = os.environ.get("MAKE_FIXTURES_SCRATCH") or os.path.join(
        ROOT, ".validation", "make-fixtures")
    os.makedirs(base, exist_ok=True)
    return base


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


# ---- extended material for the metric suite -------------------------------
# Generated on demand under a scratch directory (--extended DIR), never
# committed.  The ten committed fixtures stay unchanged and small; this matrix
# carries the cases autonomous-validation.md section 3 names: odd and non-square
# sizes, alpha and premultiplied RGBA, bit depths, HDR, padded rows (PFRAME 2),
# partial windows, alignment and boundary faults, temporal pairs, and 4K/8K
# frames when --large is passed.

def _planes(width, height, kind, channels=3):
    planes = [[0.0] * (width * height) for _ in range(channels)]
    for y in range(height):
        for x in range(width):
            if kind == "gradient":
                r = x / max(1, width - 1)
                g = y / max(1, height - 1)
                b = 0.25 + 0.5 * ((x + y) / max(1, width + height - 2))
                a = 1.0
            elif kind == "checker":
                v = 0.9 if ((x // 2) + (y // 2)) % 2 == 0 else 0.1
                r, g, b, a = v, 1.0 - v, 0.5, 1.0
            elif kind == "hdr":
                base = 0.5 + 0.25 * x / max(1, width - 1)
                highlight = 8.0 if abs(x - width // 2) < 2 and abs(y - height // 2) < 2 else base
                r, g, b, a = highlight, base * 0.5, base * 0.25, 1.0
            elif kind == "alpha":
                a = 1.0 - 0.75 * (x + 0.5) / max(1, width)
                r = (0.8 * x / max(1, width - 1)) * a
                g = (0.4 * y / max(1, height - 1)) * a
                b = 0.2 * a
            else:
                r = g = b = 0.0
                a = 1.0
            index = y * width + x
            planes[0][index] = r
            if channels > 1:
                planes[1][index] = g
            if channels > 2:
                planes[2][index] = b
            if channels > 3:
                planes[3][index] = a
    return planes


def _write_planar(path, planes):
    values = []
    for plane in planes:
        values.extend(plane)
    write_rgb(path, values)


def _write_pframe1(path, width, height, planes):
    pixels = width * height
    count = len(planes)
    with open(path, "wb") as handle:
        handle.write(b"PFRAME 1\n%d %d %d float32\n" % (width, height, count))
        row = array.array("f")
        for i in range(pixels):
            for c in range(count):
                row.append(planes[c][i])
        if sys.byteorder != "little":
            row.byteswap()
        handle.write(row.tobytes())


def _write_pframe2(path, width, height, planes, padding=16, origin="bottom"):
    count = len(planes)
    row_bytes = width * count * 4 + padding
    with open(path, "wb") as handle:
        handle.write(b"PFRAME 2\n%d %d %d float32 %d %s\n"
                     % (width, height, count, row_bytes, origin.encode("ascii")))
        for file_row in range(height):
            row_index = file_row if origin == "top" else height - 1 - file_row
            row = array.array("f")
            for x in range(width):
                index = row_index * width + x
                for c in range(count):
                    row.append(planes[c][index])
            if sys.byteorder != "little":
                row.byteswap()
            raw = row.tobytes()
            handle.write(raw)
            handle.write(b"\x00" * (row_bytes - len(raw)))


def _quantise(values, bits):
    scale = float((1 << bits) - 1)
    out = []
    for value in values:
        clamped = 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)
        out.append(round(clamped * scale) / scale)
    return out


def write_extended(directory, large=False):
    os.makedirs(directory, exist_ok=True)
    manifest = {
        "version": 1,
        "generator": "tools/make-fixtures.py --extended",
        "rule": "generated material under a scratch directory; each case names "
                "the check it feeds and the seeded defect that check must reject",
        "cases": [],
    }

    def add(name, kind, width, height, files, copies, seeded):
        manifest["cases"].append({
            "name": name, "class": kind, "size": "%dx%d" % (width, height),
            "files": files, "copies": copies, "seeded_defect": seeded,
        })

    # Odd and non-square sizes, including a single pixel and 1xN/Nx1 shapes.
    for width, height in ((1, 1), (3, 5), (7, 5), (64, 3), (3, 48), (65, 33)):
        planes = _planes(width, height, "gradient", 3)
        ref = "odd-%dx%d.rgb" % (width, height)
        render = "odd-%dx%d.frame" % (width, height)
        _write_planar(os.path.join(directory, ref), planes)
        _write_pframe1(os.path.join(directory, render), width, height,
                       planes + [[1.0] * (width * height)])
        add("odd-%dx%d" % (width, height), "odd-dimension", width, height,
            [ref, render], ["identity"], "none")

    width, height = 16, 12
    planes = _planes(width, height, "alpha", 4)
    files = []
    for suffix, mutate in (("golden", False), ("render", False), ("damaged", True)):
        changed = [list(plane) for plane in planes]
        if mutate:
            changed[3] = [value * 0.5 for value in changed[3]]
        name = "alpha-%dx%d.%s.rgba" % (width, height, suffix)
        _write_planar(os.path.join(directory, name), changed)
        files.append(name)
    add("alpha", "alpha-premultiplied", width, height, files,
        ["identity", "alpha-fault"], "alpha halved with RGB unchanged")

    width, height = 32, 24
    planes = _planes(width, height, "gradient", 3)
    ref = "depth-%dx%d.gradient.rgb" % (width, height)
    _write_planar(os.path.join(directory, ref), planes)
    flat = []
    for plane in planes:
        flat.extend(plane)
    depth_files = [ref]
    for bits in (8, 16):
        name = "depth-%dx%d.q%d.rgb" % (width, height, bits)
        write_rgb(os.path.join(directory, name), _quantise(flat, bits))
        depth_files.append(name)
    add("depth", "bit-depth", width, height, depth_files,
        ["identity", "quantise8", "quantise16"], "8-bit and 16-bit quantisation")

    width, height = 32, 24
    planes = _planes(width, height, "hdr", 3)
    ref = "hdr-%dx%d.golden.rgb" % (width, height)
    _write_planar(os.path.join(directory, ref), planes)
    q8 = "hdr-%dx%d.q8.rgb" % (width, height)
    write_rgb(os.path.join(directory, q8),
              _quantise([v for plane in planes for v in plane], 8))
    add("hdr", "hdr-highlight", width, height, [ref, q8],
        ["identity", "quantise8"], "8-bit clamping of the 8.0 highlight")

    width, height = 9, 7
    planes = _planes(width, height, "gradient", 4)
    ref = "padded-%dx%d.golden.frame" % (width, height)
    render = "padded-%dx%d.render.frame" % (width, height)
    _write_pframe1(os.path.join(directory, ref), width, height, planes)
    _write_pframe2(os.path.join(directory, render), width, height, planes,
                   padding=16, origin="bottom")
    add("padded", "padded-bottom-up", width, height, [ref, render],
        ["identity"], "16-byte row padding and bottom-up rows")

    width, height = 12, 8
    planes = _planes(width, height, "gradient", 3)
    ref = "partial-%dx%d.golden.rgb" % (width, height)
    render = "partial-%dx%d.render.frame" % (width, height)
    damaged = "partial-%dx%d.edge-damaged.frame" % (width, height)
    _write_planar(os.path.join(directory, ref), planes)
    _write_pframe1(os.path.join(directory, render), width, height,
                   planes + [[1.0] * (width * height)])
    edge = [list(plane) for plane in planes + [[1.0] * (width * height)]]
    for y in range(height):
        edge[0][y * width + width - 1] = 0.0
    _write_pframe1(os.path.join(directory, damaged), width, height, edge)
    add("partial-window", "partial-window", width, height, [ref, render, damaged],
        ["identity", "boundary-fault"], "right border of the window zeroed")

    width, height = 24, 16
    planes = _planes(width, height, "checker", 3)
    ref = "alignment-%dx%d.golden.rgb" % (width, height)
    render = "alignment-%dx%d.render.frame" % (width, height)
    shifted = "alignment-%dx%d.shifted.frame" % (width, height)
    _write_planar(os.path.join(directory, ref), planes)
    _write_pframe1(os.path.join(directory, render), width, height,
                   planes + [[1.0] * (width * height)])
    shifted_planes = [[0.0] * (width * height) for _ in range(4)]
    for y in range(height):
        for x in range(width):
            sx = max(0, x - 1)
            for c in range(3):
                shifted_planes[c][y * width + x] = planes[c][y * width + sx]
            shifted_planes[3][y * width + x] = 1.0
    _write_pframe1(os.path.join(directory, shifted), width, height, shifted_planes)
    add("alignment", "alignment-shift", width, height, [ref, render, shifted],
        ["identity", "shift-fault"], "frame shifted one pixel to the right")

    width, height = 20, 14
    planes = _planes(width, height, "gradient", 3)
    ref = "boundary-%dx%d.golden.rgb" % (width, height)
    render = "boundary-%dx%d.render.frame" % (width, height)
    damaged = "boundary-%dx%d.edge-damaged.frame" % (width, height)
    _write_planar(os.path.join(directory, ref), planes)
    _write_pframe1(os.path.join(directory, render), width, height,
                   planes + [[1.0] * (width * height)])
    edge = [list(plane) for plane in planes + [[1.0] * (width * height)]]
    for x in range(width):
        edge[1][x] = 1.0
    _write_pframe1(os.path.join(directory, damaged), width, height, edge)
    add("boundary", "boundary-fault", width, height, [ref, render, damaged],
        ["identity", "boundary-fault"], "top row changed")

    width, height = 16, 12
    planes = _planes(width, height, "checker", 3)
    ref_prev = "temporal-%dx%d.ref-prev.rgb" % (width, height)
    ref_cur = "temporal-%dx%d.ref-current.rgb" % (width, height)
    ren_prev = "temporal-%dx%d.render-prev.frame" % (width, height)
    ren_cur = "temporal-%dx%d.render-current.frame" % (width, height)
    ren_flicker = "temporal-%dx%d.render-flicker.frame" % (width, height)
    _write_planar(os.path.join(directory, ref_prev), planes)
    _write_planar(os.path.join(directory, ref_cur), planes)
    _write_pframe1(os.path.join(directory, ren_prev), width, height,
                   planes + [[1.0] * (width * height)])
    _write_pframe1(os.path.join(directory, ren_cur), width, height,
                   planes + [[1.0] * (width * height)])
    flicker = [list(plane) for plane in planes + [[1.0] * (width * height)]]
    for y in range(height):
        for x in range(4):
            flicker[1][y * width + x] = 0.0
    _write_pframe1(os.path.join(directory, ren_flicker), width, height, flicker)
    add("temporal", "temporal-flicker", width, height,
        [ref_prev, ref_cur, ren_prev, ren_cur, ren_flicker],
        ["identity", "flicker-fault"], "previous output changed while reference did not")

    if large:
        for label, width, height in (("4k", 3840, 2160), ("8k", 7680, 4320)):
            name = "large-%s.frame" % label
            path = os.path.join(directory, name)
            row = array.array("f")
            for x in range(width):
                v = x / max(1, width - 1)
                row.extend((v, 1.0 - v, 0.5, 1.0))
            if sys.byteorder != "little":
                row.byteswap()
            raw = row.tobytes()
            with open(path, "wb") as handle:
                handle.write(b"PFRAME 1\n%d %d 4 float32\n" % (width, height))
                for _ in range(height):
                    handle.write(raw)
            add("large-%s" % label, "large-frame", width, height, [name],
                ["header"], "not metric-measured here; material for host/GPU runs")

    with open(os.path.join(directory, "extended-manifest.json"), "w",
              encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    print("make-fixtures: %d extended case(s) in %s"
          % (len(manifest["cases"]), shown(directory)))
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
    with tempfile.TemporaryDirectory(dir=scratch_root()) as temporary:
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
    parser.add_argument("--extended", metavar="DIR",
                        help="write the extended metric-suite material here")
    parser.add_argument("--large", action="store_true",
                        help="with --extended, also write 4K and 8K frames")
    args = parser.parse_args()

    if args.extended:
        write_extended(args.extended, large=args.large)
        return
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
