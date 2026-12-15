#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# Host-side checks for the ONNX inference plug-in. No GPU, no OFX host.
#
#   1. pipeline test: packing, whole-frame inference against a Python golden,
#      tiled inference against whole-frame, and the halo=0 negative control
#   2. sanitizers, when SANITIZE is set (address,undefined or thread)
#   3. host contract: dlopen the built .ofx and drive it through a fake host
#      (testkit/), once per host shape (nuke, resolve, natron) - the render is
#      compared against the same golden, but through the OFX API instead of
#      AiCore directly
#   4. the model a bundle ships: a copy of the built bundle, models/test_conv.onnx
#      written to Contents/Resources/model.onnx, ONNX_MODEL_PATH unset, the same
#      golden compared - the branch the reference host actually used
#   5. CPU vs CUDA frame parity: the same model rendered by the bundle under
#      test and by a copy with libonnxruntime_providers_cuda.so removed,
#      compared per channel with tools/check-parity.py (tolerance onnx-float)
#   6. bundle hygiene, when a build/ tree exists
#   7. valgrind memcheck of the contract harness, whole-frame and tiled, when
#      valgrind is installed
#
# Environment:
#   ONNXRUNTIME_ROOT  required: onnxruntime_cxx_api.h + libonnxruntime.so
#   CXX               C++17 compiler (default g++)
#   SANITIZE          value for -fsanitize, e.g. address,undefined
#   RUN_VALGRIND      auto (default) | 1 (require) | 0 (skip)
#   SUITE_THREADS     4 (default) | random - concurrent host render threads
#
# The fixtures in models/ are committed, so this needs no Python. Regenerate
# them with: python3 tools/make-test-model.py   (needs onnx + onnxruntime)

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
BUILD="${OFXPLUGIN_BUILD_DIR:-${ROOT}/build}"
SAN="${SANITIZE:-}"

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

if [[ -z "${ONNXRUNTIME_ROOT:-}" ]]; then
  echo "error: ONNXRUNTIME_ROOT is not set (see ./build.sh --help)" >&2
  exit 2
fi

# Does this root ship the CUDA provider? A CPU package has no
# libonnxruntime_providers_cuda.so, so the question answers itself there. When it
# does, a session that ends on the CPU is a broken bundle rather than a passing
# run - see require_gpu_label below.
PROVIDER_IN_ROOT=""
for candidate in "${ONNXRUNTIME_ROOT}/lib/libonnxruntime_providers_cuda.so" \
                 "${ONNXRUNTIME_ROOT}/onnxruntime/capi/libonnxruntime_providers_cuda.so" \
                 "${ONNXRUNTIME_ROOT}/bin/onnxruntime_providers_cuda.dll" \
                 "${ONNXRUNTIME_ROOT}/lib/onnxruntime_providers_cuda.dll"; do
  if [[ -f "${candidate}" ]]; then
    PROVIDER_IN_ROOT="${candidate}"
    break
  fi
done

# Called after each label check that accepts "CPU (...)". With a CPU package
# that is the expected answer; with a GPU root it means the provider did not
# load, which is exactly what a wiped build directory produces: no provider in
# the bundle, session falls back, every pixel check still passes. The suite has
# to fail there instead of going green on the CPU path.
require_gpu_label() {
  local log="$1" what="$2"
  [[ -z "${PROVIDER_IN_ROOT}" ]] && return 0
  if grep -q "label parameter 'provider' = \"CPU" "${log}"; then
    echo "  FAIL: ${PROVIDER_IN_ROOT} exists, so this root's session had to run on the" >&2
    echo "        device - and it fell back to the CPU (contract run: ${what})." >&2
    grep "label parameter 'provider'" "${log}" | sed 's/^ *//; s/^/        /' >&2
    echo "        The label's \"- fallback: <reason>\" is the load error: either the bundle" >&2
    echo "        has no provider beside the .ofx, or its CUDA imports are missing. Build" >&2
    echo "        with OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON, and point" >&2
    echo "        OFXPLUGIN_CUDA_RUNTIME_DIRS at cuDNN 9, cuBLAS, cuFFT and cudart when they" >&2
    echo "        are not under the runtime root." >&2
    exit 1
  fi
  echo "  provider label names CUDA (the runtime root ships a CUDA provider)"
}

