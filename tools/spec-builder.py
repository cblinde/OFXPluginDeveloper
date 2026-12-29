#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Turn an effect description into a factory specification and open questions.

    python3 tools/spec-builder.py --text "Create a Resolve CPU gain filter called my-gain ..." --name my-gain --identifier com.example.mygain --pixel-formats "float32 RGBA, four components" --performance-budget "16 ms" --spatial no --out .validation/specs/my-gain.json
    python3 tools/spec-builder.py --file description.txt ... [--json]
    python3 tools/spec-builder.py --selftest

The builder is deterministic: it reads the words the user gave, fills the fields
the factory already expects, and lists every missing or ambiguous requirement in
`questions` instead of inventing an answer. `pixel_formats`,
`performance_budget` and `spatial` are filled only from clear text statements or
explicit flags; otherwise they stay `unanswered` and become blocking questions. A specification with any question is
refused by G1 of `tools/factory.py` (drop-in extension, see
`references/factory-evolution.md`).

Two artifacts are written when `--out` is inside the project root: the JSON
specification and a decision record `<out>.decision.md` that names the chosen
architecture, template and one sentence for every rejected alternative. Existing
specs under `tools/factory-specs/` are untouched.

Exit status: 0 a specification (with or without questions) was written, 1 a
problem writing or validating, 2 usage.
"""

import argparse
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHITECTURES = ("cpu", "cuda", "opencl", "vulkan", "onnx")
TEMPLATES = {"cpu": "minimal-ofx", "cuda": "minimal-cuda-ofx",
             "opencl": "minimal-opencl-ofx", "vulkan": "minimal-vulkan-ofx",
             "onnx": "onnx-inference-ofx"}
UNSUPPORTED_CATEGORIES = (
    ("inpainting", "inpainting"), ("denoising", "temporal denoising"),
    ("segmentation", "segmentation"),
    ("object detection", "object detection"), ("depth estimation", "depth estimation"),
    ("optical flow", "optical flow"), ("super-resolution", "super-resolution"),
    ("restoration", "restoration"), ("relighting", "relighting"),
    ("motion estimation", "motion estimation"), ("stabilization", "stabilization"),
    ("background replacement", "background replacement"),
)
PARAMS = ("strength", "gain", "mix", "radius", "threshold", "amount", "brightness",
          "denoise strength", "denoising strength", "seed")

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")
FORMAT_TOKEN = r"(?:float32|float16|half|32f|16f|8[- ]?bit|16[- ]?bit|32[- ]?bit)"
FORMAT_RE = re.compile(
    r"\b(" + FORMAT_TOKEN + r"\s+(?:RGBA|RGB)|(?:RGBA|RGB)\s+" + FORMAT_TOKEN + r")\b",
    re.IGNORECASE)
PERFORMANCE_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:ms|milliseconds?|fps|frames per second))\b",
    re.IGNORECASE)
SPATIAL_YES = "yes - the effect reads neighbouring or tiled pixels"
SPATIAL_NO = "no - output(x,y) depends only on input(x,y)"


def slug_of(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")


def question(field, text):
    return {"field": field, "question": text}


def detect_name(text):
    match = re.search(
        r"\b(?:called|named)\s+[\"']?([A-Za-z][A-Za-z0-9 _-]{0,40}?)"
        r"(?=\s+(?:com\.|with|that|which|for|and)\b|[,.;]|$)", text)
    if match:
        return match.group(1).strip()
    return None


def detect_params(text):
    lowered = text.lower()
    found = []
    for known in ("denoising strength", "denoise strength", "strength", "gain", "mix",
                  "radius", "threshold", "amount", "brightness", "seed"):
        if re.search(r"\b" + re.escape(known) + r"\b", lowered):
            canonical = known.replace("denoising strength", "strength").replace(
                "denoise strength", "strength")
            entry = canonical + (":int" if canonical == "seed" else ":double")
            if entry not in found:
                found.append(entry)
    return found


def detect_pixel_formats(text):
    match = FORMAT_RE.search(text or "")
    if not match:
        return None
    phrase = match.group(1)
    depth = re.search(FORMAT_TOKEN, phrase, re.IGNORECASE).group(0).lower()
    channels = re.search(r"\b(RGBA|RGB)\b", phrase, re.IGNORECASE).group(1).upper()
    if depth in ("half", "16f"):
        depth = "float16"
    elif depth == "32f":
        depth = "float32"
    depth = re.sub(r"^(\d+)\s*bit$", r"\1-bit", depth)
    components = "four components" if channels == "RGBA" else "three components"
    return "%s %s, %s" % (depth, channels, components)


def detect_performance_budget(text):
    match = PERFORMANCE_RE.search(text or "")
    if not match:
        return None
    return re.sub(r"\s+", " ", match.group(1)).strip().lower()


def detect_spatial(text):
    lowered = (text or "").lower()
    if re.search(
            r"\b(no spatial(?: awareness)?|not spatial|non[- ]?spatial|"
            r"without spatial(?: awareness)?|no neighbour(?:ing)?|per[- ]?pixel only|"
            r"pointwise|does not read neighbour(?:s|ing)?)\b", lowered):
        return "no"
    if re.search(
            r"\b(spatial(?: awareness)?|tiled|tiling|neighbou?r(?:ing|hood)?|"
            r"reads? neighbour|blur|denois\w*)\b", lowered):
        return "yes"
    return None


def explicit_spatial(value):
    if value is None:
        return None
    lowered = str(value).strip().lower()
    if lowered in ("yes", "true", "1"):
        return "yes"
    if lowered in ("no", "false", "0"):
        return "no"
    return None


def provided(value):
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def choose_architecture(text):
    lowered = text.lower()
    if re.search(r"\b(onnx|tensorrt|model|inference)\b", lowered):
        return "onnx"
    if re.search(r"\bvulkan\b", lowered):
        return "vulkan"
    if re.search(r"\bopencl\b", lowered):
        return "opencl"
    if re.search(r"\b(cuda|gpu)\b", lowered):
        return "cuda"
    return "cpu"


def rejected_reasons(chosen, text):
    reasons = {
        "cpu": "a CPU loop would not use the acceleration the description asks for",
        "cuda": "no CUDA kernel path is needed; the chosen runtime owns the device path",
        "opencl": "the host queue path is not requested and no device context is needed",
        "vulkan": "no device or pipeline owned by the plug-in is needed",
        "onnx": "no model or inference runtime is requested",
    }
    out = {}
    for alternative in ARCHITECTURES:
        if alternative == chosen:
            continue
        sentence = reasons[alternative]
        if chosen == "cpu" and alternative == "cuda":
            sentence = "the description asks for per-pixel CPU maths with no device requirement"
        elif chosen == "onnx" and alternative == "cuda":
            sentence = ("ONNX Runtime owns the inference device path; a separate CUDA kernel "
                        "would duplicate it")
        out[alternative] = sentence
    return out


def build_spec(text, name=None, identifier=None, host=None,
               pixel_formats=None, performance_budget=None, spatial=None):
    """Return (spec, questions, assumptions) from the description text."""
    text = " ".join((text or "").split())
    questions = []
    assumptions = []
    if not text:
        questions.append(question("description", "what should the effect do?"))
    lowered = text.lower()

    detected = name or detect_name(text)
    slug = slug_of(detected) if detected else None
    if not slug or not SLUG_RE.match(slug):
        questions.append(question("id", "what name should the plug-in have? "
                                         "(lowercase letters, digits and dashes)"))
        slug = "pending-question"
    title = detected or slug.replace("-", " ").title()

    if not identifier:
        match = re.search(r"\b(com\.[a-z0-9.-]+)\b", text.lower())
        if match:
            identifier = match.group(1)
        else:
            questions.append(question(
                "requirements.identifier",
                "what reverse-DNS identifier should the plug-in use? "
                "(e.g. com.company.effectname)"))
    if not identifier:
        identifier = "com.example.pending"
    elif not IDENTIFIER_RE.match(identifier):
        questions.append(question("requirements.identifier",
                                  "identifier '%s' is not lowercase reverse-DNS" % identifier))

    category = "filter"
    generator = re.search(r"\b(generator|generates|fills the frame|no source clip)\b",
                          lowered)
    if generator:
        category = "generator"
    unsupported = [label for key, label in UNSUPPORTED_CATEGORIES
                   if re.search(r"\b" + re.escape(key) + r"\b", lowered)]
    if unsupported:
        questions.append(question(
            "requirements.category",
            "the description asks for %s, which has no template in this tree yet; "
            "choose a supported category or add a template first" % ", ".join(unsupported)))
    context = "Generator (eContextGenerator)" if category == "generator" else (
        "Filter (eContextFilter) and General")

    architecture = choose_architecture(text)
    template = TEMPLATES[architecture]
    if category == "generator":
        template = "minimal-generator-ofx"
        if architecture != "cpu":
            questions.append(question(
                "decision.architecture",
                "the generator template is CPU-only; a %s generator needs a new template"
                % architecture))

    target_host = host
    if not target_host:
        match = re.search(r"\b(DaVinci Resolve|Resolve|Nuke|SCRATCH|Natron)\b", text, re.I)
        target_host = match.group(1) if match else None
    if target_host and target_host.lower() == "resolve":
        target_host = "Resolve"
    if not target_host:
        questions.append(question("requirements.host", "which host should the effect target? "
                                                      "(Resolve, Natron, Nuke or SCRATCH)"))

    params = detect_params(text)
    if not params:
        questions.append(question("contract.params",
                                  "which parameters should the effect expose and with what range?"))

    temporal = bool(re.search(r"\btemporal\b|other frames|neighbour|denois", lowered))
    gpu = architecture != "cpu"
    fallback = bool(re.search(r"cpu fallback|fallback|cpu path", lowered))
    if gpu and not fallback:
        questions.append(question("requirements.cpu_fallback",
                                  "should the plug-in fall back to CPU when the device is absent?"))

    resolved_formats = provided(pixel_formats) or detect_pixel_formats(text)
    if not resolved_formats:
        questions.append(question(
            "requirements.pixel_formats",
            "which pixel formats and depths should the effect support? "
            "(e.g. 'float32 RGBA, four components'; pass --pixel-formats)"))
    resolved_budget = provided(performance_budget) or detect_performance_budget(text)
    if not resolved_budget:
        questions.append(question(
            "requirements.performance_budget",
            "what performance budget should the effect meet? "
            "(e.g. '16 ms' or '60 fps'; pass --performance-budget)"))
    spatial_flag = explicit_spatial(spatial)
    spatial_choice = spatial_flag if spatial_flag is not None else detect_spatial(text)
    if spatial_choice is None:
        questions.append(question(
            "requirements.spatial",
            "does the effect read neighbouring or tiled pixels, or only the pixel at "
            "(x,y)? (pass --spatial yes|no)"))
        spatial_value = "unanswered"
    else:
        spatial_value = SPATIAL_YES if spatial_choice == "yes" else SPATIAL_NO

    spec = {
        "id": slug,
        "title": title,
        "template": template,
        "config": "Release",
        "host": {"name": (target_host or "unanswered").lower()},
        "requirements": {
            "category": category,
            "context": context,
            "host": target_host or "unanswered",
            "identifier": identifier,
            "performance_budget": resolved_budget or "unanswered",
            "pixel_formats": resolved_formats or "unanswered",
            "spatial": spatial_value,
            "temporal": ("yes - reads frames other than args.time" if temporal
                         else "no - only the frame at args.time is read"),
        },
        "decision": {
            "architecture": architecture,
            "rejected": rejected_reasons(architecture, text),
            "record": os.path.splitext(slug)[0] + ".decision.md",
        },
        "contract": {
            "id": identifier,
            "version": "1.0",
            "clips": (["Source", "Output"] if category != "generator" else ["Output"]),
            "params": params,
        },
    }
    if gpu:
        spec["requirements"]["cpu_fallback"] = "yes" if fallback else "unanswered"
    return spec, questions, assumptions


def decision_record(spec, questions):
    decision = spec["decision"]
    lines = ["# Architecture decision record", "",
             "Plugin: %s (`%s`)" % (spec["title"], spec["id"]), "",
             "Chosen architecture: **%s**" % decision["architecture"],
             "Template: `templates/%s/`" % spec["template"], "",
             "Rejected alternatives:", ""]
    for alternative, sentence in sorted(decision["rejected"].items()):
        lines.append("- **%s**: %s" % (alternative, sentence))
    lines += ["", "Source: `tools/spec-builder.py` read the description and chose from "
              "the template catalogue. No capability probe ran for this record; run "
              "`python tools/ofx.py doctor` before building on another machine.", ""]
    if questions:
        lines += ["Open questions blocking G1:", ""]
        lines += ["- %s: %s" % (item["field"], item["question"]) for item in questions]
        lines.append("")
    return "\n".join(lines)


def inside_root(path):
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(ROOT)]) == os.path.abspath(ROOT)
    except ValueError:
        return False


def selftest():
    checks = 0
    failures = []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    sample = ("Create a DaVinci Resolve OFX plugin that performs temporal video denoising "
              "using an ONNX model. It should support CUDA inference, tiled processing, "
              "adjustable denoising strength and a CPU fallback.")
    spec, questions, assumptions = build_spec(sample)
    check(spec["decision"]["architecture"] == "onnx", "ONNX description picks the onnx architecture")
    check(spec["template"] == "onnx-inference-ofx", "ONNX architecture picks the inference template")
    check("strength:double" in spec["contract"]["params"], "denoising strength becomes a parameter")
    check(spec["requirements"]["temporal"].startswith("yes"), "temporal keyword is recorded")
    check(spec["requirements"]["cpu_fallback"] == "yes", "stated CPU fallback is recorded")
    check(spec["requirements"]["spatial"].startswith("yes"),
          "tiled processing is recorded as spatial yes")
    fields = {item["field"] for item in questions}
    check("requirements.category" in fields, "inpainting has no template and asks a question")
    check(any("identifier" in field for field in fields),
          "a missing identifier is a question, not an invented value")
    check("requirements.pixel_formats" in fields and
          "requirements.performance_budget" in fields,
          "missing formats and budget are blocking questions")
    check("requirements.spatial" not in fields, "a stated spatial value is not asked again")
    check(set(ARCHITECTURES) - {spec["decision"]["architecture"]} ==
          set(spec["decision"]["rejected"]), "every rejected architecture has a sentence")

    incomplete = ("Create a Resolve CPU gain filter called my-gain com.example.mygain "
                  "with adjustable gain and gain strength.")
    plain_spec, plain_questions, _ = build_spec(incomplete)
    plain_fields = {item["field"] for item in plain_questions}
    check({"requirements.pixel_formats", "requirements.performance_budget",
           "requirements.spatial"} <= plain_fields,
          "missing critical fields become blocking questions, not defaults")
    check(plain_spec["requirements"]["pixel_formats"] == "unanswered" and
          plain_spec["requirements"]["performance_budget"] == "unanswered" and
          plain_spec["requirements"]["spatial"] == "unanswered",
          "missing critical fields stay unanswered")

    spec2, questions2, _ = build_spec(
        incomplete, pixel_formats="float32 RGBA, four components",
        performance_budget="16 ms", spatial="no")
    check(not questions2,
          "a complete description with explicit critical flags has no open questions")
    check(spec2["decision"]["architecture"] == "cpu", "CPU description picks cpu")
    check(spec2["template"] == "minimal-ofx", "CPU description picks the reference template")
    check(spec2["requirements"]["pixel_formats"] == "float32 RGBA, four components" and
          spec2["requirements"]["performance_budget"] == "16 ms" and
          spec2["requirements"]["spatial"].startswith("no"),
          "explicit flags are recorded as the critical answers")

    stated = ("Create a Resolve CPU gain filter called stated-gain com.example.statedgain "
              "in float32 RGBA with adjustable gain within 16 ms and no spatial awareness.")
    stated_spec, stated_questions, _ = build_spec(stated)
    check(not stated_questions,
          "formats, budget and spatial stated in text need no flags")
    check(stated_spec["requirements"]["pixel_formats"].startswith("float32 RGBA") and
          stated_spec["requirements"]["performance_budget"] == "16 ms" and
          stated_spec["requirements"]["spatial"].startswith("no"),
          "text-stated critical values are parsed clearly")

    gpu = "Create a Resolve CUDA blur filter called gpu-blur com.example.gpub blur."
    _, gpu_questions, _ = build_spec(gpu)
    gpu_fields = {item["field"] for item in gpu_questions}
    check("requirements.cpu_fallback" in gpu_fields,
          "a GPU description without fallback asks about fallback")
    check("requirements.pixel_formats" in gpu_fields,
          "a GPU description without formats asks pixel formats")

    generator = "A Resolve generator called page-fill com.example.pagefill that fills the frame."
    gen_spec, gen_questions, _ = build_spec(generator)
    check(gen_spec["template"] == "minimal-generator-ofx",
          "a generator description picks the generator template")
    check(any(item["field"] == "contract.params" for item in gen_questions),
          "a description without parameters asks which parameters it needs")

    record = decision_record(spec, questions)
    check("Chosen architecture: **onnx**" in record and "Open questions blocking G1" in record,
          "the decision record names the architecture and the open questions")

    # The complete spec must pass the factory's own shape validation (drop-in check).
    import importlib.util
    factory_path = os.path.join(ROOT, "tools", "factory.py")
    module_spec = importlib.util.spec_from_file_location("factory", factory_path)
    factory = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(factory)
    scratch_dir = os.path.join(ROOT, ".validation", "spec-builder-selftest")
    os.makedirs(scratch_dir, exist_ok=True)
    spec_path = os.path.join(scratch_dir, "complete.json")
    bad_path = os.path.join(scratch_dir, "incomplete.json")
    run_dir = os.path.join(scratch_dir, "incomplete-run")
    try:
        with open(spec_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(spec2, handle, indent=2)
            handle.write("\n")
        loaded = factory.load_spec(spec_path)
        check(loaded["template"] == "minimal-ofx", "the generated spec passes factory.load_spec")

        plain_spec["questions"] = plain_questions
        plain_spec["assumptions"] = []
        with open(bad_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(plain_spec, handle, indent=2)
            handle.write("\n")
        loaded_bad = factory.load_spec(bad_path)
        check(bool(factory.question_problems(loaded_bad)),
              "a spec with open questions keeps them for G1")
        run = factory.Run(loaded_bad, bad_path, run_dir)
        check(run.gate_requirements() is False and
              run.gates[-1]["status"] == "fail" and
              "open question" in run.gates[-1]["reason"],
              "a spec with questions stops at G1 before any work")
    except factory.SpecError as error:
        check(False, "the generated spec passes factory.load_spec (%s)" % error)
    finally:
        for name in (spec_path, bad_path):
            try:
                os.remove(name)
            except OSError:
                pass
        shutil.rmtree(run_dir, ignore_errors=True)

    print("spec-builder: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: %s" % failure, file=sys.stderr)
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", help="the effect description as one string")
    source.add_argument("--file", help="read the description from a text file")
    parser.add_argument("--name", help="plug-in name (default: read 'called X' from the text)")
    parser.add_argument("--identifier", help="reverse-DNS identifier")
    parser.add_argument("--host", help="target host name")
    parser.add_argument("--pixel-formats",
                        help="pixel formats, e.g. 'float32 RGBA, four components'")
    parser.add_argument("--performance-budget",
                        help="performance budget, e.g. '16 ms' or '60 fps'")
    parser.add_argument("--spatial", choices=("yes", "no"),
                        help="whether the effect reads neighbouring or tiled pixels")
    parser.add_argument("--out", help="write the spec JSON here (must be inside the project)")
    parser.add_argument("--json", action="store_true", help="print the spec JSON to stdout")
    parser.add_argument("--selftest", action="store_true", help="run the builder self-test")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.text is not None:
        text = args.text
    elif args.file:
        try:
            with open(args.file, encoding="utf-8") as handle:
                text = handle.read()
        except OSError as error:
            print("spec-builder: cannot read %s: %s" % (args.file, error), file=sys.stderr)
            return 2
    else:
        parser.error("pass --text, --file or --selftest")

    spec, questions, assumptions = build_spec(
        text, args.name, args.identifier, args.host,
        pixel_formats=args.pixel_formats,
        performance_budget=args.performance_budget, spatial=args.spatial)
    spec["questions"] = questions
    spec["assumptions"] = assumptions
    if args.out:
        if not inside_root(args.out):
            print("spec-builder: output %s is outside the project root (AGENTS.md rule 7)"
                  % args.out, file=sys.stderr)
            return 2
        directory = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(directory, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(spec, handle, indent=2)
            handle.write("\n")
        record_path = os.path.splitext(args.out)[0] + ".decision.md"
        with open(record_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(decision_record(spec, questions))
        print("spec-builder: wrote %s and %s" % (args.out, record_path))
    if args.json or not args.out:
        print(json.dumps(spec, indent=2))
    if questions:
        print("spec-builder: %d open question(s) - the factory will stop at G1 until answered:"
              % len(questions), file=sys.stderr)
        for item in questions:
            print("  - %s: %s" % (item["field"], item["question"]), file=sys.stderr)
        return 1 if args.out else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
