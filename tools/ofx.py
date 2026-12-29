#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""One entry point for the common tasks in this repository.

This is a thin wrapper. It does not replace any tool: each verb calls the
existing script and returns its exit code, keeps its full log on screen, and
tells you the next command when a prerequisite is missing.

    python tools/ofx.py doctor             # what this machine can build and run
    python tools/ofx.py examples           # the runnable examples and their status
    python tools/ofx.py init my-effect     # a new plug-in from a template spec
    python tools/ofx.py build minimal-ofx  # build one template or plug-in
    python tools/ofx.py test minimal-ofx   # run its test ladder
    python tools/ofx.py validate minimal-ofx  # install-check and load the bundle
    python tools/ofx.py report             # summarize factory report.json files
    python tools/ofx.py diagnose build.log # classify a failure log

Exit codes: 0 success, 1 a command failed or a prerequisite is missing, 2 usage.
No verb prompts; everything works in CI. Generated files stay under the project
root, per AGENTS.md rule 7. Run `python tools/ofx.py <verb> --help` for options.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPECS = os.path.join(ROOT, "tools", "template-specs")
VALIDATION = os.path.join(ROOT, ".validation", "ofx-cli")

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# One row per template: what it is for, and what its build and tests need.
EXAMPLES = (
    ("minimal-ofx", "Reference gain (CPU filter)",
     "OFX life cycle, bundle layout and the fake-host contract", "CMake and a C++ compiler"),
    ("minimal-generator-ofx", "Solid gradient (generator)",
     "Generator context, no source clip and top-down row order", "CMake and a C++ compiler"),
    ("minimal-transform-ofx", "Pan transform (whole-pixel shift)",
     "Whole-pixel offsets, edge clamping and golden shift/clamp checks", "CMake and a C++ compiler"),
    ("minimal-composite-ofx", "Colour composite (constant-colour blend)",
     "Constant-colour blend over the source with opacity and preserved alpha", "CMake and a C++ compiler"),
    ("minimal-overlay-ofx", "Crosshair overlay (pointwise overlay)",
     "Crosshair overlay with enabled, thickness and intensity parameters", "CMake and a C++ compiler"),
    ("minimal-cuda-ofx", "CUDA gain with CPU fallback",
     "Stream contract, pitch, device guard and the CPU/device parity", "CUDA Toolkit; a device for the GPU path"),
    ("minimal-opencl-ofx", "OpenCL gain",
     "Host-provided OpenCL queue and the plug-in's own device path", "An OpenCL device"),
    ("minimal-vulkan-ofx", "Vulkan gain",
     "A Vulkan device and pipelines the plug-in owns", "Vulkan SDK with headers and glslc"),
    ("onnx-inference-ofx", "ONNX inference",
     "Model session, packing, tiling and provider labels", "ONNXRUNTIME_ROOT"),
)


class UsageError(Exception):
    """A named refusal printed without a traceback, exit code 2."""


def python():
    return sys.executable or "python"


def run_tool(arguments):
    """Run an existing script, passing its output through and returning its code."""
    command = [python()] + arguments
    done = subprocess.run(command, cwd=ROOT)
    return done.returncode


def target_name(slug):
    return "".join(part.capitalize() for part in slug.split("-") if part)


def display_name(slug):
    return " ".join(part.capitalize() for part in slug.split("-") if part)


def identifier_for(slug):
    return "com.example." + slug.replace("-", "")


def available_specs():
    """Template names `init` can emit, from the specs committed under tools/."""
    if not os.path.isdir(SPECS):
        return []
    names = []
    for name in sorted(os.listdir(SPECS)):
        if not name.endswith(".json"):
            continue
        slug = name[:-len(".json")]
        # Only a spec that names a real template can be a parent; an example
        # spec such as saturate-ofx is a child, not a template in the tree.
        if os.path.isfile(os.path.join(ROOT, "templates", slug, "CMakeLists.txt")):
            names.append(slug)
    return names


def inside_root(path):
    resolved = os.path.abspath(path)
    root = os.path.abspath(ROOT)
    try:
        return os.path.commonpath([resolved, root]) == root
    except ValueError:
        return False


