#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Unpack the ONNX Runtime NuGet package into the layout ONNXRUNTIME_ROOT expects.

Why this is a file and not a here-document inside
`.github/actions/onnx-runtime/action.yml`: a `run: |` block scalar has its common
indentation stripped, so a `<<'PY'` terminator written in that block arrives
indented as well and bash never sees the end of the here-document. The action
failed on every job of every workflow with "here-document at line 10 delimited by
end-of-file (wanted `PY')" and the suites never started. A script in the tree is
also runnable without a runner, which is how the layout below is checked.

    tools/unpack-ort-nuget.py <package.nupkg> <root> <linux-x64|win-x64>
    tools/unpack-ort-nuget.py --selftest

Every `*.h` under a `*/native/include/` prefix goes to `<root>/include`, which
covers both the core package's `build/native/include` and the GPU package's
`buildTransitive/native/include`. Under `runtimes/<platform>/native/`, `*.dll`
goes to `<root>/bin` and `*.so`/`*.lib` to `<root>/lib`.

The package's SHA-256 is checked against `PINS` below before anything is
unpacked. This is the only fetch path CI uses, and until 2026-12-14 it verified
nothing: `curl` wrote whatever nuget.org served straight into this script, while
`tools/fetch-ort.ps1` refused any version without a pinned hash. The package id
and version are read from the package's own `.nuspec`, so a package renamed, or a
version bumped in the action without a pin here, is refused by name instead of
built. `tools/check-deps.py` refuses a pin whose name is not on the dependency
allowlist and a pin that disagrees with `tools/fetch-ort.ps1`'s.

Exit 2 on a wrong argument count, an unpinned package, or a package whose
version cannot be read; 1 when the archive cannot be read, holds no header, or
does not match its pin - so the action fails on the line that is wrong instead
of on a later `test -f`.
"""

import hashlib
import io
import os
import re
import sys
import zipfile

USAGE = "usage: unpack-ort-nuget.py <package.nupkg> <root> <platform>"

# Pinned packages. Key: (package id, version), lower case. The hash is of the
# .nupkg exactly as nuget.org serves it, computed from the downloaded file.
# `tools/fetch-ort.ps1` pins the same GPU package for the developer path;
# check-deps.py refuses the two files disagreeing. Add a row only after
# downloading the package and checking what it contains.
PINS = {
    ("microsoft.ml.onnxruntime", "1.32.0"):
        "a9150bc2992cbbb6722070da9910e1ffa989a8bfc67bdd5bb8e745ca755641db",
    ("microsoft.ml.onnxruntime.gpu.windows", "1.32.0"):
        "485c1af4e5719d7336c2f1cdf6d3342a3fcec88d3bad9621e33a283fff77c4c7",
}

NUSPEC = re.compile(r"<id>\s*([^<\s]+)\s*</id>\s*<version>\s*([^<\s]+)\s*</version>",
                    re.IGNORECASE)
ID = re.compile(r"<id>\s*([^<\s]+)\s*</id>", re.IGNORECASE)
VERSION = re.compile(r"<version>\s*([^<\s]+)\s*</version>", re.IGNORECASE)


def digest(path):
    """SHA-256 of a file, read in chunks: these packages are hundreds of MB."""
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            sha.update(chunk)
    return sha.hexdigest().lower()


def identity(package):
    """The package id and version from the .nuspec inside the archive."""
    names = [name for name in package.namelist() if name.lower().endswith(".nuspec")]
    if not names:
        return None, None
    text = package.read(sorted(names)[0]).decode("utf-8", "replace")
    found = NUSPEC.search(text)
    if found:
        return found.group(1).lower(), found.group(2)
    name = ID.search(text)
    version = VERSION.search(text)
    return (name.group(1).lower() if name else None,
            version.group(1) if version else None)


def verify(package_path, package, pins=None):
    """Return (status, message): 0 checked, 1 wrong, 2 unpinned or unreadable."""
    pins = PINS if pins is None else pins
    name, version = identity(package)
    if not name or not version:
        return 2, ("%s carries no readable .nuspec id/version, so its bytes "
                   "cannot be matched to a pin" % package_path)
    expected = pins.get((name, version))
    if not expected:
        known = ", ".join("%s/%s" % key for key in sorted(pins)) or "none"
        return 2, ("no pinned SHA-256 for %s/%s, so it is not unpacked "
                   "(pinned: %s)" % (name, version, known))
    actual = digest(package_path)
    if actual != expected:
        return 1, ("FAIL: %s is not the package this repository pins for %s/%s\n"
                   "  expected %s\n  actual   %s"
                   % (package_path, name, version, expected, actual))
    return 0, "onnxruntime %s: sha256 ok" % version


def unpack(package_path, root, platform, pins=None):
    native = "runtimes/%s/native/" % platform
    try:
        package = zipfile.ZipFile(package_path)
    except (OSError, zipfile.BadZipFile) as error:
        print("unpack-ort-nuget: cannot read %s: %s" % (package_path, error),
              file=sys.stderr)
        return 1
    with package:
        status, message = verify(package_path, package, pins)
        if status != 0:
            print("unpack-ort-nuget: %s" % message, file=sys.stderr)
            return status
        for sub in ("include", "lib", "bin"):
            os.makedirs(os.path.join(root, sub), exist_ok=True)
        headers = 0
        libraries = 0
        for name in package.namelist():
            if "/native/include/" in name and name.endswith(".h"):
                target = os.path.join(root, "include", os.path.basename(name))
                headers += 1
            elif name.startswith(native) and name.endswith(".dll"):
                target = os.path.join(root, "bin", os.path.basename(name))
                libraries += 1
            elif name.startswith(native) and name.endswith((".lib", ".so")):
                target = os.path.join(root, "lib", os.path.basename(name))
                libraries += 1
            else:
                continue
            with package.open(name) as source, open(target, "wb") as destination:
                while True:
                    chunk = source.read(1 << 20)
                    if not chunk:
                        break
                    destination.write(chunk)
    if headers == 0:
        print("unpack-ort-nuget: %s holds no header under */native/include/"
              % package_path, file=sys.stderr)
        return 1
    print("unpack-ort-nuget: %s; %d header(s) and %d librar(y/ies) from %s"
          % (message, headers, libraries, package_path))
    return 0


# ---- self-test ------------------------------------------------------------
def selftest():
    """The pin is shown refusing a wrong package before it is credited."""
    import tempfile

    checks = []

    def make(directory, name="demo.runtime", version="1.0.0"):
        path = os.path.join(directory, "package.nupkg")
        with zipfile.ZipFile(path, "w") as package:
            package.writestr("%s.nuspec" % name,
                             "<package><metadata><id>%s</id><version>%s</version>"
                             "</metadata></package>" % (name, version))
            package.writestr("build/native/include/onnxruntime_cxx_api.h", "// h\n")
            package.writestr("runtimes/linux-x64/native/libonnxruntime.so", "so")
        return path

    directory = tempfile.mkdtemp(prefix="unpack-ort-")
    try:
        good = make(directory)
        right = {("demo.runtime", "1.0.0"): digest(good)}
        wrong = {("demo.runtime", "1.0.0"): "0" * 64}

        root = os.path.join(directory, "root")
        status = unpack(good, root, "linux-x64", pins=right)
        checks.append((status, 0, "a pinned package unpacks"))
        checks.append((os.path.isfile(os.path.join(root, "include",
                                                   "onnxruntime_cxx_api.h")), True,
                       "the header landed in include/"))

        status = unpack(good, os.path.join(directory, "r1"), "linux-x64", pins=wrong)
        checks.append((status, 1, "a package that does not match its pin is refused"))
        checks.append((os.path.isdir(os.path.join(directory, "r1", "include")), False,
                       "nothing was written for a refused package"))

        status = unpack(good, os.path.join(directory, "r2"), "linux-x64", pins={})
        checks.append((status, 2, "a package with no pin at all is refused"))

        renamed = make(directory, name="demo.runtime", version="2.0.0")
        status = unpack(renamed, os.path.join(directory, "r3"), "linux-x64",
                        pins=right)
        checks.append((status, 2, "a version with no pin of its own is refused"))
    finally:
        import shutil
        shutil.rmtree(directory, ignore_errors=True)

    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
        if got != want:
            print("        got %r, wanted %r" % (got, want))
    print("unpack-ort-nuget: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv):
    if len(argv) == 2 and argv[1] == "--selftest":
        return selftest()
    if len(argv) != 4:
        print(USAGE, file=sys.stderr)
        return 2
    return unpack(argv[1], argv[2], argv[3])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