if [[ -n "${SAN}" ]]; then
  case ",${SAN}," in
    *,address,*) export ASAN_OPTIONS="${ASAN_OPTIONS:-detect_leaks=1:strict_string_checks=1}" ;;
  esac
  case ",${SAN}," in
    *,undefined,*) export UBSAN_OPTIONS="${UBSAN_OPTIONS:-print_stacktrace=1:halt_on_error=1}" ;;
  esac
fi

echo "== [1/6] inference pipeline (cmake target ai_pipeline_test, sanitizer: ${SAN:-none}) =="
# Built by the CMake target, not by a second hard-coded compiler line: the
# source list and the ONNX Runtime flags live in CMakeLists.txt once. A
# sanitizer needs its own tree because the flags are baked in at configure time,
# and reconfiguring build/ would leave it sanitized for every later run.
if [[ -n "${SAN}" ]]; then
  TEST_BUILD="${BUILD}-sanitize"
  CMAKE_EXTRA=(-DONNXRUNTIME_ROOT="${ONNXRUNTIME_ROOT}")
  if [[ -n "${OFX_SOURCE_DIR:-}" ]]; then
    CMAKE_EXTRA+=(-DOFX_SOURCE_DIR="${OFX_SOURCE_DIR}")
  fi
  cmake -S "${ROOT}" -B "${TEST_BUILD}" "${CMAKE_EXTRA[@]}" \
    -DCMAKE_BUILD_TYPE=RelWithDebInfo \
    -DCMAKE_CXX_FLAGS="-fsanitize=${SAN} -fno-omit-frame-pointer -O1 -g" \
    -DCMAKE_EXE_LINKER_FLAGS="-fsanitize=${SAN}"
  cmake --build "${TEST_BUILD}" --target ai_pipeline_test preset_host_test --parallel
  TEST_BIN="${TEST_BUILD}/ai_pipeline_test"
  PRESET_HOST_BIN="${TEST_BUILD}/preset_host_test"
else
  if [[ ! -f "${BUILD}/CMakeCache.txt" ]]; then
    echo "error: ${BUILD} is not configured; run ./build.sh first" >&2
    exit 2
  fi
  cmake --build "${BUILD}" --target ai_pipeline_test preset_host_test --parallel
  TEST_BIN="${BUILD}/ai_pipeline_test"
  PRESET_HOST_BIN="${BUILD}/preset_host_test"
fi

# ONNX Runtime is a prebuilt, uninstrumented library here, so TSan cannot see the
# handoff inside its thread pool and reports the runtime's own allocation
# bookkeeping as a race - measured 2026-12-03 in linux.yml's thread-sanitizer job.
# testkit/tsan.supp names that one library (and says why); the suites that do not
# load it run without the file, so this repository's own code is never suppressed.
# Printed rather than implied: the log has to say what the run was allowed to ignore.
if [[ "${SAN}" == *thread* ]]; then
  TSAN_SUPP="$(cd "${ROOT}/../.." && pwd)/testkit/tsan.supp"
  if [[ -f "${TSAN_SUPP}" ]]; then
    TSAN_OPTIONS="suppressions=${TSAN_SUPP}:print_suppressions=1${TSAN_OPTIONS:+:${TSAN_OPTIONS}}"
    export TSAN_OPTIONS
    echo "TSAN_OPTIONS=${TSAN_OPTIONS}"
  fi
fi
"${TEST_BIN}" "${ROOT}/models"

