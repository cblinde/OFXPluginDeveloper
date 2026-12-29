#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Run the visual-regression fixture matrix (testing-layers.md §6).

Two modes, a file-level comparison and a self-test:

  * gate     -- for every fixture in `tests/fixtures/manifest.json`, run the
              contract harness once with the fixture as its source and as its
              reference, and require the recorded PSNR/SSIM floors.  The floors
              are read from `tests/fixtures/thresholds.json`; the harness's own
              `--psnr-min`/`--ssim-min` are what enforce them, so the number
              and the run are the same check (the JSON report is then compared
              with the exit status rather than trusted instead of it).
  * measure  -- run the same fixtures against their two derived lossy
              references (an 8-bit round trip and a twice-applied 3x3 box, both
              written by `tools/make-fixtures.py`) and write the thresholds:
              the PSNR floor is the 8-bit round trip's own measured value
              truncated to whole decibels, so the gate rejects a path that loses
              more than 8 bits; SSIM gets a floor only where that round trip
              actually lost SSIM, because a metric with nothing to tell apart has
              no business being a gate (`competitive-analysis.md` section 9).
              The blur's score is recorded as whether it falls below the floor,
              which is what makes the floor a check rather than a number.
  * --compare DST REF -- file-level extended metrics for raw planar RGB/RGBA
              and PFRAME files. It REQUIRES `--metrics-thresholds FILE` (for
              example `tests/fixtures/extended-thresholds.json` together with
              `--profile identity`); without limits the command refuses with
              exit 2 instead of printing PASS after checking nothing. When a
              thresholds file defines profiles, `--profile NAME` is required
              unless the file carries top-level limits, and an empty limits
              object is refused.
  * --selftest -- the truth table of the comparison and the report parser,
              so a green matrix is not a matrix that never looked.

The measured values and the floors are both written to the thresholds file:
a reader can see the distribution a floor came from instead of a number
someone chose.

Usage:
    python3 tools/check-fixtures.py --harness B --bundle F --selftest
    python3 tools/check-fixtures.py --harness B --bundle F --list
    python3 tools/check-fixtures.py --harness B --bundle F
    python3 tools/check-fixtures.py --measure --harness B --bundle F \
        --out tests/fixtures/thresholds.json
    python3 tools/check-fixtures.py --harness B --bundle F --reference blur3
                                            # what the floors reject
                                            # (calibration, not CI)
    python3 tools/check-fixtures.py --compare DST REF \
        --metrics-thresholds tests/fixtures/extended-thresholds.json \
        --profile identity

Exit status: 0 every fixture within its floors, 1 a fixture out of them or a
harness run that failed, 2 a usage error (including --compare without
--metrics-thresholds) or a threshold file that cannot be used.
"""

import argparse
import array
import contextlib
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
DEFAULT_ID = "com.ofxplugindeveloper.referencegain"
# the key in the thresholds file -> the suffix tools/make-fixtures.py writes
SUFFIX = {"quantise8": "q8", "blur3": "blur3"}


def shown(path):
    """A path for a message: relative to the root, or absolute across mounts."""
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:  # a temporary directory on another drive
        return path


def read_report(path):
    """The harness's --json report: a dict, or a reason it cannot be used."""
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as error:
        return None, "unreadable report %s (%s)" % (path, error)
    if not isinstance(report, dict) or "metrics" not in report or "failed" not in report:
        return None, "%s is not a contract_test report" % path
    if not isinstance(report["metrics"], list) or not report["metrics"]:
        return None, "%s holds no metric comparisons" % path
    if not all(isinstance(entry, dict) for entry in report["metrics"]):
        return None, "%s has a metric entry that is not an object" % path
    return report, ""


def number(entry, key):
    """A metric from one report entry: +inf for the identity flag, NaN if absent."""
    value = entry.get(key)
    if value is None:
        return math.inf if entry.get("psnr_infinite") else math.nan
    return float(value)


def worst(report):
    """The lowest PSNR and SSIM any comparison in the report reached."""
    psnr = math.inf
    ssim = math.inf
    for entry in report["metrics"]:
        psnr = min(psnr, number(entry, "psnr_db"))
        ssim = min(ssim, number(entry, "ssim"))
    return psnr, ssim


def ok(value, floor):
    """The comparison the gate makes, used by the matrix and the self-test."""
    if math.isnan(value):
        return False
    return value >= floor


def run(harness, bundle, fixture, reference, width, height, grid, out, metrics_only=False):
    command = [harness, bundle, "--id", grid.identifier,
               "--param", "gain:double", "--clip", "Source", "--clip", "Output",
               "--concurrency-threads", "0",
               "--size", "%dx%d" % (width, height),
               "--src", os.path.join(FIXTURES, fixture["file"]),
               "--golden", reference, "--json", out]
    if metrics_only or grid.psnr_min is not None or grid.ssim_min is not None:
        # A degraded reference is supposed to differ, so the pixel bound is not
        # the question: the metric bound is (--metrics-only).
        command.append("--metrics-only")
    if grid.psnr_min is not None:
        command += ["--psnr-min", "%g" % grid.psnr_min]
    if grid.ssim_min is not None:
        command += ["--ssim-min", "%g" % grid.ssim_min]
    return subprocess.run(command, capture_output=True, text=True)


def load_matrix(thresholds):
    manifest_path = os.path.join(FIXTURES, "manifest.json")
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    with open(thresholds, encoding="utf-8") as f:
        recorded = json.load(f)
    if recorded.get("version") != 1:
        raise SystemExit("check-fixtures: %s has no version 1" % thresholds)
    return manifest["fixtures"], recorded["fixtures"]


class Grid(object):
    """One fixture's floors, and the id the harness is asked for."""

    def __init__(self, identifier, psnr_min, ssim_min):
        self.identifier = identifier
        self.psnr_min = psnr_min
        self.ssim_min = ssim_min


def references_for(directory):
    """The derived lossy references, written by the generator into `directory`."""
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make-fixtures.py"),
                    "--manifest", os.path.join(FIXTURES, "manifest.json"),
                    "--degraded", directory], check=True, capture_output=True)
    return directory


