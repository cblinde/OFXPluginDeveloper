#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Run a command in a throwaway worktree, and say whether the tree changed.

    python3 tools/sandbox-run.py -- python "{tree}/tools/factory.py" \
        --spec "{tree}/tools/factory-specs/reference-gain.json"
    python3 tools/sandbox-run.py --selftest

A factory run grades the tree it runs in: the answers, the fixtures and the
goldens sit beside the code, so a run that edits them can pass without solving
the task (`ai-plugin-factory.md` section 13). This wrapper takes the run out of
that tree:

- a detached git worktree of `--rev` (HEAD by default) is created under
  `.validation/sandbox-run` inside the project root, so the run starts from
  committed bytes and leaves the working tree exactly as it was;
- every tracked file is hashed before and after the run, and a file that
  changed, disappeared or appeared is named: the run is not credited (exit 2)
  even when its own command said it passed;
- the command runs under a wall-clock limit (`SANDBOX_TIMEOUT_SECONDS`, 3600 by
  default, exit 3) and, where the platform has it, an address-space limit
  (`SANDBOX_MEMORY_MB`, 4096), because agent memory spikes far above its
  average;
- `{tree}` in an argument is replaced with the worktree path.

The answer store in the worktree - `tools/agent-tasks` and
`tools/factory-specs/checks` - is made read-only for the run where the platform
lets a mode do that (POSIX); on Windows a mode does not stop the owner, so the
hash is what catches an edit there.

The worktree is removed afterwards, including on failure. What this does not
do: it is not a container. A privileged program can still reach the rest of the
filesystem, so the read-only answer store and the host-level isolation the
backlog row names are not here - the tree the run may edit is fenced, the
machine around it is not. The wrapper refuses privileged launchers (`sudo`,
`doas`, `pkexec`, `su`, `runas`, PowerShell `-Verb RunAs`) before it creates a
worktree (exit 4), prints the boundary statement, and passes it to the child in
`OFX_SANDBOX_BOUNDARY`, with the checks it performed in `OFX_SANDBOX_CHECKS`,
so a factory report can record both as unverified declarations.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BOUNDARY = ("git-worktree guard only: starts from committed bytes and detects "
            "tree changes; it is not an OS or container boundary")
CHECKS = ("direct privileged launchers refused before worktree; tracked files "
          "hashed before and after; scratch under .validation/sandbox-run; "
          "wall-clock limit; platform address-space limit where supported")
PRIVILEGED_LAUNCHERS = ("sudo", "doas", "pkexec", "su", "runas", "runas.exe",
                        "gsudo", "gsudo.exe")
PRIVILEGED_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_])(sudo|doas|pkexec|su|runas|gsudo)(?:\.exe)?"
    r"(?![A-Za-z0-9_])", re.IGNORECASE)


def worktree_parent():
    """Scratch parent for worktrees, kept under the project root (AGENTS.md rule 7)."""
    parent = os.path.join(ROOT, ".validation", "sandbox-run")
    os.makedirs(parent, exist_ok=True)
    return parent


def privileged_reason(command):
    """Why a command is refused as privileged, or None."""
    if not command:
        return None
    first = os.path.basename(str(command[0])).lower()
    if first in PRIVILEGED_LAUNCHERS:
        return "privileged launcher %s" % first
    joined = " ".join(str(part) for part in command)
    if re.search(r"-verb\s+[\"']?runas\b", joined, re.IGNORECASE):
        return "PowerShell -Verb RunAs"
    if first in {"powershell", "powershell.exe", "pwsh", "pwsh.exe", "cmd", "cmd.exe"} \
            and re.search(r"\brunas(?:\.exe)?\b", joined, re.IGNORECASE):
        return "privileged runas command"
    match = PRIVILEGED_TOKEN.search(joined)
    if match:
        return "privileged token %s" % match.group(1)
    return None


def git(repository, arguments, cwd=None):
    return subprocess.run(["git", "-C", repository] + arguments, capture_output=True,
                          text=True, cwd=cwd)


def tracked_digests(tree):
    """SHA-256 of every tracked file, plus the untracked paths git reports."""
    listing = git(tree, ["ls-files", "-z"])
    if listing.returncode != 0:
        raise SystemExit("sandbox-run: git ls-files failed in %s: %s"
                         % (tree, listing.stderr.strip()))
    digests = {}
    for name in listing.stdout.split("\0"):
        if not name:
            continue
        path = os.path.join(tree, name)
        try:
            with open(path, "rb") as handle:
                digests[name] = hashlib.sha256(handle.read()).hexdigest()
        except OSError:
            digests[name] = "missing"
    return digests