echo
echo "== [2/6] host contract (dlopen + fake host) =="
BUNDLE_OFX="$(find "${BUILD}/bundle" -type f -name '*.ofx' 2>/dev/null | head -1 || true)"
if [[ -n "${BUNDLE_OFX}" ]]; then
  OFX_CHECKOUT="$(sed -n 's/^OFX_SOURCE_DIR:PATH=//p' "${BUILD}/CMakeCache.txt" 2>/dev/null | head -1 || true)"
  "${ROOT}/../../testkit/build-contract-test.sh" "${TMP}/contract_test" ${OFX_CHECKOUT:+"${OFX_CHECKOUT}"}
  echo "  ${BUNDLE_OFX#"${ROOT}"/}"
  echo "  preset buttons and hidden precision control (fake host):"
  "${PRESET_HOST_BIN}" "${BUNDLE_OFX}" "${ROOT}/test/presets/reference.preset" \
    | tee "${TMP}/preset-host.log"
  # The model is not a parameter any more: it arrives through ONNX_MODEL_PATH (or
  # from Contents/Resources/model.onnx), read once at instance creation. So
  # identity and pixels are two runs - one with no model in the environment, which
  # must report identity, and one with it set, which must render.
  MODEL_ENV="${ROOT}/models/test_conv.onnx"
  IDENTITY_ARGS=("${BUNDLE_OFX}"
    --id com.ofxplugindeveloper.onnxinference
    --param tileSize:int --param halo:int
    --clip Source --clip Output --identity --size 64x48)
  CONTRACT_ARGS=("${BUNDLE_OFX}"
    --id com.ofxplugindeveloper.onnxinference
    --param tileSize:int --param halo:int
    --clip Source --clip Output --size 64x48
    --src "${ROOT}/models/test_input.bin" --golden "${ROOT}/models/test_golden.bin"
    --set halo=2
    --roi-expand 2 --roi-context --label-param provider
    --negative-pitch --byte-dst-rejected
    --src-bounds-inset 2 --dst-bounds-inset 2)
  # Which reference, and with which bound, is a property of the reference rather
  # than one tolerance for everything: `--fuzz NAME` reads
  # models/test_golden.<NAME>.fuzz, so the CPU reference keeps its exact demand
  # (cpu.fuzz = 0) and only a reference a CUDA session cannot reproduce bit for
  # bit says 1e-05. The file itself resolves to models/test_golden-<platform>.bin
  # first, then models/test_golden.bin, so a reference rendered on another
  # platform sits beside the generic one instead of replacing it. Both decisions
  # are printed by the harness, so the log says which claim a run made.
  FUZZ=cpu
  [[ -n "${PROVIDER_IN_ROOT}" ]] && FUZZ=cuda

  # One process holds one host (OfxSetHost ignores every call after the first),
  # so each shape is a run of its own: the dumps in openfx-misc's README-hosts.txt
  # (nuke: tiles + multi-resolution + temporal access; resolve: none of them) and
  # the background renderer NatronRenderer presents (natron: tiles, isBackground=1,
  # no UI). Every window, RoI and pixel check is the same in all three.
  HOST_PROFILES=(nuke resolve natron)

  # SUITE_THREADS=random picks a different concurrent-render count per run, the
  # way FATE's threads=randomN does - a race has to show up in some run rather
  # than in the one configuration someone hard-coded.
  THREADS="${SUITE_THREADS:-4}"
  if [[ "${THREADS}" == "random" ]]; then
    THREADS=$(( (RANDOM % 4) + 1 ))
    echo "  SUITE_THREADS=random: ${THREADS} concurrent render thread(s) this run"
  fi

  for profile in "${HOST_PROFILES[@]}"; do
    echo "  host profile: ${profile} (reference fuzz: ${FUZZ})"
    # First without a model in the environment: a host on a machine that never
    # set ONNX_MODEL_PATH must be told identity, or it renders a pass-through
    # nobody asked for.
    env -u ONNX_MODEL_PATH "${TMP}/contract_test" "${IDENTITY_ARGS[@]}" \
      --host-profile "${profile}" 2>&1 | tee "${TMP}/${profile}-identity.log"
    ONNX_MODEL_PATH="${MODEL_ENV}" "${TMP}/contract_test" "${CONTRACT_ARGS[@]}" \
      --host-profile "${profile}" --fuzz "${FUZZ}" \
      --concurrency-threads "${THREADS}" | tee "${TMP}/${profile}.log"

    # The plug-in writes its execution provider into a label parameter. CUDA is
    # requested first and the CPU session is the fallback, so the value has to
    # name one of them and, when it is the fallback, carry the reason. Both are
    # accepted here: the harness cannot know which runtime a GPU machine links.
    # A CUDA session must say which arithmetic it runs: without "tf32 off" the
    # label describes a device session whose numbers nobody has pinned down.
    if ! grep -qE "label parameter 'provider' = \"(CUDA \(device 0, 1 thread, .*tf32 off|CPU)" "${TMP}/${profile}.log"; then
      echo "  FAIL: the provider label does not name an execution provider (${profile} profile)" >&2
      exit 1
    fi
    require_gpu_label "${TMP}/${profile}.log" "${profile} profile"
  done

  # The half of the provider label that a one-node Conv cannot produce: "all
  # nodes on CUDA" is what a covered model gives, "nodes left on CPU" needs a
  # node the CUDA EP does not implement, and models/cpu_node.onnx is Hardmax for
  # that reason. Without a CUDA provider in the bundle the label is CPU and the
  # question does not arise - printed as NOT VERIFIED rather than skipped.
  if [[ -f "$(dirname "${BUNDLE_OFX}")/onnxruntime_providers_cuda.so" ]]; then
    echo "  cpu-node label: models/cpu_node.onnx - Hardmax, which the CUDA EP does not implement"
    # The phrases are asserted by the harness (--label-contains), so this script
    # and the .bat ask the same question and a failure names the label it read.
    ONNX_MODEL_PATH="${ROOT}/models/cpu_node.onnx" "${TMP}/contract_test" "${BUNDLE_OFX}" \
      --id com.ofxplugindeveloper.onnxinference \
      --param tileSize:int --param halo:int \
      --clip Source --clip Output --size 64x48 \
      --label-param provider \
      --label-contains "provider=nodes left on CPU" \
      --label-contains "provider=fallback: " \
      --host-profile resolve 2>&1 | tee "${TMP}/cpunode.log"
    if [[ ${PIPESTATUS[0]} -ne 0 ]]; then
      echo "  FAIL: the CPU-node label run failed" >&2
      exit 1
    fi
  else
    echo "  NOT VERIFIED: no CUDA provider beside the .ofx, so the CPU-node half of"
    echo "    the label cannot be produced here"
  fi

  # The same pixel comparison with the plug-in's own tiling engaged: tileSize=16
  # makes the 64x48 window go through RunTiled, so the frame is assembled from
  # overlapping data rects whose disjoint cores are stitched. There the comparison
  # is a bound rather than bit-equality - the model's own per-tile arithmetic
  # need not group a neighbourhood in the same order as the whole-frame call, and
  # the harness cannot promise it by construction. Measured on this model: 0
  # deviation with halo=2
  # and 0.1875 without the context region, so 0.02 leaves an order of magnitude
  # between the check and the failure, and matches the halo-ladder threshold in
  # references/onnx-and-tensorrt.md section 4 ("The halo is measured, not guessed").
  # One list for the tiled render, used here and by the memcheck pass below:
  # the two have to ask the plug-in the same question, or memcheck covers a
  # different run than the one the suite reports.
  TILED_ARGS=(
    --id com.ofxplugindeveloper.onnxinference
    --param tileSize:int --param halo:int
    --clip Source --clip Output --size 64x48
    --set halo=2 --set tileSize=16
    --set-status-only --concurrency-threads 0 --roi-context-tolerance 0.02
  )
  echo "  tiled render (tileSize=16), tolerance 0.02:"
  ONNX_MODEL_PATH="${MODEL_ENV}" "${TMP}/contract_test" "${BUNDLE_OFX}" "${TILED_ARGS[@]}"

  # Progress, host abort and Cancel through the fake host's V1 progress suite
  # (references/progress-and-abort.md §7). tileSize=16 gives the tiled path
  # multiple work units; --set-status-only skips the gain comparison because this
  # run is about the bar and the stop paths, not the pixels. The harness runs two
  # full cycles, so both cycles have to pass the same checks.
  echo "  progress, host abort and Cancel (OfxProgressSuiteV1 only):"
  PROGRESS_ARGS=(
    --id com.ofxplugindeveloper.onnxinference
    --param tileSize:int --param halo:int
    --clip Source --clip Output --size 64x48
    --set halo=2 --set tileSize=16
    --set-status-only --concurrency-threads 0
    --progress "ONNX inference: rendering the frame"
  )
  ONNX_MODEL_PATH="${MODEL_ENV}" "${TMP}/contract_test" "${BUNDLE_OFX}" "${PROGRESS_ARGS[@]}" \
    --host-profile resolve 2>&1 | tee "${TMP}/progress.log"
