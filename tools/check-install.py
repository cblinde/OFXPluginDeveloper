#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Prove the install, uninstall and did-it-load path, in seven steps.

`tools/ofx-install.py` is the diagnostic a user runs when a host shows nothing.
A diagnostic that always passes is worse than none, so this harness runs it
against a copy of a real built bundle and against states that must be refused:

  1. the tool still offers the `check` verb              (removing it fails here)
  2. install into an empty folder                        exits 0, writes the record
  3. check on that folder                                exits 0, names the plug-ins
  4. uninstall                                           exits 0, removes all of it
  5. check on the emptied folder                         exits 1, says nothing installed
  6. check on a bundle whose module is not a library     exits 1, says NOT LOADED
  7. reinstall over an installed tree                    mirrors Contents/<arch>, keeps the
                                                        user's files in Contents/Resources

Step 1 is why deleting the diagnostic cannot pass silently: the harness reads the
tool's own help and fails when the verb it depends on is gone.

Usage:
    tools/check-install.py [--bundle PATH] [--tool PATH]

Exit status: 0 every step passed, 1 a step failed, 2 usage.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_BUNDLE = os.path.join(ROOT, "templates", "minimal-ofx", "build", "bundle",
                              "ReferenceGain.ofx.bundle")
DEFAULT_TOOL = os.path.join(ROOT, "tools", "ofx-install.py")


def run(tool, arguments):
    done = subprocess.run([sys.executable, tool, *arguments],
                          capture_output=True, text=True)
    return done.returncode, (done.stdout + done.stderr).strip()


def main(argv):
    parser = argparse.ArgumentParser(prog="check-install.py")
    parser.add_argument("--bundle", default=DEFAULT_BUNDLE)
    parser.add_argument("--tool", default=DEFAULT_TOOL)
    arguments = parser.parse_args(argv)

    checks = 0
    failures = []

    def step(name, condition, detail=""):
        nonlocal checks
        checks += 1
        if condition:
            print(f"  ok   {name}")
        else:
            print(f"  FAIL {name}: {detail}")
            failures.append(name)

    help_code, help_text = run(arguments.tool, ["--help"])
    # The verb has to be in the usage line, not in the prose: a description that
    # mentions "check" while the subparser is gone must not count as present.
    usage = re.search(r"\{[^}]*\}", help_text)
    offered = usage.group(0) if usage else ""
    for verb in ("install", "uninstall", "check"):
        step(f"the tool offers `{verb}`", help_code == 0 and re.search(
            r"\b%s\b" % verb, offered) is not None,
             f"exit {help_code}: usage {offered or '(none)'}")

    if not os.path.isdir(arguments.bundle):
        print(f"check-install: no built bundle at {arguments.bundle}; build "
              f"templates/minimal-ofx first", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as directory:
        folder = os.path.join(directory, "plugins")
        code, text = run(arguments.tool, ["install", arguments.bundle, "--into", folder])
        step("install copies the bundle and writes the record", code == 0 and os.path.isfile(
            os.path.join(folder, ".ofx-install.json")), f"exit {code}: {text}")

        code, text = run(arguments.tool, ["check", "--into", folder])
        step("check on the installed folder loads the module",
             code == 0 and "loaded " in text and "plug-in(s)" in text, f"exit {code}: {text}")

        code, text = run(arguments.tool, ["uninstall", "--into", folder])
        left = [name for name in os.listdir(folder) if name.endswith(".ofx.bundle")]
        step("uninstall removes the bundle and the record",
             code == 0 and not left and not os.path.exists(os.path.join(folder, ".ofx-install.json")),
             f"exit {code}: {text}; left {left}")

        code, text = run(arguments.tool, ["check", "--into", folder])
        step("check on the emptied folder says nothing is installed",
             code == 1 and "NOT LOADED" in text and "nothing installed" in text,
             f"exit {code}: {text}")

        broken = os.path.join(directory, "broken")
        code, text = run(arguments.tool, ["install", arguments.bundle, "--into", broken])
        if code == 0:
            for base, _dirs, names in os.walk(broken):
                for name in names:
                    if name.endswith(".ofx"):
                        with open(os.path.join(base, name), "wb") as handle:
                            handle.write(b"this file is not a shared library\n")
            code, text = run(arguments.tool, ["check", "--into", broken])
        step("check refuses a module that is not a library",
             code == 1 and "NOT LOADED" in text and "does not load" in text,
             f"exit {code}: {text}")

        # 8.7 of the third feedback pass: an upgrade mirrors the binary folder and
        # merges the data folder. A stale module must not survive, and a file the
        # user put in Contents/Resources must.
        upgrade = os.path.join(directory, "upgrade")
        code, text = run(arguments.tool, ["install", arguments.bundle, "--into", upgrade])
        installed = os.path.join(upgrade, os.path.basename(arguments.bundle))
        asset = os.path.join(installed, "Contents", "Resources", "user-notes.txt")
        modules = [os.path.join(base, name) for base, _dirs, names in os.walk(installed)
                   for name in names if name.endswith(".ofx")]
        wrote_asset = False
        if code == 0 and modules:
            os.makedirs(os.path.dirname(asset), exist_ok=True)
            with open(asset, "w", encoding="utf-8") as handle:
                handle.write("the user's own note\n")
            wrote_asset = True
            with open(modules[0], "wb") as handle:
                handle.write(b"a stale module the new bundle does not ship\n")
        code, text = run(arguments.tool, ["install", arguments.bundle, "--into", upgrade,
                                         "--force"])
        repaired = False
        if code == 0 and wrote_asset and os.path.exists(modules[0]):
            source_module = os.path.join(arguments.bundle,
                                         os.path.relpath(modules[0], installed))
            with open(modules[0], "rb") as handle:
                restored = handle.read()
            with open(source_module, "rb") as handle:
                original = handle.read()
            repaired = restored == original
        step("reinstall mirrors the binary folder and keeps the user's Resources files",
             code == 0 and repaired and os.path.isfile(asset) and "kept 1 file(s)" in text,
             f"exit {code}: module restored {repaired}, user file kept "
             f"{os.path.isfile(asset)}: {text}")

        code, text = run(arguments.tool, ["uninstall", "--into", upgrade])
        step("uninstall removes the recorded files and leaves a user asset in place",
             code == 0 and os.path.isfile(asset) and not os.path.exists(modules[0])
             and os.path.isdir(installed)
             and not os.path.exists(os.path.join(upgrade, ".ofx-install.json"))
             and "kept" in text,
             f"exit {code}: user file kept {os.path.isfile(asset)}: {text}")

    if failures:
        print(f"check-install: {checks} checks, {len(failures)} failed")
        return 1
    print(f"check-install: {checks} checks, 0 failed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