def gate(args):
    fixtures, recorded = load_matrix(args.thresholds)
    with tempfile.TemporaryDirectory(prefix="ofx-fixture-gate-",
                                         dir=scratch_root()) as scratch:
        report_path = os.path.join(scratch, "report.json")
        problem = 0
        rows = []
        for fixture in fixtures:
            entry = recorded.get(fixture["name"])
            if not entry or "gate" not in entry:
                print("check-fixtures: %s has no recorded threshold" % fixture["name"],
                      file=sys.stderr)
                problem = 1
                continue
            limits = entry["gate"]
            reference = os.path.join(FIXTURES, fixture["file"])
            if args.reference:
                reference = os.path.join(args.references, "%s.%s.rgb"
                                         % (fixture["name"], args.reference))
            grid = Grid(args.id, limits.get("psnr_min"), limits.get("ssim_min"))
            if os.path.exists(report_path):
                os.unlink(report_path)
            result = run(args.harness, args.bundle, fixture, reference, fixture["width"],
                         fixture["height"], grid, report_path)
            parsed, why = read_report(report_path)
            if parsed is None:
                print("check-fixtures: %s: %s" % (fixture["name"], why), file=sys.stderr)
                problem = 1
                continue
            psnr, ssim = worst(parsed)
            # The harness enforced the floors; the report is read to print what it
            # measured, and a report that disagrees with the exit status is a
            # failure rather than a line to trust.
            enforced = ok(psnr, grid.psnr_min) if grid.psnr_min is not None else True
            if grid.ssim_min is not None:
                enforced = enforced and ok(ssim, grid.ssim_min)
            agrees = (result.returncode == 0) == (enforced and parsed["failed"] == 0)
            if result.returncode != 0 or not agrees:
                print("check-fixtures: %s failed (exit %d, psnr %s, ssim %s)"
                      % (fixture["name"], result.returncode, psnr, ssim), file=sys.stderr)
                problem = 1
            rows.append({"fixture": fixture["name"], "psnr_db": psnr, "ssim": ssim,
                         "exit": result.returncode})
            print("  %-12s %-11s psnr %8s dB  ssim %-10s %s"
                  % (fixture["name"], fixture["class"],
                     "inf" if math.isinf(psnr) else "%.2f" % psnr,
                     "n/a" if math.isnan(ssim) else "%.6f" % ssim,
                     "pass" if result.returncode == 0 else "FAIL"))
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump({"reference": args.reference or "source", "fixtures": rows,
                           "failed": problem}, f, indent=2)
                f.write("\n")
        if problem:
            print("check-fixtures: the matrix FAILED", file=sys.stderr)
            return 1
        print("check-fixtures: %d fixture(s) within their recorded floors" % len(rows))
        return 0


def measure(args):
    directory = tempfile.mkdtemp(prefix="ofx-fixtures-", dir=scratch_root())
    try:
        return measure_into(args, directory)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def measure_into(args, directory):
    fixtures = load_manifest()
    references_for(directory)
    recorded = {"version": 1,
                "generator": "tools/check-fixtures.py --measure",
                "instrument": "the contract harness's psnr/ssim (--json), the same "
                              "bytes --src/--golden compare",
                "rule": "psnr_min is the measured 8-bit round-trip PSNR "
                        "truncated to whole decibels and ssim_min the measured SSIM "
                        "truncated to two decimals, recorded only where the round "
                        "trip lost SSIM; a path that loses more than the 8-bit path "
                        "fails, and the blur's score is recorded as whether it is "
                        "below that floor (a witness) or not",
                "degradations": ["quantise8", "blur3"],
                "fixtures": {}}
    report_path = os.path.join(directory, "measure-report.json")
    for fixture in fixtures:
        measured = {}
        for degradation in ("quantise8", "blur3"):
            reference = os.path.join(directory, "%s.%s.rgb"
                                   % (fixture["name"], SUFFIX[degradation]))
            if os.path.exists(report_path):
                os.unlink(report_path)
            result = run(args.harness, args.bundle, fixture, reference, fixture["width"],
                         fixture["height"], Grid(args.id, None, None), report_path,
                         metrics_only=True)
            parsed, why = read_report(report_path)
            if parsed is None or result.returncode != 0:
                raise SystemExit(
                    "check-fixtures: %s/%s: %s\n  %s\n  %s"
                    % (fixture["name"], degradation,
                       why or "run failed (exit %d)" % result.returncode,
                       " ".join(result.args), result.stdout[-1200:] + result.stderr[-800:]))
            psnr, ssim = worst(parsed)
            measured[degradation] = {"psnr_db": None if math.isinf(psnr) else psnr,
                                     "psnr_infinite": math.isinf(psnr),
                                     "ssim": ssim}
        finite = [(name, value) for name, value in measured.items()
                  if not value["psnr_infinite"]]
        if not finite:
            raise SystemExit("check-fixtures: %s: both degradations are lossless, so "
                             "no measured floor exists" % fixture["name"])
        # The tighter of the two measured losses is the floor: a path that
        # loses more than either measured path fails.  Which one is tighter is a
        # property of the fixture, not a choice - an 8-bit round trip loses more
        # on an HDR highlight (it clamps), the blur loses more on a texture.
        best_name, best = max(finite, key=lambda pair: pair[1]["psnr_db"])  # finite
        gate_entry = {"psnr_min": float(math.floor(best["psnr_db"]))}
        def dbshow(entry):
            return "inf" if entry["psnr_infinite"] else "%.3f" % entry["psnr_db"]

        why = ("the tighter measured loss is %s at %s dB (quantise8 %s, blur3 "
               "%s), so a path that loses more fails"
               % (best_name, dbshow(best), dbshow(measured["quantise8"]),
                  dbshow(measured["blur3"])))
        if best["ssim"] < 1.0:
            gate_entry["ssim_min"] = math.floor(best["ssim"] * 1000.0) / 1000.0
            why += "; ssim on that path is %.6f, bounded the same way" % best["ssim"]
        else:
            why += "; ssim on that path is 1.0, so ssim is not a gate here"
        other = measured["blur3"] if best_name == "quantise8" else measured["quantise8"]
        other_psnr = math.inf if other["psnr_infinite"] else other["psnr_db"]
        witness = other_psnr < gate_entry["psnr_min"]
        if witness:
            why += "; the other path (%.3f dB) is the run this floor rejects" % (
                other_psnr)
        else:
            why += ("; the other path (%.3f dB) is not worse, so it is not a witness "
                    "for this floor" % other_psnr)
        recorded["fixtures"][fixture["name"]] = {
            "class": fixture["class"], "size": "%dx%d" % (fixture["width"],
                                                         fixture["height"]),
            "measured": measured, "gate": gate_entry, "witness": witness,
            "why": why,
        }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(recorded, f, indent=2)
        f.write("\n")
    print("check-fixtures: measured %d fixture(s) into %s"
          % (len(recorded["fixtures"]), shown(args.out)))
    return 0


