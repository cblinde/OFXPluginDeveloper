#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Emit a template from a spec instead of copying one and renaming it by hand.

    python3 tools/new-template.py --spec tools/template-specs/saturate-ofx.json --out plugins/saturate-ofx
    python3 tools/new-template.py --check-spec tools/template-specs/minimal-ofx.json
    python3 tools/new-template.py --verify tools/template-specs/saturate-ofx.json
    python3 tools/new-template.py --selftest

The templates in this tree began as copies of one another, and a
copy carries its parent's identity: the bundle name, the plug-in identifier, the
label a host shows, the description, and the name the ladder asserts. This script
reads the parent's *committed* bytes (`git cat-file blob`, so a build directory or
a CRLF checkout cannot change the result), substitutes the child's identity, and
refuses to leave a copy behind: any parent identity string still present in the
output is an error, and so is a spec that does not say which parent it derives
from.

`--check-spec` is the trust anchor: it regenerates an existing template from that
template's own spec and compares every file with the committed bytes, so the
transform is proved lossless rather than assumed. `--verify` goes further - it
writes a spec's template into `templates/.new-template-<slug>`, builds it with the
template's own build script, runs the parent's own ladder, and reads the artifact's
dynamic imports: a CPU-only plug-in that links a CUDA, OpenCL or Vulkan library
fails there, which is the row-121 promise made a check instead of a sentence.

A spec is JSON; the fields are the identity a host reads:

    {
      "parent": "minimal-ofx",
      "slug": "saturate-ofx",
      "target": "SaturateGain",
      "display_name": "Saturate Gain",
      "identifier": "com.example.saturategain",
      "description": "Multiplies RGBA by a constant."
    }

