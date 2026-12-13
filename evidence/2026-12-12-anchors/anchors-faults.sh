#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# The fault-injection run behind anchors.log. Every fault is one edit in its own
# real copy of the tree (cp -r of a clean tar copy, no hard links) under the
# system temp folder; the tree itself is never written to.
set -u
PY=/c/Users/cblinde/AppData/Local/Programs/Python/Python310/python.exe
SCRATCH="$TEMP/anchors-faults"
rm -rf "$SCRATCH"; mkdir -p "$SCRATCH/clean"

echo "# The two verification gaps closed, 2026-12-12"
echo
echo "Host: this Windows machine, Python 3.10. Tools: tools/check-anchors.py and"
echo "tools/check-splits.py, both driven by bash run-tests.sh."
echo

echo "## the tree as it stands"
$PY tools/check-anchors.py; echo "exit=$?"
$PY tools/check-anchors.py --selftest | tail -3; echo "exit=$?"
$PY tools/check-splits.py; echo "exit=$?"
$PY tools/check-splits.py --selftest | grep "^selftest case"; echo "exit=$?"
$PY tools/check-docs.py > "$SCRATCH/docs.txt" 2>&1; status=$?; tail -1 "$SCRATCH/docs.txt"; echo "exit=$status"
echo

echo "## a clean copy of the whole tree"
tar -cf - --exclude=build --exclude=.git --exclude=.ofx-ref --exclude=.validation \
    --exclude=.cloud-attachments --exclude='.venv*' \
    references tools testkit templates cmake .github tests scripts evidence docs \
    SKILL.md README.md AGENTS.md llms.txt LICENSE THIRD_PARTY_NOTICES.md 2>/dev/null \
    | tar -xf - -C "$SCRATCH/clean"
mkdir -p "$SCRATCH/clean/templates/minimal-generator-ofx/build/Release"
cp templates/minimal-generator-ofx/build/Release/SolidGradient-half-test.exe \
   "$SCRATCH/clean/templates/minimal-generator-ofx/build/Release/" 2>/dev/null
$PY tools/check-docs.py --root "$SCRATCH/clean" > "$SCRATCH/cleandocs.txt" 2>&1
status=$?; tail -1 "$SCRATCH/cleandocs.txt"; echo "exit=$status"
$PY tools/check-anchors.py --root "$SCRATCH/clean"; echo "exit=$?"
$PY tools/check-splits.py --root "$SCRATCH/clean"; echo "exit=$?"
echo

echo "== fault: broken-anchor (one link fragment in the testing contents list)"
cp -r "$SCRATCH/clean" "$SCRATCH/broken-anchor"
sed -i 's#test-runs-and-tools.md\#1-what-this-repository-actually-runs#test-runs-and-tools.md\#1-what-it-used-to-run#' \
       "$SCRATCH/broken-anchor/references/testing-layers.md"
$PY tools/check-anchors.py --root "$SCRATCH/broken-anchor"; echo "check-anchors exit=$?"
$PY tools/check-docs.py --root "$SCRATCH/broken-anchor" > "$SCRATCH/broken.txt" 2>&1
status=$?; grep "anchor #" "$SCRATCH/broken.txt" | head -2; echo "check-docs exit=$status"
echo

echo "== fault: heading-in-the-wrong-part (the packaging split, given two parts)"
cp -r "$SCRATCH/clean" "$SCRATCH/wrong-part"
$PY - "$SCRATCH/wrong-part" wrong <<'PYEOF'
import sys
root, mode = sys.argv[1], sys.argv[2]
path = root + "/references/packaging-standards.md"
data = open(path, "rb").read().decode("utf-8").replace("\r\n", "\n")
lines = data.split("\n")
marks = [i for i, line in enumerate(lines) if line.startswith("### ")]
finding = next(i for i in marks if "Finding a bundled file" in lines[i])
ci = next(i for i in marks if "The packaging build in CI" in lines[i])
build = lines[:finding]
find_block = lines[finding:ci]
ci_block = lines[ci:]
open(path, "wb").write(("\n".join(build).rstrip() + "\n").replace("\n", "\r\n").encode("utf-8"))
second = ["# The packaging build, in its own file", ""] + ci_block + find_block
open(root + "/references/packaging-standards-ci.md", "wb").write(
    ("\n".join(second).rstrip() + "\n").replace("\n", "\r\n").encode("utf-8"))
registry = root + "/tools/doc-splits/splits.tsv"
rows = open(registry, "rb").read().decode("utf-8").split("\r\n")
rows = [("references/packaging-and-install.md\t2\t"
         "references/packaging-standards.md,references/packaging-standards-ci.md\t"
         "tools/doc-splits/packaging-and-install.before.txt")
        if row.startswith("references/packaging-and-install.md\t") else row for row in rows]
open(registry, "wb").write("\r\n".join(rows).encode("utf-8"))
PYEOF
$PY tools/check-splits.py --root "$SCRATCH/wrong-part"; echo "check-splits exit=$?"
echo

echo "== fault: headings-reordered (two moved headings swapped inside one part)"
cp -r "$SCRATCH/clean" "$SCRATCH/reordered"
$PY - "$SCRATCH/reordered" <<'PYEOF'
import sys
root = sys.argv[1]
path = root + "/references/packaging-standards.md"
data = open(path, "rb").read().decode("utf-8").replace("\r\n", "\n")
lines = data.split("\n")
first = next(i for i, line in enumerate(lines) if line.startswith("### Finding a bundled file"))
second = next(i for i, line in enumerate(lines) if line.startswith("### The packaging build in CI"))
head, block_a, block_b = lines[:first], lines[first:second], lines[second:]
open(path, "wb").write(("\n".join(head + block_b + block_a).rstrip() + "\n")
                       .replace("\n", "\r\n").encode("utf-8"))
PYEOF
$PY tools/check-splits.py --root "$SCRATCH/reordered"; echo "check-splits exit=$?"
echo

echo "== fault: anchor-rule-removed (the anchor comparison deleted from check-docs.py)"
cp -r "$SCRATCH/clean" "$SCRATCH/rule-removed"
$PY - "$SCRATCH/rule-removed" <<'PYEOF'
import sys
root = sys.argv[1]
path = root + "/tools/check-docs.py"
data = open(path, "rb").read().decode("utf-8")
for old, new in (("target[1:] not in own_headings", "False"),
                 ("anchor not in headings(texts[relative])", "False")):
    assert old in data, old
    data = data.replace(old, new)
open(path, "wb").write(data.encode("utf-8"))
PYEOF
sed -i 's#test-runs-and-tools.md\#1-what-this-repository-actually-runs#test-runs-and-tools.md\#1-what-it-used-to-run#' \
       "$SCRATCH/rule-removed/references/testing-layers.md"
echo "-- the same broken anchor, in the copy, run by the copy's own tools (a silent"
echo "   pass is the defect a reader has to be able to see):"
(cd "$SCRATCH/rule-removed" && $PY tools/check-anchors.py); echo "check-anchors exit=$?"
echo "-- the rule's own selftest, which is the stage the suite runs:"
(cd "$SCRATCH/rule-removed" && $PY tools/check-anchors.py --selftest | grep "selftest case")
(cd "$SCRATCH/rule-removed" && $PY tools/check-anchors.py --selftest > /dev/null); echo "check-anchors --selftest exit=$?"
echo

rm -rf "$SCRATCH"
echo "scratch copies removed"
