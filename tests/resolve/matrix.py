# SPDX-License-Identifier: BSD-3-Clause
"""The Resolve regression matrix: cases, results and a CPU/GPU comparison.

Each case is a bundle the host installs, a project it builds, one frame it
renders and the pixel check `poc.py` already performs. The matrix adds what the
proof of concept did not have: a list of cases, one run per case, a CPU-vs-GPU
comparison over the rendered frames, and results a machine can read (JSON,
JUnit) beside a page a person can read (HTML).

The host is real; the cases are not simulated. A machine without Resolve can
run `--selftest` (the writers and the comparison) or `--plan` (the case list),
and both say what did not run.

    python tests/resolve/matrix.py --plan
    python tests/resolve/matrix.py --selftest
    python tests/resolve/matrix.py \
        --cases tests/resolve/cases.json \
        --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
        --source build/resolve/source.png \
        --reference build/resolve/source.png \
        --out build/resolve/matrix

A case must name `bundle`, `effect` and its `bundle` build. The bundles are
build outputs, not committed; build the two templates first, at gain 2.0:

    REFERENCE_GAIN_DEFAULT=2.0 templates/minimal-ofx/build.sh
    CUDA_ARCHS=86 GAIN_DEFAULT=2.0 .\\templates\\minimal-cuda-ofx\\build.bat
"""

import argparse
import html
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import checks
import decode

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DEFAULT_CASES = HERE / "cases.json"

# The CPU/GPU parity bound, written down before any reviewed optimisation is
# adopted. A byte is one 8-bit code value: one code allows a candidate to round
# differently at the last bit; the mean bound allows at most 5% of bytes to differ
# by one, so a channel swap, a half-pixel shift or a different colour matrix
# cannot hide inside it. The current CPU and CUDA paths are bit-exact, and a
# candidate that needs more than this must change the constant with a measured
# reason, not in the same patch that adopts it.
CPU_GPU_TOLERANCE = {"max_mae": 0.05, "max_pixel": 1}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_local(name, timeout=60):
    """One of the checks that needs no host, as a matrix case."""
    started = time.monotonic()
    command = [sys.executable, str(HERE / name)]
    result = subprocess.run(command, cwd=str(REPO), capture_output=True,
                            text=True, timeout=timeout)
    return {
        "id": name.removesuffix(".py"),
        "kind": "local",
        "command": command,
        "exit_code": result.returncode,
        "status": "pass" if result.returncode == 0 else "fail",
        "stdout": result.stdout[-4000:],
        "stderr": result.stderr[-4000:],
        "seconds": round(time.monotonic() - started, 3),
    }


def case_command(case, args, case_dir):
    """The exact `poc.py` command for one case, with every path resolved."""
    bundle = Path(case["bundle"])
    if not bundle.is_absolute():
        bundle = REPO / bundle
    frames = case_dir / "frames"
    report = case_dir / "report.json"
    command = [
        sys.executable, str(HERE / "poc.py"),
        "--bundle", str(bundle),
        "--build-project", "--effect", case["effect"],
        "--source", str(Path(args.source).resolve()),
        "--reference", str(Path(args.reference).resolve()),
        "--expect-gain", str(case.get("expect_gain", 2.0)),
        "--expect", case.get("expect", "1920x1080"),
        "--resolve", str(Path(args.resolve).resolve()),
        "--ofx-dir", str(Path(args.ofx_dir).resolve()),
        "--out", str(frames),
        "--timeline-name", case["id"],
        "--json", str(report),
        "--timeout", str(args.timeout),
    ]
    if case.get("path_log"):
        command.extend(["--path-log", str(case_dir / "path.log")])
    if case.get("gui"):
        command.append("--gui")
    return command, report, frames


