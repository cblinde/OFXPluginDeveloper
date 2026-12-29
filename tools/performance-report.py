#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Build a per-plugin performance report from measured logs and JSON.

    python3 tools/performance-report.py \
        --source evidence/2026-12-03-bench-matrix/run.json \
        --source evidence/2026-11-27-windows/onnx-ep-frame-timings.log \
        --out .validation/performance.md --json .validation/performance.json

The report separates the cold start (initialisation, model or session load,
first frame) from the steady state (warm frame median and percentiles). It
also shows scaling against 1920x1080 where both sizes were measured, and
states every stage that the input sources did not measure. It never fills a
missing value from another source or from an estimate.

Supported inputs (auto-detected per file):

* a `tools/bench-frames.py --json` array: rows with `setup_ms`, `first_ms`,
  `median_ms`, `p90_ms`, `p99_ms`, `min_ms`, `max_ms`, `fps`, `gbps`;
* a `bench_main` text output: blocks starting `bench: WxH, ... frames after ...`;
* an ONNX `bench-ep` JSON object with `results` (median_ms, p90_ms, fps);
* an ONNX `bench-ep-frame` text log: `session created`, `first frame` and
  `frame(s), ms/frame` blocks (median of round medians is reported as such);
  a `bench-frames` Markdown table (steady values only; setup and first frame
  are named as not measured).

Exit status: 0 a report has at least one record, 1 no record parsed, 2 bad
usage, a missing source, an unreadable source, or an output path outside the
project root. Both `--out` and `--json` must resolve inside the project root
(realpath containment).
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFERENCE_SIZE = "1920x1080"
MISSING = "not measured"


class ReportError(Exception):
    pass


def inside_root(path):
    """True only when the real target path stays inside the project root."""
    try:
        root = os.path.realpath(str(ROOT))
        target = os.path.realpath(os.path.abspath(str(path)))
        return os.path.commonpath([target, root]) == root
    except (OSError, ValueError):
        return False


def output_path(value, flag):
    """Validate an output path with realpath containment; raise ReportError."""
    if not inside_root(value):
        raise ReportError("%s %s is outside the project root" % (flag, value))
    return Path(value)


def first_value(mapping, *keys):
    """First key present with a non-None value; a measured 0 is kept."""
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def parse_size(size, width=None, height=None):
    if width and height:
        return int(width), int(height)
    match = re.match(r"^(\d+)x(\d+)$", str(size or "").strip())
    if not match:
        raise ReportError("cannot read size %r" % (size,))
    return int(match.group(1)), int(match.group(2))


def fmt(value, digits=3):
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return ("%." + str(digits) + "f") % value
    return str(value)


def esc(text):
    return str(text).replace("|", "\\|")


def blank_record(source, kind, plugin, configuration, width, height):
    return {
        "plugin": plugin,
        "configuration": configuration,
        "size": "%dx%d" % (width, height),
        "width": width,
        "height": height,
        "source": source,
        "kind": kind,
        "frames": None,
        "warmup": None,
        "init_ms": None,
        "model_load_ms": None,
        "first_frame_ms": None,
        "steady_median_ms": None,
        "steady_min_ms": None,
        "steady_p90_ms": None,
        "steady_p99_ms": None,
        "steady_max_ms": None,
        "transfer_ms": None,
        "synchronisation_ms": None,
        "fps": None,
        "gbps": None,
        "vram_mib": None,
        "vram_basis": None,
        "rounds": None,
        "notes": [],
    }


def number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def environment_from_text(text):
    facts = []
    for line in text.splitlines():
        match = re.match(r"^\s*(?:#\s*)?(?:Machine|Machine\s*:)\s*:?\s*(.+?)\s*$",
                         line)
        if match and match.group(1):
            facts.append("machine: " + match.group(1))
        match = re.match(r"^\s*(?:#\s*)?runtime\s*:\s*(.+?)\s*$", line)
        if match:
            facts.append("runtime: " + match.group(1))
        match = re.match(r"^\s*(?:#\s*)?Command\s*:\s*(.+?)\s*$", line)
        if match:
            facts.append("command: " + match.group(1))
    return "; ".join(dict.fromkeys(facts)) if facts else MISSING


def command_from_text(text):
    for line in text.splitlines():
        match = re.match(r"^\s*(?:#\s*)?Command\s*:\s*(.+?)\s*$", line)
        if match:
            return match.group(1)
    return None


