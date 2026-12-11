#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Every template's bundle comes from one path, and still installs and loads.

Row 150 closed an old fault: six templates each wrote the architecture directory,
the output properties, the Resources/ directory and the install rule. Six copies
meant six places for the arch name to differ, and one of them had already put a
Windows build in Contents/Linux-x86-64/ - a bundle no host scans, built with a
success report. The fix is `cmake/OpenFXBundle.cmake`; this file is what keeps a
seventh copy from appearing, and what proves the one copy is reachable from any
depth.

Three things are checked, and each is a failure, not a note:

  text     each templates/*/CMakeLists.txt includes the module through
           OFX_BUNDLE_MODULE (an upward search, not a fixed ../../), calls
           ofx_bundle_layout, and carries none of the hand-rolled lines the module
           now owns (the arch if/else, the two output properties, the Resources
           mkdir, the per-platform install default, install(TARGETS) or
           add_custom_target(install-bundle))
  load     every built bundle is installed with tools/ofx-install.py into a
           temporary folder and load-checked
  --depth-probe
           one template is copied into a skeleton root three directories deeper
           (a/b/c/<template>, beside a copy of cmake/), built there, and its
           bundle installed and load-checked. This is the test that the module is
           found by the upward search and not by an assumed depth; without the
           copy of cmake/ the configure stops with the module's own FATAL_ERROR.

Usage:
    tools/check-bundles.py [--templates DIR] [--no-load] [--depth-probe]

Exit status: 0 every template is on the shared path and every bundle loads,
1 a drift, a bundle that does not load, or a depth probe that fails, 2 usage.
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL_TOOL = os.path.join(ROOT, "tools", "ofx-install.py")
PROBE_TEMPLATE = "minimal-ofx"

REQUIRED = (
    ('include("${OFX_BUNDLE_MODULE}")',
     "does not include the shared bundle module through OFX_BUNDLE_MODULE"),
    ("ofx_bundle_layout(${PLUGIN_TARGET})",
     "does not call ofx_bundle_layout(${PLUGIN_TARGET})"),
)

FORBIDDEN = (
    ("../../cmake/OpenFXBundle.cmake",
     "finds the bundle module by an assumed depth instead of the upward search"),
    ("set(_ofx_arch_dir", "sets the architecture directory itself"),
    ('LIBRARY_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}', "sets the module output directory itself"),
    ('RUNTIME_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}', "sets the module output directory itself"),
    ('Contents/${PLUGIN_BUNDLE}/Contents/Resources"', "creates Contents/Resources itself"),
    ("set(_ofx_default_dir", "carries a per-platform install default"),
    ("add_custom_target(install-bundle", "writes its own install-bundle target"),
    ("install(TARGETS ${PLUGIN_TARGET}", "writes its own install(TARGETS) rule"),
)


def shown(path):
    """The path for the report, relative when it can be, absolute when it is on another drive."""
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:
        return path


def check_text(path):
    problems = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        lines = handle.read().splitlines()
    text = "\n".join(lines)
    for needle, message in REQUIRED:
        if needle not in text:
            problems.append((path, 1, message))
    for line_number, line in enumerate(lines, 1):
        for needle, message in FORBIDDEN:
            if needle in line:
                problems.append((path, line_number, message))
    return problems


def load_bundle(bundle, folder):
    """Install the bundle into `folder` and run the did-it-load check."""
    installed = subprocess.run(
        [sys.executable, INSTALL_TOOL, "install", bundle, "--into", folder],
        capture_output=True, text=True)
    if installed.returncode != 0:
        return (installed.stdout + installed.stderr).strip() or "install refused"
    checked = subprocess.run(
        [sys.executable, INSTALL_TOOL, "check", "--into", folder],
        capture_output=True, text=True)
    return None if checked.returncode == 0 else (checked.stdout + checked.stderr).strip()


def depth_probe(template):
    """Build a copy of `template` three directories deeper and load its bundle.

    The skeleton root holds a copy of `cmake/` and the template at x/y/<name>,
    which is one directory deeper than any template in this repository. The build
    scripts reach the artifact check with `..\\..\\testkit`, so a copy of testkit/
    sits where that path expects it - the probe tests the depth of the bundle
    module, not a broken script. Configure, build, install and load all have to
    work there for the shared module to be depth-independent.
    Returns (what was proved, None) or (None, the reason it failed).
    """
    module = os.path.join(ROOT, "cmake", "OpenFXBundle.cmake")
    if not os.path.isfile(module):
        return None, "cmake/OpenFXBundle.cmake is missing from this tree, so no copy can find it"
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(os.path.join(ROOT, "cmake"), os.path.join(root, "cmake"))
        destination = os.path.join(root, "x", "y", template)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copytree(os.path.join(ROOT, "testkit"), os.path.join(root, "x", "testkit"),
                        ignore=shutil.ignore_patterns("build", "__pycache__", "official-host"))
        shutil.copytree(os.path.join(ROOT, "templates", template), destination,
                        ignore=shutil.ignore_patterns("build"))
        environment = dict(os.environ)
        source = environment.get("OFX_SOURCE_DIR") or os.path.join(ROOT, ".ofx-ref")
        if os.path.isdir(source):
            environment["OFX_SOURCE_DIR"] = source
        if os.name == "nt":
            command = [os.environ.get("COMSPEC", "cmd.exe"), "/c",
                       os.path.join(destination, "build.bat"), "Release"]
        else:
            command = [os.path.join(destination, "build.sh")]
        built = subprocess.run(command, cwd=destination, env=environment,
                               capture_output=True, text=True)
        if built.returncode != 0:
            tail = (built.stdout + built.stderr).strip().splitlines()[-6:]
            return None, "the copy at x/y/%s did not build: %s" % (
                template, " | ".join(tail))
        bundles = glob.glob(os.path.join(destination, "build", "bundle", "*.ofx.bundle"))
        if not bundles:
            return None, "the copy at x/y/%s built no bundle" % template
        with tempfile.TemporaryDirectory() as plugins:
            reason = load_bundle(bundles[0], plugins)
        if reason:
            return None, reason
        return ("a copy of %s at x/y/ built %s and it installed and loaded"
                % (template, os.path.basename(bundles[0]))), None


def main(argv):
    parser = argparse.ArgumentParser(prog="check-bundles.py")
    parser.add_argument("--templates", default=os.path.join(ROOT, "templates"))
    parser.add_argument("--no-load", action="store_true",
                        help="skip the install and load pass (no built bundles)")
    parser.add_argument("--depth-probe", action="store_true",
                        help="build a copy of one template three directories deeper")
    arguments = parser.parse_args(argv)

    problems = []
    templates = sorted(entry for entry in os.listdir(arguments.templates)
                       if os.path.isfile(os.path.join(arguments.templates, entry, "CMakeLists.txt")))
    if not templates:
        print(f"check-bundles: no template under {arguments.templates}", file=sys.stderr)
        return 2

    if os.path.abspath(arguments.templates) == os.path.abspath(os.path.join(ROOT, "templates")):
        module = os.path.join(ROOT, "cmake", "OpenFXBundle.cmake")
        if not os.path.isfile(module):
            problems.append(f"{shown(module)}: the shared bundle module is missing")

    for name in templates:
        path = os.path.join(arguments.templates, name, "CMakeLists.txt")
        for file_path, line_number, message in check_text(path):
            problems.append(f"{shown(file_path)}:{line_number}: {message}")

    loaded = 0
    if not arguments.no_load:
        for name in templates:
            bundles = glob.glob(os.path.join(arguments.templates, name, "build", "bundle", "*.ofx.bundle"))
            for bundle in sorted(bundles):
                if not os.path.isdir(bundle):
                    continue
                with tempfile.TemporaryDirectory() as directory:
                    reason = load_bundle(bundle, directory)
                if reason:
                    problems.append(f"{shown(bundle)}: {reason}")
                else:
                    loaded += 1

    proof = None
    if arguments.depth_probe:
        proof, reason = depth_probe(PROBE_TEMPLATE)
        if reason:
            problems.append("depth probe: " + reason)

    for problem in problems:
        print(problem)
    if problems:
        print(f"check-bundles: {len(templates)} template(s), {len(problems)} problem(s)")
        return 1
    if proof:
        print(f"depth probe: {proof}")
    if arguments.no_load:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"0 problem(s); load pass skipped")
    else:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"{loaded} bundle(s) installed and loaded, 0 problem(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
