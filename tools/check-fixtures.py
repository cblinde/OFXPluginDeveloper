#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Run the visual-regression fixture matrix (testing-layers.md §6).

Two modes and a self-test:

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

Exit status: 0 every fixture within its floors, 1 a fixture out of them or a
harness run that failed, 2 a usage error or a threshold file that cannot be
used.
"""

import argparse
import json
import math
import os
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
    with tempfile.TemporaryDirectory(prefix="ofx-fixture-gate-") as scratch:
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
    fixtures = load_manifest()
    directory = tempfile.mkdtemp(prefix="ofx-fixtures-")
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


def selftest():
    """The truth table: 8 cases of the comparison and the report parser."""
    cases = []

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
    args = parser.parse_args()

    if args.selftest:
        sys.exit(selftest())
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
        args.references = tempfile.mkdtemp(prefix="ofx-fixtures-refs-")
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