def parse_bench_json(rows, source):
    records = []
    gaps = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            gaps.append("%s row %d: not an object" % (source, index))
            continue
        if "error" in row:
            gaps.append("%s row %d: failed run (%s)" % (source, index, row.get("error")))
            continue
        width, height = parse_size(row.get("size"), row.get("width"), row.get("height"))
        plugin = row.get("label") or row.get("template") or "unknown plugin"
        configuration = str(row.get("path") or "default")
        record = blank_record(source, "bench-frames", plugin, configuration, width, height)
        record["template"] = row.get("template")
        record["frames"] = row.get("frames")
        record["warmup"] = row.get("warmup")
        record["init_ms"] = number(row.get("setup_ms"))
        record["model_load_ms"] = number(row.get("model_load_ms"))
        record["first_frame_ms"] = number(row.get("first_ms"))
        record["steady_median_ms"] = number(row.get("median_ms"))
        record["steady_min_ms"] = number(row.get("min_ms"))
        record["steady_p90_ms"] = number(row.get("p90_ms"))
        record["steady_p99_ms"] = number(row.get("p99_ms"))
        record["steady_max_ms"] = number(row.get("max_ms"))
        record["transfer_ms"] = number(row.get("transfer_ms"))
        record["synchronisation_ms"] = number(first_value(row, "sync_ms", "synchronisation_ms"))
        record["fps"] = number(row.get("fps"))
        record["gbps"] = number(row.get("gbps"))
        record["vram_mib"] = number(row.get("vram_mib"))
        record["vram_basis"] = row.get("vram_basis")
        if record["init_ms"] is not None:
            record["notes"].append("init_ms is setup_ms (load + describe + createInstance)")
        records.append(record)
    return records, gaps


BENCH_BLOCK = re.compile(r"^bench:\s+(\d+)x(\d+),\s+(\d+)\s+frames after\s+(\d+)\s+warm-up")
SETUP_RE = re.compile(r"^\s+setup\s+([0-9.]+)\s+ms")
FIRST_RE = re.compile(r"^\s+first\s+([0-9.]+)\s+ms")
FRAME_RE = re.compile(r"^\s+frame\s+min\s+([0-9.]+),\s+median\s+([0-9.]+),\s+p90\s+([0-9.]+),"
                      r"\s+p99\s+([0-9.]+),\s+max\s+([0-9.]+)\s+ms")
RATE_RE = re.compile(r"^\s+rate\s+([0-9.]+)\s+fps,\s+([0-9.]+)\s+GB/s")
PATH_RE = re.compile(r"^\s+path\s+(.*)$")
VRAM_RE = re.compile(r"^\s+vram\s+([0-9.]+)\s+MiB held")
TRANSFER_RE = re.compile(r"^\s+transfer\s+([0-9.]+)\s+ms\b")
SYNC_RE = re.compile(r"^\s+sync\s+([0-9.]+)\s+ms\b")


def parse_bench_log(text, source):
    records = []
    gaps = []
    current = None
    for line in text.splitlines():
        match = BENCH_BLOCK.match(line)
        if match:
            if current is not None:
                records.append(current)
            width, height = int(match.group(1)), int(match.group(2))
            record = blank_record(source, "bench-log", Path(source).stem,
                                  "default", width, height)
            record["frames"] = int(match.group(3))
            record["warmup"] = int(match.group(4))
            current = record
            continue
        if current is None:
            continue
        match = PATH_RE.match(line)
        if match:
            current["configuration"] = match.group(1).strip()
            continue
        match = SETUP_RE.match(line)
        if match:
            current["init_ms"] = float(match.group(1))
            current["notes"].append("init_ms is setup (load + describe + createInstance)")
            continue
        match = FIRST_RE.match(line)
        if match:
            current["first_frame_ms"] = float(match.group(1))
            continue
        match = FRAME_RE.match(line)
        if match:
            current["steady_min_ms"] = float(match.group(1))
            current["steady_median_ms"] = float(match.group(2))
            current["steady_p90_ms"] = float(match.group(3))
            current["steady_p99_ms"] = float(match.group(4))
            current["steady_max_ms"] = float(match.group(5))
            continue
        match = RATE_RE.match(line)
        if match:
            current["fps"] = float(match.group(1))
            current["gbps"] = float(match.group(2))
            continue
        match = VRAM_RE.match(line)
        if match:
            current["vram_mib"] = float(match.group(1))
            current["vram_basis"] = "cuMemGetInfo delta (text log)"
            continue
        match = TRANSFER_RE.match(line)
        if match:
            current["transfer_ms"] = float(match.group(1))
            continue
        match = SYNC_RE.match(line)
        if match:
            current["synchronisation_ms"] = float(match.group(1))
    if current is not None:
        records.append(current)
    if not records:
        gaps.append("%s: no bench: block found" % source)
    return records, gaps


def parse_onnx_provider_json(data, source):
    records = []
    gaps = []
    size = data.get("size") if isinstance(data.get("size"), dict) else {}
    width, height = parse_size(data.get("size"), size.get("width"), size.get("height"))
    model = data.get("model") or "model"
    for result in data.get("results") or []:
        if not isinstance(result, dict):
            continue
        provider = result.get("provider") or "unknown provider"
        record = blank_record(source, "onnx-provider", "onnx-inference-ofx",
                              "%s [%s]" % (provider, Path(str(model)).name), width, height)
        record["frames"] = first_value(result, "iterations")
        if record["frames"] is None:
            record["frames"] = first_value(data, "iterations")
        record["warmup"] = data.get("warmup")
        if result.get("error"):
            gaps.append("%s %s: %s" % (source, provider, result["error"]))
            continue
        record["model_load_ms"] = number(first_value(result, "model_load_ms", "session_create_ms"))
        record["first_frame_ms"] = number(first_value(result, "first_frame_ms", "first_run_ms"))
        record["steady_median_ms"] = number(result.get("median_ms"))
        record["steady_p90_ms"] = number(result.get("p90_ms"))
        record["transfer_ms"] = number(result.get("transfer_ms"))
        record["synchronisation_ms"] = number(first_value(result, "sync_ms", "synchronisation_ms"))
        record["fps"] = number(result.get("fps"))
        records.append(record)
    if not records:
        gaps.append("%s: no ONNX provider result found" % source)
    return records, gaps


