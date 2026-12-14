#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# Configure and build the ONNX inference plug-in.
#
#   ./build.sh [Release|Debug|RelWithDebInfo|MinSizeRel] [install]
#
# Environment:
#   ONNXRUNTIME_ROOT   root holding include/onnxruntime_cxx_api.h and
#                      lib/libonnxruntime.so (required; see below)
#   OFX_SOURCE_DIR     existing OpenFX checkout (default: fetch OFX_Release_1.5.1)
#   OFX_INSTALL_DIR    host plug-in directory for the `install` step
#   BUILD_DIR          build directory (default: ./build)
#
# Where to get ONNX Runtime:
#   * release tarball, the documented C/C++ route:
#       https://github.com/microsoft/onnxruntime/releases
#       -> onnxruntime-linux-x64-<version>.tgz  (CPU)  ~10 MB
#   * a pip wheel, which ships the .so but NOT the headers:
#       pip download --no-deps onnxruntime -d /tmp/ort
#       cd /tmp/ort && unzip -q onnxruntime-*.whl
#     then add the headers from the same release tag (see
#     references/ai-architectures-and-runtimes.md, "Getting the runtime").

set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_TYPE="Release"
DO_INSTALL=0

for arg in "$@"; do
  case "${arg}" in
    Release|Debug|RelWithDebInfo|MinSizeRel) BUILD_TYPE="${arg}" ;;
    install) DO_INSTALL=1 ;;
    -h|--help)
      sed -n '2,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "error: unknown argument '${arg}' (try --help)" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${ONNXRUNTIME_ROOT:-}" ]]; then
  echo "error: ONNXRUNTIME_ROOT is not set." >&2
  echo "  It must contain include/onnxruntime_cxx_api.h and lib/libonnxruntime.so." >&2
  echo "  Download onnxruntime-linux-x64-<ver>.tgz from" >&2
  echo "  https://github.com/microsoft/onnxruntime/releases and extract it." >&2
  exit 2
fi

if [[ ! -f "${ONNXRUNTIME_ROOT}/include/onnxruntime_cxx_api.h" &&
      ! -f "${ONNXRUNTIME_ROOT}/onnxruntime/capi/onnxruntime_cxx_api.h" ]]; then
  echo "error: ${ONNXRUNTIME_ROOT} has no onnxruntime_cxx_api.h (include/ or onnxruntime/capi/)" >&2
  exit 2
fi

BUILD_DIR="${BUILD_DIR:-${HERE}/build}"
CMAKE_ARGS=(-S "${HERE}" -B "${BUILD_DIR}" "-DCMAKE_BUILD_TYPE=${BUILD_TYPE}"
            "-DONNXRUNTIME_ROOT=${ONNXRUNTIME_ROOT}")
if [[ -n "${OFX_SOURCE_DIR:-}" ]]; then
  CMAKE_ARGS+=("-DOFX_SOURCE_DIR=${OFX_SOURCE_DIR}")
fi
if [[ -n "${OFX_INSTALL_DIR:-}" ]]; then
  CMAKE_ARGS+=("-DOFX_INSTALL_DIR=${OFX_INSTALL_DIR}")
fi
# The CUDA bundle switches, forwarded the same way build.bat does: an exported
# OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON that never reached CMake produced a bundle
# with no provider, and the suite accepted the CPU fallback.
# The CUDA EULA and the cuDNN SLA are not beside the libraries; a provider
# bundle names the directory that holds them, and the artifact check refuses
# the bundle without them.
if [[ -n "${OFXPLUGIN_LICENCE_DIRS:-}" ]]; then
  CMAKE_ARGS+=("-DOFXPLUGIN_LICENCE_DIRS=${OFXPLUGIN_LICENCE_DIRS}")
fi
if [[ -n "${OFXPLUGIN_BUNDLE_CUDA_PROVIDER:-}" ]]; then
  CMAKE_ARGS+=("-DOFXPLUGIN_BUNDLE_CUDA_PROVIDER=${OFXPLUGIN_BUNDLE_CUDA_PROVIDER}")