else
  echo "  FAIL: no .ofx under ${BUILD}/bundle; run ./build.sh first" >&2
  exit 1
fi

echo
echo "== [3/6] the model the bundle ships (Contents/Resources, no ONNX_MODEL_PATH) =="
# The branch a user relies on, and the one no run above reaches: those set the
# variable or unset it, never ship a model. A packaging step would put the .onnx
# in Contents/Resources beside the arch directory, and the plug-in resolves it
# relative to the module it was loaded from - the part a copied or symlinked
# install breaks. So this copies the built bundle into the temp directory, writes
# the fixture where the packager would, removes the variable from the environment
# and compares the same golden. Non-identity, because a model that loads leaves
# nothing to short-circuit: if the copy is not found, isIdentity() answers true
# and the plug-in passes the frame through, which `--non-identity` fails.
ARCH_DIR="$(basename "$(dirname "${BUNDLE_OFX}")")"
BUNDLE_ROOT="${BUNDLE_OFX%/Contents/*}"
SHIPPED_ROOT="${TMP}/shipped"
cp -a "${BUNDLE_ROOT}" "${SHIPPED_ROOT}"
SHIPPED_OFX="${SHIPPED_ROOT}/Contents/${ARCH_DIR}/$(basename "${BUNDLE_OFX}")"
cp "${MODEL_ENV}" "${SHIPPED_ROOT}/Contents/Resources/model.onnx"
if [[ ! -f "${SHIPPED_OFX}" ]]; then
  echo "  FAIL: the copied bundle has no ${ARCH_DIR}/$(basename "${BUNDLE_OFX}")" >&2
  exit 1