ONNX_MODEL = re.compile(r"^model:\s*(.+?)\s+(\d+)x(\d+),\s+(\d+)\s+channel")
ONNX_THREADS = re.compile(r"^intra-op threads\s+(\d+)")
ONNX_SESSION = re.compile(r"^(CPU|CUDA)\s+session created in\s+([0-9.]+)\s+ms")
ONNX_FIRST = re.compile(r"^(CPU|CUDA)\s+first frame \(untimed run\):\s+([0-9.]+)\s+ms")
ONNX_FRAMES = re.compile(r"^(CPU|CUDA)\s+(\d+)\s+frame\(s\), ms/frame:")
ONNX_SUMMARY = re.compile(r"^\s+min\s+([0-9.]+)\s+median\s+([0-9.]+)\s+p90\s+([0-9.]+)"
                          r"\s+max\s+([0-9.]+)\s+mean\s+([0-9.]+)")
ONNX_TRANSFER = re.compile(r"^(CPU|CUDA)\s+transfer\s+([0-9.]+)\s+ms\b(.*)$")
ONNX_SYNC = re.compile(r"^(CPU|CUDA)\s+sync\s+([0-9.]+)\s+ms\b(.*)$")


def parse_onnx_log(text, source):
    records = []
    gaps = []
    sections = []

    def new_section(model, width, height, channels):
        return {"model": model, "width": width, "height": height,
                "channels": channels, "threads": None,
                "session_ms": {}, "first_ms": {}, "rounds": {},
                "transfer_ms": {}, "sync_ms": {}, "stage_note": None}

    def finish(section):
        if section is None:
            return
        for provider in ("CPU", "CUDA"):
            rounds = section["rounds"].get(provider, [])
            if not rounds and provider not in section["first_ms"] and provider not in section["session_ms"]:
                continue
            record = blank_record(
                source, "onnx-log", "onnx-inference-ofx",
                "%s EP, model %s, %s thread(s)" % (
                    provider, Path(str(section["model"])).name,
                    section["threads"] if section["threads"] is not None else "unknown"),
                section["width"], section["height"])
            record["model_load_ms"] = section["session_ms"].get(provider)
            record["first_frame_ms"] = section["first_ms"].get(provider)
            record["transfer_ms"] = section["transfer_ms"].get(provider)
            record["synchronisation_ms"] = section["sync_ms"].get(provider)
            if record["transfer_ms"] is not None and section.get("stage_note"):
                record["notes"].append(section["stage_note"])
            record["rounds"] = rounds
            if rounds:
                record["steady_median_ms"] = statistics.median(
                    [item["median"] for item in rounds])
                record["frames"] = sum(item["frames"] for item in rounds)
                record["notes"].append(
                    "steady_median_ms is the median of %d round median(s)" % len(rounds))
            if record["model_load_ms"] is not None:
                record["notes"].append("model_load_ms is ONNX Runtime session creation")
            if round(record["steady_median_ms"] or 0, 2) > 0:
                record["fps"] = 1000.0 / record["steady_median_ms"]
            records.append(record)

    current = None
    pending_provider = None
    for line in text.splitlines():
        match = ONNX_MODEL.match(line)
        if match:
            finish(current)
            current = new_section(match.group(1), int(match.group(2)), int(match.group(3)),
                                  int(match.group(4)))
            pending_provider = None
            continue
        if current is None:
            continue
        match = ONNX_THREADS.match(line)
        if match:
            current["threads"] = int(match.group(1))
            continue
        match = ONNX_SESSION.match(line)
        if match:
            current["session_ms"][match.group(1)] = float(match.group(2))
            continue
        match = ONNX_FIRST.match(line)
        if match:
            current["first_ms"][match.group(1)] = float(match.group(2))
            continue
        match = ONNX_FRAMES.match(line)
        if match:
            pending_provider = match.group(1)
            current["_frames"] = int(match.group(2))
            continue
        match = ONNX_SUMMARY.match(line)
        if match and pending_provider:
            current["rounds"].setdefault(pending_provider, []).append({
                "frames": current.get("_frames", 0),
                "min": float(match.group(1)), "median": float(match.group(2)),
                "p90": float(match.group(3)), "max": float(match.group(4)),
                "mean": float(match.group(5)),
            })
            pending_provider = None
            continue
        match = ONNX_TRANSFER.match(line)
        if match:
            current["transfer_ms"][match.group(1)] = float(match.group(2))
            if "standalone" in match.group(3) or "not a split" in match.group(3):
                current["stage_note"] = (
                    "transfer_ms/synchronisation_ms are a standalone CUDA frame-copy "
                    "probe at this size, not a split of the ORT Run() internals")
            continue
        match = ONNX_SYNC.match(line)
        if match:
            current["sync_ms"][match.group(1)] = float(match.group(2))
            continue
    finish(current)
    if not records:
        gaps.append("%s: no ONNX session/first/frame block found" % source)
    return records, gaps


