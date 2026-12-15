#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Install, uninstall and load-check one .ofx.bundle in a host's plugin folder.

A bundle that built is not a bundle a host finds. Two things get in the way, and
neither shows up in a build log: the folder a host scans is not the build folder,
and a host that fails to load a plug-in writes nothing a user reads - Resolve
skips a plug-in whose last load crashed or hung at the next start, and Nuke loads
every bundle in its default folder whether or not it was built for Nuke. Silence
is the failure mode.

So this tool has three verbs and no fourth:

    install    copy a .ofx.bundle into a plugin folder and record exactly what it
               copied, so the copy can be taken back out without a guess
    uninstall  remove what the record lists, and say so when there is no record
    check      read the folder the way a host does: find each .ofx.bundle, check
               the layout a host needs, then dlopen the module and call
               OfxGetNumberOfPlugins and OfxGetPlugin - the two entry points
               every host calls first - and report the identifiers it got back

`check` is the "did it load?" diagnostic: exit 0 and the plug-in names, or exit 1
and the line that says what a host would say nothing about.

Usage:
    tools/ofx-install.py install   BUNDLE --into DIR [--force]
    tools/ofx-install.py uninstall --into DIR
    tools/ofx-install.py check     --into DIR

Exit status: 0 pass, 1 not installed or not loaded, 2 usage or I/O.
"""

import argparse
import ctypes
import json
import os
import shutil
import sys

RECORD = ".ofx-install.json"
RESOURCES = os.path.join("Contents", "Resources")
ARCHS = ("Win64", "Win-arm64ec", "Linux-x86-64", "Linux-aarch64", "MacOS")


class Refused(Exception):
    """A refusal the caller must print, not a traceback."""


def relative_files(directory):
    """Every file under `directory`, as POSIX paths, deepest last."""
    found = []
    for base, _dirs, names in os.walk(directory):
        for name in names:
            path = os.path.join(base, name)
            found.append(os.path.relpath(path, directory).replace("\\", "/"))
    return sorted(found)


def layout_problem(bundle):
    """What a host needs and the tree may not have, or None when the layout is sound.

    The rule is the one in packaging-and-install.md section 2: the module sits in
    Contents/<arch>/, the file ends in .ofx, and its stem equals the bundle's.
    """
    if not os.path.isdir(bundle):
        return f"{bundle} is not a directory"
    if not bundle.endswith(".ofx.bundle"):
        return f"{bundle} does not end in .ofx.bundle"
    stem = os.path.basename(bundle)[: -len(".ofx.bundle")]
    contents = os.path.join(bundle, "Contents")
    if not os.path.isdir(contents):
        return "there is no Contents/ directory"
    modules = []
    for arch in sorted(os.listdir(contents)):
        directory = os.path.join(contents, arch)
        if arch == "Resources" or not os.path.isdir(directory):
            continue
        if arch not in ARCHS:
            return f"Contents/{arch}/ is not one of the architecture names a host scans"
        for name in sorted(os.listdir(directory)):
            if name.endswith(".ofx"):
                modules.append((arch, name))
    if not modules:
        return "Contents/<arch>/ carries no .ofx module"
    for arch, name in modules:
        if name[: -len(".ofx")] != stem:
            return (f"Contents/{arch}/{name} has a different stem from the bundle "
                    f"({stem}); a host looks for {stem}.ofx")
    return None


class OfxPlugin(ctypes.Structure):
    """The first fields of OfxPlugin, as the SDK declares them (ofxCore.h).

    A host reads the identifier out of the struct OfxGetPlugin returns; the
    function pointers after these fields are what the host calls later, and no
    part of this check calls them. apiVersion sits between the two strings: the
    first attempt at this struct left it out and read a pointer out of an int,
    which is a segfault, not a wrong name.
    """

    _fields_ = [
        ("pluginApi", ctypes.c_char_p),
        ("apiVersion", ctypes.c_int),
        ("pluginIdentifier", ctypes.c_char_p),
        ("pluginVersionMajor", ctypes.c_uint),
        ("pluginVersionMinor", ctypes.c_uint),
        ("setHost", ctypes.c_void_p),
    ]


def plug_in_names(module):
    """Load the module and ask it what it carries; raise Refused with the reason.

    These are the host's first two calls: the count, then the struct for each
    index. A library that will not load, or hands back no struct, is what a host
    records as a failed load and then forgets.
    """
    loader = ctypes.WinDLL if os.name == "nt" else ctypes.CDLL
    try:
        library = loader(os.path.abspath(module))
    except OSError as error:
        raise Refused(f"does not load: {error}")
    try:
        count = library.OfxGetNumberOfPlugins
        count.restype = ctypes.c_int
        count.argtypes = []
        first = library.OfxGetPlugin
        first.restype = ctypes.POINTER(OfxPlugin)
        first.argtypes = [ctypes.c_int]
    except AttributeError as error:
        raise Refused(f"does not export the OFX entry points: {error}")
    number = count()
    if number <= 0:
        raise Refused(f"OfxGetNumberOfPlugins returned {number}")
    names = []
    for index in range(number):
        plugin = first(index)
        if not plugin:
            raise Refused(f"OfxGetPlugin({index}) returned null")
        identifier = plugin.contents.pluginIdentifier
        if not identifier:
            raise Refused(f"OfxGetPlugin({index}) carries no pluginIdentifier")
        names.append(identifier.decode("utf-8", "replace"))
    return names


def read_record(directory):
    path = os.path.join(directory, RECORD)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_record(directory, record):
    path = os.path.join(directory, RECORD)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")


def carry_user_resources(installed, staging):
    """Merge the data folder: copy across what the bundle does not ship, return the names.

    Only Contents/Resources is merged. Every other directory under Contents is a
    binary folder, and a file there that the new bundle does not ship is a stale
    module, not the user's property - it is left behind, which is what mirroring
    means and what an upgrade needs.
    """
    source_root = os.path.join(installed, RESOURCES)
    target_root = os.path.join(staging, RESOURCES)
    kept = []
    if not os.path.isdir(source_root):
        return kept
    for base, _dirs, names in os.walk(source_root):
        for name in names:
            path = os.path.join(base, name)
            relative = os.path.relpath(path, source_root)
            destination = os.path.join(target_root, relative)
            if os.path.exists(destination):
                continue
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.copy2(path, destination)
            kept.append(relative.replace(os.sep, "/"))
    return kept


def install(bundle, directory, force):
    problem = layout_problem(bundle)
    if problem:
        raise Refused(f"refusing to install: {problem}")
    name = os.path.basename(bundle)
    target = os.path.join(directory, name)
    if os.path.exists(target) and not force:
        raise Refused(f"{name} is already in {directory}; pass --force to replace it")
    os.makedirs(directory, exist_ok=True)
    staging = target + ".installing"
    if os.path.exists(staging):
        shutil.rmtree(staging)
    shutil.copytree(bundle, staging)
    shipped = relative_files(staging)
    kept = []
    if os.path.exists(target):
        # Mirror the binary folders, merge the data folder (packaging-and-install.md
        # §3): Contents/<arch> is exactly what the build produced, so a module the
        # new bundle no longer ships must not survive here, while Contents/Resources
        # also holds the user's own assets and those must not be deleted by an
        # upgrade. The staging tree is the mirror; this loop carries the user's
        # files across before the old tree goes.
        kept = carry_user_resources(target, staging)
        shutil.rmtree(target)
    os.replace(staging, target)
    record = read_record(directory) or {"schema": 1, "items": []}
    record["items"] = [item for item in record["items"] if item["bundle"] != name]
    record["items"].append({"bundle": name, "source": os.path.abspath(bundle),
                            "files": shipped})
    write_record(directory, record)
    print(f"installed {name} into {directory} ({len(relative_files(target))} file(s))")
    if kept:
        print(f"kept {len(kept)} file(s) in {RESOURCES} that the bundle does not ship: "
              + ", ".join(kept))
    return 0


def uninstall(directory):
    record = read_record(directory)
    if record is None:
        raise Refused(f"nothing installed: no {RECORD} in {directory}, so nothing here "
                      f"was put here by this tool and nothing is removed")
    items = []
    for item in record.get("items") or []:
        name = item.get("bundle") or ""
        files = item.get("files") or []
        if not name or os.path.basename(name) != name or not isinstance(files, list):
            raise Refused(f"{RECORD} has a malformed bundle entry; nothing is removed")
        for relative in files:
            parts = str(relative).replace("\\", "/").split("/")
            if not relative or os.path.isabs(str(relative)) or ".." in parts:
                raise Refused(f"{RECORD} lists '{relative}', which leaves the bundle; "
                              f"nothing is removed")
        items.append((name, files))
    removed = []
    for name, files in items:
        target = os.path.join(directory, name)
        if not os.path.isdir(target):
            continue
        files_removed = 0
        for relative in files:
            path = os.path.join(target, *str(relative).replace("\\", "/").split("/"))
            if os.path.isfile(path) or os.path.islink(path):
                os.remove(path)
                files_removed += 1
        for base, _dirs, _names in os.walk(target, topdown=False):
            try:
                os.rmdir(base)
            except OSError:
                pass
        if os.path.isdir(target):
            leftovers = [rel for rel in relative_files(target)]
            print(f"uninstalled {name} from {directory}, kept {len(leftovers)} file(s) "
                  f"not in the install record: {', '.join(leftovers)}")
        else:
            print(f"uninstalled {name} from {directory} ({files_removed} file(s))")
        removed.append(name)
    os.remove(os.path.join(directory, RECORD))
    if not removed:
        print(f"nothing installed: {RECORD} listed no bundle still present in {directory}")
        return 0
    print(f"uninstalled: {len(removed)} bundle(s) removed, {RECORD} deleted")
    return 0


def check(directory):
    if not os.path.isdir(directory):
        raise Refused(f"NOT LOADED: {directory} does not exist, so no host scans it")
    bundles = sorted(os.path.join(directory, name) for name in os.listdir(directory)
                     if name.endswith(".ofx.bundle") and os.path.isdir(os.path.join(directory, name)))
    if not bundles:
        raise Refused(f"NOT LOADED: nothing installed in {directory}: no *.ofx.bundle, "
                      f"so a host has nothing to scan")
    failed = 0
    for bundle in bundles:
        name = os.path.basename(bundle)
        problem = layout_problem(bundle)
        if problem:
            print(f"NOT LOADED: {name}: {problem}")
            failed += 1
            continue
        module = None
        for arch in sorted(os.listdir(os.path.join(bundle, "Contents"))):
            directory_of_arch = os.path.join(bundle, "Contents", arch)
            if not os.path.isdir(directory_of_arch) or arch == "Resources":
                continue
            for entry in sorted(os.listdir(directory_of_arch)):
                if entry.endswith(".ofx"):
                    module = os.path.join(directory_of_arch, entry)
        if module is None:
            print(f"NOT LOADED: {name}: there is no .ofx module to load")
            failed += 1
            continue
        try:
            names = plug_in_names(module)
        except Refused as refusal:
            print(f"NOT LOADED: {name}: {refusal}")
            failed += 1
            continue
        print(f"loaded {name}: {len(names)} plug-in(s): {', '.join(names)}")
    return 1 if failed else 0


def main(argv):
    parser = argparse.ArgumentParser(
        prog="ofx-install.py",
        description="Install, uninstall and load-check a .ofx.bundle in a plugin folder.")
    verbs = parser.add_subparsers(dest="verb", required=True)

    installer = verbs.add_parser("install", help="copy a bundle in and record what was copied")
    installer.add_argument("bundle", help="the .ofx.bundle directory to install")
    installer.add_argument("--into", required=True, metavar="DIR", help="the plugin folder")
    installer.add_argument("--force", action="store_true", help="replace a bundle already there")

    remover = verbs.add_parser("uninstall", help="remove what this tool installed")
    remover.add_argument("--into", required=True, metavar="DIR", help="the plugin folder")

    checker = verbs.add_parser("check", help="did it load: layout, then the OFX entry points")
    checker.add_argument("--into", required=True, metavar="DIR", help="the plugin folder")

    arguments = parser.parse_args(argv)
    try:
        if arguments.verb == "install":
            return install(arguments.bundle, arguments.into, arguments.force)
        if arguments.verb == "uninstall":
            return uninstall(arguments.into)
        return check(arguments.into)
    except Refused as refusal:
        print(refusal)
        return 1
    except OSError as error:
        print(f"ofx-install: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