fi
echo "  ${SHIPPED_OFX#"${TMP}"/} (model from Contents/Resources, ONNX_MODEL_PATH unset)"
env -u ONNX_MODEL_PATH "${TMP}/contract_test" "${SHIPPED_OFX}" \
  --id com.ofxplugindeveloper.onnxinference \
  --param tileSize:int --param halo:int \
  --clip Source --clip Output --size 64x48 \
  --src "${ROOT}/models/test_input.bin" --golden "${ROOT}/models/test_golden.bin" \
  --set halo=2 --non-identity --label-param provider --fuzz "${FUZZ}" \
  --host-profile resolve 2>&1 | tee "${TMP}/shipped.log"
if ! grep -qE "label parameter 'provider' = \"(CUDA \(device 0, 1 thread, .*tf32 off|CPU)" "${TMP}/shipped.log"; then
  echo "  FAIL: a bundle that ships its model still has no execution provider" >&2
  exit 1
fi
require_gpu_label "${TMP}/shipped.log" "shipped model"

echo
echo "== [4/7] CPU vs CUDA frame parity (tools/check-parity.py, tolerance onnx-float) =="
# The parity bound declared in tests/resolve/parity.py (policy: references/testing-layers.md §6): `onnx-float` was declared and unapplied,
# because a CPU-only package has no device frame and a CPU-only suite pass was
# never the same statement as the device frame. The two frames here come from
# the same bundle and the same model: the CPU copy is the built bundle with
# libonnxruntime_providers_cuda.so removed, so the only difference between the
# two sessions is the execution provider. The copy is in the temp directory,
# and the built bundle is left exactly as it is.
if [[ -z "${PROVIDER_IN_ROOT}" ]]; then
  echo "  NOT RUN: ONNXRUNTIME_ROOT ships no CUDA provider, so this root has no"
  echo "    device frame to compare with. Point ONNXRUNTIME_ROOT at the CUDA"
  echo "    package to run this step."
elif [[ -z "${BUNDLE_OFX:-}" ]]; then
  echo "  skipped: no .ofx under ${BUILD}/bundle"