def parse_markdown_table(text, source):
    """Rows of a bench-frames Markdown table; setup/first are not in this format."""
    records = []
    gaps = []
    header = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and "Plug-in" in stripped and "Median ms" in stripped:
            header = [part.strip().lower() for part in stripped.strip("|").split("|")]
            continue
        if header is None or not stripped.startswith("|"):
            continue
        parts = [part.strip() for part in stripped.strip("|").split("|")]
        if not parts or set("".join(parts)) <= set("-: "):
            continue
        if len(parts) < len(header):
            continue
        row = dict(zip(header, parts))
        if row.get("size") in (None, "-") or row.get("path") in ("FAILED", "NOT RUN"):
            gaps.append("%s: skipped %s %s row (%s)" % (
                source, row.get("plug-in"), row.get("size"), row.get("path")))
            continue
        try:
            width, height = parse_size(row.get("size"))
        except ReportError:
            continue
        record = blank_record(source, "bench-table", row.get("plug-in") or "unknown plugin",
                              row.get("path") or "default", width, height)
        try:
            record["steady_median_ms"] = float(row.get("median ms"))
            record["steady_p90_ms"] = float(row.get("p90"))
            record["steady_p99_ms"] = float(row.get("p99"))
        except (TypeError, ValueError):
            gaps.append("%s: %s %s has no numeric metric" % (
                source, record["plugin"], record["size"]))
            continue
        try:
            record["fps"] = float(row.get("fps"))
            record["gbps"] = float(row.get("gb/s"))
        except (TypeError, ValueError):
            pass
        vram = row.get("vram mib", "")
        match = re.match(r"^([0-9.]+)", vram)
        if match:
            record["vram_mib"] = float(match.group(1))
            record["vram_basis"] = ("cuMemGetInfo delta" if "(driver)" in vram else
                                    "machine-wide delta (table)" if "*" in vram else
                                    "table value")
        for key, name in (("transfer_ms", "transfer ms"), ("synchronisation_ms", "sync ms")):
            try:
                record[key] = float(row.get(name))
            except (TypeError, ValueError):
                pass
        records.append(record)
    if not records:
        gaps.append("%s: no bench-frames table rows found" % source)
    return records, gaps


