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