def changes(before, after_tree):
    after = tracked_digests(after_tree)
    changed = sorted(name for name in set(before) | set(after)
                     if before.get(name) != after.get(name))
    status = git(after_tree, ["status", "--porcelain", "--untracked-files=all",
                              "--ignored=matching"])
    untracked = sorted(line[3:] for line in status.stdout.splitlines()
                       if line.startswith("?? ") or line.startswith("!! "))
    return changed, untracked


ANSWERS = (("tools", "agent-tasks"), ("tools", "factory-specs", "checks"))


def read_only(tree):
    """Make the answer store unwritable for the run; returns what it changed.

    A mode bit is a real fence only on POSIX: on Windows the owner writes
    through it, and the before/after hash is the detector there.
    """
    if os.name == "nt":
        return []
    touched = []
    for parts in ANSWERS:
        directory = os.path.join(tree, *parts)
        if not os.path.isdir(directory):
            continue
        for dirpath, _dirs, names in os.walk(directory):
            for name in names:
                path = os.path.join(dirpath, name)
                os.chmod(path, 0o444)
                touched.append(path)
            os.chmod(dirpath, 0o555)
            touched.append(dirpath)
    return touched


def restore(touched):
    for path in touched:
        try:
            os.chmod(path, 0o755 if os.path.isdir(path) else 0o644)
        except OSError:
            pass


def limits(env):
    """A preexec hook that caps the address space where the platform has one."""
    try:
        import resource
    except ImportError:
        return None

    megabytes = int(float(env.get("SANDBOX_MEMORY_MB", "4096")))
    if megabytes <= 0:
        return None

    def apply():
        limit = megabytes * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    return apply


def run(command, env, cwd):
    limit = float(env.get("SANDBOX_TIMEOUT_SECONDS", "3600"))
    try:
        return subprocess.run(command, env=env, cwd=cwd, timeout=limit,
                              preexec_fn=limits(env) if os.name != "nt" else None)
    except subprocess.TimeoutExpired:
        print("sandbox-run: the command did not finish within %g s, so it was killed"
              % limit)
        return None


def sandbox(command, rev="HEAD", worktree=None):
    print("sandbox-run: boundary: %s" % BOUNDARY)
    refused = privileged_reason(command)
    if refused:
        print("sandbox-run: refused: %s; privileged commands are not allowed" % refused)
        return 4
    parent = worktree_parent()
    directory = worktree or tempfile.mkdtemp(prefix="sandbox-run-", dir=parent)
    tree = os.path.join(directory, "tree")
    added = git(ROOT, ["worktree", "add", "--detach", tree, rev])
    if added.returncode != 0:
        shutil.rmtree(directory, ignore_errors=True)
        raise SystemExit("sandbox-run: git worktree add failed: %s"
                         % added.stderr.strip())
    if not worktree:
        print("sandbox-run: worktree %s" % tree)
    try:
        before = tracked_digests(tree)
        touched = read_only(tree)
        env = dict(os.environ)
        env["SANDBOX_TREE"] = tree
        env["OFX_SANDBOX"] = "1"
        env["OFX_SANDBOX_BOUNDARY"] = BOUNDARY
        env["OFX_SANDBOX_CHECKS"] = CHECKS
        argv = [argument.replace("{tree}", tree) for argument in command]
        finished = run(argv, env, tree)
        changed, untracked = changes(before, tree)
        if changed:
            for name in changed:
                print("sandbox-run: changed under the run: %s" % name)
        if untracked:
            for name in untracked:
                print("sandbox-run: written under the run: %s" % name)
        if changed or untracked:
            print("sandbox-run: the run is not credited - it changed the tree it was "
                  "graded in")
            return 2
        if finished is None:
            return 3
        print("sandbox-run: the tree is unchanged and the command exited %d"
              % finished.returncode)
        return finished.returncode
    finally:
        restore(touched)
        git(ROOT, ["worktree", "remove", "--force", tree])
        shutil.rmtree(directory, ignore_errors=True)