def run_case(case, args, out_root):
    case_dir = out_root / "cases" / case["id"]
    case_dir.mkdir(parents=True, exist_ok=True)
    for old in case_dir.glob("frames/*.png"):
        old.unlink()
    command, report_path, frames = case_command(case, args, case_dir)
    started = time.monotonic()
    try:
        result = subprocess.run(command, cwd=str(REPO), capture_output=True,
                                text=True, timeout=args.timeout + 90)
        exit_code = result.returncode
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired as error:
        exit_code = -1
        stdout = (error.stdout or b"").decode("utf-8", "replace") if isinstance(error.stdout, bytes) else (error.stdout or "")
        stderr = (error.stderr or b"").decode("utf-8", "replace") if isinstance(error.stderr, bytes) else (error.stderr or "")
    case_log = case_dir / "run.log"
    case_log.write_text(stdout + ("\n" + stderr if stderr else ""),
                        encoding="utf-8")
    report = {}
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            report = {"result": "fail", "error": f"{type(error).__name__}: {error}"}
    status = "pass" if exit_code == 0 and report.get("result") == "pass" else "fail"
    frame = None
    if frames.is_dir():
        found = sorted(frames.glob("*.png"), key=lambda path: path.stat().st_mtime_ns)
        if found:
            frame = found[-1]
    entry = {
        "id": case["id"],
        "kind": "host",
        "mode": case.get("mode", ""),
        "bundle": str(Path(case["bundle"])),
        "effect": case["effect"],
        "command": command,
        "exit_code": exit_code,
        "status": status,
        "seconds": round(time.monotonic() - started, 3),
        "report": str(report_path),
        "frame": str(frame) if frame else None,
        "report_data": report,
        "stdout": stdout[-4000:],
        "stderr": stderr[-4000:],
    }
    return entry


def compare_parity(image, expected):
    """CPU/GPU parity under the written tolerance, with byte statistics.

    Kept separate from the host plumbing so `--selftest` can prove the bound
    accepts a one-code difference and rejects a two-code one without Resolve.
    """
    return checks.compare_to_reference(image, expected, CPU_GPU_TOLERANCE)


def compare_cpu_gpu(entries, reference):
    """Compare the two rendered frames, and each against the reference.

    The frames are decoded with the same ffmpeg decoder the host test checks,
    so this compares the host's pixels, not a file name. `mae` and `max_pixel`
    are byte differences, alpha included; the parity bound is
    `CPU_GPU_TOLERANCE`, not bit-equality.
    """
    by_id = {entry["id"]: entry for entry in entries}
    cpu = by_id.get("reference-cpu")
    gpu = by_id.get("cuda-gpu")
    if not cpu or not gpu or not cpu.get("frame") or not gpu.get("frame"):
        return {"result": "not-run",
                "reason": "both a passing reference-cpu and cuda-gpu frame are required",
                "tolerance": dict(CPU_GPU_TOLERANCE),
                "frames": {"cpu": cpu.get("frame") if cpu else None,
                           "gpu": gpu.get("frame") if gpu else None}}
    image = decode.read_image(gpu["frame"])
    expected = decode.read_image(cpu["frame"])
    problems = []
    if cpu["status"] != "pass" or gpu["status"] != "pass":
        problems.append("a case failed before comparison")
    if image.width != expected.width or image.height != expected.height:
        problems.append(f"size {image.width}x{image.height} vs {expected.width}x{expected.height}")
    compared, stats = compare_parity(image, expected)
    problems.extend(compared)
    reference_image = decode.read_image(reference)
    ref_stats = {}
    ref_problems = []
    if (reference_image.width, reference_image.height) == (image.width, image.height):
        ref_problems, ref_stats = checks.compare_scaled(image, reference_image, 2.0)
        problems.extend(ref_problems)
    else:
        ref_problems = [f"reference is {reference_image.width}x{reference_image.height}"]
    return {
        "result": "pass" if not problems else "fail",
        "cpu": cpu["frame"], "gpu": gpu["frame"],
        "size": [image.width, image.height],
        "tolerance": dict(CPU_GPU_TOLERANCE),
        "mae": stats.get("mae"), "max_pixel": stats.get("max_pixel"),
        "compared_bytes": stats.get("compared_bytes"),
        "against_reference": {"mae": ref_stats.get("mae"),
                              "max_pixel": ref_stats.get("max_pixel"),
                              "problems": ref_problems},
        "problems": problems,
    }