fi
if [[ -n "${OFXPLUGIN_CUDA_RUNTIME_DIRS:-}" ]]; then
  CMAKE_ARGS+=("-DOFXPLUGIN_CUDA_RUNTIME_DIRS=${OFXPLUGIN_CUDA_RUNTIME_DIRS}")
fi
# The third switch had the same fault: a provider-only bundle cannot be built
# from an exported variable that never reaches CMake.
if [[ -n "${OFXPLUGIN_CUDA_FROM_HOST:-}" ]]; then
  CMAKE_ARGS+=("-DOFXPLUGIN_CUDA_FROM_HOST=${OFXPLUGIN_CUDA_FROM_HOST}")
fi

# ---- generator and platform ------------------------------------------------
# A build folder is configured once: CMake refuses it when the generator or its
# platform changes afterwards. build.bat names the Visual Studio generator and
# passes -A x64, so a build.sh that let CMake choose left a cache with no
# platform, and the suite that followed died at its build step with
# "generator platform: x64 / Does not match the platform used previously" -
# measured here on 2026-12-14 on an empty folder, this script being the one that
# still let CMake choose. The cache is read first, so whichever script ran
# first fixes the pair for both; with no cache, the generator CMake would
# default to gets the same platform build.bat gives it. The same block is in
# every other template's build.sh; the CUDA one adds that on Windows only
# build.bat's Ninja branch can pin the MSVC toolset nvcc accepts.
gen="${CMAKE_GENERATOR:-}"
platform=""
if [[ -f "${BUILD_DIR}/CMakeCache.txt" ]]; then
  cached_gen="$(sed -n 's/^CMAKE_GENERATOR:INTERNAL=//p' "${BUILD_DIR}/CMakeCache.txt" | head -1)"
  cached_platform="$(sed -n 's/^CMAKE_GENERATOR_PLATFORM:INTERNAL=//p' "${BUILD_DIR}/CMakeCache.txt" | head -1)"
  if [[ -n "${cached_gen}" ]]; then
    gen="${cached_gen}"
    platform="${cached_platform}"
    echo "      generator from ${BUILD_DIR}/CMakeCache.txt: ${gen}${platform:+ (${platform})}"
  fi
fi
if [[ -z "${gen}" ]]; then
  # `cmake --help` marks the default with a leading '*', then pads the line with
  # "= Generates ..." - keep the name only.
  gen="$(cmake --help 2>/dev/null | sed -n 's/^\* //p' | head -1 | sed 's/[[:space:]]*=.*//')"
fi
case "${gen}" in
  Visual\ Studio*) platform="${platform:-x64}" ;;
esac
gen_args=()
if [[ -n "${gen}" ]]; then gen_args+=(-G "${gen}"); fi
if [[ -n "${platform}" ]]; then gen_args+=(-A "${platform}"); fi

echo "[build] configuring (${BUILD_TYPE})"
cmake "${CMAKE_ARGS[@]}" "${gen_args[@]}"

echo "[build] compiling"
cmake --build "${BUILD_DIR}" --config "${BUILD_TYPE}" -j "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"

BUNDLE="${BUILD_DIR}/bundle/OnnxInference.ofx.bundle"
OFX_BIN="$(find "${BUNDLE}" -type f -name '*.ofx' | head -1)"
if [[ -z "${OFX_BIN}" ]]; then
  echo "error: the build produced no .ofx under ${BUNDLE}" >&2
  exit 1
fi

command -v nm >/dev/null 2>&1 || die "nm is not installed, and this step proves the artifact with it; on Windows run build.bat (dumpbin) or test/test.bat"
EXPORTED="$(nm -D --defined-only "${OFX_BIN}" | awk '$2 == "T" {print $3}' | sort)"
EXPECTED=$'OfxGetNumberOfPlugins\nOfxGetPlugin'
WITH_SET_HOST=$'OfxGetNumberOfPlugins\nOfxGetPlugin\nOfxSetHost'
if [[ "${EXPORTED}" == "${EXPECTED}" ]]; then
  EXPORT_SET=2