def load_source(path, machine=None, command=None):
    path = Path(path)
    if not path.is_file():
        raise ReportError("source does not exist: %s" % path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise ReportError("cannot read %s: %s" % (path, error))
    source = str(path)
    gaps = []
    data = None
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ReportError("invalid JSON in %s: %s" % (path, error))
        if isinstance(data, list):
            records, gaps = parse_bench_json(data, source)
            kind = "bench-frames"
        elif isinstance(data, dict) and isinstance(data.get("results"), list):
            records, gaps = parse_onnx_provider_json(data, source)
            kind = "onnx-provider"
        else:
            raise ReportError("unsupported JSON shape in %s (expected a bench row list or an object with results)" % path)
        env = data.get("environment") if isinstance(data, dict) else None
        env = env or machine or MISSING
        cmd = (data.get("command") if isinstance(data, dict) else None) or command or "not recorded in source"
    else:
        env = environment_from_text(text)
        if machine:
            env = "machine: " + machine + ("; " + env if env != MISSING else "")
        cmd = command_from_text(text) or command or "not recorded in source"
        if "bench-json:" in text:
            rows = []
            for line in text.splitlines():
                if line.startswith("bench-json: "):
                    try:
                        rows.append(json.loads(line[len("bench-json: "):]))
                    except ValueError as error:
                        gaps.append("%s: bad bench-json line: %s" % (source, error))
            records, extra = parse_bench_json(rows, source)
            gaps.extend(extra)
            kind = "bench-frames"
        elif "first frame" in text and "session created" in text:
            records, gaps = parse_onnx_log(text, source)
            kind = "onnx-log"
        elif re.search(r"^bench:\s+\d+x\d+", text, re.MULTILINE):
            records, gaps = parse_bench_log(text, source)
            kind = "bench-log"
        elif "| Plug-in" in text and "Median ms" in text:
            records, gaps = parse_markdown_table(text, source)
            kind = "bench-table"
        else:
            raise ReportError("unrecognized performance source: %s" % path)
    return {
        "path": source,
        "kind": kind,
        "sha256": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(),
        "environment": env,
        "command": cmd,
        "records": records,
        "gaps": gaps,
    }


def build_report(source_paths, machine=None, command=None):
    sources = []
    records = []
    gaps = []
    for path in source_paths:
        source = load_source(path, machine=machine, command=command)
        sources.append({key: source[key] for key in
                        ("path", "kind", "sha256", "environment", "command")})
        records.extend(source["records"])
        gaps.extend(source["gaps"])
    scaling = []
    groups = {}
    for record in records:
        key = (record["plugin"], record["configuration"])
        groups.setdefault(key, {})[record["size"]] = record
    for (plugin, configuration), sizes in sorted(groups.items()):
        reference = sizes.get(REFERENCE_SIZE)
        others = sorted(size for size in sizes if size != REFERENCE_SIZE)
        if not others:
            continue
        if reference is None or reference["steady_median_ms"] in (None, 0):
            gaps.append("%s / %s: no %s steady row, scaling not computed"
                        % (plugin, configuration, REFERENCE_SIZE))
            continue
        for size in others:
            row = sizes[size]
            if row["steady_median_ms"] is None:
                continue
            scaling.append({
                "plugin": plugin, "configuration": configuration, "size": size,
                "steady_ratio": round(row["steady_median_ms"] / reference["steady_median_ms"], 3),
                "first_frame_ratio": (
                    round(row["first_frame_ms"] / reference["first_frame_ms"], 3)
                    if row["first_frame_ms"] is not None
                    and reference["first_frame_ms"] not in (None, 0) else None),
                "reference_size": REFERENCE_SIZE,
                "source": row["source"],
            })
    stage_gaps = []
    stages = []
    for record in records:
        entry = {
            "plugin": record["plugin"], "configuration": record["configuration"],
            "size": record["size"], "source": record["source"],
            "init": record["init_ms"] is not None,
            "model_load": record["model_load_ms"] is not None,
            "first_frame": record["first_frame_ms"] is not None,
            "steady_frame": record["steady_median_ms"] is not None,
            "transfers": record["transfer_ms"] is not None,
            "synchronisation": record["synchronisation_ms"] is not None,
            "values": {
                "init_ms": record["init_ms"], "model_load_ms": record["model_load_ms"],
                "first_frame_ms": record["first_frame_ms"],
                "steady_median_ms": record["steady_median_ms"],
                "transfer_ms": record["transfer_ms"],
                "synchronisation_ms": record["synchronisation_ms"],
            },
        }
        stages.append(entry)
        for stage, value in (("transfers", record["transfer_ms"]),
                             ("synchronisation", record["synchronisation_ms"]),
                             ("model load", record["model_load_ms"]),
                             ("init", record["init_ms"]),
                             ("first frame", record["first_frame_ms"]),
                             ("steady frame", record["steady_median_ms"])):
            if value is None:
                stage_gaps.append("%s / %s / %s: %s not measured in this source"
                                  % (record["plugin"], record["size"], record["configuration"], stage))
    if not records:
        gaps.append("no performance records found in the given sources")
    return {
        "generated_by": "tools/performance-report.py",
        "sources": sources,
        "records": records,
        "scaling": scaling,
        "stages": stages,
        "gaps": gaps + stage_gaps,
    }


def render_markdown(report):
    lines = [
        "# Performance report",
        "",
        "Generated by `tools/performance-report.py` from the sources below. A "
        "missing value is `n/a`; it is not inferred from another source.",
        "",
        "## Sources and environment",
        "",
        "| Source | Kind | SHA-256 (first 12) | Command | Environment |",
        "| --- | --- | --- | --- | --- |",
    ]
    for source in report["sources"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            esc(source["path"]), esc(source["kind"]), source["sha256"][:12],
            esc(source["command"]), esc(source["environment"])))
    if not report["sources"]:
        lines.append("| (none) | - | - | - | - |")
    lines += [
        "",
        "## Cold start and steady state",
        "",
        "| Plug-in | Configuration | Size | Init ms | Model load ms | First frame ms | "
        "Steady median ms | p90 ms | p99 ms | Min ms | Max ms | FPS | GB/s | Frames (warm-up) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in report["records"]:
        frames = "n/a"
        if record["frames"] is not None:
            frames = "%s (%s)" % (record["frames"],
                                  record["warmup"] if record["warmup"] is not None else "?")
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            esc(record["plugin"]), esc(record["configuration"]), record["size"],
            fmt(record["init_ms"]), fmt(record["model_load_ms"]),
            fmt(record["first_frame_ms"]), fmt(record["steady_median_ms"]),
            fmt(record["steady_p90_ms"]), fmt(record["steady_p99_ms"]),
            fmt(record["steady_min_ms"]), fmt(record["steady_max_ms"]),
            fmt(record["fps"], 2), fmt(record["gbps"]), esc(frames)))
    if not report["records"]:
        lines.append("| (no records) | - | - | - | - | - | - | - | - | - | - | - | - | - |")
    lines += [
        "",
        "`Init` is load + describe + createInstance where the source measured it; "
        "`Model load` is the ONNX Runtime session-creation time where a log "
        "reported it; `First frame` is the first render; `Steady` is the warm "
        "frame distribution.",
        "",
        "## Scaling against 1920x1080",
        "",
        "| Plug-in | Configuration | Size | Steady ratio | First-frame ratio | Source |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["scaling"]:
        lines.append("| %s | %s | %s | %.3fx | %s | %s |" % (
            esc(row["plugin"]), esc(row["configuration"]), row["size"],
            row["steady_ratio"],
            ("%.3fx" % row["first_frame_ratio"]) if row["first_frame_ratio"] is not None else "n/a",
            esc(row["source"])))
    if not report["scaling"]:
        lines.append("| (no comparable sizes) | - | - | - | - | - |")
    lines += [
        "",
        "## Stages measured and not measured",
        "",
        "| Plug-in | Configuration | Size | Init | Model load | First frame | Steady frame | Transfers | Synchronisation |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for stage in report["stages"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            esc(stage["plugin"]), esc(stage["configuration"]), stage["size"],
            fmt(stage["init"]), fmt(stage["model_load"]), fmt(stage["first_frame"]),
            fmt(stage["steady_frame"]), fmt(stage["transfers"]),
            fmt(stage["synchronisation"])))
    if not report["stages"]:
        lines.append("| (no records) | - | - | - | - | - | - | - | - |")
    lines += ["", "## Gaps", ""]
    unique = list(dict.fromkeys(report["gaps"]))
    if unique:
        for gap in unique:
            lines.append("- " + gap)
    else:
        lines.append("- No gaps recorded by this tool from these sources.")
    lines += [
        "",
        "Transfers and synchronisation are reported only when a source measures "
        "them separately. `bench-frames` steady time is the whole render call; "
        "when a CUDA stream row reports the two stages, Sync is the host wait in "
        "cudaEventSynchronize for the plug-in kernel and Transfer is the destination "
        "D2H copy GPU time after it; they are not added to the steady time. For ONNX "
        "sources the transfer and synchronisation values come from the standalone "
        "CUDA frame-copy probe recorded in the source notes, not from a split of "
        "the ORT `Run()` internals.",
        "",
    ]
    return "\n".join(lines)