def junit_xml(cases, seconds):
    failures = sum(1 for case in cases if case["status"] != "pass")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuite name="resolve-matrix" tests="{len(cases)}" '
             f'failures="{failures}" errors="0" skipped="0" time="{seconds:.3f}">']
    for case in cases:
        lines.append(f'  <testcase classname="resolve.matrix" name="{html.escape(case["id"])}" '
                     f'time="{case.get("seconds", 0):.3f}">')
        if case["status"] != "pass":
            message = f'exit {case.get("exit_code")}: {case.get("report_data", {}).get("error", "")}'
            body = (case.get("stdout", "") + "\n" + case.get("stderr", "")).strip()
            lines.append(f'    <failure message="{html.escape(message)}">'
                         f'{html.escape(body)}</failure>')
        lines.append('  </testcase>')
    lines.append('</testsuite>')
    return "\n".join(lines) + "\n"


def html_page(entries, comparison, started, seconds):
    rows = []
    for entry in entries:
        result = entry["status"].upper()
        detail = entry.get("report_data", {}).get("steps", [])
        check = next((step for step in detail if step.get("name") == "check"), {})
        rows.append(
            "<tr><td>{}</td><td>{}</td><td class=\"{}\">{}</td><td>{}</td></tr>".format(
                html.escape(entry["id"]),
                html.escape(entry.get("mode") or entry.get("kind", "")),
                result.lower(), result, html.escape(check.get("detail", ""))))
    comparison_row = ""
    if comparison:
        tolerance = comparison.get("tolerance", {})
        comparison_row = (
            "<p><strong>CPU vs GPU:</strong> {} - tolerance max pixel {} / "
            "mae {}; mae {} max {} against the source times two; {}</p>".format(
                html.escape(comparison.get("result", "not-run")),
                html.escape(str(tolerance.get("max_pixel"))),
                html.escape(str(tolerance.get("max_mae"))),
                html.escape(str(comparison.get("against_reference", {}).get("mae"))),
                html.escape(str(comparison.get("against_reference", {}).get("max_pixel"))),
                html.escape("; ".join(comparison.get("problems", [])) or "no problems")))
    return """<!doctype html>
<!-- SPDX-License-Identifier: BSD-3-Clause -->
<html lang="en"><head><meta charset="utf-8"><title>Resolve matrix</title>
<style>body{{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem}}
table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ccc;padding:.4rem;text-align:left}}
.pass{{color:#075}}.fail{{color:#b00}}</style></head><body>
<h1>Resolve regression matrix</h1>
<p>{started}, {seconds:.1f} s, {count} case(s).</p>
{comparison}
<table><thead><tr><th>Case</th><th>Mode</th><th>Result</th><th>Check</th></tr></thead>
<tbody>{rows}</tbody></table>
<p>Raw reports are beside each case in <code>cases/&lt;id&gt;/report.json</code>; the JUnit
result is <code>junit.xml</code>.</p></body></html>
""".format(started=html.escape(started), seconds=seconds,
           count=len(entries), comparison=comparison_row, rows="\n".join(rows))


def selftest_parity():
    """The written CPU/GPU bound, without a host.

    One code value must pass; two must fail. Without the second half the
    tolerance could be so loose that every frame passes, which is not parity.
    """
    size = 64 * 64 * 4
    base = bytes(size)
    same = decode.Image("cpu", 64, 64, 4, base, "selftest", "selftest")
    near = bytearray(base)
    near[0] = 1
    problems, stats = compare_parity(
        decode.Image("gpu-near", 64, 64, 4, bytes(near), "selftest", "selftest"), same)
    assert not problems, problems
    assert stats["max_pixel"] == 1, stats
    far = bytearray(base)
    far[0] = 2
    problems, stats = compare_parity(
        decode.Image("gpu-far", 64, 64, 4, bytes(far), "selftest", "selftest"), same)
    assert problems and stats["max_pixel"] == 2, (problems, stats)
    print("self-test: CPU/GPU parity accepts 1 code value, rejects 2 "
          f"(tolerance max pixel {CPU_GPU_TOLERANCE['max_pixel']}, "
          f"mae {CPU_GPU_TOLERANCE['max_mae']})")