`description` is optional and defaults to the parent's, so a spec that does not
care about the describe() text does not have to repeat it.
"""

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPECS = os.path.join(ROOT, "tools", "template-specs")

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TARGET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")
GPU_IMPORT_RE = re.compile(r"(cuda|nvcuda|nvrtc|opencl|vulkan)", re.IGNORECASE)

REQUIRED = ("slug", "target", "display_name", "identifier")


class SpecError(Exception):
    pass


def load_spec(path):
    try:
        with open(path, encoding="utf-8") as handle:
            spec = json.load(handle)
    except OSError as error:
        raise SpecError("cannot read %s: %s" % (path, error))
    except ValueError as error:
        raise SpecError("%s is not JSON: %s" % (path, error))
    if not isinstance(spec, dict):
        raise SpecError("%s must hold one JSON object" % path)
    missing = [field for field in REQUIRED if not spec.get(field)]
    if missing:
        raise SpecError("%s does not set %s" % (path, ", ".join(missing)))
    for field, pattern, shape in (
            ("slug", SLUG_RE, "lowercase letters, digits and dashes"),
            ("target", TARGET_RE, "a C++ identifier"),
            ("identifier", IDENTIFIER_RE, "lowercase reverse-DNS, e.g. com.company.name")):
        if not pattern.match(spec[field]):
            raise SpecError("%s: '%s' is not %s" % (path, spec[field], shape))
    if spec.get("parent") is not None:
        if not SLUG_RE.match(spec["parent"]):
            raise SpecError("%s: parent '%s' is not a templates/<name> name"
                            % (path, spec["parent"]))
        if spec["slug"] == spec["parent"]:
            raise SpecError("%s derives from itself" % path)
    return spec


def parent_spec(spec):
    """The identity a child spec derives from; a root spec is its own."""
    if not spec.get("parent"):
        return spec
    path = os.path.join(SPECS, spec["parent"] + ".json")
    if not os.path.exists(path):
        raise SpecError("no spec for parent '%s' (expected %s): the generator will "
                        "not guess a template's identity from its source"
                        % (spec["parent"], os.path.relpath(path, ROOT)))
    parent = load_spec(path)
    if parent["slug"] != spec["parent"]:
        raise SpecError("%s describes '%s', not '%s'"
                        % (os.path.relpath(path, ROOT), parent["slug"], spec["parent"]))
    return parent


def git(*args, **kwargs):
    result = subprocess.run(["git", "-C", ROOT] + list(args), capture_output=True, **kwargs)
    if result.returncode != 0:
        raise SpecError("git %s failed: %s" % (" ".join(args),
                                               result.stderr.decode("utf-8", "replace").strip()))
    return result.stdout


def parent_files(parent):
    """(mode, path) pairs for the parent template, as git tracks them."""
    listing = git("ls-files", "--stage", "templates/" + parent).decode("utf-8")
    files = []
    for line in listing.splitlines():
        meta, path = line.split("\t", 1)
        mode = meta.split()[0]
        files.append((int(mode, 8), path))
    if not files:
        raise SpecError("templates/%s has no committed files" % parent)
    return files


def parent_bytes(parent, path):
    return git("cat-file", "blob", "HEAD:" + path)


def replacements(parent, spec):
    """Identity strings, longest first so a replacement cannot eat a prefix."""
    pairs = [
        (parent["identifier"], spec["identifier"]),
        (parent["target"], spec["target"]),
        (parent["display_name"], spec["display_name"]),
        (parent["description"], spec.get("description") or parent["description"]),
        (parent["slug"], spec["slug"]),
    ]
    return [(old, new) for old, new in pairs if old and old != new]


def substitute(data, pairs, where):
    for old, new in pairs:
        data = data.replace(old.encode("utf-8"), new.encode("utf-8"))
    return data


def describe_call(text):
    """Locate desc.setPluginDescription(...) in a Plugin.cpp source text."""
    return re.search(r"desc\.setPluginDescription\((?:[^;]|\n)*?\);", text)


def render(parent, spec):
    """[(mode, relative path, bytes)] for the child template."""
    pairs = replacements(parent, spec)
    description_changed = (spec.get("description")
                           and spec["description"] != parent["description"])
    child = []
    for mode, path in parent_files(parent["slug"]):
        relative = path[len("templates/" + parent["slug"]) + 1:]
        data = parent_bytes(parent["slug"], path)
        text = data.decode("utf-8")
        if description_changed and relative == "src/Plugin.cpp":
            match = describe_call(text)
            if not match:
                raise SpecError("no desc.setPluginDescription(...) call in %s; the "
                                "generator will not guess where the text belongs" % path)
            text = (text[:match.start()]
                    + 'desc.setPluginDescription(%s);'
                    % json.dumps(spec["description"], ensure_ascii=False)
                    + text[match.end():])
            data = text.encode("utf-8")
        data = substitute(data, pairs, path)
        child.append((mode, relative, data))
    leftovers = []
    for old, new in [(parent["identifier"], spec["identifier"]),
                     (parent["target"], spec["target"]),
                     (parent["display_name"], spec["display_name"]),
                     (parent["slug"], spec["slug"])]:
        if old == new:
            continue
        for _mode, relative, data in child:
            if old.encode("utf-8") in data:
                leftovers.append("%s still contains '%s'" % (relative, old))
    if leftovers:
        raise SpecError("refusing to emit a copy: " + "; ".join(leftovers))
    for field, needle in (("identifier", spec["identifier"]), ("target", spec["target"])):
        if not any(needle.encode("utf-8") in data for _mode, _rel, data in child):
            raise SpecError("the spec's %s '%s' appears in no file; the substitution "
                            "did not land" % (field, needle))
    return child


def write_child(child, out):
    for mode, relative, data in child:
        path = os.path.join(out, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        if mode & 0o111:
            os.chmod(path, 0o755)
    return [relative for _mode, relative, _data in child]


def check_spec(path):
    """Regenerate a template from its own spec and compare with HEAD, byte for byte."""
    spec = load_spec(path)
    parent = parent_spec(spec)
    if (spec["slug"], spec["target"], spec["display_name"], spec["identifier"]) != (
            parent["slug"], parent["target"], parent["display_name"], parent["identifier"]):
        raise SpecError("%s is not the identity spec of templates/%s; --check-spec "
                        "compares a template with itself" % (path, parent["slug"]))
    if spec.get("fork"):
        raise SpecError("%s describes a fork, not an identity substitution; "
                        "--check-fork compares it with templates/%s"
                        % (path, spec["fork"].get("of", "?")))
    child = render(parent, spec)
    committed = {path: data for _mode, path, data in
                 [(m, p, parent_bytes(parent["slug"], p))
                  for m, p in parent_files(parent["slug"])]}
    problems = []
    for _mode, relative, data in child:
        blob = committed["templates/%s/%s" % (parent["slug"], relative)]
        if data != blob:
            problems.append(relative)
    if len(child) != len(committed):
        problems.append("%d file(s) emitted, %d committed" % (len(child), len(committed)))
    if problems:
        print("new-template: %s does not reproduce templates/%s: %s"
              % (os.path.relpath(path, ROOT), parent["slug"], ", ".join(problems)),
              file=sys.stderr)
        return 1
    print("new-template: reproduces templates/%s file-for-file: %d file(s)"
          % (parent["slug"], len(child)))
    return 0


FORK_KEYS = ("of", "same", "own")


def load_fork(path):
    """Validate a fork spec and return (spec, parent slug, same, own)."""
    spec = load_spec(path)
    fork = spec.get("fork")
    if not isinstance(fork, dict):
        raise SpecError("%s has no fork block; --check-fork compares a hand-written "
                        "template with the parent it was copied from" % path)
    unknown = sorted(set(fork) - set(FORK_KEYS))
    if unknown:
        raise SpecError("%s: fork has unknown key(s) %s; it takes %s"
                        % (path, ", ".join(unknown), " and ".join(FORK_KEYS)))
    if not isinstance(fork.get("of"), str) or not SLUG_RE.match(fork["of"]):
        raise SpecError("%s: fork.of names no templates/<name>" % path)
    if fork["of"] == spec["slug"]:
        raise SpecError("%s forks from itself" % path)
    lists = {}
    for field in ("same", "own"):
        value = fork.get(field) or []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise SpecError("%s: fork.%s must be a list of paths" % (path, field))
        for rel in value:
            if (not rel) or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
                raise SpecError("%s: fork.%s holds '%s', which is not a path inside "
                                "the template" % (path, field, rel))
        lists[field] = value
    both = sorted(set(lists["same"]) & set(lists["own"]))
    if both:
        raise SpecError("%s lists %s as both same and own" % (path, ", ".join(both)))
    return spec, fork["of"], lists["same"], lists["own"]


def normalised(data):
    """Line endings out of the way: git stores LF, a Windows checkout is CRLF."""
    return None if data is None else data.replace(b"\r\n", b"\n")


def tree_files(slug):
    """Every file of templates/<slug> in the working tree, minus its build dir."""
    base = os.path.join(ROOT, "templates", slug)
    if not os.path.isdir(base):
        raise SpecError("templates/%s does not exist" % slug)
    found = {}
    for dirpath, dirs, names in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d != "build")
        for name in sorted(names):
            if name.startswith("."):
                continue                     # a swap file is not part of the template
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            with open(path, "rb") as handle:
                found[rel] = handle.read()
    return found


def check_fork(path):
    """A hand-written fork is allowed, but only the differences its spec names.

    Identity substitution cannot express a different OFX context, a different
    describe(), a mask clip or a new test, so a template that changes those is
    written by hand. This check holds that hand copy to a spec: every file is
    either byte-identical to the parent's committed blob (`same`) or declared as
    the fork's own (`own`), so a change to the parent that the fork does not
    take fails here instead of drifting quietly.
    """
    spec, of, same, own = load_fork(path)
    parent = {rel: data for _mode, rel, data in
              [(m, p[len("templates/" + of) + 1:], parent_bytes(of, p))
               for m, p in parent_files(of)]}
    files = tree_files(spec["slug"])
    committed = [(0, rel, data) for rel, data in sorted(files.items())]
    problems = []
    listed = set(same) | set(own)
    for rel in sorted(set(files) - listed):
        problems.append("%s is in the template but in neither fork.same nor fork.own" % rel)
    for rel in sorted(listed - set(files)):
        problems.append("%s is listed in the spec but not in the template" % rel)
    for rel in same:
        if rel not in parent:
            problems.append("%s is listed as same but templates/%s has no such file"
                            % (rel, of))
        elif normalised(files.get(rel)) != normalised(parent[rel]):
            problems.append("%s has drifted from templates/%s" % (rel, of))
    for rel in own:
        if rel not in parent:
            continue
        if normalised(files.get(rel)) == normalised(parent[rel]):
            problems.append("%s is identical to templates/%s; list it under fork.same"
                            % (rel, of))
    joined = b"\n".join(data for _mode, _rel, data in committed)
    for field in ("identifier", "target"):
        if spec[field].encode("utf-8") not in joined:
            problems.append("the spec's %s '%s' appears in no file" % (field, spec[field]))
    parent_spec_doc = load_spec(os.path.join(SPECS, of + ".json")) if os.path.exists(
        os.path.join(SPECS, of + ".json")) else None
    if parent_spec_doc:
        for field in ("identifier", "target"):
            old = parent_spec_doc[field]
            for _mode, rel, data in committed:
                if old.encode("utf-8") in data:
                    problems.append("%s still contains the parent's %s '%s'"
                                    % (rel, field, old))
    if problems:
        print("new-template: fork check of templates/%s failed:" % spec["slug"],
              file=sys.stderr)
        for problem in problems:
            print("  %s" % problem, file=sys.stderr)
        return 1
    print("new-template: fork check: templates/%s, %d file(s) byte-identical to "
          "templates/%s, %d own file(s), identity %s"
          % (spec["slug"], len(same), of, len(own), spec["identifier"]))
    return 0


def pe_imports(data):
    if data[:2] != b"MZ":
        raise ValueError("not a PE image")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("no PE signature")
    coff = pe + 4
    sections_count = struct.unpack_from("<H", data, coff + 2)[0]
    optional_size = struct.unpack_from("<H", data, coff + 16)[0]
    optional = coff + 20
    magic = struct.unpack_from("<H", data, optional)[0]
    directories = optional + (112 if magic == 0x20B else 96)
    import_rva = struct.unpack_from("<I", data, directories + 8)[0]
    if not import_rva:
        return []
    sections = []
    table = optional + optional_size
    for index in range(sections_count):
        entry = table + index * 40
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from(
            "<IIII", data, entry + 8)
        sections.append((virtual_address, max(virtual_size, raw_size), raw_pointer))

    def offset(rva):
        for virtual_address, size, raw in sections:
            if virtual_address <= rva < virtual_address + size:
                return raw + (rva - virtual_address)
        raise ValueError("RVA 0x%x is in no section" % rva)

    names = []
    cursor = offset(import_rva)
    while True:
        descriptor = data[cursor:cursor + 20]
        if len(descriptor) < 20 or descriptor == b"\0" * 20:
            break
        name_rva = struct.unpack_from("<I", descriptor, 12)[0]
        if name_rva:
            start = offset(name_rva)
            names.append(data[start:data.index(b"\0", start)].decode("ascii", "replace"))
        cursor += 20
    return names


def elf_imports(data):
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("not a little-endian ELF64 image")
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    sections = []
    for index in range(shnum):
        entry = shoff + index * shentsize
        sh_type = struct.unpack_from("<I", data, entry + 4)[0]
        sh_offset = struct.unpack_from("<Q", data, entry + 0x18)[0]
        sh_size = struct.unpack_from("<Q", data, entry + 0x20)[0]
        sh_link = struct.unpack_from("<I", data, entry + 0x28)[0]
        sections.append((sh_type, sh_offset, sh_size, sh_link))
    dynamic = next((s for s in sections if s[0] == 6), None)
    if dynamic is None:
        return []
    strings = sections[dynamic[3]]
    names = []
    for entry in range(dynamic[1], dynamic[1] + dynamic[2], 16):
        tag, value = struct.unpack_from("<QQ", data, entry)
        if tag == 0:
            break
        if tag == 1:
            start = strings[1] + value
            names.append(data[start:data.index(b"\0", start)].decode("ascii", "replace"))
    return names


def dynamic_imports(path):
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:2] == b"MZ":
        return pe_imports(data)
    if data[:4] == b"\x7fELF":
        return elf_imports(data)
    raise ValueError("%s is neither PE nor ELF" % os.path.basename(path))


def check_imports(plugin):
    names = dynamic_imports(plugin)
    print("new-template: dynamic imports of %s: %s"
          % (os.path.basename(plugin), ", ".join(names) if names else "<none>"))
    gpu = [name for name in names if GPU_IMPORT_RE.search(os.path.basename(name))]
    if gpu:
        print("new-template: FAIL - a CPU-only plug-in links %s" % ", ".join(gpu),
              file=sys.stderr)
        return 1
    print("new-template: no CUDA, OpenCL or Vulkan library among them")
    return 0


def run_template_ladder(directory):
    """Build the template the way its own scripts do, then run its ladder."""
    env = dict(os.environ)
    headers = os.path.join(ROOT, ".ofx-ref")
    if os.path.isdir(headers) and "OFX_SOURCE_DIR" not in env:
        env["OFX_SOURCE_DIR"] = headers
    if os.name == "nt":
        build = os.path.join(directory, "build.bat")
        ladder = os.path.join(directory, "test", "run-tests.bat")
        commands = [["cmd", "/c", build, "Release"],
                    ["cmd", "/c", ladder, "Release", "nobuild"]]
    else:
        build = os.path.join(directory, "build.sh")
        ladder = os.path.join(directory, "test", "run-tests.sh")
        env.setdefault("RUN_VALGRIND", "0")
        commands = [["bash", build], ["bash", ladder]]
    for command in commands:
        print("new-template: %s" % " ".join(os.path.basename(part) for part in command))
        result = subprocess.run(command, cwd=directory, env=env)
        if result.returncode != 0:
            print("new-template: FAIL - %s exited %d" % (command[0], result.returncode),
                  file=sys.stderr)
            return None
    found = []
    for dirpath, _dirs, names in os.walk(os.path.join(directory, "build")):
        found += [os.path.join(dirpath, name) for name in names if name.endswith(".ofx")]
    if not found:
        print("new-template: FAIL - the ladder built no .ofx", file=sys.stderr)
        return None
    return found[0]


def verify(path, keep=False):
    spec = load_spec(path)
    parent = parent_spec(spec)
    directory = os.path.join(ROOT, "templates", ".new-template-" + spec["slug"])
    if os.path.exists(directory):
        shutil.rmtree(directory)
    status = 0
    try:
        write_child(render(parent, spec), directory)
        plugin = run_template_ladder(directory)
        if plugin is None:
            status = 1
        else:
            status = check_imports(plugin)
    finally:
        if not keep:
            shutil.rmtree(directory, ignore_errors=True)
    return status


def selftest():
    checks = 0
    failures = []

    def check(condition, what):
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(what)

    minimal = load_spec(os.path.join(SPECS, "minimal-ofx.json"))
    check(check_spec(os.path.join(SPECS, "minimal-ofx.json")) == 0,
          "the reference spec reproduces templates/minimal-ofx")

    fork_path = os.path.join(SPECS, "minimal-generator-ofx.json")
    check(check_fork(fork_path) == 0, "the generator fork matches its spec")

    transform_path = os.path.join(SPECS, "minimal-transform-ofx.json")
    check(check_fork(transform_path) == 0, "the transform fork matches its spec")
    transform = load_spec(transform_path)
    check(transform.get("category") == "transform",
          "the transform spec records its effect category")
    check(transform.get("contexts") == ["Filter", "General"],
          "the transform spec names only the contexts this tree builds")
    child_parent = dict(transform, slug="selftest-transform-child-ofx",
                        target="SelftestTransformChild")
    child_parent["parent"] = "minimal-transform-ofx"
    check(parent_spec(child_parent)["identifier"] == transform["identifier"],
          "a child can name the transform template as its parent")
    with open(fork_path, encoding="utf-8") as handle:
        fork_doc = json.load(handle)
    moved = json.loads(json.dumps(fork_doc))
    moved["fork"]["same"].remove("exports.map")
    moved["fork"]["own"].append("exports.map")
    dropped = json.loads(json.dumps(fork_doc))
    dropped["fork"]["own"].remove("test/make_golden.py")
    drifted = json.loads(json.dumps(fork_doc))
    drifted["fork"]["own"].remove("src/Plugin.cpp")
    drifted["fork"]["same"].append("src/Plugin.cpp")
    for label, doc in (("a fork that calls a copied file its own", moved),
                       ("a fork spec that does not list a file", dropped),
                       ("a file that drifted from its parent", drifted)):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(doc, handle)
            probe = handle.name
        try:
            check(check_fork(probe) == 1, label + " is refused")
        finally:
            os.unlink(probe)

    child = dict(minimal)
    child.update(slug="selftest-ofx", target="SelftestGain",
                 display_name="Selftest Gain", identifier="com.example.selftestgain",
                 description="A selftest template.")
    files = render(minimal, child)
    joined = b"\n".join(data for _mode, _rel, data in files)
    check(minimal["identifier"].encode() not in joined, "no parent identifier is left")
    check(minimal["target"].encode() not in joined, "no parent target name is left")
    check(child["identifier"].encode() in joined, "the child identifier landed")
    check(child["target"].encode() in joined, "the child target name landed")
    check(not any(GPU_IMPORT_RE.search(os.path.basename(name))
                  for name in ("kernel32.dll", "libc.so.6")),
          "the GPU import pattern does not fire on an ordinary dependency")

    bad = dict(child)
    bad["identifier"] = "Com.Example.Selftest"
    try:
        load_spec_text = json.dumps(bad)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write(load_spec_text)
            bad_path = handle.name
        try:
            load_spec(bad_path)
            check(False, "a non-lowercase identifier is refused")
        except SpecError:
            check(True, "a non-lowercase identifier is refused")
        finally:
            os.unlink(bad_path)
    except OSError as error:
        check(False, "could not write the refusal fixture: %s" % error)

    print("new-template: selftest %d checks, %d failed" % (checks, len(failures)))
    for failure in failures:
        print("  FAIL: %s" % failure, file=sys.stderr)
    return 0 if not failures else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--spec", help="write the template this spec describes")
    parser.add_argument("--out", help="directory to write the template into")
    parser.add_argument("--check-spec", help="regenerate a template and compare with HEAD")
    parser.add_argument("--check-fork",
                        help="hold a hand-written fork to the files its spec calls "
                             "same as, or own beyond, its parent")
    parser.add_argument("--verify", help="generate, build, run the ladder, check imports")
    parser.add_argument("--keep", action="store_true", help="keep --verify's scratch tree")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    try:
        if args.selftest:
            return selftest()
        if args.check_spec:
            return check_spec(args.check_spec)
        if args.check_fork:
            return check_fork(args.check_fork)
        if args.verify:
            return verify(args.verify, args.keep)
        if args.spec:
            if not args.out:
                parser.error("--spec needs --out")
            spec = load_spec(args.spec)
            parent = parent_spec(spec)
            child = render(parent, spec)
            written = write_child(child, args.out)
            print("new-template: wrote %d file(s) from %s into %s"
                  % (len(written), os.path.relpath(args.spec, ROOT), args.out))
            return 0
    except SpecError as error:
        print("new-template: %s" % error, file=sys.stderr)
        return 2
    parser.error("nothing to do: pass --spec/--out, --check-spec or --verify")


if __name__ == "__main__":
    sys.exit(main())
