#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# The fault-injection run behind splits.log. Every fault is one edit in its own
# real copy of the tree (cp -r, no hard links) under the system temp folder; the
# tree itself is never written to.
set -u
PY=/c/Users/cblinde/AppData/Local/Programs/Python/Python310/python.exe
SCRATCH="$TEMP/splits4"
rm -rf "$SCRATCH"; mkdir -p "$SCRATCH"

echo "# The five document splits, proven lossless, 2026-12-12"
echo
echo "Host: this Windows machine, Python 3.10. Tools: tools/check-splits.py and"
echo "tools/check-docs.py. Every fault is one edit in its own real copy (cp -r, no"
echo "hard links) under the system temp folder; nothing writes into the tree."
echo
echo "## the tree as it stands"
$PY tools/check-splits.py; echo "exit=$?"
$PY tools/check-docs.py > "$SCRATCH/docs.txt" 2>&1; status=$?; tail -1 "$SCRATCH/docs.txt"; echo "exit=$status"
echo

echo "## a clean copy of the whole tree"
mkdir -p "$SCRATCH/clean"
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
$PY "$SCRATCH/clean/tools/check-splits.py" --root "$SCRATCH/clean"; echo "exit=$?"
echo

fault_tree () {
  mkdir -p "$SCRATCH/$1/references" "$SCRATCH/$1/tools"
  cp -r references/*.md "$SCRATCH/$1/references/"
  cp -r tools/doc-splits "$SCRATCH/$1/tools/"
}

for fault in dropped-line duplicated-line invented-line heading-left-behind; do
  fault_tree "$fault"
done
sed -i '6d' "$SCRATCH/dropped-line/references/test-runs-and-tools.md"
sed -i '6p' "$SCRATCH/duplicated-line/references/test-runs-and-tools.md"
cat >> "$SCRATCH/invented-line/references/test-runs-and-tools.md" <<'EOF'

A sentence the frozen copy never had, written into a part by a move that is a rewrite.
EOF
cat >> "$SCRATCH/heading-left-behind/references/testing-layers.md" <<'EOF'

## 20. What this repository actually runs

The hub kept a copy of the section that also moved.
EOF

for fault in dropped-line duplicated-line invented-line heading-left-behind; do
  echo "== fault: $fault"
  $PY tools/check-splits.py --root "$SCRATCH/$fault"; echo "exit=$?"
  echo
done

echo "== fault: hub-link-removed (the cmake hub)"
cp -r "$SCRATCH/clean" "$SCRATCH/hub-link-removed"
sed -i 's#\[`toolchain-failures.md`\](toolchain-failures.md)#`toolchain-failures.md`#' \
       "$SCRATCH/hub-link-removed/references/cmake-and-linking.md"
$PY tools/check-docs.py --root "$SCRATCH/hub-link-removed" > "$SCRATCH/hub.txt" 2>&1
status=$?; grep "toolchain-failures.md" "$SCRATCH/hub.txt" | head -2; echo "check-docs exit=$status"
$PY "$SCRATCH/hub-link-removed/tools/check-splits.py" --root "$SCRATCH/hub-link-removed"; echo "check-splits exit=$?"
echo

echo "== fault: registry-names-a-missing-part"
cp -r "$SCRATCH/clean" "$SCRATCH/registry-gone"
sed -i 's#references/test-runs-and-tools.md#references/test-runs-gone.md#' \
       "$SCRATCH/registry-gone/tools/doc-splits/splits.tsv"
$PY tools/check-docs.py --root "$SCRATCH/registry-gone" > "$SCRATCH/gone.txt" 2>&1
status=$?; grep "splits.tsv" "$SCRATCH/gone.txt" | head -2; echo "check-docs exit=$status"
if $PY tools/check-splits.py --root "$SCRATCH/registry-gone" > "$SCRATCH/reg.txt" 2>&1; then reg=0; else reg=1; fi
head -2 "$SCRATCH/reg.txt"; echo "check-splits exit=$reg"
echo

rm -rf "$SCRATCH"
echo "scratch copies removed"