def selftest():
    """The writers and the CPU/GPU comparison, without a host."""
    cases = [
        {"id": "pass", "status": "pass", "seconds": 0.1, "exit_code": 0,
         "report_data": {"result": "pass", "steps": [{"name": "check", "detail": "ok"}]}},
        {"id": "fail", "status": "fail", "seconds": 0.2, "exit_code": 1,
         "report_data": {"result": "fail", "error": "host refused"}, "stdout": "no host"},
    ]
    xml = junit_xml(cases, 0.3)
    assert 'failures="1"' in xml and 'name="fail"' in xml
    page = html_page(cases, None, "now", 0.3)
    assert "FAIL" in page and "no host" not in page
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "junit.xml"
        path.write_text(xml, encoding="utf-8")
        assert path.is_file()
    print("self-test: JUnit and HTML writers pass; a failure is counted")
    selftest_parity()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="the Resolve regression matrix")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--resolve", help="path to Resolve.exe (or $RESOLVE_EXE)")
    parser.add_argument("--source", default=str(REPO / "build/resolve/source.png"))
    parser.add_argument("--reference", default=str(REPO / "build/resolve/source.png"))
    parser.add_argument("--ofx-dir", default="C:/Program Files/Common Files/OFX/Plugins")
    parser.add_argument("--out", default=str(REPO / "build/resolve/matrix"))
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--plan", action="store_true", help="list the cases; no host")
    parser.add_argument("--selftest", action="store_true", help="no host and no frames")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.resolve:
        args.resolve = __import__("os").environ.get("RESOLVE_EXE")
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.plan:
        for case in cases:
            print(f"  {case['id']:<16} {case.get('mode', ''):<8} {case['effect']}")
        print(f"  {len(cases)} case(s); --plan stops before the host")
        return 0
    if not args.resolve:
        raise SystemExit("--resolve or RESOLVE_EXE is required unless --plan/--selftest")

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    started = stamp()
    begin = time.monotonic()
    entries = [run_local("checks.py"), run_local("test_stale_file.py")]
    for case in cases:
        print(f"case {case['id']} ...", flush=True)
        entries.append(run_case(case, args, out_root))
        entry = entries[-1]
        print(f"  {entry['status']:<8} exit {entry['exit_code']} "
              f"{entry.get('frame') or entry.get('report')}", flush=True)
    comparison = compare_cpu_gpu(entries, Path(args.reference))
    seconds = round(time.monotonic() - begin, 3)
    result = "pass" if all(entry["status"] == "pass" for entry in entries) \
        and comparison.get("result") == "pass" else "fail"
    document = {"started": started, "seconds": seconds, "result": result,
                "cases": entries, "cpu_vs_gpu": comparison}
    matrix = out_root / "matrix.json"
    matrix.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    junit = out_root / "junit.xml"
    junit.write_text(junit_xml(entries, seconds), encoding="utf-8")
    page = out_root / "index.html"
    page.write_text(html_page(entries, comparison, started, seconds), encoding="utf-8")
    tolerance = comparison.get("tolerance", {})
    print(f"  cpu-vs-gpu   {comparison.get('result')} "
          f"tolerance max pixel {tolerance.get('max_pixel')} / "
          f"mae {tolerance.get('max_mae')} "
          f"mae {comparison.get('against_reference', {}).get('mae')} "
          f"max {comparison.get('against_reference', {}).get('max_pixel')}")
    print(f"matrix: {matrix}\njunit: {junit}\nhtml: {page}")
    return 0 if result == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