def resolve_directory(value, what="template"):
    """A directory, or a template name under templates/."""
    candidate = value
    if not os.path.isdir(candidate):
        named = os.path.join(ROOT, "templates", value)
        if os.path.isdir(named):
            candidate = named
        else:
            raise UsageError(
                "%s: no directory '%s' and no templates/%s; run `python tools/ofx.py examples` "
                "to list the templates" % (what, value, value))
    candidate = os.path.abspath(candidate)
    if not os.path.isfile(os.path.join(candidate, "CMakeLists.txt")):
        raise UsageError("%s: %s has no CMakeLists.txt, so it is not a buildable template "
                         "or plug-in directory" % (what, candidate))
    return candidate


def find_bundle(path):
    """The single .ofx.bundle for a directory, or the bundle path itself."""
    if os.path.isdir(path) and path.endswith(".ofx.bundle"):
        return path
    candidates = []
    bundle_dir = os.path.join(path, "build", "bundle")
    if os.path.isdir(bundle_dir):
        candidates = [os.path.join(bundle_dir, name)
                      for name in sorted(os.listdir(bundle_dir))
                      if name.endswith(".ofx.bundle")]
    if not candidates:
        raise UsageError(
            "no built bundle under %s/build/bundle; run `python tools/ofx.py build %s` first"
            % (path, os.path.basename(path)))
    if len(candidates) > 1:
        raise UsageError("more than one bundle under %s/build/bundle; name one on the command line"
                         % path)
    return candidates[0]


def script_for(directory, name):
    """(command prefix, environment) for a template script on this platform."""
    windows = os.name == "nt"
    if name == "build":
        bat = os.path.join(directory, "build.bat")
        sh = os.path.join(directory, "build.sh")
        if windows and os.path.isfile(bat):
            return ["cmd", "/c", bat], None
        if os.path.isfile(sh):
            return [sh], None
    if name == "test":
        bat = os.path.join(directory, "test", "run-tests.bat")
        sh = os.path.join(directory, "test", "run-tests.sh")
        if windows and os.path.isfile(bat):
            return ["cmd", "/c", bat], None
        if os.path.isfile(sh):
            return [sh], None
    raise UsageError("%s has no %s script for this platform" % (directory, name))


def verb_doctor(args):
    forwarded = []
    if args.json:
        forwarded.append("--json")
    if args.connect:
        forwarded.append("--connect")
    if args.need:
        forwarded += ["--need", args.need]
    return run_tool([os.path.join(ROOT, "tools", "probe-env.py")] + forwarded)


def verb_examples(args):
    if args.json:
        print(json.dumps([{"template": "templates/%s" % name, "title": title,
                           "teaches": teaches, "needs": needs}
                          for name, title, teaches, needs in EXAMPLES], indent=2))
        return 0
    missing = [name for name, _, _, _ in EXAMPLES
               if not os.path.isfile(os.path.join(ROOT, "templates", name, "CMakeLists.txt"))]
    if missing:
        print("ofx examples: template(s) missing from the tree: " + ", ".join(missing),
              file=sys.stderr)
        return 1
    for name, title, teaches, needs in EXAMPLES:
        print("templates/%s  -  %s" % (name, title))
        print("  teaches: %s" % teaches)
        print("  needs:   %s" % needs)
        print("  try:     python tools/ofx.py build %s && python tools/ofx.py test %s"
              % (name, name))
    print("\nRead docs/examples.md for commands, expected output and verification status.")
    return 0


