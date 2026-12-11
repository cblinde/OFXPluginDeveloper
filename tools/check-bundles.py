#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Every template's bundle comes from one path, and still installs and loads.

Row 150 closed an old fault: six templates each wrote the architecture directory,
the output properties, the Resources/ directory and the install rule. Six copies
meant six places for the arch name to differ, and one of them had already put a
Windows build in Contents/Linux-x86-64/ - a bundle no host scans, built with a
success report. The fix is `cmake/OpenFXBundle.cmake`; this file is what keeps a
seventh copy from appearing.

Two things are checked, and both are failures, not notes:

  text   each templates/*/CMakeLists.txt includes cmake/OpenFXBundle.cmake and
         calls ofx_bundle_layout, and carries none of the hand-rolled lines the
         module now owns (the arch if/else, the two output properties, the
         Resources mkdir, the per-platform install default, install(TARGETS) or
         add_custom_target(install-bundle))
  load   every built bundle is installed with tools/ofx-install.py into a
         temporary folder and load-checked: a bundle that stops loading fails
         here, not in a host a week later

Usage:
    tools/check-bundles.py [--templates DIR] [--no-load]

Exit status: 0 every template is on the shared path and every bundle loads,
1 a drift or a bundle that does not load, 2 usage.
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

REQUIRED = (
    ('include("${CMAKE_CURRENT_LIST_DIR}/../../cmake/OpenFXBundle.cmake")',
     "does not include cmake/OpenFXBundle.cmake"),
    ("ofx_bundle_layout(${PLUGIN_TARGET})",
     "does not call ofx_bundle_layout(${PLUGIN_TARGET})"),
)

FORBIDDEN = (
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


def main(argv):
    parser = argparse.ArgumentParser(prog="check-bundles.py")
    parser.add_argument("--templates", default=os.path.join(ROOT, "templates"))
    parser.add_argument("--no-load", action="store_true",
                        help="skip the install and load pass (no built bundles)")
    arguments = parser.parse_args(argv)

    problems = []
    templates = sorted(entry for entry in os.listdir(arguments.templates)
                       if os.path.isfile(os.path.join(arguments.templates, entry, "CMakeLists.txt")))
    if not templates:
        print(f"check-bundles: no template under {arguments.templates}", file=sys.stderr)
        return 2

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

    for problem in problems:
        print(problem)
    if problems:
        print(f"check-bundles: {len(templates)} template(s), {len(problems)} problem(s)")
        return 1
    if arguments.no_load:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"0 problem(s); load pass skipped")
    else:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"{loaded} bundle(s) installed and loaded, 0 problem(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
