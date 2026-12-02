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

Every `*.h` under a `*/native/include/` prefix goes to `<root>/include`, which
covers both the core package's `build/native/include` and the GPU package's
`buildTransitive/native/include`. Under `runtimes/<platform>/native/`, `*.dll`
goes to `<root>/bin` and `*.so`/`*.lib` to `<root>/lib`. Exit 2 on a wrong
argument count, 1 when the archive cannot be read or holds no header - so the
action fails on the line that is wrong instead of on a later `test -f`.
"""

import os
import sys
import zipfile

USAGE = "usage: unpack-ort-nuget.py <package.nupkg> <root> <platform>"


def unpack(package_path, root, platform):
    native = "runtimes/%s/native/" % platform
    for sub in ("include", "lib", "bin"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    headers = 0
    libraries = 0
    try:
        package = zipfile.ZipFile(package_path)
    except (OSError, zipfile.BadZipFile) as error:
        print("unpack-ort-nuget: cannot read %s: %s" % (package_path, error),
              file=sys.stderr)
        return 1
    with package:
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
    print("unpack-ort-nuget: %d header(s) and %d librar(y/ies) from %s"
          % (headers, libraries, package_path))
    return 0


def main(argv):
    if len(argv) != 4:
        print(USAGE, file=sys.stderr)
        return 2
    return unpack(argv[1], argv[2], argv[3])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