def verb_init(args):
    slug = args.name
    if not SLUG_RE.match(slug):
        raise UsageError("name '%s' must be lowercase letters, digits and dashes, e.g. my-effect"
                         % slug)
    specs = available_specs()
    if args.template not in specs:
        raise UsageError(
            "init can emit only the templates with a spec under tools/template-specs (%s); "
            "for templates/%s copy it and follow docs/quickstart.md"
            % (", ".join(specs) or "none", args.template))
    out = args.out or os.path.join(ROOT, "plugins", slug)
    if not inside_root(out):
        raise UsageError("output '%s' is outside the project root; write generated files under "
                         "the project directory (AGENTS.md rule 7)" % out)
    if os.path.exists(out):
        raise UsageError("output '%s' already exists; choose another --out or remove it first" % out)
    os.makedirs(os.path.join(VALIDATION, "specs"), exist_ok=True)
    spec_path = os.path.join(VALIDATION, "specs", slug + ".json")
    spec = {
        "parent": args.template,
        "slug": slug,
        "target": args.target or target_name(slug),
        "display_name": args.display_name or display_name(slug),
        "identifier": args.identifier or identifier_for(slug),
        "description": args.description or (
            "%s: emitted by tools/ofx.py init from %s." % (display_name(slug), args.template)),
    }
    with open(spec_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(spec, handle, indent=2, sort_keys=True)
        handle.write("\n")
    code = run_tool([os.path.join(ROOT, "tools", "new-template.py"),
                     "--spec", spec_path, "--out", out])
    if code == 0:
        print("ofx init: wrote %s" % out)
        print("ofx init: next: edit src/Plugin.cpp and CMakeLists.txt, then")
        print("  python tools/ofx.py build %s" % out)
        print("  python tools/ofx.py test %s" % out)
    return code


def verb_build(args):
    directory = resolve_directory(args.target, "build")
    command, _ = script_for(directory, "build")
    config = args.config
    if args.cpu_only:
        os.environ["CPU_ONLY"] = "1"
    if os.name == "nt" and command[0] == "cmd":
        forwarded = [config] + (["install"] if args.install else [])
        return subprocess.run(command + forwarded, cwd=directory).returncode
    forwarded = [config]
    if args.install:
        forwarded.append("install")
    if args.bootstrap_cuda and os.path.basename(command[0]) == "build.sh":
        forwarded.append("--bootstrap-cuda")
    return subprocess.run(command + forwarded, cwd=directory).returncode


def verb_test(args):
    directory = resolve_directory(args.target, "test")
    if args.cpu_only:
        os.environ["CPU_ONLY"] = "1"
    command, _ = script_for(directory, "test")
    if os.name == "nt" and command[0] == "cmd":
        return subprocess.run(command + [args.config], cwd=directory).returncode
    return subprocess.run(command, cwd=directory).returncode


def verb_validate(args):
    value = args.target
    if os.path.isdir(value) and value.endswith(".ofx.bundle"):
        bundle = os.path.abspath(value)
        if not inside_root(bundle):
            raise UsageError("bundle '%s' is outside the project root" % value)
    else:
        directory = resolve_directory(value, "validate")
        bundle = find_bundle(directory)
    if not os.path.isdir(bundle):
        raise UsageError("no bundle at %s" % bundle)
    staging = os.path.join(VALIDATION, "validate", os.path.basename(bundle))
    if os.path.isdir(staging):
        shutil.rmtree(staging)
    os.makedirs(staging, exist_ok=True)
    installer = os.path.join(ROOT, "tools", "ofx-install.py")
    try:
        code = run_tool([installer, "install", bundle, "--into", staging])
        if code == 0:
            code = run_tool([installer, "check", "--into", staging])
    finally:
        run_tool([installer, "uninstall", "--into", staging])
        shutil.rmtree(staging, ignore_errors=True)
    if code != 0:
        print("ofx validate: the bundle did not install and load; see the line above and "
              "docs/troubleshooting.md", file=sys.stderr)
    else:
        print("ofx validate: bundle layout and OFX entry points loaded: %s" % bundle)
    return code


def summarize_report(data, source):
    """One factory report as a small summary; a non-report is an error, not a guess."""
    if not isinstance(data, dict):
        return {"source": source, "error": "not a JSON report object"}
    if isinstance(data.get("fixtures"), list) and data.get("generator"):
        fixtures = [entry for entry in data["fixtures"] if isinstance(entry, dict)]
        return {"source": source, "kind": "fixtures", "count": len(fixtures),
                "format": data.get("format"),
                "fixtures": [{"name": entry.get("name"), "class": entry.get("class"),
                              "width": entry.get("width"), "height": entry.get("height")}
                             for entry in fixtures]}
    if isinstance(data.get("cases"), list) and "started" in data:
        cases = [entry for entry in data["cases"] if isinstance(entry, dict)]
        comparison = data.get("cpu_vs_gpu") if isinstance(data.get("cpu_vs_gpu"), dict) else {}
        return {"source": source, "kind": "resolve-matrix", "result": data.get("result"),
                "started": data.get("started"), "seconds": data.get("seconds"),
                "cpu_vs_gpu": comparison.get("result"),
                "cases": [{"id": entry.get("id"), "status": entry.get("status"),
                           "exit_code": entry.get("exit_code")} for entry in cases]}
    if not isinstance(data.get("run"), dict):
        return {"source": source,
                "error": "not a factory, resolve-matrix or fixtures report"}
    run = data["run"]
    gates = []
    for entry in data.get("gates") or []:
        if isinstance(entry, dict):
            gates.append({"gate": entry.get("gate"), "name": entry.get("name"),
                          "status": entry.get("status"), "reason": entry.get("reason", "")})
    cost = data.get("cost") if isinstance(data.get("cost"), dict) else {}
    return {"source": source, "kind": "factory", "id": run.get("id"),
            "title": run.get("title"),
            "result": run.get("result"), "reason": run.get("reason"),
            "started": run.get("started"), "finished": run.get("finished"),
            "gates": gates, "seconds": cost.get("seconds"), "calls": cost.get("calls"),
            "tokens_in": cost.get("tokens_in"), "tokens_out": cost.get("tokens_out")}


# Ordered rules for `diagnose`; categories match autonomous-validation.md and
# autonomous-plugin-engineering.md. A log can match several; the category with
# the most matching lines wins, ties resolve by this order.
DIAGNOSIS_RULES = (
    ("compilation", r"BUILD FAILED|CMake Error|error C\d+|fatal error|unsupported configuration",
     "the build or configure step failed",
     "read the full build log, then fix the first error and rerun: python tools/ofx.py build <dir>",
     "docs/troubleshooting.md"),
    ("cuda", r"\bnvcc\b|cudaError|CUDA_PATH|CUDAToolkit|unsupported Microsoft Visual Studio|cudaSetDevice",
     "the CUDA toolkit, device or host compiler is missing or mismatched",
     "run: python tools/ofx.py doctor   (or build with CPU_ONLY=1 to test the fallback)",
     "references/toolchain-failures.md"),
    ("gpu-sync", r"cudaDeviceSynchronize|host stream|stream sync|synchroniz",
     "the host stream contract is not honoured",
     "check whether the host supplied a stream and wait only on your own stream",
     "references/cuda-streams-and-memory.md"),
    ("pitch-stride", r"rowBytes|stride|shear|pitch",
     "the row stride or pitch arithmetic is wrong",
     "re-run with a non-square odd frame such as 1919x1081 and check rowBytes",
     "references/pixel-formats-and-pitch.md"),
    ("image-memory", r"AddressSanitizer|heap-buffer|use-after-free|segmentation fault|access violation|out of memory|memory allocation",
     "a buffer overrun, use-after-free or allocation failure occurred",
     "re-run the template tests with SANITIZE=address,undefined",
     "references/testing-layers.md"),
    ("pixel-format", r"pixel format|ePixelComponent|eBitDepth|byte-dst-rejected",
     "the pixel format or depth is not the one the plug-in declared",
     "check the declared formats against the host profile",
     "references/ofx-api-constants.md"),
    ("colour-alpha", r"colour space|color space|premultipl|\balpha\b",
     "alpha or colour-management handling differs from the host convention",
     "check the premultiplication rule for this host",
     "references/colour-and-alpha.md"),
    ("temporal", r"temporal|args\.time|fetchImage.*frame",
     "a temporal clip or frame-range request failed",
     "check the clip handle lifetime and frame range",
     "references/temporal-effects.md"),
    ("packaging", r"NOT LOADED|not loaded|\.ofx\.bundle|no Contents|entry points|bundle layout",
     "the bundle layout or exported symbols do not match what a host loads",
     "run: python tools/ofx.py validate <dir>",
     "references/packaging-and-install.md"),
    ("runtime-dependencies", r"DLL load failed|cannot open shared object|NEEDED|onnxruntime|cudnn|libcudart",
     "a runtime dependency is missing from the bundle or the search path",
     "run: python tools/check-runtime.py --root <bundle> (or check NEEDED/DLL imports)",
     "references/onnx-and-tensorrt.md"),
    ("host-integration", r"Resolve|Nuke|Natron|SCRATCH|blacklist|OFXPluginCache",
     "the host did not load or render the plug-in",
     "check the host cache and its log; a started host is not a render",
     "references/host-resolve.md"),
    ("ofx-lifecycle", r"contract_test|describeInContext|createInstance|OfxGetPlugin|OfxStatus|not a library|dlopen|LoadLibraryExW",
     "the OFX life cycle or a host call failed",
     "run the template contract: python tools/ofx.py test <dir>",
     "references/ofx-lifecycle-and-threads.md"),
    ("performance", r"timeout|deadline|too slow|throughput|frame time|did not finish within",
     "the run exceeded a time limit or missed a performance budget",
     "measure with the frame benchmark and separate cold start from steady state",
     "references/performance-model.md"),
)


def diagnose_text(text, source="<text>"):
    """Classify a log by failure evidence and keyword rules.

    A keyword alone is not a failure: `OfxGetPlugin` is printed by a passing
    contract test, `exports: 2` describes a good bundle, and `.ofx.bundle`
    appears in normal build paths. Only lines that carry failure wording (for
    example failed, error, crash, mismatch, not found, timeout) are candidates,
    and passing summary lines (`0 failed`, `all checks passed`, TAP `ok N - ...`)
    and expected negative-control lines (`failed as required`) are ignored. If no
    rule matches a candidate line the result is `unknown`, never a guess.
    """
    pass_line = re.compile(
        r"\b0 failed\b|\b0 errors?\b|all checks passed|checks passed|tests passed|"
        r"^\s*ok\s+\d+\s+-|^\s*(?:PASS(?:ED)?|\[stage\]|--|==)\b|"
        r"failed as required|fail as required|expected failure|negative control",
        re.IGNORECASE)
    failure_evidence = re.compile(
        r"fail(?:ed|s|ure)?|error|fatal|crash|abort|exception|panic|"
        r"segmentation fault|access violation|assert|denied|refused|missing|"
        r"not found|cannot|can't|unable|invalid|wrong|mismatch|misalign|corrupt|"
        r"out of memory|timed out|timeout|deadline|exceeded|too slow|smaller|"
        r"not loaded|not a library|no contents|blacklist|non-zero|"
        r"heap-buffer|use-after-free|overflow|killed|did not finish|"
        r"returned\s+[1-9]\d*", re.IGNORECASE)
    lines = [(number, line)
             for number, line in enumerate(text.splitlines(), 1)
             if not pass_line.search(line) and failure_evidence.search(line)]
    matches = []
    for order, (category, pattern, cause, action, doc) in enumerate(DIAGNOSIS_RULES):
        regex = re.compile(pattern, re.IGNORECASE)
        hits = [(number, line.strip()) for number, line in lines
                if regex.search(line)]
        if hits:
            matches.append({"order": order, "category": category, "count": len(hits),
                            "line": hits[0][0], "evidence": hits[0][1][:200],
                            "likely_cause": cause, "next_step": action, "doc": doc})
    if not matches:
        return {"source": source, "result": "unknown", "primary": None, "matches": []}
    matches.sort(key=lambda item: (-item["count"], item["order"]))
    for item in matches:
        del item["order"]
    return {"source": source, "result": "diagnosed", "primary": matches[0],
            "matches": matches}


def verb_report(args):
    paths = []
    if args.paths:
        paths = list(args.paths)
    else:
        factory = os.path.join(ROOT, ".validation", "factory")
        if os.path.isdir(factory):
            for dirpath, _dirs, names in os.walk(factory):
                if "report.json" in names:
                    paths.append(os.path.join(dirpath, "report.json"))
    reports = []
    for path in sorted(paths):
        if os.path.isdir(path):
            candidate = os.path.join(path, "report.json")
            path = candidate if os.path.isfile(candidate) else path
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as error:
            reports.append({"source": path, "error": "cannot read report: %s" % error})
            continue
        reports.append(summarize_report(data, path))
    if not reports:
        print("ofx report: no factory report.json found; pass a report path or run "
              "tools/factory.py --spec <spec>", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"reports": reports}, indent=2))
    else:
        for report in reports:
            if "error" in report:
                print("%s: %s" % (report["source"], report["error"]))
                continue
            kind = report.get("kind")
            if kind == "fixtures":
                print("%s: %d fixture(s), %s" % (report["source"], report["count"],
                                                  report.get("format")))
                continue
            if kind == "resolve-matrix":
                print("%s: %s in %s s, cpu-vs-gpu %s, %d case(s)" % (
                    report["source"], report.get("result"), report.get("seconds"),
                    report.get("cpu_vs_gpu"), len(report["cases"])))
                for entry in report["cases"]:
                    if entry["status"] != "pass":
                        print("  %-16s %-8s exit %s" % (entry["id"], entry["status"],
                                                        entry["exit_code"]))
                continue
            print("%s: %s - %s" % (report.get("id"), report.get("result"),
                                    report.get("reason")))
            for gate in report["gates"]:
                print("  %-4s %-14s %-8s %s" % (gate["gate"], gate["name"],
                                               gate["status"], gate["reason"]))
    return 0 if all("error" not in report for report in reports) else 1