def load_manifest():
    with open(os.path.join(FIXTURES, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)["fixtures"]


# ---- extended deterministic metrics (MAE/RMSE/per-channel/alpha/alignment/
# boundary/temporal) --------------------------------------------------------
# The contract harness reports MAE, RMSE, per-channel and alpha numbers too
# (testkit/contract_metrics.h).  These functions are the standalone, file-level
# path for frames the harness does not render (temporal pairs, padded buffers,
# partial windows, RGBA goldens), shared with the self-test so a metric cannot
# stop failing.

def scratch_root():
    """A scratch directory under the project root (AGENTS.md rule 7)."""
    base = os.environ.get("CHECK_FIXTURES_SCRATCH") or os.path.join(
        ROOT, ".validation", "check-fixtures")
    os.makedirs(base, exist_ok=True)
    return base


class Frame(object):
    def __init__(self, width, height, channels, planes):
        self.width = width
        self.height = height
        self.channels = channels
        self.planes = planes  # list of 3 or 4 lists/arrays, each width*height floats


class FrameError(Exception):
    pass


def parse_size(text):
    if not text or "x" not in text.lower():
        raise FrameError("a raw frame needs --size WxH")
    left, right = text.lower().split("x", 1)
    try:
        width, height = int(left), int(right)
    except ValueError:
        raise FrameError("size %r is not WxH" % text)
    if width <= 0 or height <= 0:
        raise FrameError("size %r must be positive" % text)
    return width, height


def float_plane(raw):
    values = array.array("f")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return list(values)


def load_frame(path, size=None, channels=None):
    """Read planar RGB/RGBA floats or the harness PFRAME format (v1 or v2)."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as error:
        raise FrameError("cannot read %s: %s" % (path, error))
    pixels_per_row = None
    if data.startswith(b"PFRAME "):
        first = data.find(b"\n")
        second = data.find(b"\n", first + 1)
        if first < 0 or second < 0:
            raise FrameError("%s has a truncated PFRAME header" % path)
        try:
            version = int(data[len(b"PFRAME "):first].strip())
            tokens = data[first + 1:second].decode("ascii").split()
            width, height, count = int(tokens[0]), int(tokens[1]), int(tokens[2])
        except (ValueError, IndexError):
            raise FrameError("%s has an unreadable PFRAME header" % path)
        if tokens[3:4] != ["float32"] or count not in (3, 4):
            raise FrameError("%s is not float32 RGB/RGBA" % path)
        if version == 1:
            if count != 4:
                raise FrameError("%s PFRAME 1 must carry 4 channels" % path)
            row_bytes, origin = width * 4 * 4, "top"
        elif version == 2:
            if len(tokens) < 6:
                raise FrameError("%s PFRAME 2 needs rowBytes and origin" % path)
            try:
                row_bytes = int(tokens[4])
            except ValueError:
                raise FrameError("%s PFRAME 2 rowBytes is not an integer" % path)
            origin = tokens[5].lower()
            if row_bytes < width * count * 4 or origin not in ("top", "bottom"):
                raise FrameError("%s PFRAME 2 rowBytes or origin is invalid" % path)
        else:
            raise FrameError("%s uses unsupported PFRAME version %d" % (path, version))
        payload = data[second + 1:]
        if len(payload) < row_bytes * height:
            raise FrameError("%s holds fewer bytes than its header says" % path)
        planes = [[0.0] * (width * height) for _ in range(count)]
        row_floats = width * count
        for file_row in range(height):
            row = file_row if origin == "top" else height - 1 - file_row
            start = file_row * row_bytes
            values = float_plane(payload[start:start + row_floats * 4])
            for x in range(width):
                base = x * count
                index = row * width + x
                for c in range(count):
                    planes[c][index] = values[base + c]
        return Frame(width, height, count, planes)
    if size is None:
        raise FrameError("raw frame %s needs --size WxH" % path)
    width, height = size
    pixels = width * height
    count = channels
    if count is None:
        if len(data) == pixels * 12:
            count = 3
        elif len(data) == pixels * 16:
            count = 4
        else:
            raise FrameError("%s holds %d bytes, neither RGB nor RGBA at %dx%d"
                             % (path, len(data), width, height))
    if len(data) != pixels * count * 4:
        raise FrameError("%s holds %d bytes, expected %d at %dx%d x %d channel(s)"
                         % (path, len(data), pixels * count * 4, width, height, count))
    values = float_plane(data)
    return Frame(width, height, count,
                 [values[c * pixels:(c + 1) * pixels] for c in range(count)])


def frame_metrics(dst, ref, max_shift=2, alignment=True):
    """All deterministic metrics for two frames of the same size."""
    if dst.width != ref.width or dst.height != ref.height:
        raise FrameError("frame is %dx%d, reference is %dx%d"
                         % (dst.width, dst.height, ref.width, ref.height))
    if ref.channels == 4 and dst.channels != 4:
        raise FrameError("an RGBA reference needs an RGBA frame")
    width, height = dst.width, dst.height
    pixels = width * height
    if pixels <= 0:
        raise FrameError("empty frame")
    sums_abs = [0.0] * 4
    sums_sq = [0.0] * 4
    max_abs = [0.0] * 4
    peaks = [1.0] * 4
    alpha_reference = "golden" if ref.channels == 4 else "opaque 1.0"
    for c in range(4):
        if c < 3:
            a_plane = dst.planes[c]
            b_plane = ref.planes[c]
        else:
            if dst.channels < 4:
                continue
            a_plane = dst.planes[3]
            b_plane = ref.planes[3] if ref.channels == 4 else None
        abs_sum = 0.0
        sq_sum = 0.0
        worst = 0.0
        peak = 1.0 if c == 3 else 1.0
        for i in range(pixels):
            a = a_plane[i]
            b = b_plane[i] if b_plane is not None else 1.0
            if not math.isfinite(a) or not math.isfinite(b):
                raise FrameError("frame or reference has a non-finite value")
            delta = a - b
            absolute = abs(delta)
            abs_sum += absolute
            sq_sum += delta * delta
            if absolute > worst:
                worst = absolute
            if c < 3:
                peak = max(peak, abs(a), abs(b))
        sums_abs[c] = abs_sum
        sums_sq[c] = sq_sum
        max_abs[c] = worst
        peaks[c] = peak
    rgb_count = pixels * 3.0
    mse = sum(sums_sq[:3]) / rgb_count
    mae = sum(sums_abs[:3]) / rgb_count
    rmse = math.sqrt(mse)
    peak = max(peaks[:3])
    psnr_infinite = (sum(sums_sq[:3]) == 0.0)
    psnr = None if psnr_infinite else 10.0 * math.log10(peak * peak / mse) if mse > 0 else None
    names = ("R", "G", "B", "A")
    channels = {}
    for c in range(4):
        if c == 3 and dst.channels < 4:
            continue
        count = pixels
        ch_mse = sums_sq[c] / count
        ch_rmse = math.sqrt(ch_mse)
        ch_inf = sums_sq[c] == 0.0
        ch_peak = 1.0 if c == 3 else peaks[c]
        ch_psnr = None if ch_inf or ch_rmse == 0.0 else 20.0 * math.log10(ch_peak / ch_rmse)
        channels[names[c]] = {"mae": sums_abs[c] / count, "rmse": ch_rmse,
                              "psnr_db": ch_psnr, "psnr_infinite": ch_inf,
                              "max_abs": max_abs[c]}
    # Single-scale luma SSIM, the same window and constants as the harness.
    luma_got = [0.0] * pixels
    luma_want = [0.0] * pixels
    weights = (0.299, 0.587, 0.114)
    for i in range(pixels):
        luma_got[i] = sum(weights[c] * dst.planes[c][i] for c in range(3))
        luma_want[i] = sum(weights[c] * ref.planes[c][i] for c in range(3))
    c1 = (0.01 * peak) ** 2
    c2 = (0.03 * peak) ** 2
    window = min(8, width, height)
    step = max(1, window // 2)
    total = 0.0
    count = 0
    for wy in range(0, height - window + 1, step):
        for wx in range(0, width - window + 1, step):
            mean_got = 0.0
            mean_want = 0.0
            for dy in range(window):
                row = (wy + dy) * width + wx
                for dx in range(window):
                    mean_got += luma_got[row + dx]
                    mean_want += luma_want[row + dx]
            n = float(window * window)
            mean_got /= n
            mean_want /= n
            var_got = 0.0
            var_want = 0.0
            cov = 0.0
            for dy in range(window):
                row = (wy + dy) * width + wx
                for dx in range(window):
                    a = luma_got[row + dx] - mean_got
                    b = luma_want[row + dx] - mean_want
                    var_got += a * a
                    var_want += b * b
                    cov += a * b
            var_got /= n
            var_want /= n
            cov /= n
            total += ((2.0 * mean_got * mean_want + c1) * (2.0 * cov + c2)) / (
                (mean_got * mean_got + mean_want * mean_want + c1) *
                (var_got + var_want + c2))
            count += 1
    ssim = total / count if count else None
    result = {
        "valid": True,
        "psnr_db": psnr, "psnr_infinite": psnr_infinite,
        "mae": mae, "rmse": rmse, "mse": mse, "ssim": ssim, "peak": peak,
        "channels": channels,
        "alpha": {"reference": alpha_reference,
                  "mae": sums_abs[3] / pixels if dst.channels == 4 else 0.0,
                  "max": max_abs[3] if dst.channels == 4 else 0.0},
        "boundary": boundary_metrics(dst, ref),
        "alignment": alignment_metrics(dst, ref, max_shift) if alignment else None,
    }
    return result


def boundary_metrics(dst, ref):
    width, height = dst.width, dst.height
    border_abs = 0.0
    border_sq = 0.0
    border_max = 0.0
    border_n = 0
    inner_abs = 0.0
    inner_max = 0.0
    inner_n = 0
    for y in range(height):
        for x in range(width):
            index = y * width + x
            edge = x == 0 or y == 0 or x == width - 1 or y == height - 1
            for c in range(3):
                delta = abs(dst.planes[c][index] - ref.planes[c][index])
                if edge:
                    border_abs += delta
                    border_sq += delta * delta
                    border_max = max(border_max, delta)
                    border_n += 1
                else:
                    inner_abs += delta
                    inner_max = max(inner_max, delta)
                    inner_n += 1
    return {
        "border_mae": border_abs / border_n if border_n else 0.0,
        "border_rmse": math.sqrt(border_sq / border_n) if border_n else 0.0,
        "border_max": border_max,
        "interior_mae": inner_abs / inner_n if inner_n else None,
        "interior_max": inner_max if inner_n else None,
    }


def alignment_metrics(dst, ref, max_shift=2):
    """Integer shift search; a shifted frame must not report shift (0,0)."""
    width, height = dst.width, dst.height
    max_shift = max(0, int(max_shift))
    best = None
    candidates = [(dx, dy) for dy in range(-max_shift, max_shift + 1)
                  for dx in range(-max_shift, max_shift + 1)]
    # On a periodic image (a two-pixel checker) several shifts score zero.  The
    # smallest shift wins the tie, so an identity frame always reports [0, 0].
    candidates.sort(key=lambda pair: (abs(pair[0]) + abs(pair[1]),
                                      abs(pair[0]), abs(pair[1]), pair[0], pair[1]))
    for dx, dy in candidates:
        x0, x1 = max(0, -dx), min(width, width - dx)
        y0, y1 = max(0, -dy), min(height, height - dy)
        if x1 <= x0 or y1 <= y0:
            continue
        total = 0.0
        count = 0
        for y in range(y0, y1):
            ref_row = y * width
            dst_row = (y + dy) * width
            for x in range(x0, x1):
                for c in range(3):
                    total += abs(dst.planes[c][dst_row + x + dx] -
                                 ref.planes[c][ref_row + x])
                    count += 1
        score = total / count if count else math.inf
        if best is None or score < best[0] - 1e-15:
            best = (score, dx, dy)
    if best is None:
        return {"shift": [0, 0], "aligned": True, "aligned_mae": None,
                "unaligned_mae": None, "max_shift": max_shift}
    unaligned = 0.0
    count = width * height * 3
    for c in range(3):
        for i in range(width * height):
            unaligned += abs(dst.planes[c][i] - ref.planes[c][i])
    unaligned /= count
    return {"shift": [best[1], best[2]], "aligned": best[1] == 0 and best[2] == 0,
            "aligned_mae": best[0], "unaligned_mae": unaligned,
            "max_shift": max_shift}


def temporal_metrics(dst, ref, prev_dst, prev_ref):
    """The output delta against the reference delta: flicker shows up here."""
    if (dst.width, dst.height) != (prev_dst.width, prev_dst.height):
        raise FrameError("temporal frames differ in size")
    if (ref.width, ref.height) != (prev_ref.width, prev_ref.height):
        raise FrameError("temporal references differ in size")
    if (dst.width, dst.height) != (ref.width, ref.height):
        raise FrameError("temporal frame and reference differ in size")
    pixels = dst.width * dst.height
    error_abs = 0.0
    error_max = 0.0
    output_change = 0.0
    reference_change = 0.0
    for c in range(3):
        for i in range(pixels):
            out_delta = dst.planes[c][i] - prev_dst.planes[c][i]
            ref_delta = ref.planes[c][i] - prev_ref.planes[c][i]
            error_abs += abs(out_delta - ref_delta)
            error_max = max(error_max, abs(out_delta - ref_delta))
            output_change += abs(out_delta)
            reference_change += abs(ref_delta)
    count = pixels * 3.0
    return {"delta_mae": error_abs / count, "delta_max": error_max,
            "output_change_mae": output_change / count,
            "reference_change_mae": reference_change / count}


def apply_thresholds(metrics, limits):
    """Check a metrics dict against one limits object; returns failure names."""
    problems = []

    def at_most(name, value, bound):
        if bound is None:
            return
        if value is None or value > bound:
            problems.append("%s %s > %s" % (name, value, bound))

    def at_least(name, value, bound, infinite=False):
        if bound is None:
            return
        if infinite:
            return
        if value is None or value < bound:
            problems.append("%s %s < %s" % (name, value, bound))

    at_most("mae", metrics.get("mae"), limits.get("mae_max"))
    at_most("rmse", metrics.get("rmse"), limits.get("rmse_max"))
    at_least("psnr", metrics.get("psnr_db"), limits.get("psnr_min"),
             metrics.get("psnr_infinite", False))
    at_least("ssim", metrics.get("ssim"), limits.get("ssim_min"))
    channel_limits = limits.get("channels", {})
    for name, channel in (metrics.get("channels") or {}).items():
        limit = channel_limits.get(name, {})
        at_most("%s.mae" % name, channel.get("mae"), limit.get("mae_max"))
        at_most("%s.rmse" % name, channel.get("rmse"), limit.get("rmse_max"))
        at_most("%s.max_abs" % name, channel.get("max_abs"), limit.get("max_abs_max"))
        at_least("%s.psnr" % name, channel.get("psnr_db"), limit.get("psnr_min"),
                 channel.get("psnr_infinite", False))
    alpha = metrics.get("alpha") or {}
    at_most("alpha.mae", alpha.get("mae"), limits.get("alpha_mae_max"))
    at_most("alpha.max", alpha.get("max"), limits.get("alpha_max_max"))
    boundary = metrics.get("boundary") or {}
    at_most("boundary.mae", boundary.get("border_mae"),
            limits.get("boundary_mae_max"))
    at_most("boundary.max", boundary.get("border_max"),
            limits.get("boundary_max_max"))
    alignment = metrics.get("alignment")
    if alignment is not None and limits.get("require_alignment"):
        if not alignment.get("aligned", False):
            problems.append("alignment shift %s is not [0, 0]"
                            % (alignment.get("shift"),))
    # Temporal bounds are not applicable to a single-frame comparison; only
    # check them when the caller supplied --prev and a temporal delta exists.
    if "temporal" in metrics:
        temporal = metrics.get("temporal") or {}
        at_most("temporal.delta_mae", temporal.get("delta_mae"),
                limits.get("temporal_delta_mae_max"))
        at_most("temporal.delta_max", temporal.get("delta_max"),
                limits.get("temporal_delta_max_max"))
    return problems


def compare_limits(args):
    """Read and validate the limits for --compare; returns (limits, error).

    A comparison without limits is refused with exit 2 by compare_command: an
    empty limits object made every error pass after checking no threshold. The
    message names the committed example file so the caller can copy the command.
    """
    if not args.metrics_thresholds:
        return None, ("--compare requires --metrics-thresholds FILE; for example "
                      "tests/fixtures/extended-thresholds.json with --profile identity; "
                      "a comparison without limits cannot pass")
    try:
        with open(args.metrics_thresholds, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as error:
        return None, "cannot read %s: %s" % (args.metrics_thresholds, error)
    if not isinstance(record, dict):
        return None, "%s is not a JSON limits object" % args.metrics_thresholds
    profiles = record.get("profiles") or {}
    if args.profile:
        if not isinstance(profiles, dict) or args.profile not in profiles:
            available = ", ".join(sorted(profiles)) if isinstance(profiles, dict) else ""
            suffix = " (available: %s)" % available if available else ""
            return None, "%s has no profile '%s'%s" % (args.metrics_thresholds,
                                                        args.profile, suffix)
        profile = profiles[args.profile]
        if not isinstance(profile, dict):
            return None, "%s profile '%s' is not an object" % (args.metrics_thresholds,
                                                                args.profile)
        limits = profile.get("limits", profile)
    else:
        limits = record.get("limits", record.get("profile", {}))
        if not limits and isinstance(profiles, dict) and profiles:
            available = ", ".join(sorted(profiles))
            return None, ("%s defines profiles (%s); pass --profile NAME"
                          % (args.metrics_thresholds, available))
    if not isinstance(limits, dict) or not limits:
        return None, ("%s selects no limits; pass --profile NAME or give a file "
                      "that carries limits" % args.metrics_thresholds)
    return limits, None


def compare_command(args):
    limits, error = compare_limits(args)
    if error:
        print("check-fixtures: %s" % error, file=sys.stderr)
        return 2
    dst_path, ref_path = args.compare
    try:
        size = parse_size(args.size) if args.size else None
        dst = load_frame(dst_path, size)
        ref = load_frame(ref_path, (dst.width, dst.height))
        metrics = frame_metrics(dst, ref, max_shift=args.max_shift)
        if args.prev:
            prev_dst = load_frame(args.prev, (dst.width, dst.height))
            prev_ref_path = args.prev_reference or ref_path
            prev_ref = load_frame(prev_ref_path, (dst.width, dst.height))
            metrics["temporal"] = temporal_metrics(dst, ref, prev_dst, prev_ref)
    except FrameError as error:
        print("check-fixtures: %s" % error, file=sys.stderr)
        return 2
    problems = apply_thresholds(metrics, limits)
    output = {"compared": [dst_path, ref_path], "metrics": metrics,
              "limits": limits, "problems": problems, "passed": not problems}
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(output, handle, indent=2)
            handle.write("\n")
    print("  mae %.9g  rmse %.9g  psnr %s dB  ssim %s" % (
        metrics["mae"], metrics["rmse"],
        "inf" if metrics["psnr_infinite"] else "%.3f" % metrics["psnr_db"]
        if metrics["psnr_db"] is not None else "n/a",
        "n/a" if metrics["ssim"] is None else "%.6f" % metrics["ssim"]))
    print("  channels: " + "  ".join(
        "%s mae %.6g rmse %.6g max %.6g" % (name, value["mae"], value["rmse"],
                                            value["max_abs"])
        for name, value in metrics["channels"].items()))
    print("  alpha (%s): mae %.6g max %.6g" % (
        metrics["alpha"]["reference"], metrics["alpha"]["mae"],
        metrics["alpha"]["max"]))
    print("  boundary: border mae %.6g max %.6g, interior max %s" % (
        metrics["boundary"]["border_mae"], metrics["boundary"]["border_max"],
        metrics["boundary"]["interior_max"]))
    if metrics["alignment"]:
        print("  alignment: shift %s, aligned mae %.6g (unaligned %.6g)" % (
            metrics["alignment"]["shift"], metrics["alignment"]["aligned_mae"],
            metrics["alignment"]["unaligned_mae"]))
    if "temporal" in metrics:
        print("  temporal delta: mae %.6g max %.6g (output change %.6g, reference %.6g)"
              % (metrics["temporal"]["delta_mae"], metrics["temporal"]["delta_max"],
                 metrics["temporal"]["output_change_mae"],
                 metrics["temporal"]["reference_change_mae"]))
    for problem in problems:
        print("  FAIL %s" % problem, file=sys.stderr)
    print("check-fixtures: %s" % ("PASS" if not problems else "FAILED"))
    return 0 if not problems else 1


def selftest():
    """The truth table, including seeded failures for every extended metric."""
    cases = []
    previous_tempdir = tempfile.tempdir
    tempfile.tempdir = scratch_root()

    def expect(what, condition):
        cases.append((what, condition))

    for value, floor, wanted in ((1.0, 1.0, True), (0.99, 1.0, False),
                                 (math.inf, 30.0, True), (math.nan, 0.0, False)):
        expect("value %s against floor %s is %s" % (value, floor, wanted),
               ok(value, floor) == wanted)

    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "report.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"checks": 2, "skipped": 0, "failed": 0, '
                    '"metrics": [{"golden": "a", "psnr_db": null, '
                    '"psnr_infinite": true, "ssim": 1.0, "valid": true}]}')
        parsed, why = read_report(path)
        expect("an infinite PSNR is read as infinity, not as a missing number",
               parsed is not None and math.isinf(worst(parsed)[0]))
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"checks": 2, "skipped": 0, "failed": 1, "metrics": []}')
        parsed, _ = read_report(path)
        expect("a report that holds no metrics is refused, not read as infinity",
               parsed is None)
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"checks": 1, "failed": 0}')  # no metrics at all
        expect("a file that is not a report is refused by name",
               read_report(path)[0] is None)
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"checks": 1, "failed": 0, "metrics": [not json]}')
        expect("malformed JSON is refused, not parsed as zero",
               read_report(path)[0] is None)
        os.unlink(path)
        expect("a missing report is refused by name", read_report(path)[0] is None)
        limits_path = os.path.join(directory, "limits.json")
        with open(limits_path, "w", encoding="utf-8") as f:
            f.write('{"profiles": {"identity": {"limits": {"mae_max": 0.0}}}, '
                    '"limits": {}}')
        missing = argparse.Namespace(metrics_thresholds=None, profile=None,
                                     compare=("missing-dst", "missing-ref"))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = compare_command(missing)
        expect("compare without --metrics-thresholds is refused with exit 2 and "
               "names tests/fixtures/extended-thresholds.json",
               code == 2 and "tests/fixtures/extended-thresholds.json" in stderr.getvalue())
        expect("a profiles file without --profile is refused, not treated as empty limits",
               compare_limits(argparse.Namespace(metrics_thresholds=limits_path,
                                                 profile=None))[1] is not None and
               "--profile" in compare_limits(argparse.Namespace(
                   metrics_thresholds=limits_path, profile=None))[1])
        empty_path = os.path.join(directory, "empty-limits.json")
        with open(empty_path, "w", encoding="utf-8") as f:
            f.write('{"limits": {}}')
        expect("an empty limits object is refused instead of passing",
               compare_limits(argparse.Namespace(metrics_thresholds=empty_path,
                                                 profile=None))[0] is None)

    # ---- seeded failures for the extended file-level metrics ---------------
    width, height = 16, 12
    pixels = width * height

    def make_frame(damage=None, alpha=1.0, channels=4):
        planes = [[], [], [], []][:channels]
        for c in range(channels):
            for y in range(height):
                for x in range(width):
                    if c == 3:
                        value = alpha
                    else:
                        value = ((x / 15.0) if c == 0 else
                                 (y / 11.0) if c == 1 else 0.25 + 0.5 * ((x + y) / 26.0))
                    if damage and damage(c, x, y) is not None:
                        value = damage(c, x, y)
                    planes[c].append(value)
        return Frame(width, height, channels, planes)

    base = make_frame()
    identity = frame_metrics(base, base)
    expect("identity: MAE and RMSE are zero",
           identity["mae"] == 0.0 and identity["rmse"] == 0.0)
    expect("identity: PSNR is infinite and SSIM is one",
           identity["psnr_infinite"] and identity["ssim"] == 1.0)
    expect("identity: all four channels and boundary are zero",
           all(value["mae"] == 0.0 and value["psnr_infinite"]
               for value in identity["channels"].values()) and
           identity["boundary"]["border_max"] == 0.0 and
           identity["alpha"]["mae"] == 0.0)
    expect("identity: alignment reports shift [0, 0]",
           identity["alignment"]["shift"] == [0, 0] and
           identity["alignment"]["aligned"] and
           identity["alignment"]["unaligned_mae"] == 0.0)

    damaged = make_frame(damage=lambda c, x, y: 0.4 if (c == 0 and x >= 4 and y >= 3) else None)
    metrics = frame_metrics(damaged, base)
    expect("seeded RGB error moves MAE, RMSE, PSNR and SSIM",
           metrics["mae"] > 0.0 and metrics["rmse"] > 0.0 and
           not metrics["psnr_infinite"] and metrics["psnr_db"] < 60.0 and
           metrics["ssim"] < 1.0)
    exact_limits = {"mae_max": 0.0, "rmse_max": 0.0, "psnr_min": 60.0,
                    "ssim_min": 0.999, "alpha_mae_max": 0.0,
                    "alpha_max_max": 0.0, "require_alignment": True,
                    "boundary_max_max": 0.0, "channels": {
                        "R": {"mae_max": 0.0, "rmse_max": 0.0, "psnr_min": 60.0,
                              "max_abs_max": 0.0},
                        "G": {"mae_max": 0.0}, "B": {"mae_max": 0.0},
                        "A": {"mae_max": 0.0}}}
    problems = apply_thresholds(metrics, exact_limits)
    expect("seeded RGB error fails the MAE, RMSE, PSNR and SSIM thresholds",
           any(p.startswith("mae ") for p in problems) and
           any(p.startswith("rmse ") for p in problems) and
           any(p.startswith("psnr ") for p in problems) and
           any(p.startswith("ssim ") for p in problems))
    zero_limits = {"mae_max": 0.0, "rmse_max": 0.0, "psnr_min": 60.0,
                   "ssim_min": 1.0}
    expect("zero-limit thresholds pass an identity frame",
           apply_thresholds(identity, zero_limits) == [])
    expect("zero-limit thresholds fail a damaged frame",
           any(p.startswith("mae ") for p in apply_thresholds(metrics, zero_limits)))
    expect("a red-only seeded error fails R but not G",
           metrics["channels"]["R"]["mae"] > 0.0 and
           metrics["channels"]["G"]["mae"] == 0.0 and
           metrics["channels"]["B"]["mae"] == 0.0 and
           any(p.startswith("R.") for p in problems) and
           not any(p.startswith("G.") for p in problems) and
           metrics["channels"]["R"]["psnr_db"] < 60.0)

    alpha_damaged = make_frame(damage=lambda c, x, y: 0.5 if c == 3 else None)
    alpha_metrics = frame_metrics(alpha_damaged, base)
    alpha_problems = apply_thresholds(alpha_metrics, exact_limits)
    expect("alpha-only damage leaves RGB exact but fails alpha",
           alpha_metrics["mae"] == 0.0 and alpha_metrics["alpha"]["mae"] > 0.0 and
           alpha_metrics["channels"]["A"]["mae"] > 0.0 and
           any(p.startswith("alpha.mae") for p in alpha_problems) and
           any(p.startswith("A.") for p in alpha_problems))
    golden_alpha = make_frame(channels=4)
    golden_alpha.planes[3] = [0.75] * pixels
    golden_alpha_damage = make_frame(channels=4)
    golden_alpha_damage.planes[3] = [0.25] * pixels
    golden_alpha_metrics = frame_metrics(golden_alpha_damage, golden_alpha,
                                         alignment=False)
    expect("an RGBA golden measures alpha against the golden alpha",
           golden_alpha_metrics["alpha"]["reference"] == "golden" and
           abs(golden_alpha_metrics["alpha"]["mae"] - 0.5) < 1e-12)

    boundary_damaged = make_frame(
        damage=lambda c, x, y: 0.2 if (c == 2 and x == width - 1) else None)
    boundary_metrics_value = frame_metrics(boundary_damaged, base, alignment=False)
    expect("a boundary-only error raises border_max and fails the boundary bound",
           boundary_metrics_value["boundary"]["border_max"] > 0.0 and
           boundary_metrics_value["boundary"]["interior_max"] == 0.0 and
           any(p.startswith("boundary.max")
               for p in apply_thresholds(boundary_metrics_value, exact_limits)))
    interior_damaged = make_frame(
        damage=lambda c, x, y: 0.2 if (c == 2 and x == 3 and y == 3) else None)
    interior = frame_metrics(interior_damaged, base, alignment=False)
    expect("an interior-only error leaves border_max zero",
           interior["boundary"]["border_max"] == 0.0 and
           interior["boundary"]["interior_max"] > 0.0)

    shifted_planes = [[0.0] * pixels for _ in range(4)]
    for y in range(height):
        for x in range(width):
            sx = max(0, x - 1)
            for c in range(3):
                shifted_planes[c][y * width + x] = base.planes[c][y * width + sx]
            shifted_planes[3][y * width + x] = 1.0
    shifted = Frame(width, height, 4, shifted_planes)
    shifted_metrics = frame_metrics(shifted, base, max_shift=2)
    expect("a one-pixel shift is found by alignment and fails require_alignment",
           shifted_metrics["alignment"]["shift"] != [0, 0] and
           not shifted_metrics["alignment"]["aligned"] and
           any(p.startswith("alignment") for p in
               apply_thresholds(shifted_metrics, exact_limits)))

    prev = base
    current = base
    temporal_ok = temporal_metrics(current, base, prev, base)
    expect("temporal: identical output and reference frames have zero delta error",
           temporal_ok["delta_mae"] == 0.0 and temporal_ok["delta_max"] == 0.0)
    flicker_prev = make_frame(damage=lambda c, x, y: 0.9 if c == 1 and x < 5 else None)
    temporal_bad = temporal_metrics(current, base, flicker_prev, base)
    temporal_limits = {"temporal_delta_mae_max": 0.0,
                       "temporal_delta_max_max": 0.0}
    expect("a flickering previous frame fails the temporal delta threshold",
           temporal_bad["delta_mae"] > 0.0 and temporal_bad["delta_max"] > 0.0 and
           any(p.startswith("temporal.delta_mae")
               for p in apply_thresholds({"temporal": temporal_bad}, temporal_limits)))

    with tempfile.TemporaryDirectory(prefix="extended-") as directory:
        rw, rh = 5, 3
        rp = rw * rh
        rgb = make_frame(channels=3)
        raw_path = os.path.join(directory, "raw.rgb")
        with open(raw_path, "wb") as handle:
            for c in range(3):
                handle.write(struct.pack("<%df" % rp, *rgb.planes[c][:rp]))
        loaded = load_frame(raw_path, (rw, rh))
        expect("a raw planar file loads with the given size",
               loaded.width == rw and loaded.height == rh and loaded.channels == 3 and
               loaded.planes[0][0] == rgb.planes[0][0])
        rgba_path = os.path.join(directory, "raw.rgba")
        with open(rgba_path, "wb") as handle:
            for c in range(3):
                handle.write(struct.pack("<%df" % rp, *rgb.planes[c][:rp]))
            handle.write(struct.pack("<%df" % rp, *([1.0] * rp)))
        loaded_rgba = load_frame(rgba_path, (rw, rh))
        expect("a raw planar RGBA file loads with four channels",
               loaded_rgba.channels == 4 and loaded_rgba.planes[3][0] == 1.0)
        pframe_path = os.path.join(directory, "padded.frame")
        row_bytes = rw * 4 * 4 + 16
        header = b"PFRAME 2\n%d %d 4 float32 %d bottom\n" % (rw, rh, row_bytes)
        payload = bytearray()
        for file_row in range(rh):
            row = rh - 1 - file_row
            values = []
            for x in range(rw):
                values += [rgb.planes[0][row * rw + x], rgb.planes[1][row * rw + x],
                           rgb.planes[2][row * rw + x], 1.0]
            payload += struct.pack("<%df" % len(values), *values)
            payload += b"\x00" * (row_bytes - len(values) * 4)
        with open(pframe_path, "wb") as handle:
            handle.write(header + bytes(payload))
        loaded_padded = load_frame(pframe_path)
        expect("PFRAME 2 padded bottom-up rows load in the right order",
               loaded_padded.width == rw and loaded_padded.height == rh and
               loaded_padded.planes[0][0] == rgb.planes[0][0] and
               loaded_padded.planes[1][rw - 1] == rgb.planes[1][rw - 1])
        reference = Frame(rw, rh, 4, [p[:rp] for p in rgb.planes] +
                          [[1.0] * rp])
        mismatch = frame_metrics(loaded_padded, reference)
        expect("a padded frame compares equal to its unpacked reference",
               mismatch["mae"] < 1e-6 and mismatch["alpha"]["mae"] < 1e-6 and
               mismatch["boundary"]["border_max"] < 1e-6)

    tempfile.tempdir = previous_tempdir

    failed = 0
    for what, condition in cases:
        if condition:
            print("ok - self-test: %s" % what)
        else:
            failed += 1
            print("FAIL self-test: %s" % what)
    print("self-test: %d case(s), %d failed" % (len(cases), failed))
    return 0 if failed == 0 else 1


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harness", help="the built contract_test binary")
    parser.add_argument("--bundle", help="the .ofx bundle the matrix renders")
    parser.add_argument("--id", default=DEFAULT_ID, help="the plug-in identifier")
    parser.add_argument("--thresholds", default=os.path.join(FIXTURES, "thresholds.json"))
    parser.add_argument("--reference", choices=["q8", "blur3"],
                        help="compare with a derived lossy reference instead of the "
                             "fixture: what a floor rejects")
    parser.add_argument("--references", default=None,
                        help="where the derived references were generated")
    parser.add_argument("--measure", action="store_true",
                        help="measure the two degradations and write the thresholds")
    parser.add_argument("--out", help="where --measure writes")
    parser.add_argument("--json", help="write the gate's own report here")
    parser.add_argument("--list", action="store_true", help="print the matrix")
    parser.add_argument("--selftest", action="store_true", help="run the truth table")
    parser.add_argument("--compare", nargs=2, metavar=("DST", "REF"),
                        help="compare two frame files with the extended metrics; "
                             "requires --metrics-thresholds (for example "
                             "tests/fixtures/extended-thresholds.json with --profile identity)")
    parser.add_argument("--size", help="WxH for raw planar frames without a PFRAME header")
    parser.add_argument("--max-shift", type=int, default=2,
                        help="largest integer shift the alignment check searches (default 2)")
    parser.add_argument("--prev", help="previous rendered frame for the temporal delta check")
    parser.add_argument("--prev-reference", help="previous reference frame (default: REF)")
    parser.add_argument("--metrics-thresholds",
                        help="REQUIRED with --compare: JSON limits file (for example "
                             "tests/fixtures/extended-thresholds.json); a comparison "
                             "without limits exits 2 instead of passing")
    parser.add_argument("--profile",
                        help="profile name inside the --metrics-thresholds file "
                             "(required when the file defines profiles, e.g. identity)")
    args = parser.parse_args()

    if args.selftest:
        sys.exit(selftest())
    if args.compare:
        sys.exit(compare_command(args))
    if args.list:
        manifest = os.path.join(FIXTURES, "manifest.json")
        with open(manifest, encoding="utf-8") as f:
            for entry in json.load(f)["fixtures"]:
                print("  %-12s %-15s %dx%d" % (entry["name"], entry["class"],
                                               entry["width"], entry["height"]))
        return
    if not args.harness or not args.bundle:
        parser.error("--harness and --bundle are required for a run")
    # CreateProcess on Windows does not resolve a relative executable written
    # with forward slashes; absolute paths are what every caller passes anyway.
    args.harness = os.path.abspath(args.harness)
    args.bundle = os.path.abspath(args.bundle)
    if args.reference and not args.references:
        args.references = tempfile.mkdtemp(prefix="ofx-fixtures-refs-",
                                          dir=scratch_root())
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make-fixtures.py"),
                        "--manifest", os.path.join(FIXTURES, "manifest.json"),
                        "--degraded", args.references], check=True, capture_output=True)
    if args.measure:
        if not args.out:
            parser.error("--measure writes --out thresholds.json")
        sys.exit(measure(args))
    sys.exit(gate(args))


if __name__ == "__main__":
    main()
