#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Create, check and self-test the release manifest of one .ofx.bundle.

A bundle that loads is not a bundle that may ship. This tool answers the second
question with the tree a release would hand over: every file's path, size and
SHA-256, and the third-party licence row each file answers to in
THIRD_PARTY_NOTICES.md. It says nothing about whether the plug-in works - the
suites do that - and nothing about whether the host will load it, which only a
host run can say.

Why a file at all, when the bundles are uploaded by CI anyway: an artifact that
arrives without a list cannot be checked by the person downloading it, and a
component that goes missing between two builds is invisible in a log that only
reports success. The manifest is what a release verification starts from: `verify`
recomputes every hash and names a file that is present but unlisted, listed but
absent, or changed since the manifest was written.

Licences are rules, not a hand-written table: an unexpected file is an error, so a
new runtime or a stray DLL cannot enter a release without a decision about it. The
rule's `notice` key has to appear in a row of THIRD_PARTY_NOTICES.md, which is
what makes the manifest's licence column a pointer into the ledger rather than a
second copy of it that can drift.

Usage:
    tools/bundle-manifest.py create  BUNDLE [--out FILE] [--sums FILE]
    tools/bundle-manifest.py verify  BUNDLE --manifest FILE
    tools/bundle-manifest.py --selftest

Exit status: 0 pass, 1 a file or licence the manifest refuses, 2 usage or I/O.
"""

import argparse
import fnmatch
import hashlib
import json
import os
import shutil
import sys
import tempfile

SCHEMA = 1

# Each rule: (glob over the bundle-relative POSIX path, licence, what it is,
# notice key that has to exist in THIRD_PARTY_NOTICES.md). Order matters: the
# first match wins. An unmatched file is an error, never "unknown".
RULES = (
    ("Contents/*/*.ofx", "BSD-3-Clause",
     "this repository's code, with the OpenFX SDK compiled in", "OpenFX SDK"),
    # The loader's own names, not a guess: Windows ships onnxruntime-ofx.dll,
    # Linux ships libonnxruntime.so.1, and the first CI run of this gate failed
    # on exactly that difference.
    ("Contents/*/*onnxruntime*.dll", "MIT",
     "ONNX Runtime, shipped beside the module", "ONNX Runtime"),
    ("Contents/*/*onnxruntime*.so*", "MIT",
     "ONNX Runtime, shipped beside the module", "ONNX Runtime"),
    ("Contents/*/*onnxruntime*.dylib", "MIT",
     "ONNX Runtime, shipped beside the module", "ONNX Runtime"),
    ("Contents/Resources/ONNXRuntime-LICENSE", "licence text",
     "ONNX Runtime's own licence, shipped with the runtime", "ONNX Runtime"),
)
# Globs are compared against a POSIX path, so the Windows tree a CI job builds
# produces the same manifest as the Linux one.


def posix_rel(path):
    return path.replace(os.sep, "/")


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def walk_bundle(bundle):
    """Relative POSIX paths of every file under the bundle, sorted."""
    found = []
    for directory, _dirs, names in os.walk(bundle):
        for name in names:
            full = os.path.join(directory, name)
            found.append(posix_rel(os.path.relpath(full, bundle)))
    return sorted(found)


def rule_for(rel):
    for pattern, licence, what, notice in RULES:
        if fnmatch.fnmatchcase(rel, pattern):
            return licence, what, notice
    return None


def notice_rows(notices_path):
    """The dependency names of THIRD_PARTY_NOTICES.md's first column."""
    if not os.path.exists(notices_path):
        raise SystemExit("bundle-manifest: error: no %s to read the licence "
                         "ledger from" % notices_path)
    names = []
    with open(notices_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line.startswith("|") or set(line) <= set("|-: "):
                continue
            first = line.strip("|").split("|")[0]
            name = first.replace("*", "").strip()
            if name and name.lower() != "dependency":
                names.append(name)
    return names


def build_manifest(bundle, notices_path):
    if not os.path.isdir(bundle):
        raise SystemExit("bundle-manifest: error: %s is not a directory" % bundle)
    rows = notice_rows(notices_path)
    files, problems = [], []
    for rel in walk_bundle(bundle):
        rule = rule_for(rel)
        if rule is None:
            problems.append("%s: no licence rule, so its licence is a question "
                            "nobody answered" % rel)
            continue
        licence, what, notice = rule
        if not any(notice.lower() in row.lower() for row in rows):
            problems.append("%s: needs the '%s' row in the licence ledger, which "
                            "is not there" % (rel, notice))
            continue
        full = os.path.join(bundle, rel.replace("/", os.sep))
        files.append({
            "path": rel,
            "size": os.path.getsize(full),
            "sha256": sha256_of(full),
            "licence": licence,
            "what": what,
            "notice": notice,
        })
    if problems:
        for problem in problems:
            print("bundle-manifest: error: %s" % problem, file=sys.stderr)
        raise SystemExit(1)
    if not files:
        raise SystemExit("bundle-manifest: error: %s holds no files, which is not "
                         "a bundle a host could load" % bundle)
    return {
        "schema": SCHEMA,
        "bundle": os.path.basename(os.path.normpath(bundle)),
        "generated_by": "tools/bundle-manifest.py",
        "files": files,
        "totals": {"files": len(files), "bytes": sum(f["size"] for f in files)},
    }


def write_manifest(manifest, out_path):
    directory = os.path.dirname(out_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print("bundle-manifest: %s: %d file(s), %d byte(s) -> %s"
          % (manifest["bundle"], manifest["totals"]["files"],
             manifest["totals"]["bytes"], out_path))


def write_sums(manifest, sums_path):
    directory = os.path.dirname(sums_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(sums_path, "w", encoding="utf-8", newline="\n") as handle:
        for entry in manifest["files"]:
            handle.write("%s  %s\n" % (entry["sha256"], entry["path"]))
    print("bundle-manifest: checksums for %d file(s) -> %s"
          % (len(manifest["files"]), sums_path))


def verify(bundle, manifest_path):
    try:
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as error:
        raise SystemExit("bundle-manifest: error: cannot read %s: %s"
                         % (manifest_path, error))
    if manifest.get("schema") != SCHEMA:
        raise SystemExit("bundle-manifest: error: %s is schema %r, this tool "
                         "writes %d" % (manifest_path, manifest.get("schema"), SCHEMA))
    if manifest.get("bundle") != os.path.basename(os.path.normpath(bundle)):
        raise SystemExit("bundle-manifest: error: %s describes %r, not %r"
                         % (manifest_path, manifest.get("bundle"),
                            os.path.basename(os.path.normpath(bundle))))
    listed = {entry["path"]: entry for entry in manifest.get("files", [])}
    problems = []
    present = walk_bundle(bundle)
    for rel in present:
        entry = listed.pop(rel, None)
        if entry is None:
            problems.append("%s: present but not in the manifest" % rel)
            continue
        full = os.path.join(bundle, rel.replace("/", os.sep))
        if os.path.getsize(full) != entry.get("size"):
            problems.append("%s: %d byte(s) here, %r in the manifest"
                            % (rel, os.path.getsize(full), entry.get("size")))
            continue
        if sha256_of(full) != entry.get("sha256"):
            problems.append("%s: content differs from the manifest" % rel)
        for field in ("licence", "notice"):
            if not entry.get(field):
                problems.append("%s: the manifest has no '%s' for it"
                                % (rel, field))
    for rel in sorted(listed):
        problems.append("%s: in the manifest but not in the bundle" % rel)
    if problems:
        for problem in problems:
            print("bundle-manifest: error: %s" % problem, file=sys.stderr)
        raise SystemExit(1)
    print("bundle-manifest: %s: %d file(s) match the manifest"
          % (manifest["bundle"], len(manifest.get("files", []))))


# --------------------------------------------------------------------------
# Self-test: the verifier is shown rejecting each defect it exists to catch.
# --------------------------------------------------------------------------
def selftest():
    root = tempfile.mkdtemp(prefix="bundle-manifest-")
    cases, failed = 0, 0

    def case(name, expected_exit, run):
        nonlocal cases, failed
        cases += 1
        try:
            got = run()
        except SystemExit as exit_code:
            got = exit_code.code if isinstance(exit_code.code, int) else 2
        if got != expected_exit:
            failed += 1
            print("  FAIL %s: expected exit %d, got %r"
                  % (name, expected_exit, got), file=sys.stderr)

    try:
        notices = os.path.join(root, "THIRD_PARTY_NOTICES.md")
        with open(notices, "w", encoding="utf-8") as handle:
            handle.write("| Dependency | Licence |\n|---|---|\n")
            handle.write("| **OpenFX SDK** 1.5.1 | BSD-3-Clause |\n")
            handle.write("| **ONNX Runtime** 1.32.0 | MIT |\n")
        bundle = os.path.join(root, "FakeGain.ofx.bundle")
        for rel, body in (("Contents/Win64/FakeGain.ofx", b"module"),
                          ("Contents/Win64/onnxruntime-ofx.dll", b"runtime"),
                          ("Contents/Linux-x86-64/libonnxruntime.so.1", b"runtime"),
                          ("Contents/Resources/ONNXRuntime-LICENSE", b"MIT")):
            full = os.path.join(bundle, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as handle:
                handle.write(body)
        manifest_path = os.path.join(root, "manifest.json")

        def create():
            write_manifest(build_manifest(bundle, notices), manifest_path)
            return 0

        case("create", 0, create)
        case("verify a good bundle", 0, lambda: verify(bundle, manifest_path) or 0)

        def linux_runtime_is_labelled():
            with open(manifest_path, encoding="utf-8") as handle:
                manifest = json.load(handle)
            entries = {e["path"]: e for e in manifest["files"]}
            entry = entries.get("Contents/Linux-x86-64/libonnxruntime.so.1")
            if not entry:
                print("  siblings: %s" % sorted(entries), file=sys.stderr)
                return 1
            return 0 if entry["licence"] == "MIT" and entry["notice"] == "ONNX Runtime" else 1
        case("the Linux runtime's own name is labelled", 0, linux_runtime_is_labelled)

        extra = os.path.join(bundle, "Contents", "Win64", "helper.dll")
        with open(extra, "wb") as handle:
            handle.write(b"unlisted")

        def verify_extra():
            verify(bundle, manifest_path)
            return 0
        case("verify rejects an unlisted file", 1, verify_extra)
        os.remove(extra)

        module = os.path.join(bundle, "Contents", "Win64", "FakeGain.ofx")
        with open(module, "ab") as handle:
            handle.write(b"!")

        def verify_changed():
            verify(bundle, manifest_path)
            return 0
        case("verify rejects changed content", 1, verify_changed)

        os.remove(os.path.join(bundle, "Contents", "Resources",
                               "ONNXRuntime-LICENSE"))

        def verify_missing():
            verify(bundle, manifest_path)
            return 0
        case("verify rejects a missing file", 1, verify_missing)

        def create_unknown():
            os.makedirs(os.path.join(bundle, "Contents", "Resources"), exist_ok=True)
            with open(os.path.join(bundle, "Contents", "Resources", "weights.bin"),
                      "wb") as handle:
                handle.write(b"weights")
            try:
                build_manifest(bundle, notices)
            finally:
                os.remove(os.path.join(bundle, "Contents", "Resources", "weights.bin"))
            return 0
        case("create refuses a file with no licence rule", 1, create_unknown)

        def create_no_notice():
            short = os.path.join(root, "short-notices.md")
            with open(short, "w", encoding="utf-8") as handle:
                handle.write("| **OpenFX SDK** 1.5.1 | BSD-3-Clause |\n")
            with open(os.path.join(bundle, "Contents", "Resources",
                                   "ONNXRuntime-LICENSE"), "wb") as handle:
                handle.write(b"MIT")
            try:
                build_manifest(bundle, short)
            except SystemExit:
                raise
            finally:
                # keep the bundle usable for the last case
                pass
            return 0
        case("create needs the ledger row for a shipped runtime", 1, create_no_notice)

        def verify_blank_licence():
            with open(manifest_path, encoding="utf-8") as handle:
                broken = json.load(handle)
            broken["files"][0]["licence"] = ""
            blank = os.path.join(root, "blank-manifest.json")
            with open(blank, "w", encoding="utf-8") as handle:
                json.dump(broken, handle)
            verify(bundle, blank)
            return 0
        case("verify rejects a manifest with no licence", 1, verify_blank_licence)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("bundle-manifest: selftest, %d case(s), %d failed" % (cases, failed))
    return 0 if failed == 0 else 1


def main(argv):
    parser = argparse.ArgumentParser(
        prog="bundle-manifest.py",
        description="Create or verify a .ofx.bundle release manifest.")
    parser.add_argument("--selftest", action="store_true",
                        help="show the verifier rejecting each defect it exists to catch")
    parser.add_argument("command", nargs="?", choices=("create", "verify"))
    parser.add_argument("bundle", nargs="?")
    parser.add_argument("--out", help="where to write the manifest (create)")
    parser.add_argument("--sums", help="also write sha256sum-style lines here (create)")
    parser.add_argument("--manifest", help="the manifest to check against (verify)")
    parser.add_argument("--notices", default=None,
                        help="the licence ledger (default: THIRD_PARTY_NOTICES.md "
                             "in the repository root)")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    notices = args.notices or os.path.join(root, "THIRD_PARTY_NOTICES.md")

    if args.command == "create":
        if not args.bundle:
            parser.error("create needs a bundle directory")
        out = args.out or os.path.join(
            os.path.dirname(os.path.normpath(args.bundle)),
            os.path.basename(os.path.normpath(args.bundle)) + ".manifest.json")
        manifest = build_manifest(args.bundle, notices)
        write_manifest(manifest, out)
        if args.sums:
            write_sums(manifest, args.sums)
        return 0
    if args.command == "verify":
        if not args.bundle or not args.manifest:
            parser.error("verify needs a bundle directory and --manifest")
        verify(args.bundle, args.manifest)
        return 0
    parser.error("nothing to do: name create, verify or --selftest")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