def verb_diagnose(args):
    if args.log and args.text:
        raise UsageError("pass a log path or --text, not both")
    if not args.log and args.text is None:
        raise UsageError("pass a log path or --text \"...\"")
    if args.log:
        try:
            with open(args.log, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError as error:
            raise UsageError("cannot read log '%s': %s" % (args.log, error))
        source = args.log
    else:
        text, source = args.text, "<text>"
    result = diagnose_text(text, source)
    if args.json:
        print(json.dumps(result, indent=2))
    elif result["primary"] is None:
        print("ofx diagnose: no known failure pattern matched; read the full log")
    else:
        primary = result["primary"]
        print("ofx diagnose: %s (%s)" % (primary["category"], primary["likely_cause"]))
        print("  first evidence: line %d: %s" % (primary["line"], primary["evidence"]))
        print("  next step: %s" % primary["next_step"])
        print("  owner doc: %s" % primary["doc"])
        others = [item["category"] for item in result["matches"][1:]]
        if others:
            print("  also matched: %s" % ", ".join(others))
    return 0 if result["result"] == "diagnosed" else 1


def selftest():
    checks = 0
    failures = []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    check(SLUG_RE.match("my-effect") is not None, "a lowercase dashed name is accepted")
    check(SLUG_RE.match("My Effect") is None, "a name with spaces is refused")
    check(SLUG_RE.match("-bad") is None, "a leading dash is refused")
    check(target_name("my-effect") == "MyEffect", "the C++ target is PascalCase")
    check(display_name("my-effect") == "My Effect", "the display name is title case")
    check(identifier_for("my-effect") == "com.example.myeffect",
          "the default identifier is reverse-DNS")
    specs = available_specs()
    check("minimal-ofx" in specs, "the reference template has an init spec")
    check("saturate-ofx" not in specs, "an example child spec is not offered as a template")
    check(all(os.path.isfile(os.path.join(ROOT, "templates", name, "CMakeLists.txt"))
              for name, _, _, _ in EXAMPLES),
          "every example row names a template with a CMakeLists.txt")
    check(inside_root(os.path.join(ROOT, "plugins", "x")),
          "a plugin directory under the project root is allowed")
    check(not inside_root(os.path.join(os.path.dirname(ROOT), "outside")),
          "a path outside the project root is refused")
    summary = summarize_report({"run": {"id": "x", "title": "X", "result": "complete",
                                        "reason": "ok"},
                                "gates": [{"gate": "G1", "name": "requirements",
                                           "status": "pass", "reason": "1"}],
                                "cost": {"seconds": 1.0, "calls": 2}},
                               "synthetic")
    check(summary["result"] == "complete" and len(summary["gates"]) == 1,
          "a factory report summarizes to its result and gates")
    check(summarize_report({"generator": "g", "format": "f",
                            "fixtures": [{"name": "a", "width": 2, "height": 2}]},
                           "synthetic")["kind"] == "fixtures",
          "a fixtures manifest summarizes to its fixture list")
    check(summarize_report({"started": "t", "seconds": 1, "result": "pass",
                            "cases": [{"id": "c", "status": "pass", "exit_code": 0}],
                            "cpu_vs_gpu": {"result": "pass"}},
                           "synthetic")["kind"] == "resolve-matrix",
          "a resolve matrix summarizes to its cases and result")
    check("error" in summarize_report({"not": "a report"}, "synthetic"),
          "a non-report JSON is an error, not an empty pass")
    check(diagnose_text("nvcc: command not found\nBUILD FAILED")["primary"]["category"] in
          ("cuda", "compilation"), "a CUDA build failure is classified")
    check(diagnose_text("rowBytes 1024 is smaller than width * bytesPerPixel")["primary"]
          ["category"] == "pitch-stride", "a stride failure is classified as pitch-stride")
    check(diagnose_text("DLL load failed while importing onnxruntime")["primary"]
          ["category"] == "runtime-dependencies", "a missing runtime DLL is classified")
    check(diagnose_text("all checks passed")["result"] == "unknown",
          "a clean log is unknown, not a guessed failure")
    check(diagnose_text("contract_test: 96 checks, 0 failed")["result"] == "unknown",
          "a passing contract summary is not read as a failure")
    clean_composite = "\n".join((
        "  layout: ColourComposite.ofx.bundle/Contents/Win64 (an architecture the spec names)",
        "  exports: 2 (OfxGetNumberOfPlugins, OfxGetPlugin)",
        "ok 3 - OfxGetPlugin is exported",
        "ok 36 - descriptor: CPURenderSupported refused by this host, the plug-in still described",
        "FAIL render matches the golden: max deviation 0.877451 at pixel 63,47 channel 1",
        "contract_test: 98 checks, 4 skipped, 0 failed (skips are named above)",
        "the unblended control failed as required, and the installed copy loads",
    ))
    check(diagnose_text(clean_composite)["result"] == "unknown",
          "a clean composite log with normal bundle and export lines is unknown")
    clean_transform = "\n".join((
        "-- Bundle     : PanTransform.ofx.bundle",
        "ok 7 - OfxGetPlugin(0) returns a plug-in",
        "contract_test: 88 checks, 6 skipped, 0 failed",
        "unshifted control failed as required, and the installed copy loads",
    ))
    check(diagnose_text(clean_transform)["result"] == "unknown",
          "a clean transform log with normal bundle and export lines is unknown")
    check(diagnose_text("OfxGetPlugin is exported\nexports: 2 (OfxGetPlugin)")["result"]
          == "unknown", "a keyword without failure wording is not enough")
    check(diagnose_text("contract_test: 12 checks, 1 failed")["primary"]["category"]
          == "ofx-lifecycle", "a failing contract summary is classified as ofx-lifecycle")
    check(diagnose_text("FAIL OfxGetPlugin: kOfxStatErrMissingHostFeature")["primary"]
          ["category"] == "ofx-lifecycle", "a failed OfxGetPlugin call is classified")
    check(diagnose_text("segmentation fault at address 0x0")["primary"]["category"]
          == "image-memory", "a crash is classified as image-memory")
    check(diagnose_text("ERROR: AddressSanitizer: heap-buffer-overflow")["primary"]
          ["category"] == "image-memory", "a sanitizer buffer error is classified")
    check(diagnose_text("cudaSetDevice returned 100")["primary"]["category"] == "cuda",
          "a CUDA device error without the word failed is classified")
    check(diagnose_text("sandbox-run: command did not finish within 1 s, so it was killed")
          ["primary"]["category"] == "performance",
          "a timeout message is classified as performance")
    print("ofx: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: %s" % failure, file=sys.stderr)
    return 1 if failures else 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ofx.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--selftest", action="store_true",
                        help="check the name rules and the example table, no build")
    sub = parser.add_subparsers(dest="verb")

    doctor = sub.add_parser("doctor", help="what this machine can build and run")
    doctor.add_argument("--json", action="store_true", help="print the report as JSON")
    doctor.add_argument("--connect", action="store_true",
                        help="also ask a running Resolve whether it is Studio")
    doctor.add_argument("--need", help="comma-separated capabilities that must be true")
    doctor.set_defaults(handler=verb_doctor)

    examples = sub.add_parser("examples", help="the runnable examples and their status")
    examples.add_argument("--json", action="store_true", help="print the list as JSON")
    examples.set_defaults(handler=verb_examples)

    init = sub.add_parser("init", help="write a new plug-in from a template spec")
    init.add_argument("name", help="plug-in name: lowercase letters, digits and dashes")
    init.add_argument("--template", default="minimal-ofx",
                      help="parent template with a spec (default: minimal-ofx)")
    init.add_argument("--out", help="output directory (default: plugins/<name>)")
    init.add_argument("--target", help="C++ target name (default: PascalCase of name)")
    init.add_argument("--display-name", help="host-visible name (default: Title Case of name)")
    init.add_argument("--identifier", help="reverse-DNS identifier (default: com.example.<name>)")
    init.add_argument("--description", help="describe() text")
    init.set_defaults(handler=verb_init)

    build = sub.add_parser("build", help="build one template or plug-in directory")
    build.add_argument("target", nargs="?", default=".",
                       help="template name or directory (default: current directory)")
    build.add_argument("--config", default="Release", choices=("Release", "Debug",
                                                               "RelWithDebInfo", "MinSizeRel"))
    build.add_argument("--cpu-only", action="store_true",
                       help="build the CPU path only for a CUDA template")
    build.add_argument("--install", action="store_true", help="also run the install target")
    build.add_argument("--bootstrap-cuda", action="store_true",
                       help="POSIX build.sh only: fetch a CUDA toolkit when none is found")
    build.set_defaults(handler=verb_build)

    test = sub.add_parser("test", help="run a template or plug-in test ladder")
    test.add_argument("target", nargs="?", default=".",
                      help="template name or directory (default: current directory)")
    test.add_argument("--config", default="Release", choices=("Release", "Debug",
                                                              "RelWithDebInfo", "MinSizeRel"))
    test.add_argument("--cpu-only", action="store_true",
                      help="set CPU_ONLY=1 for a CUDA template")
    test.set_defaults(handler=verb_test)

    validate = sub.add_parser("validate",
                              help="install a built bundle in scratch and check that it loads")
    validate.add_argument("target", help="template/plug-in directory or a .ofx.bundle path")
    validate.set_defaults(handler=verb_validate)

    report = sub.add_parser("report", help="summarize factory report.json files")
    report.add_argument("paths", nargs="*", help="report.json paths or run directories")
    report.add_argument("--json", action="store_true", help="print the summary as JSON")
    report.set_defaults(handler=verb_report)

    diagnose = sub.add_parser("diagnose", help="classify a failure log by known categories")
    diagnose.add_argument("log", nargs="?", help="path to a log file")
    diagnose.add_argument("--text", help="classify this text instead of a file")
    diagnose.add_argument("--json", action="store_true", help="print the diagnosis as JSON")
    diagnose.set_defaults(handler=verb_diagnose)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "selftest", False):
        return selftest()
    if not getattr(args, "handler", None):
        parser.print_help()
        return 2
    try:
        return args.handler(args)
    except UsageError as error:
        print("ofx: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