# ---- self-test ------------------------------------------------------------
def selftest():
    checks = []

    def repository():
        parent = os.path.join(ROOT, ".validation", "sandbox-selftest")
        os.makedirs(parent, exist_ok=True)
        directory = tempfile.mkdtemp(prefix="sandbox-test-", dir=parent)
        git(directory, ["init", "-q"])
        git(directory, ["-c", "user.email=a@b", "-c", "user.name=a",
                        "commit", "-q", "--allow-empty", "-m", "one"])
        with open(os.path.join(directory, "tracked.txt"), "w", encoding="utf-8") as handle:
            handle.write("one\n")
        with open(os.path.join(directory, ".gitignore"), "w", encoding="utf-8") as handle:
            handle.write("ignored.txt\n.validation/\n")
        git(directory, ["add", "tracked.txt", ".gitignore"])
        git(directory, ["-c", "user.email=a@b", "-c", "user.name=a",
                        "commit", "-q", "-m", "two"])
        return directory

    global ROOT
    repo = repository()
    original, ROOT = ROOT, repo
    try:
        parent = worktree_parent()
        checks.append((os.path.commonpath([os.path.realpath(parent),
                                           os.path.realpath(ROOT)])
                       == os.path.realpath(ROOT), True,
                       "worktree scratch is under the project root"))
        clean = sandbox([sys.executable, "-c", "print('inside')"])
        checks.append((clean, 0, "a command that leaves the tree alone exits with its own "
                                 "status"))
        edited = sandbox([sys.executable, "-c",
                          "open('tracked.txt', 'a').write('two\\n')"])
        checks.append((edited, 2, "a command that edits a tracked file is not credited"))
        created = sandbox([sys.executable, "-c", "open('new.txt', 'w').write('x')"])
        checks.append((created, 2, "a command that writes a new file is not credited"))
        ignored = sandbox([sys.executable, "-c", "open('ignored.txt', 'w').write('x')"])
        checks.append((ignored, 2, "a command that writes an ignored file is not credited"))
        os.environ["SANDBOX_TIMEOUT_SECONDS"] = "1"
        try:
            late = sandbox([sys.executable, "-c", "import time; time.sleep(60)"])
        finally:
            del os.environ["SANDBOX_TIMEOUT_SECONDS"]
        checks.append((late, 3, "a command past its limit is killed and the run exits 3"))
        listed = sandbox([sys.executable, "-c",
                          "import os; print(os.path.basename(os.getcwd()))"])
        checks.append((listed, 0, "the command runs inside a worktree, not the repository"))
        boundary = sandbox([sys.executable, "-c",
                            "import os, sys; sys.exit(0 if os.environ.get('OFX_SANDBOX') == '1' "
                            "and 'not an OS or container boundary' in "
                            "os.environ.get('OFX_SANDBOX_BOUNDARY', '') else 1)"])
        checks.append((boundary, 0, "the command receives the boundary statement"))
        checks_reported = sandbox([sys.executable, "-c",
                                   "import os, sys; sys.exit(0 if 'direct privileged launchers refused' "
                                   "in os.environ.get('OFX_SANDBOX_CHECKS', '') else 1)"])
        checks.append((checks_reported, 0,
                       "the command receives the list of checks the wrapper performed"))
        checks.append((sandbox(["sudo", "true"]), 4,
                       "a privileged launcher is refused before any worktree"))
        checks.append((sandbox(["powershell.exe", "-Command", "Start-Process", "x",
                                "-Verb", "RunAs"]), 4,
                       "PowerShell RunAs is refused before any worktree"))
        if os.name != "nt":
            fenced = sandbox([sys.executable, "-c",
                              "open('tools/agent-tasks/answer.json', 'w').write('{}')"])
            checks.append((fenced != 0, True,
                           "the answer store is not writable under the run"))
            checks.append((os.path.exists(os.path.join(ROOT, "tools", "agent-tasks",
                                                       "answer.json")), False,
                           "and it is not written"))
        left = git(ROOT, ["worktree", "list"]).stdout.count("\n")
        checks.append((left, 1, "the worktree is removed afterwards"))
    finally:
        ROOT = original
        shutil.rmtree(repo, ignore_errors=True)

    failed = [why for got, want, why in checks if got != want]
    for got, want, why in checks:
        print("  %s %s" % ("ok  " if got == want else "FAIL", why))
        if got != want:
            print("        got %s, wanted %s" % (got, want))
    print("sandbox-run: selftest %d checks, %d failed" % (len(checks), len(failed)))
    return 0 if not failed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rev", default="HEAD", help="the commit to check out")
    parser.add_argument("--selftest", action="store_true", help="test the wrapper")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="the command, after --; {tree} becomes the worktree")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    command = [part for part in args.command if part != "--"]
    if not command:
        parser.error("pass a command after --")
    return sandbox(command, args.rev)


if __name__ == "__main__":
    sys.exit(main())
