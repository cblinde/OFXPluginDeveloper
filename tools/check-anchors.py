#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Every `path.md#anchor` in this tree names a heading in the target (row 156).

The rule lives in `tools/check-docs.py`'s link check, and this drives the same
function rather than writing a second one: an anchor is checked by resolving the
target file, taking its headings through the same GitHub slug rule the links were
written with, and refusing a link whose fragment matches none of them. A link
that resolves to a file but lands nowhere is the failure a restructure produces -
`[`x.md`](x.md#13-what-it-ran)` after §13 moved to another file - and a file
check alone cannot see it.

Two normalisations the real renderer has and an earlier slug did not:

  * a heading inside a fenced block is not a heading. A shell comment that starts
    with `# ` in a transcript made an anchor "exist" that no reader can jump to;
  * two headings with one text get `-1`, `-2` from GitHub. `check-docs.py` refuses
    duplicates in one file, so the suffix is generated for the anchor map and
    that duplicate rule keeps the tree free of them.

`--selftest` writes a two-file document set into a temporary directory, passes it,
breaks the anchor, and shows the refusal naming file and line. Both cases print,
so the suite has a test rather than a claim.

Usage:
    tools/check-anchors.py [--root DIR] [--selftest]

Exit status: 0 every anchor resolves, 1 one does not, 2 the checker cannot load.
"""

import argparse
import importlib.util
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK_DOCS = os.path.join(ROOT, "tools", "check-docs.py")


def load_check_docs():
    spec = importlib.util.spec_from_file_location("check_docs", CHECK_DOCS)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_docs"] = module
    spec.loader.exec_module(module)
    return module


def anchor_problems(root):
    """The link-check problems about a `#fragment`, the anchors seen and documents read."""
    module = load_check_docs()
    files = module.markdown_files(root)
    texts = {path: module.read(os.path.join(root, path)) for path in files}
    report = module.Report()
    module.check_links(root, files, texts, report)
    problems = [problem for problem in report.problems if "anchor #" in problem[2]]
    anchors = sum(text.count("](#") for text in texts.values())
    return problems, anchors, len(files)


def run(root):
    problems, anchors, documents = anchor_problems(root)
    if documents == 0:
        # A root with no markdown is not a tree whose anchors resolve, and
        # "0 anchors in 0 documents, all resolve" reads like a pass beside the
        # gates that refuse the same shape (check-splits exits 2 on a missing
        # registry). A moved path or a broken glob has to fail here, or the
        # gate is green with nothing checked.
        print(f"check-anchors: no markdown under {root}; nothing was checked",
              file=sys.stderr)
        return 2
    if problems:
        for path, line, text in problems:
            print(f"{path}:{line}: {text}")
        print(f"check-anchors: {len(problems)} broken anchor(s) in {documents} documents")
        return 1
    print(f"check-anchors: {anchors} in-file and cross-document anchor(s) in "
          f"{documents} documents, all resolve")
    return 0


def selftest():
    """A valid anchor passes; a broken one, and one that names fence text, fail."""
    scratch = tempfile.mkdtemp(prefix="check-anchors-")
    try:
        os.makedirs(os.path.join(scratch, "references"))
        with open(os.path.join(scratch, "references", "target.md"), "w", encoding="utf-8") as handle:
            handle.write("# Target\n\n## 13. What this repository actually runs\n\nBody.\n\n"
                         "```bash\n# not a heading\nself-test\n```\n")
        hub = os.path.join(scratch, "hub.md")
        cases = [
            ("a real heading's anchor passes",
             "[ok](references/target.md#13-what-this-repository-actually-runs)\n", 0),
            ("an anchor that names no heading is refused",
             "[broken](references/target.md#13-what-it-used-to-run)\n", 1),
            ("a line inside a fence is not a heading",
             "[fenced](references/target.md#not-a-heading)\n", 1),
        ]
        failures = 0
        for index, (label, link, wanted) in enumerate(cases, 1):
            with open(hub, "w", encoding="utf-8") as handle:
                handle.write(link)
            status = run(scratch)
            ok = status == wanted
            failures += 0 if ok else 1
            print(f"selftest case {index}: {label} ... {'ok' if ok else 'FAILED'} "
                  f"(exit {status}, expected {wanted})")
        return 1 if failures else 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def main(argv):
    parser = argparse.ArgumentParser(prog="check-anchors.py")
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--selftest", action="store_true")
    arguments = parser.parse_args(argv)
    try:
        if arguments.selftest:
            return selftest()
        return run(os.path.abspath(arguments.root))
    except FileNotFoundError:
        print("check-anchors: tools/check-docs.py or the root is not there", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
