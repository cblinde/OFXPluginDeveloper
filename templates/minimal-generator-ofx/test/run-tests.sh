#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# The generator's test: build it (which already inspects the artifact), drive the
# shared contract harness through the host protocol in the *generator* context,
# compile the binary16 conversion test, and compare the frame against a committed
# golden in both legal image layouts.
# Two controls must fail: the same frame against the upside-down golden, and the
# same frame under a host that claims its pointer addresses the top. A comparison
# that cannot catch the flip is not the test this template exists for
# (`references/generators.md` §4).
#
#   ./run-tests.sh
#   SANITIZE=address,undefined ./run-tests.sh
#
# Two details of the harness matter for a generator and are easy to get wrong:
#
#   * `--context` wants the OFX constant's value, `OfxImageEffectContextGenerator`,
#     not the short word "generator". A short word is a valid string that Support
#     cannot map, and the run stops at DescribeInContext with kOfxStatFailed
#     before any plug-in code executes.
#   * the source clip is declared *optional* by the plug-in and still passed with
#     `--clip Source`: a generator that declares no source clip at all cannot be
#     described by the Support library (`.ofx-ref/Support/Plugins/Generator/noise.cpp:253`).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TPL="$(cd "${HERE}/.." && pwd)"
ROOT="$(cd "${TPL}/../.." && pwd)"
BUILD_DIR="${OFXPLUGIN_BUILD_DIR:-${TPL}/build}"

echo "[1/9] building the generator (and verifying the artifact)"
"${TPL}/build.sh"

OFX_FILE="$(find "${BUILD_DIR}/bundle" -name '*.ofx' -type f | head -1)"
[[ -n "${OFX_FILE}" ]] || { echo "FAIL: no .ofx in ${BUILD_DIR}/bundle" >&2; exit 1; }
OFX_DIR="${OFX_SOURCE_DIR:-${ROOT}/.ofx-ref}"
HARNESS="${BUILD_DIR}/contract_test"

HALF_TEST="$(find "${BUILD_DIR}" -name 'SolidGradient-half-test' -type f | head -1)"
[[ -n "${HALF_TEST}" ]] || { echo "FAIL: the binary16 conversion test was not built" >&2; exit 1; }
echo "[2/9] the binary16 conversion against the platform conversion"
"${HALF_TEST}"

echo "[3/9] compiling the shared contract harness (sanitizer: ${SANITIZE:-none})"
SANITIZE="${SANITIZE:-}" "${ROOT}/testkit/build-contract-test.sh" "${HARNESS}" "${OFX_DIR}"

GOLDEN="${TPL}/test/golden-gradient.bin"
[[ -f "${GOLDEN}" ]] || { echo "FAIL: ${GOLDEN} is missing; run test/make_golden.py" >&2; exit 1; }

ARGS=(
  --id com.ofxplugindeveloper.solidgradient
  --context OfxImageEffectContextGenerator
  --clip Source --clip Output
  --param topColor:rgb --param bottomColor:rgb
  --param canvasWidth:int --param canvasHeight:int
  --non-identity
  --size 64x48
  # A generator's frame depends on nothing the harness varies per thread; the
  # default 4x3 concurrency run would only repeat the same render.
  --concurrency-threads 0
)

# The two layouts a real CPU image uses: bottom-first memory (Resolve) and
# top-first memory with a negative pitch. `--image-origin top` is a host lie -
# the pointer addresses the frame's top while `bounds` still says `y1` - so a
# plug-in that draws at image positions reads back mirrored there, and it is a
# control below rather than a layout to pass (testkit/README.md §3).
echo "[4/9] the frame in the two legal image layouts"
for layout in "" "--negative-pitch"; do
  echo "  layout: ${layout:-bottom-up, positive pitch}"
  # shellcheck disable=SC2086  # ${layout} is one optional flag, split on purpose
  "${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" ${layout} --golden "${GOLDEN}"
done

echo "[5/9] the two controls must not match"
FLIPPED="$(mktemp -d)/golden-flipped.bin"
python3 "${TPL}/test/make_golden.py" --flip "${FLIPPED}" >/dev/null
if "${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --golden "${FLIPPED}" > "${BUILD_DIR}/flipped.log" 2>&1; then
  echo "FAIL: the upside-down golden matched, so the comparison cannot see a flip" >&2
  exit 1
fi
grep -q "render matches the golden" "${BUILD_DIR}/flipped.log" \
  || { echo "FAIL: the control failed for another reason; see build/flipped.log" >&2; exit 1; }
echo "  upside-down golden refused: $(grep 'FAIL render matches' "${BUILD_DIR}/flipped.log" | head -1)"

# The Top-origin host is the second control: a plug-in that trusts
# kOfxImagePropData over the row mapping draws upside down there, and the same
# golden comparison must say so.
if "${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --image-origin top --golden "${GOLDEN}"      > "${BUILD_DIR}/top-origin.log" 2>&1; then
  echo "FAIL: the top-origin host matched, so the render is not row-mapped at all" >&2
  exit 1
fi
grep -q "render matches the golden" "${BUILD_DIR}/top-origin.log"   || { echo "FAIL: the top-origin control failed for another reason; see build/top-origin.log" >&2; exit 1; }
echo "  top-origin host refused: $(grep 'FAIL render matches' "${BUILD_DIR}/top-origin.log" | head -1)"

echo
# references/generators.md §2: a mask is its own clip with its own bounds, its
# own components and its own pitch. Three runs, because they are three rules: a
# one-channel mask over the whole frame, the same mask with its bounds inset so
# the window holds pixels no mask pixel covers (those read 0), and an RGBA mask
# whose first channel is a marker and whose alpha channel carries the mask.
echo "[6/9] the mask clip: an in-bounds Alpha mask, one channel a pixel"
"${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --clip Mask --mask alpha

echo "[7/9] the mask clip: bounds inset, so the window has pixels no mask covers"
"${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --clip Mask --mask alpha --mask-inset 6

echo "[8/9] the mask clip: RGBA, where the mask is the alpha channel and not the first"
"${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --clip Mask --mask rgba

# The fourth mask run is the refusal: a mask in a component set the plug-in does
# not support (RGB) is a frame it must refuse, and nothing may be composed.
echo "[9/9] the mask clip: an unsupported RGB mask is refused and nothing is composed"
"${HARNESS}" "${OFX_FILE}" "${ARGS[@]}" --clip Mask --mask rgb

echo "OK: generator frame matches the golden in both layouts, both controls are refused,"
echo "    the documented binary16 conversion matches the platform conversion, and the"
echo "    mask clip's bounds, components and pitch are composed, and an unsupported"
echo "    mask is refused, as generators.md §2 says"