else
  CPU_BUNDLE="${TMP}/parity-bundle"
  cp -a "${BUNDLE_ROOT}" "${CPU_BUNDLE}"
  find "${CPU_BUNDLE}" -type f -name 'libonnxruntime_providers_cuda.so' -delete
  CPU_OFX="${CPU_BUNDLE}/Contents/${ARCH_DIR}/$(basename "${BUNDLE_OFX}")"
  if [[ ! -f "${CPU_OFX}" ]]; then
    echo "  FAIL: the CPU copy has no ${ARCH_DIR}/$(basename "${BUNDLE_OFX}")" >&2
    exit 1
  fi
  PARITY_ARGS=(--id com.ofxplugindeveloper.onnxinference
    --param tileSize:int --param halo:int
    --clip Source --clip Output --size 64x48
    --src "${ROOT}/models/test_input.bin" --golden "${ROOT}/models/test_golden.bin"
    --set halo=2 --roi-expand 2 --roi-context --label-param provider)
  echo "  cpu frame: the same bundle with libonnxruntime_providers_cuda.so removed"
  ONNX_MODEL_PATH="${MODEL_ENV}" "${TMP}/contract_test" "${CPU_OFX}" "${PARITY_ARGS[@]}" \
    --fuzz cpu --host-profile resolve --frame-out "${TMP}/onnx-cpu.frame" \
    2>&1 | tee "${TMP}/parity-cpu.log"
  if ! grep -qE "label parameter 'provider' = \"CPU" "${TMP}/parity-cpu.log"; then
    echo "  FAIL: the copy without the provider did not run on the CPU" >&2
    exit 1
  fi
  echo "  device frame: the bundle under test"
  ONNX_MODEL_PATH="${MODEL_ENV}" "${TMP}/contract_test" "${BUNDLE_OFX}" "${PARITY_ARGS[@]}" \
    --fuzz cuda --host-profile resolve --frame-out "${TMP}/onnx-device.frame" \
    2>&1 | tee "${TMP}/parity-device.log"
  if ! grep -qE "label parameter 'provider' = \"CUDA" "${TMP}/parity-device.log"; then
    echo "  FAIL: the bundle under test did not run on the device" >&2
    exit 1
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 "${ROOT}/../../tools/check-parity.py" --cpu "${TMP}/onnx-cpu.frame" \
      --device "${TMP}/onnx-device.frame" --tolerance onnx-float \
      --json "${TMP}/onnx-parity.json"
  else
    echo "  NOT RUN: no python3, so tools/check-parity.py did not run"
  fi
fi

echo
echo "== [5/7] model fixtures =="
for f in test_conv.onnx test_input.bin test_golden.bin test_shape.txt; do
  if [[ -f "${ROOT}/models/${f}" ]]; then
    echo "  ${f}: $(stat -c%s "${ROOT}/models/${f}") bytes"
  else
    echo "  FAIL: models/${f} is missing; run tools/make-test-model.py" >&2
    exit 1
  fi
done

echo
echo "== [6/7] bundle hygiene =="
BUNDLE_OFX="$(find "${BUILD}/bundle" -type f -name '*.ofx' 2>/dev/null | head -1 || true)"
if [[ -n "${BUNDLE_OFX}" ]]; then
  EXPORTS="$(nm -D --defined-only "${BUNDLE_OFX}" | grep -c ' T ' || true)"
  NEEDED="$(readelf -d "${BUNDLE_OFX}" | grep -c 'libonnxruntime' || true)"
  RPATH="$(readelf -d "${BUNDLE_OFX}" | grep -c "\$ORIGIN" || true)"
  echo "  ${BUNDLE_OFX#"${ROOT}"/}"
  echo "  exported dynamic symbols: ${EXPORTS} (expect 2)"
  echo "  NEEDED libonnxruntime:    ${NEEDED} (expect 1)"
  echo "  RUNPATH \$ORIGIN:          ${RPATH} (expect 1)"
  if [[ "${EXPORTS}" != "2" || "${NEEDED}" != "1" || "${RPATH}" != "1" ]]; then
    echo "  FAIL: packaging regression" >&2
    exit 1
  fi
  # The texts the bundle owes, counted rather than assumed: the configure copies
  # them and refuses to finish without ONNX Runtime's, and this is the same claim
  # made against the artifact instead of the log. NVIDIA's arm applies only when
  # the provider DLLs are in the bundle, because that is when their EULA ships.
  RESOURCES="$(find "${BUILD}/bundle" -type d -name Resources -print -quit || true)"
  ONNX_TEXTS="$(find "${RESOURCES}" -maxdepth 1 -type f -name 'ONNXRuntime-*' 2>/dev/null | wc -l | tr -d ' ')"
  NVIDIA_TEXTS="$(find "${RESOURCES}" -maxdepth 1 -type f -name 'NVIDIA-*' 2>/dev/null | wc -l | tr -d ' ')"
  PROVIDED="$(find "${BUILD}/bundle" -type f \( -name 'onnxruntime_providers_cuda.dll' -o -name 'libonnxruntime_providers_cuda.so' \) -print -quit || true)"
  echo "  licence texts:            ${ONNX_TEXTS} ONNX Runtime, ${NVIDIA_TEXTS} NVIDIA"
  if [[ "${ONNX_TEXTS}" -lt 1 ]]; then
    echo "  FAIL: Contents/Resources carries no ONNX Runtime notice" >&2
    exit 1
  fi
  if [[ -n "${PROVIDED}" && "${NVIDIA_TEXTS}" -lt 1 ]]; then
    echo "  FAIL: the bundle ships onnxruntime_providers_cuda but no NVIDIA licence text" >&2
    exit 1
  fi
