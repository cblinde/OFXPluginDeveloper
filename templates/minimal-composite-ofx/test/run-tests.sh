#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# The composite template's test: build, artifact check, host contract, goldens
# for a half blend and a full overlay, a control that must fail, and an
# install/load pass. The harness is the shared one in testkit/.
#
#   ./run-tests.sh
#   SANITIZE=address,undefined ./run-tests.sh
#   RUN_VALGRIND=0 ./run-tests.sh
#   RUN_VALGRIND=1 ./run-tests.sh
#
# Scratch output stays under <repo>/.validation/template-composite.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TPL="$(cd "${HERE}/.." && pwd)"
ROOT="$(cd "${TPL}/../.." && pwd)"
BUILD_DIR="${OFXPLUGIN_BUILD_DIR:-${TPL}/build}"
SCRATCH="${ROOT}/.validation/template-composite"
rm -rf "${SCRATCH}"
mkdir -p "${SCRATCH}"

echo "[0/9] fixture regeneration check"
python3 "${TPL}/test/make_fixture.py" --check

echo "[1/9] building the composite plug-in (and verifying the artifact)"
"${TPL}/build.sh"

OFX_FILE="$(find "${BUILD_DIR}/bundle" -name '*.ofx' -type f | head -1)"
OFX_DIR="${OFX_SOURCE_DIR:-${ROOT}/.ofx-ref}"
HARNESS="${BUILD_DIR}/contract_test"

echo "[2/9] compiling the shared contract harness (sanitizer: ${SANITIZE:-none})"
SANITIZE="${SANITIZE:-}" "${ROOT}/testkit/build-contract-test.sh" "${HARNESS}" "${OFX_DIR}"

ID_ARGS=(
  --id com.ofxplugindeveloper.colourcomposite
  --version 1.0
  --param red:double
  --param green:double
  --param blue:double
  --param opacity:double
  --clip Source
  --clip Output
)
BASE=(
  "${ID_ARGS[@]}"
  --identity
  --byte-dst-rejected
  --src-bounds-inset 2 --dst-bounds-inset 2
  --negative-pitch
  --concurrency-threads 0
)
GOLDEN_BASE=(
  "${ID_ARGS[@]}"
  --size 64x48
  --set-status-only
  --not-identity-after-set
  --concurrency-threads 0
  --src "${TPL}/test/composite-source.bin"
)

echo "[3/9] host contract: identity at opacity 0"
for profile in nuke resolve natron; do
  echo "  host profile: ${profile}"
  "${HARNESS}" "${OFX_FILE}" --host-profile "${profile}" "${BASE[@]}"
done

echo "[4/9] host refuses CPURenderSupported: the guard keeps it loading"
"${HARNESS}" "${OFX_FILE}" --host-profile resolve \
  --reject-property kOfxImageEffectPropCPURenderSupported "${BASE[@]}"

echo "[5/9] golden: colour 0.25,0.5,0.75 opacity 0.5"
"${HARNESS}" "${OFX_FILE}" "${GOLDEN_BASE[@]}" \
  --golden "${TPL}/test/golden-blend.bin" \
  --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=0.5

echo "[6/9] golden: colour 0.25,0.5,0.75 opacity 1.0, negative pitch"
"${HARNESS}" "${OFX_FILE}" --negative-pitch "${GOLDEN_BASE[@]}" \
  --golden "${TPL}/test/golden-full.bin" \
  --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=1.0

echo "[7/9] control: unblended golden must NOT match opacity 0.5"
if "${HARNESS}" "${OFX_FILE}" "${GOLDEN_BASE[@]}" \
  --golden "${TPL}/test/golden-identity.bin" \
  --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=0.5 \
  > "${SCRATCH}/control.log" 2>&1; then
  echo "  FAIL: the unblended golden matched a blended render" >&2
  exit 1
fi
grep -q "render matches the golden" "${SCRATCH}/control.log" || {
  echo "  FAIL: the control failed for another reason; see ${SCRATCH}/control.log" >&2
  exit 1
}
grep "FAIL render matches" "${SCRATCH}/control.log"

echo "[8/9] install and load the installed copy"
INSTALL_PREFIX="${SCRATCH}/install"
cmake --install "${BUILD_DIR}" --prefix "${INSTALL_PREFIX}" > "${SCRATCH}/install.log" 2>&1 || {
  cat "${SCRATCH}/install.log" >&2
  exit 1
}
INSTALLED="$(find "${INSTALL_PREFIX}/OFX/Plugins" -name "*.ofx" -type f | head -1)"
if [[ -z "${INSTALLED}" ]]; then
  echo "  FAIL: cmake --install wrote no .ofx under ${INSTALL_PREFIX}/OFX/Plugins" >&2
  exit 1
fi
echo "  ${INSTALLED}"
"${HARNESS}" "${INSTALLED}" --host-profile resolve "${BASE[@]}"

echo
echo "== [9/9] valgrind memcheck =="
WANT="${RUN_VALGRIND:-auto}"
if [[ "${WANT}" == "0" ]]; then
  echo "  skipped: RUN_VALGRIND=0"
elif [[ -n "${SANITIZE:-}" ]]; then
  echo "  skipped: sanitizer build does not run under memcheck"
elif ! command -v valgrind >/dev/null 2>&1; then
  if [[ "${WANT}" == "1" ]]; then
    echo "error: RUN_VALGRIND=1 but valgrind is not on PATH" >&2
    exit 2
  fi
  echo "  skipped: valgrind not on PATH"
else
  HARNESS_VG="${BUILD_DIR}/contract_test-memcheck"
  SANITIZE="" "${ROOT}/testkit/build-contract-test.sh" "${HARNESS_VG}" "${OFX_DIR}"
  valgrind --error-exitcode=1 --leak-check=full --show-leak-kinds=definite \
    --errors-for-leak-kinds=definite --track-origins=yes \
    "${HARNESS_VG}" "${OFX_FILE}" --host-profile resolve "${BASE[@]}" \
    > "${BUILD_DIR}/vg-resolve.log" 2>&1 || {
      echo "  FAIL: memcheck reported errors" >&2
      grep -E "ERROR SUMMARY|Invalid|uninitialised|definitely lost" \
        "${BUILD_DIR}/vg-resolve.log" | head -20 >&2
      exit 1
    }
  grep -E "contract_test:|ERROR SUMMARY|definitely lost" "${BUILD_DIR}/vg-resolve.log" \
    | sed 's/^==[0-9]*== /  /'
fi
