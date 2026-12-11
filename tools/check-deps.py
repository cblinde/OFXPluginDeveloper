#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Refuse a dependency the allowlist does not carry.

    python3 tools/check-deps.py
    python3 tools/check-deps.py --root .
    python3 tools/check-deps.py --selftest

A factory fetches code: every template's `CMakeLists.txt` declares the OpenFX
checkout, and the inference template needs an ONNX Runtime package. The risk
that matters for an agent pipeline is not an old version but an invented name -
a name a later edit added, or a package id that only looks like the real one.
The allowlist `tools/dependency-allowlist.json` is the one place a name may come
from, so a name that reaches a build without a row there is refused here rather
than downloaded.

What this checks, against the allowlist:

- every `FetchContent_Declare(<name>` in `templates/*/CMakeLists.txt` is listed,
  with the repository or URL it fetches from;
- every declared source carries a pin: `GIT_TAG` or `URL_HASH SHA256=`;
- every package id in `tools/fetch-ort.ps1`'s hash table is listed, and its
  SHA-256 is a full 64 hex characters;
- every `Microsoft.*` default in `.github/actions/onnx-runtime/action.yml` is
  listed.

Exit status: 0 every name is allowed and pinned, 1 a name or a pin is wrong,
2 a usage error.

`versions.md` owns the pins themselves; this tool only refuses a name that has
no row, so a pin can change in one file without touching the list.
"""

import argparse
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWLIST = os.path.join("tools", "dependency-allowlist.json")
DECLARE = re.compile(r"FetchContent_Declare\(\s*([A-Za-z0-9_.\-]+)")
SOURCE = re.compile(r"(GIT_REPOSITORY|URL)\s+(\S+)")
TAG = re.compile(r"GIT_TAG\s+(\S+)")
HASH = re.compile(r"URL_HASH\s+(?:SHA256=)?([0-9a-fA-F]+)")
NUGET_PIN = re.compile(r'"([a-z0-9.\-]+)/([^"]+)"\s*=\s*"([0-9a-fA-F]+)"')
DEFAULT = re.compile(r'^\s+default:\s*"(Microsoft\.[^"]+)"', re.MULTILINE)


def load_allowlist(root):
    path = os.path.join(root, ALLOWLIST)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as error:
        raise SystemExit("check-deps: cannot read %s: %s" % (path, error))
    except ValueError as error:
        raise SystemExit("check-deps: %s is not JSON: %s" % (path, error))
    fetch = data.get("fetchcontent") or {}
    nuget = data.get("nuget") or {}
    return {name.lower(): [url.lower() for url in (entry or {}).get("urls") or []]
            for name, entry in fetch.items()}, \
           [name.lower() for name in nuget.get("packages") or []]


def declarations(text):
    """Every `FetchContent_Declare` name with the body up to its closing `)`."""
    found = []
    for match in DECLARE.finditer(text):
        tail = text[match.end():]
        end = tail.find(")")
        found.append((match.group(1), tail[:end] if end >= 0 else tail))
    return found


def check_templates(root, allowed, report):
    directory = os.path.join(root, "templates")
    if not os.path.isdir(directory):
        return
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name, "CMakeLists.txt")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        for declared, body in declarations(text):
            where = "templates/%s/CMakeLists.txt" % name
            if declared.lower() not in allowed:
                report.append("%s: %s is not on the allowlist" % (where, declared))
                continue
            source = SOURCE.search(body)
            if not source:
                report.append("%s: %s declares no repository or URL" % (where, declared))
                continue
            url = source.group(2).strip().lower().rstrip("/")
            if url not in [entry.rstrip("/") for entry in allowed[declared.lower()]]:
                report.append("%s: %s fetches %s, which is not the allowed source"
                              % (where, declared, source.group(2)))
            if not TAG.search(body) and not HASH.search(body):
                report.append("%s: %s carries no GIT_TAG and no URL_HASH" % (where, declared))


def check_runtime(root, packages, report):
    script = os.path.join(root, "tools", "fetch-ort.ps1")
    if os.path.isfile(script):
        with open(script, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        pins = NUGET_PIN.findall(text)
        for package, version, digest in pins:
            if package.lower() not in packages:
                report.append("tools/fetch-ort.ps1: %s is not on the allowlist" % package)
            if len(digest) != 64:
                report.append("tools/fetch-ort.ps1: %s %s has a %d-character hash, not "
                              "SHA-256" % (package, version, len(digest)))
        if not pins:
            report.append("tools/fetch-ort.ps1: no NuGet package carries a SHA-256 pin")
    action = os.path.join(root, ".github", "actions", "onnx-runtime", "action.yml")
    if os.path.isfile(action):
        with open(action, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        for package in DEFAULT.findall(text):
            if package.lower() not in packages:
                report.append(".github/actions/onnx-runtime/action.yml: %s is not on "
                              "the allowlist" % package)


def check(root, report):
    allowed, packages = load_allowlist(root)
    if not allowed:
        report.append("%s lists no FetchContent name" % ALLOWLIST)
    if not packages:
        report.append("%s lists no NuGet package" % ALLOWLIST)
    check_templates(root, allowed, report)
    check_runtime(root, packages, report)
    return report


# ---- self-test ------------------------------------------------------------
def selftest():
    checks = []

    def build(directory, template, nuget):
        os.makedirs(os.path.join(directory, "templates", "demo"), exist_ok=True)
        os.makedirs(os.path.join(directory, "tools"), exist_ok=True)
        os.makedirs(os.path.join(directory, ".github", "actions", "onnx-runtime"),
                    exist_ok=True)
        with open(os.path.join(directory, ALLOWLIST), "w", encoding="utf-8") as handle:
            json.dump({"fetchcontent": {"openfx": {
                "urls": ["https://github.com/AcademySoftwareFoundation/openfx.git"]}},
                "nuget": {"packages": ["microsoft.ml.onnxruntime"]}}, handle)
        with open(os.path.join(directory, "templates", "demo", "CMakeLists.txt"), "w",
                  encoding="utf-8") as handle:
            handle.write(template)
        with open(os.path.join(directory, "tools", "fetch-ort.ps1"), "w",
                  encoding="utf-8") as handle:
            handle.write(nuget)
        with open(os.path.join(directory, ".github", "actions", "onnx-runtime",
                               "action.yml"), "w", encoding="utf-8") as handle:
            handle.write('inputs:\n  package:\n    default: "Microsoft.ML.OnnxRuntime"\n')

    good_template = ("if(NOT OFX_SOURCE_DIR)\n  FetchContent_Declare(openfx\n"
                     "    GIT_REPOSITORY https://github.com/AcademySoftwareFoundation/openfx.git\n"
                     "    GIT_TAG        OFX_Release_1.5.1)\nendif()\n")
    good_nuget = ('$Hashes = @{\n  "microsoft.ml.onnxruntime/1.32.0" = "%s"\n}\n'
                  % ("a" * 64))

    def run(text_template, text_nuget):
        directory = tempfile.mkdtemp(prefix="check-deps-")
        try:
            build(directory, text_template, text_nuget)
            return check(directory, [])
        finally:
            import shutil
            shutil.rmtree(directory, ignore_errors=True)

    checks.append((run(good_template, good_nuget), [], "the allowlisted tree passes"))
    checks.append((run(good_template.replace("openfx", "openfxx"), good_nuget)[0],
                   "templates/demo/CMakeLists.txt: openfxx is not on the allowlist",
                   "a name that is not on the list is refused"))
    checks.append((run(good_template.replace("AcademySoftwareFoundation/openfx",
                                             "attacker/openfx"), good_nuget)[0],
                   "templates/demo/CMakeLists.txt: openfx fetches "
                   "https://github.com/attacker/openfx.git, which is not the allowed source",
                   "an allowed name from another repository is refused"))
    checks.append((run(good_template.replace("GIT_TAG        OFX_Release_1.5.1", ""),
                       good_nuget)[0],
                   "templates/demo/CMakeLists.txt: openfx carries no GIT_TAG and no URL_HASH",
                   "an unpinned declaration is refused"))
    checks.append((run(good_template, good_nuget.replace("microsoft.ml.onnxruntime",
                                                         "microsoft.ml.onnxruntme"))[0],
                   "tools/fetch-ort.ps1: microsoft.ml.onnxruntme is not on the allowlist",
                   "an invented NuGet id is refused"))
    checks.append((run(good_template, good_nuget.replace("a" * 64, "abc"))[0],
                   "tools/fetch-ort.ps1: microsoft.ml.onnxruntime 1.32.0 has a "
                   "3-character hash, not SHA-256",
                   "a short hash is not a pin"))

    failed = [why for got, want, why in checks
              if (got != want if isinstance(want, list) else (want not in got))]
    for got, want, why in checks:
        ok = (got == want) if isinstance(want, list) else (want in got)
        print("  %s %s" % ("ok  " if ok else "FAIL", why))
        if not ok:
            print("        got: %s" % (got,))
    print("check-deps: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=ROOT, help="the tree to read")
    parser.add_argument("--selftest", action="store_true", help="test the checks")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    found = check(os.path.abspath(args.root), [])
    for problem in found:
        print("check-deps: %s" % problem)
    print("check-deps: %d problem(s)" % len(found))
    return 0 if not found else 1


if __name__ == "__main__":
    sys.exit(main())