else
  echo "  FAIL: no .ofx under ${BUILD}/bundle; run ./build.sh first" >&2
  exit 1
fi

echo
echo "== [7/7] valgrind memcheck (contract harness, whole frame and tiled) =="
WANT="${RUN_VALGRIND:-auto}"
if [[ "${WANT}" == "0" ]]; then
  echo "  skipped: RUN_VALGRIND=0"
elif [[ -n "${SAN}" ]]; then
  echo "  skipped: a -fsanitize build does not run under memcheck"
elif ! command -v valgrind >/dev/null 2>&1; then
  if [[ "${WANT}" == "1" ]]; then
    echo "error: RUN_VALGRIND=1 but valgrind is not on PATH" >&2
    exit 2
  fi
  echo "  skipped: valgrind not on PATH"
elif [[ ! -x "${TMP}/contract_test" || -z "${BUNDLE_OFX}" ]]; then
  echo "  skipped: the contract harness did not run"
else
  # ONNX Runtime keeps a few MB in process-lifetime arenas: still reachable,
  # which is not a leak. --errors-for-leak-kinds=definite is the line that
  # matters - anything the plug-in itself drops is reported.
  ONNX_MODEL_PATH="${ROOT}/models/test_conv.onnx" \
  valgrind --error-exitcode=1 --leak-check=full --show-leak-kinds=definite \
    --errors-for-leak-kinds=definite --track-origins=yes \
    "${TMP}/contract_test" "${BUNDLE_OFX}" \
    --id com.ofxplugindeveloper.onnxinference \
    --param tileSize:int --param halo:int \
    --clip Source --clip Output --size 64x48 \
    --src "${ROOT}/models/test_input.bin" --golden "${ROOT}/models/test_golden.bin" \
    --byte-dst-rejected --src-bounds-inset 2 \
    --dst-bounds-inset 2 --set halo=2 --roi-expand 2 --roi-context \
    > "${TMP}/vg-contract.log" 2>&1 || {
      echo "  FAIL: memcheck reported errors" >&2
      grep -E "ERROR SUMMARY|Invalid|uninitialised|definitely lost" "${TMP}/vg-contract.log" | head -20 >&2
      exit 1
    }
  grep -E "ERROR SUMMARY|definitely lost|indirectly lost|possibly lost|still reachable" \
    "${TMP}/vg-contract.log" | sed 's/^==[0-9]*== /  /'

  # The tiled pass allocates the whole accumulator and its halo rings, and it is
  # the path a real render of a large frame takes -
  # so it gets its own memcheck run rather than being covered by the whole-frame
  # one. Same bound, not bit-equality: see the tolerance note above.
  echo "  tiled render under the same tool:"
  ONNX_MODEL_PATH="${ROOT}/models/test_conv.onnx" \
  valgrind --error-exitcode=1 --leak-check=full --show-leak-kinds=definite \
    --errors-for-leak-kinds=definite --track-origins=yes \
    "${TMP}/contract_test" "${BUNDLE_OFX}" "${TILED_ARGS[@]}" \
    > "${TMP}/vg-tiled.log" 2>&1 || {
      echo "  FAIL: memcheck reported errors on the tiled pass" >&2
      grep -E "ERROR SUMMARY|Invalid|uninitialised|definitely lost" "${TMP}/vg-tiled.log" | head -20 >&2
      exit 1
    }
  grep -E "contract_test:|ERROR SUMMARY|definitely lost|indirectly lost|possibly lost" \
    "${TMP}/vg-tiled.log" | sed 's/^==[0-9]*== /  /'
fi

echo
echo "all checks passed"