elif [[ "${EXPORTED}" == "${WITH_SET_HOST}" ]]; then
  EXPORT_SET=3
else
  echo "error: wrong set of exported entry points" >&2
  printf '    %s\n' "${EXPORTED:-<none>}" >&2
  echo "  expected: ${EXPECTED//$'\n'/ and }, or those plus OfxSetHost" >&2
  exit 1
fi

# Same two artifact facts the test asserts, so a plain ./build.sh cannot report
# success on a bundle a host would reject. readelf ships with the binutils the
# rest of this build already needs (nm).
if command -v readelf >/dev/null 2>&1; then
  NEEDED="$(readelf -d "${OFX_BIN}" | grep -c 'libonnxruntime' || true)"
  # shellcheck disable=SC2016  # matching the literal text $ORIGIN, not expanding it
  RUNPATH="$(readelf -d "${OFX_BIN}" | grep -cF '$ORIGIN' || true)"
  if [[ "${NEEDED}" != "1" || "${RUNPATH}" != "1" ]]; then
    echo "error: ${OFX_BIN} must need libonnxruntime once and record \$ORIGIN" >&2
    echo "       (NEEDED=${NEEDED}, \$ORIGIN entries=${RUNPATH})" >&2
    exit 1
  fi
fi

# The CUDA provider's major is what a host refuses at load: Resolve 21.2 ships
# CUDA 12, so the 1.20.1 provider (imports libcublas.so.12) loads and the 1.32.0
# one (imports 13) does not - the Windows host calls that Error 1114 and says
# nothing else. The number the bundle must satisfy is read from the host when one
# is named (OFXPLUGIN_HOST_DIR, else RESOLVE_DIR) and its own libcublas.so.<major>,
# because a driver reports the toolkit it supports, not the libraries a host
# ships. With no host the build says which default it used.
PROVIDER="$(find "$(dirname "${OFX_BIN}")" -name 'libonnxruntime_providers_cuda.so' | head -1)"
if [[ -n "${PROVIDER}" ]]; then
  HOST_CUDA_MAJOR="${OFXPLUGIN_HOST_CUDA_MAJOR:-}"
  HOST_DIR="${OFXPLUGIN_HOST_DIR:-${RESOLVE_DIR:-}}"
  if [[ -z "${HOST_CUDA_MAJOR}" && -n "${HOST_DIR}" && -d "${HOST_DIR}" ]]; then
    HOST_CUDA_MAJOR="$(python3 "${HERE}/../../tools/check-runtime.py" \
      --detect-host-major "${HOST_DIR}" 2>/dev/null || true)"
  fi
  if [[ -z "${HOST_CUDA_MAJOR}" ]]; then
    HOST_CUDA_MAJOR=12
    echo "  CUDA-major gate: 12 (no host directory given; using the major Resolve"
    echo "  ships - set OFXPLUGIN_HOST_DIR or RESOLVE_DIR to read it from a host)"
  else
    echo "  CUDA-major gate: ${HOST_CUDA_MAJOR}"
  fi
  python3 "${HERE}/../../tools/check-runtime.py" "${BUNDLE}" \
    --require-cuda-major "${HOST_CUDA_MAJOR}"
fi

echo
echo "Bundle: ${BUNDLE}"
echo "  ${OFX_BIN}"
echo "  exported dynamic symbols: ${EXPORT_SET} (2, or 3 with OfxSetHost)"
echo "  ONNX Runtime beside the .ofx: $(find "$(dirname "${OFX_BIN}")" -name 'libonnxruntime.*' | wc -l) file(s)"

if [[ "${DO_INSTALL}" == "1" ]]; then
  cmake --build "${BUILD_DIR}" --target install-bundle
fi