def selftest():
    checks = 0
    failures = []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    scratch = ROOT / ".validation" / "agent-170" / "selftest"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        rows = [
            {"template": "minimal-ofx", "label": "ReferenceGain (CPU)", "size": "1920x1080",
             "width": 1920, "height": 1080, "frames": 20, "warmup": 3, "path": "unlabelled",
             "setup_ms": 15.0, "first_ms": 30.0, "median_ms": 4.0, "p90_ms": 4.5,
             "p99_ms": 5.0, "min_ms": 3.5, "max_ms": 5.2, "fps": 250.0, "gbps": 16.0},
            {"template": "minimal-ofx", "label": "ReferenceGain (CPU)", "size": "3840x2160",
             "width": 3840, "height": 2160, "frames": 20, "warmup": 3, "path": "unlabelled",
             "setup_ms": 60.0, "first_ms": 120.0, "median_ms": 16.0, "p90_ms": 17.0,
             "p99_ms": 18.0, "min_ms": 15.0, "max_ms": 19.0, "fps": 62.5, "gbps": 17.0},
        ]
        path = scratch / "bench.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        report = build_report([str(path)], machine="TestOS 1 (synthetic)", command="synthetic run")
        check(len(report["records"]) == 2, "bench JSON makes two records")
        first = report["records"][0]
        check(first["init_ms"] == 15.0 and first["first_frame_ms"] == 30.0
              and first["steady_median_ms"] == 4.0, "bench JSON maps init, first and steady values")
        check(report["scaling"] and report["scaling"][0]["steady_ratio"] == 4.0
              and report["scaling"][0]["first_frame_ratio"] == 4.0,
              "scaling ratios use the 1920x1080 row")
        check(any("transfers not measured" in gap for gap in report["gaps"]),
              "missing transfers are named as a gap")
        markdown = render_markdown(report)
        check("Cold start and steady state" in markdown and "Scaling against 1920x1080" in markdown
              and "Transfers" in markdown, "Markdown has cold/steady, scaling and stages sections")

        optional = scratch / "optional.json"
        optional.write_text(json.dumps([dict(rows[0], transfer_ms=1.5, sync_ms=0.25)]),
                            encoding="utf-8")
        opt_report = build_report([str(optional)])
        check(opt_report["records"][0]["transfer_ms"] == 1.5
              and opt_report["records"][0]["synchronisation_ms"] == 0.25,
              "explicit transfer and sync values pass through when a source has them")
        zero = scratch / "zero.json"
        zero.write_text(json.dumps([dict(rows[0], sync_ms=0.0, transfer_ms=0.0)]),
                        encoding="utf-8")
        zero_report = build_report([str(zero)])
        zero_record = zero_report["records"][0]
        check(zero_record["synchronisation_ms"] == 0.0
              and zero_record["transfer_ms"] == 0.0,
              "a measured zero transfer/sync value is kept, not turned into n/a")
        zero_stage = zero_report["stages"][0]
        check(zero_stage["synchronisation"] and zero_stage["transfers"],
              "a measured zero marks transfers and sync as measured")
        zero_fallback = scratch / "zero-fallback.json"
        zero_fallback.write_text(json.dumps([dict(rows[0], synchronisation_ms=0.0)]),
                                 encoding="utf-8")
        check(build_report([str(zero_fallback)])["records"][0]["synchronisation_ms"] == 0.0,
              "the synchronisation_ms fallback keeps a measured zero")
        zero_iterations = scratch / "zero-iterations.json"
        zero_iterations.write_text(json.dumps({"model": "m.onnx",
                                                "size": {"width": 256, "height": 256},
                                                "results": [{"provider": "CPU",
                                                             "iterations": 0,
                                                             "median_ms": 1.0}]}),
                                    encoding="utf-8")
        check(build_report([str(zero_iterations)])["records"][0]["frames"] == 0,
              "a measured zero iterations value is kept")
        check(output_path(str(scratch / "inside.md"), "--out") == scratch / "inside.md",
              "an output path inside the project root is accepted")
        for flag, bad_output in (("--out", ROOT.parent / "outside-performance.md"),
                                 ("--json", ROOT.parent / "outside-performance.json"),
                                 ("--out", scratch / ".." / ".." / ".." / ".." / "outside.md")):
            refused = False
            try:
                output_path(str(bad_output), flag)
            except ReportError:
                refused = True
            check(refused, "%s outside the project root is refused" % flag)
        with contextlib.redirect_stderr(io.StringIO()):
            outside_code = main(["--source", str(path), "--out",
                                 str(ROOT.parent / "outside-performance.md")])
        check(outside_code == 2, "the CLI exits 2 for an outside --out path")
        with contextlib.redirect_stderr(io.StringIO()):
            outside_json_code = main(["--source", str(path), "--json",
                                      str(ROOT.parent / "outside-performance.json")])
        check(outside_json_code == 2, "the CLI exits 2 for an outside --json path")

        log = scratch / "bench.log"
        log.write_text("bench: 1920x1080, 20 frames after 3 warm-up\n"
                       "  path      CPU_CUDA_HYBRID - label\n"
                       "  setup     124.69 ms (load + describe + createInstance)\n"
                       "  first     55.02 ms\n"
                       "  frame     min 14.468, median 14.468, p90 14.468, p99 14.468, max 14.468 ms\n"
                       "  rate      69.12 fps, 4.59 GB/s read+written at 33.2 MB per image\n"
                       "  vram      64.0 MiB held (cuMemGetInfo: 1.0 free before)\n",
                       encoding="utf-8")
        log_report = build_report([str(log)])
        check(log_report["records"][0]["init_ms"] == 124.69
              and log_report["records"][0]["first_frame_ms"] == 55.02
              and log_report["records"][0]["steady_median_ms"] == 14.468,
              "bench_main text log maps setup, first and frame lines")

        onnx_log = scratch / "onnx.log"
        onnx_log.write_text(
            "== 1. model ==\n"
            "model: C:/x/test_conv.onnx  64x48, 3 channel(s), 9216 values per frame\n"
            "intra-op threads 1, ORT_ENABLE_ALL\n"
            "CPU session created in 6.2 ms, input 'input' output 'output'\n"
            "CPU first frame (untimed run): 0.28 ms\n"
            "CUDA session created in 241.7 ms, input 'input' output 'output'\n"
            "CUDA first frame (untimed run): 136.58 ms\n"
            "== round 1: CPU then CUDA ==\n"
            "CPU  10 frame(s), ms/frame:\n"
            "  min 0.05  median 0.05  p90 0.06  max 0.07  mean 0.05\n"
            "CUDA 10 frame(s), ms/frame:\n"
            "  min 0.09  median 0.12  p90 0.33  max 0.43  mean 0.18\n"
            "== round 2: CUDA then CPU ==\n"
            "CUDA 10 frame(s), ms/frame:\n"
            "  min 0.09  median 0.10  p90 0.10  max 0.10  mean 0.10\n"
            "CPU 10 frame(s), ms/frame:\n"
            "  min 0.05  median 0.05  p90 0.05  max 0.05  mean 0.05\n",
            encoding="utf-8")
        onnx_report = build_report([str(onnx_log)])
        cpu = [r for r in onnx_report["records"] if r["configuration"].startswith("CPU")][0]
        cuda = [r for r in onnx_report["records"] if r["configuration"].startswith("CUDA")][0]
        check(cpu["model_load_ms"] == 6.2 and cpu["first_frame_ms"] == 0.28,
              "ONNX log maps CPU session and first frame")
        check(cuda["model_load_ms"] == 241.7 and cuda["steady_median_ms"] == 0.11,
              "ONNX log takes median of round medians for CUDA")
        check(cuda["frames"] == 20 and len(cuda["rounds"]) == 2,
              "ONNX log keeps both rounds and their frame counts")

        provider = scratch / "bench-ep.json"
        provider.write_text(json.dumps({"model": "m.onnx",
                                        "size": {"width": 256, "height": 256},
                                        "iterations": 5, "warmup": 3,
                                        "results": [{"provider": "CUDAExecutionProvider",
                                                     "error": None, "iterations": 5,
                                                     "median_ms": 235.3, "p90_ms": 237.8,
                                                     "fps": 4.25}]}), encoding="utf-8")
        provider_report = build_report([str(provider)])
        check(provider_report["records"][0]["steady_median_ms"] == 235.3
              and provider_report["records"][0]["size"] == "256x256",
              "ONNX provider JSON maps median, p90 and size")

        table = scratch / "table.log"
        table.write_text(
            "| Plug-in | Size | Path | Median ms | p90 | p99 | FPS | GB/s | VRAM MiB |\n"
            "|---|---|---|---|---|---|---|---|---|\n"
            "| VulkanGain | 7680x4320 | RTX 3060 | 1755.386 | 1870.333 | 1873.376 | 0.6 | 0.6 | n/a |\n"
            "| VulkanGain | 1920x1080 | RTX 3060 | 108.330 | 111.483 | 117.463 | 9.2 | 0.6 | n/a |\n",
            encoding="utf-8")
        table_report = build_report([str(table)])
        check(len(table_report["records"]) == 2
              and table_report["records"][0]["steady_median_ms"] == 1755.386
              and table_report["records"][0]["first_frame_ms"] is None,
              "bench-frames Markdown table maps steady rows and leaves first unmeasured")
        check(table_report["scaling"] and table_report["scaling"][0]["steady_ratio"] == 16.204,
              "Markdown table rows scale to the 1920x1080 row")

        bad = scratch / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        missing_raised = False
        try:
            build_report([str(scratch / "does-not-exist.json")])
        except ReportError:
            missing_raised = True
        check(missing_raised, "a missing source is refused")
        bad_raised = False
        try:
            build_report([str(bad)])
        except ReportError:
            bad_raised = True
        check(bad_raised, "invalid JSON is refused")
        unknown = scratch / "unknown.log"
        unknown.write_text("just some text\n", encoding="utf-8")
        unknown_raised = False
        try:
            build_report([str(unknown)])
        except ReportError:
            unknown_raised = True
        check(unknown_raised, "an unknown text source is refused")
        empty = scratch / "empty.json"
        empty.write_text("[]", encoding="utf-8")
        empty_report = build_report([str(empty)])
        check(empty_report["records"] == [] and any("no performance records" in gap
                                                    for gap in empty_report["gaps"]),
              "an empty source produces a report with an explicit gap")
        failed_row = scratch / "failed.json"
        failed_row.write_text(json.dumps([{"error": "no bundle"}, rows[1]]), encoding="utf-8")
        failed_report = build_report([str(failed_row)])
        check(len(failed_report["records"]) == 1 and any("failed run" in gap
                                                         for gap in failed_report["gaps"]),
              "a failed row is named and skipped, not counted as data")
        stage_log = scratch / "stage.log"
        stage_log.write_text(
            "bench: 1920x1080, 10 frames after 2 warm-up\n"
            "  path      CUDA_ONLY\n"
            "  setup     10.00 ms (load + describe + createInstance)\n"
            "  first     20.00 ms\n"
            "  frame     min 1.000, median 2.000, p90 3.000, p99 4.000, max 5.000 ms\n"
            "  rate      500.00 fps, 10.00 GB/s read+written at 1.0 MB per image\n"
            "  transfer  1.250 ms D2H destination readback\n"
            "  sync      0.500 ms host wait\n",
            encoding="utf-8")
        stage_report = build_report([str(stage_log)])
        stage_record = stage_report["records"][0]
        check(stage_record["transfer_ms"] == 1.25
              and stage_record["synchronisation_ms"] == 0.5,
              "bench log transfer and sync lines are mapped")
        stage_table = scratch / "stage-table.md"
        stage_table.write_text(
            "| Plug-in | Size | Path | Median ms | p90 | p99 | FPS | GB/s | VRAM MiB | "
            "Transfer ms | Sync ms |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|\n"
            "| MinimalCudaGain | 1920x1080 | CUDA_ONLY | 2.000 | 3.000 | 4.000 | 500.0 | "
            "10.0 | n/a | 1.250 | 0.500 |\n",
            encoding="utf-8")
        table_stage_report = build_report([str(stage_table)])
        table_stage_record = table_stage_report["records"][0]
        check(table_stage_record["transfer_ms"] == 1.25
              and table_stage_record["synchronisation_ms"] == 0.5,
              "bench table Transfer ms and Sync ms columns are mapped")
        onnx_stage = scratch / "onnx-stage.json"
        onnx_stage.write_text(json.dumps({
            "model": "model.onnx", "size": {"width": 1920, "height": 1080},
            "iterations": 2, "warmup": 1,
            "results": [{"provider": "CUDAExecutionProvider", "error": None,
                         "model_load_ms": 12.5, "first_frame_ms": 30.0,
                         "median_ms": 4.0, "p90_ms": 4.5, "fps": 250.0,
                         "transfer_ms": 1.5, "sync_ms": 0.25}],
        }), encoding="utf-8")
        onnx_stage_record = build_report([str(onnx_stage)])["records"][0]
        check(onnx_stage_record["model_load_ms"] == 12.5
              and onnx_stage_record["first_frame_ms"] == 30.0
              and onnx_stage_record["transfer_ms"] == 1.5
              and onnx_stage_record["synchronisation_ms"] == 0.25,
              "ONNX provider JSON model load, first frame and stages are mapped")
    finally:
        for item in scratch.glob("*"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            scratch.rmdir()
        except OSError:
            pass
    print("performance-report: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: " + failure, file=sys.stderr)
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", action="append", default=[],
                        help="measured JSON or log file (repeatable)")
    parser.add_argument("--out", help="write the Markdown report here")
    parser.add_argument("--json", help="write the JSON report here")
    parser.add_argument("--machine", help="environment label for sources that do not record one")
    parser.add_argument("--command", help="command note for sources that do not record one")
    parser.add_argument("--selftest", action="store_true", help="run the self-test")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.source:
        parser.error("pass at least one --source, or --selftest")
    try:
        out_path = output_path(args.out, "--out") if args.out else None
        json_path = output_path(args.json, "--json") if args.json else None
        report = build_report(args.source, machine=args.machine, command=args.command)
    except ReportError as error:
        print("performance-report: " + str(error), file=sys.stderr)
        return 2
    markdown = render_markdown(report)
    print(markdown)
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown + "\n", encoding="utf-8")
    if json_path:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["records"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
