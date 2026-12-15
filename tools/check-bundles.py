#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Every template's bundle comes from one path, and still installs and loads.

The shared module closed an old fault: six templates each wrote the architecture directory,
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
import concurrent.futures
import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL_TOOL = os.path.join(ROOT, "tools", "ofx-install.py")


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
        capture_output=True, text=True, errors="replace")
    if installed.returncode != 0:
        return ((installed.stdout or "") + (installed.stderr or "")).strip() or "install refused"
    checked = subprocess.run(
        [sys.executable, INSTALL_TOOL, "check", "--into", folder],
        capture_output=True, text=True, errors="replace")
    return None if checked.returncode == 0 else ((checked.stdout or "") + (checked.stderr or "")).strip()


def probe_one(root, template, environment):
    """Build the copy of `template` at x/y/<name> and load its bundle.

    Returns (name, bundle, None) on success, (name, None, reason) on a failure,
    (name, None, ("skip", reason)) when the template needs a toolchain this
    machine does not have - the same NOT RUN the suite reports, not a pass.
    """
    if template == "onnx-inference-ofx" and not environment.get("ONNXRUNTIME_ROOT"):
        return template, None, ("skip", "NOT RUN: ONNXRUNTIME_ROOT is unset")
    if (template == "minimal-vulkan-ofx"
            and environment.get("OFXPLUGIN_VULKAN", "ON") != "OFF"
            and not (environment.get("VULKAN_SDK") or environment.get("VULKAN_INCLUDE_DIR"))):
        # Same decision as run-tests.sh's plan_vulkan: without a Vulkan SDK the
        # suite reports NOT RUN instead of demanding a bundle the machine cannot
        # build. The Linux suites runner has no libvulkan-dev.
        return template, None, ("skip", "NOT RUN: no VULKAN_SDK or VULKAN_INCLUDE_DIR")
    destination = os.path.join(root, "x", "y", template)
    # The copy can be gone by the time the build starts. It happened on
    # 2026-12-14, in the third of three gate runs: CreateProcess answered
    # "NotADirectoryError: [WinError 267] The directory name is invalid" for the
    # working directory, raised a traceback inside the thread pool and took the
    # whole gate down instead of failing one line. The probe builds in the system
    # temp folder, and something there is allowed to remove a directory under it
    # (a temp cleanup, or a second gate run on the same machine). A gate reports
    # that; it does not crash on it.
    if not os.path.isdir(destination):
        return template, None, ("the copy at x/y/%s was gone before its build started - "
                                "the temp folder under the probe was removed" % template)
    if os.name == "nt":
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c",
                   os.path.join(destination, "build.bat"), "Release"]
    else:
        command = [os.path.join(destination, "build.sh")]
    # errors="replace": a compiler writing a Windows code page into stderr is not
    # a reason to crash the probe instead of reporting the build.
    try:
        built = subprocess.run(command, cwd=destination, env=environment,
                               capture_output=True, text=True, errors="replace", timeout=1800)
    except subprocess.TimeoutExpired:
        return template, None, "the copy at x/y/%s did not finish in 1800 s" % template
    except OSError as error:
        # Same fault, one line later: the launcher itself can fail when the folder
        # it was handed is removed while the probe runs.
        return template, None, ("the copy at x/y/%s could not be launched: %s"
                                % (template, error))
    output = (built.stdout or "") + (built.stderr or "")
    if built.returncode != 0:
        tail = output.strip().splitlines()[-6:]
        return template, None, "the copy at x/y/%s did not build: %s" % (
            template, " | ".join(tail))
    bundles = glob.glob(os.path.join(destination, "build", "bundle", "*.ofx.bundle"))
    if not bundles:
        return template, None, "the copy at x/y/%s built no bundle" % template
    with tempfile.TemporaryDirectory() as plugins:
        reason = load_bundle(bundles[0], plugins)
    if reason:
        return template, None, "the copy at x/y/%s built, but its bundle did not load: %s" % (
            template, reason)
    return template, os.path.basename(bundles[0]), None


def depth_probe(templates_dir, templates):
    """Build a copy of every template at a depth no template here has, and load it.

    One skeleton root serves all of them: a copy of `cmake/` at its root, a copy
    of `testkit/` where `..\\..\\testkit` expects it, and every template at
    x/y/<name> - deeper than templates/<name>, so the upward search is the only
    thing that can find the module. The builds run one at a time: they share the
    one `x/testkit` copy, and three parallel compiles of the artifact check raced
    on its temp files under load - `OfxGetPlugin is not exported` on a module that
    exports it, twice in three suite runs and never when the probe ran alone. The
    probe is what makes the text rule a first line and not the only line, so it
    has to be the same answer every time.

    `templates_dir` is where the copies come from: the real tree, or a mutated
    copy that `--templates` names, so a refusal can be measured the same way.

    Returns (proofs, skips, failures).
    """
    module = os.path.join(ROOT, "cmake", "OpenFXBundle.cmake")
    if not os.path.isfile(module):
        return [], [], ["cmake/OpenFXBundle.cmake is missing from this tree, so no copy can find it"]
    proofs, skips, failures = [], [], []
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(os.path.join(ROOT, "cmake"), os.path.join(root, "cmake"))
        shutil.copytree(os.path.join(ROOT, "testkit"), os.path.join(root, "x", "testkit"),
                        ignore=shutil.ignore_patterns("build", "build-*", "cmake-build-*",
                                                      "__pycache__", "official-host"))
        for template in templates:
            shutil.copytree(os.path.join(templates_dir, template),
                            os.path.join(root, "x", "y", template),
                            ignore=shutil.ignore_patterns("build", "build-*", "cmake-build-*"))
        environment = dict(os.environ)
        source = environment.get("OFX_SOURCE_DIR") or os.path.join(ROOT, ".ofx-ref")
        if os.path.isdir(source):
            environment["OFX_SOURCE_DIR"] = source
        workers = 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda name: probe_one(root, name, environment), templates))
    for name, bundle, reason in results:
        if isinstance(reason, tuple):
            skips.append("%s %s" % (name, reason[1]))
        elif reason:
            failures.append("depth probe: " + reason)
        else:
            proofs.append("%s -> %s" % (name, bundle))
    return proofs, skips, failures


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

    proofs, skips, probe_failures = [], [], []
    if arguments.depth_probe:
        proofs, skips, probe_failures = depth_probe(arguments.templates, templates)
        problems.extend(probe_failures)

    for problem in problems:
        print(problem)
    if problems:
        print(f"check-bundles: {len(templates)} template(s), {len(problems)} problem(s)")
        return 1
    if proofs:
        print(f"depth probe: {len(proofs)} template(s) built and loaded at x/y/: "
              + ", ".join(proofs))
    for skip in skips:
        print(f"depth probe: {skip}")
    if arguments.no_load:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"0 problem(s); load pass skipped")
    else:
        print(f"check-bundles: {len(templates)} template(s) on the shared bundle path, "
              f"{loaded} bundle(s) installed and loaded, 0 problem(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
