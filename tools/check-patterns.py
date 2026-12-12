#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Build and run the plug-in pattern checks in `testkit/patterns/`.

Six behaviours the third feedback pass found only in one project's notes are
stated in `references/debugging-and-symptoms.md` §9 and held to a check here: the
choice menu frozen after `describe`, a failed render that writes no parameter and
no pixel, a per-user write target whose folder is created first, a derived value
cached by the pointer that owns its source, a reader fuzzed with truncations and
random bytes, and an overlay drag clamped to the descriptor's range.

No OFX headers are needed, so this runs on a machine with no SDK checkout - the
rules are about the plug-in's own state and buffers, not the host. It prints the
binary's own lines and exits with its status.

Usage:
    tools/check-patterns.py [--build-dir DIR] [--keep]

Exit status: 0 every check passed, 1 a check failed, 2 the build failed.
"""

import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "testkit", "patterns")


def run(command, cwd):
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    return done.returncode, (done.stdout + done.stderr).strip()


def main(argv):
    parser = argparse.ArgumentParser(prog="check-patterns.py")
    parser.add_argument("--build-dir", default=os.path.join(ROOT, "build", "patterns"))
    parser.add_argument("--keep", action="store_true", help="keep the build directory")
    arguments = parser.parse_args(argv)

    build = os.path.abspath(arguments.build_dir)
    if not arguments.keep and os.path.isdir(build):
        shutil.rmtree(build)

    code, text = run(["cmake", "-S", SOURCE, "-B", build, "-DCMAKE_BUILD_TYPE=Release"], ROOT)
    if code != 0:
        print("check-patterns: configure failed", file=sys.stderr)
        print(text, file=sys.stderr)
        return 2
    code, text = run(["cmake", "--build", build, "--config", "Release"], ROOT)
    if code != 0:
        print("check-patterns: build failed", file=sys.stderr)
        print(text, file=sys.stderr)
        return 2

    # MSVC writes into a per-configuration subdirectory, single-config generators
    # do not; both are looked for rather than guessed from the generator name.
    candidates = [
        os.path.join(build, "Release", "patterns_test.exe"),
        os.path.join(build, "patterns_test.exe"),
        os.path.join(build, "patterns_test"),
        os.path.join(build, "Release", "patterns_test"),
    ]
    binary = next((path for path in candidates if os.path.isfile(path)), None)
    if binary is None:
        print("check-patterns: the build produced no patterns_test binary", file=sys.stderr)
        return 2

    code, text = run([binary], ROOT)
    print(text)
    if not arguments.keep:
        shutil.rmtree(build, ignore_errors=True)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
