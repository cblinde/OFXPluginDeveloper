#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Compare per-instance masks against a per-instance golden.

Why this exists (testing-layers.md §5): a harness that compares the *union* of every
instance against a golden answers a different question from the one a segmentation
model is asked. The feedback that produced this row had a matte covering 99.8 % of
every frame - a union that agreed with the golden almost perfectly - while the
per-query masks were wrong, and a "100 % of pixels changed" check passed it. The
union is also the easiest thing to get right by accident: merging two instances
that touch leaves the union identical.

So the gate is per instance: the count, each instance's IoU against its best
counterpart, and the union reported alongside so a merged run is visible as
"union fine, per-instance bad" instead of as a pass.

Golden format (JSON, one file):

    {"frame": [width, height],
     "instances": [{"id": "1", "score": 0.98, "mask": "inst_1.pgm"}, ...]}

`mask` is a PGM (P2 or P5, 8-bit) with the *same* frame size; non-zero pixels are
the instance. Paths are relative to the JSON file. `score` is optional and is only
echoed; nothing here judges a score. Produced masks use the same schema in a second
file; extra keys are ignored, so a dump from a training framework fits as long as
the two fields above exist.

Exit status is 0 only when the counts match and every instance reaches `--iou`.
"""

import argparse
import json
import os
import sys


def read_pgm(path):
    """(width, height, set-of-offsets) for a P2/P5 PGM, or a clear error."""
    with open(path, "rb") as handle:
        data = handle.read()
    tokens = []
    index = 0
    while len(tokens) < 4:
        while index < len(data) and data[index : index + 1].isspace():
            index += 1
        if index < len(data) and data[index : index + 1] == b"#":
            while index < len(data) and data[index : index + 1] not in (b"\n", b"\r"):
                index += 1
            continue
        start = index
        while index < len(data) and not data[index : index + 1].isspace():
            index += 1
        if start == index:
            raise ValueError("{}: truncated header".format(path))
        tokens.append(data[start:index])
    magic, width, height, maxval = tokens[0], int(tokens[1]), int(tokens[2]), int(tokens[3])
    if magic not in (b"P2", b"P5"):
        raise ValueError("{}: only P2 and P5 are supported".format(path))
    if maxval > 255:
        raise ValueError("{}: 16-bit masks are not supported".format(path))
    index += 1  # one whitespace byte separates the header from the raster
    pixels = []
    if magic == b"P5":
        body = data[index : index + width * height]
        if len(body) != width * height:
            raise ValueError("{}: raster is short".format(path))
        pixels = list(body)
    else:
        for token in data[index:].split():
            pixels.append(int(token))
            if len(pixels) == width * height:
                break
        if len(pixels) != width * height:
            raise ValueError("{}: raster is short".format(path))
    nonzero = {i for i, value in enumerate(pixels) if value != 0}
    return width, height, nonzero


def load_set(path):
    with open(path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    frame = spec.get("frame")
    instances = spec.get("instances")
    if not isinstance(frame, list) or len(frame) != 2 or not isinstance(instances, list):
        raise ValueError("{}: needs 'frame': [w, h] and 'instances': [...]".format(path))
    width, height = int(frame[0]), int(frame[1])
    folder = os.path.dirname(os.path.abspath(path))
    loaded = []
    for entry in instances:
        mask = os.path.join(folder, entry["mask"])
        mw, mh, nonzero = read_pgm(mask)
        if (mw, mh) != (width, height):
            raise ValueError(
                "{}: {} is {}x{}, the frame is {}x{}".format(
                    path, entry["mask"], mw, mh, width, height
                )
            )
        loaded.append(
            {
                "id": str(entry.get("id", len(loaded))),
                "score": entry.get("score"),
                "mask": entry["mask"],
                "pixels": nonzero,
            }
        )
    return {
        "path": path,
        "frame": (width, height),
        "pixels": width * height,
        "instances": loaded,
    }


def iou(left, right):
    if not left and not right:
        return 1.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def compare(golden, produced, threshold, instance_threshold=None):
    """The verdict. Deterministic, no Hungarian solver: best counterpart wins,
    ties broken by id, which is enough because two instances that tie for best
    are interchangeable for every statement this gate makes."""
    failures = []
    if golden["frame"] != produced["frame"]:
        failures.append(
            "frame mismatch: golden {}x{}, produced {}x{}".format(
                golden["frame"][0], golden["frame"][1], produced["frame"][0], produced["frame"][1]
            )
        )
    golden_union = set()
    for instance in golden["instances"]:
        golden_union |= instance["pixels"]
    produced_union = set()
    for instance in produced["instances"]:
        produced_union |= instance["pixels"]

    if len(golden["instances"]) != len(produced["instances"]):
        failures.append(
            "instance count: golden {}, produced {} - a union check cannot see this".format(
                len(golden["instances"]), len(produced["instances"])
            )
        )

    rows = []
    used = set()
    for expected in golden["instances"]:
        best = None
        best_value = -1.0
        for position, candidate in enumerate(produced["instances"]):
            value = iou(expected["pixels"], candidate["pixels"])
            if value > best_value:
                best_value, best = value, position
        rows.append((expected["id"], best_value, None if best is None else
                     produced["instances"][best]["id"], best))
        if best is not None:
            used.add(best)

    limit = instance_threshold if instance_threshold is not None else threshold
    for expected_id, value, produced_id, position in rows:
        if position is None:
            failures.append("instance {}: no produced mask at all".format(expected_id))
        elif value < limit:
            failures.append(
                "instance {}: IoU {:.4f} against {} is below {:.2f}".format(
                    expected_id, value, produced_id, limit
                )
            )
    for position, candidate in enumerate(produced["instances"]):
        if position not in used:
            failures.append(
                "instance {} of the produced set has no counterpart: an extra object".format(
                    candidate["id"]
                )
            )

    union = iou(golden_union, produced_union)
    return {
        "rows": rows,
        "union": union,
        "union_share_of_frame": len(produced_union) / float(golden["pixels"]),
        "failures": failures,
        "min_iou": min([value for _, value, _, _ in rows], default=1.0),
        "mean_iou": (sum(value for _, value, _, _ in rows) / len(rows)) if rows else 1.0,
    }


def report(result, out):
    out.write("  union IoU {:.4f}  (covers {:.1%} of the frame)\n".format(
        result["union"], result["union_share_of_frame"]))
    out.write("  per instance: min {:.4f}, mean {:.4f}, {} instance(s)\n".format(
        result["min_iou"], result["mean_iou"], len(result["rows"])))
    for expected_id, value, produced_id, _ in result["rows"]:
        out.write("    golden {} -> produced {}: IoU {:.4f}\n".format(
            expected_id, produced_id, value))
    for failure in result["failures"]:
        out.write("  FAIL {}\n".format(failure))
    out.write("  {}\n".format("PASS" if not result["failures"] else "FAIL"))


def write_pgm(path, width, height, offsets):
    raster = bytearray(width * height)
    for offset in offsets:
        raster[offset] = 255
    with open(path, "wb") as handle:
        handle.write("P5\n{} {}\n255\n".format(width, height).encode("ascii"))
        handle.write(bytes(raster))


def write_set(path, width, height, masks):
    """masks: [(id, set-of-offsets)]"""
    folder = os.path.dirname(os.path.abspath(path))
    # Named after the JSON, not by index alone: a golden and a produced set written
    # into one folder must not overwrite each other's masks. (They did once, and
    # the self-test's "same count, wrong pixels" case passed for that reason.)
    stem = os.path.splitext(os.path.basename(path))[0]
    entries = []
    for index, (identifier, offsets) in enumerate(masks):
        name = "{}_{}.pgm".format(stem, index)
        write_pgm(os.path.join(folder, name), width, height, offsets)
        entries.append({"id": identifier, "mask": name})
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"frame": [width, height], "instances": entries}, handle, indent=1)


def self_test(out):
    """Every case is a synthetic frame, so the numbers below are exact."""
    import tempfile

    failures = 0

    def case(name, golden_masks, produced_masks, expect_pass, note):
        nonlocal failures
        with tempfile.TemporaryDirectory() as folder:
            golden = os.path.join(folder, "golden.json")
            produced = os.path.join(folder, "produced.json")
            write_set(golden, 8, 6, golden_masks)
            write_set(produced, 8, 6, produced_masks)
            result = compare(load_set(golden), load_set(produced), 0.5)
            passed = not result["failures"]
            ok = passed == expect_pass
            out.write("  {:<56} {}  union {:.4f}, min IoU {:.4f}  ({})\n".format(
                name, "ok" if ok else "FAIL", result["union"], result["min_iou"], note))
            if not ok:
                failures += 1

    a = set(range(0, 8))
    b = set(range(16, 24))
    # 1. identical: the gate has to pass on the easy case.
    case("identical instance sets", [("1", a), ("2", b)], [("1", a), ("2", b)], True,
         "control")
    # 2. the union is unchanged, the instances are merged: this is the reported
    #    failure mode, and the reason a union-only check is not a gate.
    case("two instances merged into one", [("1", a), ("2", b)], [("1", a | b)], False,
         "union identical, count and per-instance wrong")
    # 3. a duplicated instance: count catches it, IoU per instance does not.
    case("a second mask on the same pixels", [("1", a)], [("1", a), ("2", a)], False,
         "extra object")
    # 4. the right count, the wrong half of the frame.
    case("one instance shifted by a pixel", [("1", a), ("2", b)], [("1", a), ("2", b | {8})],
         True, "IoU {} still above 0.5".format(8 / 9))
    # 5. same count, disjoint masks: below the threshold.
    case("instances swapped", [("1", a), ("2", b)], [("1", b), ("2", a)], True,
         "the gate matches by best IoU, so a swap is not an error")
    case("one instance missing two thirds", [("1", a)], [("1", set(list(a)[:3]))], False,
         "IoU 0.375")
    out.write("self-test: 6 case(s), {} failure(s)\n".format(failures))
    return 0 if failures == 0 else 1


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("golden", nargs="?", help="golden JSON with per-instance masks")
    parser.add_argument("produced", nargs="?", help="the plug-in's per-instance JSON")
    parser.add_argument("--iou", type=float, default=0.5,
                        help="per-instance IoU floor (default 0.5)")
    parser.add_argument("--self-test", action="store_true", help="run the built-in cases")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test(sys.stdout)
    if not args.golden or not args.produced:
        parser.error("give both files, or --self-test")

    result = compare(load_set(args.golden), load_set(args.produced), args.iou)
    report(result, sys.stdout)
    return 0 if not result["failures"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
