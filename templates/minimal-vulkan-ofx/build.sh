#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# The reference build: one command, from a clean checkout, ending in proof.
#
#   templates/minimal-vulkan-ofx/build.sh              Release
#   templates/minimal-vulkan-ofx/build.sh Debug        another configuration
#   OFX_SOURCE_DIR=/path/to/openfx ./build.sh   offline / an existing checkout
#   REFERENCE_GAIN_DEFAULT=2.0 ./build.sh       a default that is not a passthrough,
#                                               so a host cannot skip render()
#
# Step 1 fetches the OpenFX tag the repository pins (OFX_Release_1.5.1) into
# .ofx-ref/ when it is not there. Step 4 does not read the source: it inspects
# the produced .ofx - exported dynamic symbols with nm, ELF headers with
# readelf, then dlopen()s it and reads the OfxPlugin struct the registration
# hook produced.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "${here}/../.." && pwd)"
config="${1:-Release}"

case "$config" in
  Debug|Release|RelWithDebInfo|MinSizeRel) ;;
  *) echo "error: unknown configuration '$config'" >&2; exit 2 ;;
esac

die() { echo "FAIL: $*" >&2; exit 1; }

# The artifact stage is written for binutils: nm for the export set and the
# undefined-symbol probe, readelf for RPATH. Neither ships with Git for Windows,
# and the build used to succeed and then die with "nm: command not found", which
# reads as a broken build. The same claims are checked by
# testkit/check-ofx-artifact.bat with dumpbin and cuobjdump - the checker
# build.bat already calls - so delegate to it instead of parsing dumpbin twice.
verify_with_dumpbin() {
  local plugin="$1" extra="${2:-}"
  local checker="${repo}/testkit/check-ofx-artifact.bat"
  [[ -f "${checker}" ]] || return 3
  command -v cmd >/dev/null 2>&1 || return 3
  case "$(uname -s 2>/dev/null || true)" in
    MINGW*|MSYS*|CYGWIN*) ;;
    *) return 3 ;;
  esac
  echo "  nm/readelf absent: verifying with dumpbin (testkit/check-ofx-artifact.bat)"
  # shellcheck disable=SC2086  # ${extra} is a single optional flag, unquoted on purpose
  cmd //c "$(cygpath -w "${checker}")" "$(cygpath -w "${plugin}")" ${extra} --strict
}


# ---------------------------------------------------------------------------
# 1. Headers
# ---------------------------------------------------------------------------
ofx_dir="${OFX_SOURCE_DIR:-${repo}/.ofx-ref}"
if [[ -f "${ofx_dir}/include/ofxImageEffect.h" && -f "${ofx_dir}/Support/Library/ofxsImageEffect.cpp" ]]; then
  echo "[1/4] OpenFX headers: ${ofx_dir}"
else
  echo "[1/4] OpenFX headers missing at ${ofx_dir}; fetching OFX_Release_1.5.1"
  command -v git >/dev/null 2>&1 || die "git is required to fetch the OpenFX headers, or set OFX_SOURCE_DIR"
  git -c advice.detachedHead=false clone -q --depth 1 --branch OFX_Release_1.5.1 \
    https://github.com/AcademySoftwareFoundation/openfx.git "${ofx_dir}" \
    || die "cannot fetch the OpenFX headers; set OFX_SOURCE_DIR to an existing checkout"
  [[ -f "${ofx_dir}/include/ofxImageEffect.h" ]] || die "${ofx_dir} is not an openfx checkout"
  echo "      fetched $(git -C "${ofx_dir}" describe --tags --always 2>/dev/null || echo 'OFX_Release_1.5.1')"
fi

# ---------------------------------------------------------------------------
# 2. Configure + build
# ---------------------------------------------------------------------------
echo "[2/4] configuring (${config})"

# Vulkan is the one dependency this template can find by itself. The SDK puts
# its headers under include/ and its shader compiler under bin/, and a machine
# that has the SDK installed should not have to be told again on the command
# line; a machine that has neither gets CMake's own message naming the two
# variables. Nothing is guessed silently: what was picked (or that nothing was)
# is printed before the configure runs.
if [[ "${OFXPLUGIN_VULKAN:-ON}" != "OFF" ]]; then
  if [[ -z "${VULKAN_INCLUDE_DIR:-}" && -n "${VULKAN_SDK:-}" ]]; then
    for candidate in "${VULKAN_SDK}/include" "${VULKAN_SDK}/Include"; do
      if [[ -f "${candidate}/vulkan/vulkan.h" ]]; then
        VULKAN_INCLUDE_DIR="${candidate}"
        break
      fi
    done
  fi
  if [[ -z "${VULKAN_SHADER_COMPILER:-}" ]]; then
    for candidate in "${VULKAN_SDK:-/nonexistent}/bin/glslc" \
                     "${VULKAN_SDK:-/nonexistent}/Bin/glslc.exe" \
                     "${VULKAN_SDK:-/nonexistent}/bin/glslang" \
                     "${VULKAN_SDK:-/nonexistent}/Bin/glslang.exe" \
                     "$(command -v glslc 2>/dev/null || true)" \
                     "$(command -v glslang 2>/dev/null || true)"; do
      # Git Bash resolves a PATH entry to `.../glslang` with no extension, and
      # CMake's EXISTS check then rejects the path the shell would have run:
      # measured, with the SDK's Bin on PATH and no VULKAN_SHADER_COMPILER, the
      # configure failed as "no shader compiler". The shell cannot tell the two
      # apart (`[[ -e .../glslang ]]` is true through the Windows layer), so the
      # extension is put back by name on the platforms that hide it.
      case "$(uname -s 2>/dev/null)" in
        MINGW*|MSYS*|CYGWIN*)
          if [[ -n "${candidate}" && "${candidate}" != *.exe ]]; then
            candidate="${candidate}.exe"
          fi
          ;;
      esac
      if [[ -n "${candidate}" && -x "${candidate}" ]]; then
        VULKAN_SHADER_COMPILER="${candidate}"
        break
      fi
    done
  fi
  echo "      vulkan: headers ${VULKAN_INCLUDE_DIR:-<not found>}, shader compiler ${VULKAN_SHADER_COMPILER:-<not found>}"
fi

# ---- generator and platform ------------------------------------------------
# A build folder is configured once: CMake refuses it when the generator or its
# platform changes afterwards. build.bat names the Visual Studio generator and
# passes -A x64, so a build.sh that let CMake choose left a cache with no
# platform, and the suite that followed died at its build step with
# "generator platform: x64 / Does not match the platform used previously".
# The cache is read first, so whichever script ran first fixes the pair for
# both; with no cache, the generator CMake would default to gets the same
# platform build.bat gives it.
gen="${CMAKE_GENERATOR:-}"
platform=""
if [[ -f "${here}/build/CMakeCache.txt" ]]; then
  cached_gen="$(sed -n 's/^CMAKE_GENERATOR:INTERNAL=//p' "${here}/build/CMakeCache.txt" | head -1)"
  cached_platform="$(sed -n 's/^CMAKE_GENERATOR_PLATFORM:INTERNAL=//p' "${here}/build/CMakeCache.txt" | head -1)"
  if [[ -n "${cached_gen}" ]]; then
    gen="${cached_gen}"
    platform="${cached_platform}"
    echo "      generator from build/CMakeCache.txt: ${gen}${platform:+ (${platform})}"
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

cmake -S "${here}" -B "${here}/build" "${gen_args[@]}" \
  -DCMAKE_BUILD_TYPE="${config}" \
  -DOFX_SOURCE_DIR="${ofx_dir}" \
  -DREFERENCE_GAIN_DEFAULT="${REFERENCE_GAIN_DEFAULT:-1.0}" \
  -DVULKAN_INCLUDE_DIR="${VULKAN_INCLUDE_DIR:-}" \
  -DVULKAN_SHADER_COMPILER="${VULKAN_SHADER_COMPILER:-}" \
  -DOFXPLUGIN_VULKAN="${OFXPLUGIN_VULKAN:-ON}" \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON >/dev/null

echo "[3/4] compiling"
# --config is what the multi-config generators (the Visual Studio one on Windows)
# read; CMAKE_BUILD_TYPE is ignored there, so without it a `build.sh Release`
# compiled Debug, linked the debug CRT and the artifact check refused
# ucrtbased.dll at load time. Single-config generators ignore the flag.
cmake --build "${here}/build" --config "${config}" --parallel

# ---------------------------------------------------------------------------
# 3. Find the artifact
# ---------------------------------------------------------------------------
ofx_file="$(find "${here}/build/bundle" -name '*.ofx' -type f | head -1)"
[[ -n "${ofx_file}" ]] || die "the build produced no .ofx inside build/bundle"

# ---------------------------------------------------------------------------
# 4. Prove the artifact, not the source
# ---------------------------------------------------------------------------
echo "[4/4] verifying ${ofx_file}"
file "${ofx_file}"

if command -v nm >/dev/null 2>&1 && command -v readelf >/dev/null 2>&1; then
exports="$(nm -D --defined-only "${ofx_file}" | awk '$2 == "T" {print $3}' | sort)"
expected=$'OfxGetNumberOfPlugins\nOfxGetPlugin'
with_set_host=$'OfxGetNumberOfPlugins\nOfxGetPlugin\nOfxSetHost'
# Two exports are the contract; OfxSetHost is the optional third that
# ofxCore.h:577 declares and a plug-in may define itself. A gate that insisted
# on two would fail the more compliant binary, so three are accepted when the
# third is OfxSetHost, and the line below says which set was found.
if [[ "${exports}" == "${expected}" ]]; then
  export_set=2
elif [[ "${exports}" == "${with_set_host}" ]]; then
  export_set=3
else
  echo "  exported text symbols:" >&2
  printf '    %s\n' "${exports:-<none>}" >&2
  echo "  expected: ${expected//$'\n'/ and }, or those plus OfxSetHost" >&2
  die "wrong set of exported entry points"
fi
echo "  exports        : ${export_set} ($(echo "${exports}" | tr '\n' ' '))"

# Strong T symbols are what the loader resolves; weak W symbols are also visible
# in the dynamic table, so count every defined dynamic symbol. The version script
# (exports.map) is what keeps this at the set above: -fvisibility=hidden alone
# leaves five weak std::vector<OFX::...> helpers exported, and a template that
# defines OfxSetHost pins three.
defined_total="$(nm -D --defined-only "${ofx_file}" | wc -l)"
echo "  dynamic symbols: ${defined_total} defined in total"
[[ "${defined_total}" == "${export_set}" ]] || die "the dynamic symbol table has ${defined_total} defined symbols, expected exactly ${export_set}"

undef_ofx="$(nm -D -u "${ofx_file}" | awk '{print $NF}' | grep -E '^(Ofx|OFX)' || true)"
[[ -z "${undef_ofx}" ]] || die "undefined OFX symbols in the module: ${undef_ofx}"
echo "  undefined OFX  : none (all host access goes through fetchSuite at runtime)"

rpath="$(readelf -d "${ofx_file}" | grep -E 'RPATH|RUNPATH' || true)"
if [[ -n "${rpath}" ]]; then
  echo "  ${rpath}"
  # shellcheck disable=SC2016  # matching the literal text $ORIGIN, not expanding it
  [[ "${rpath}" == *'$ORIGIN'* ]] || die "the module records a build-machine library path"
fi
echo "  RPATH/RUNPATH  : ${rpath:+$ORIGIN-based}${rpath:-none}"
else
  # Windows: the export set is the contract. A PE image has no dynamic symbol
  # table to count and no RPATH to inspect - the loader resolves next to the
  # module - so those two ELF-only probes are not silently skipped, they are
  # named as inapplicable.
  verify_with_dumpbin "${ofx_file}" "" \
    || die "artifact verification needs nm/readelf, or dumpbin through testkit/check-ofx-artifact.bat on Windows"
  echo "  dynamic symbols: not applicable on PE (the export set above is the check)"
  echo "  RPATH/RUNPATH  : not applicable on PE (the loader looks next to the module)"
fi

# The registration hook is only real if a loader can call it. dlopen() the
# artifact, call the entry point, and read the struct it returns.
# The project .venv first; then "command -v python3", which is not enough on
# Windows: Git Bash resolves it to the Microsoft Store stub, which prints an
# install advert and exits 49. Ask each candidate to import ctypes, which is what
# this check needs.
loader_python=""
for candidate in "${here}/../../.venv/Scripts/python.exe" "${here}/../../.venv/bin/python" python3 python; do
  if command -v "${candidate}" >/dev/null 2>&1 &&
     "${candidate}" -c 'import ctypes' >/dev/null 2>&1; then
    loader_python="${candidate}"
    break
  fi
done
[[ -n "${loader_python}" ]] || die "python3 (or python) with ctypes is required for the registration check"
"${loader_python}" - "${ofx_file}" <<'PY'
import ctypes
import sys

class OfxPlugin(ctypes.Structure):
    _fields_ = [
        ("pluginApi", ctypes.c_char_p),
        ("apiVersion", ctypes.c_int),
        ("pluginIdentifier", ctypes.c_char_p),
        ("pluginVersionMajor", ctypes.c_uint),
        ("pluginVersionMinor", ctypes.c_uint),
        ("setHost", ctypes.c_void_p),
        ("mainEntry", ctypes.c_void_p),
    ]

lib = ctypes.CDLL(sys.argv[1])
lib.OfxGetNumberOfPlugins.restype = ctypes.c_int
lib.OfxGetPlugin.restype = ctypes.POINTER(OfxPlugin)
lib.OfxGetPlugin.argtypes = [ctypes.c_int]

count = lib.OfxGetNumberOfPlugins()
if count != 1:
    sys.exit(f"FAIL: OfxGetNumberOfPlugins() = {count}, expected 1")

plugin = lib.OfxGetPlugin(0).contents
print(f"  dlopen         : OfxGetNumberOfPlugins() = {count}")
print(f"  pluginApi      : {plugin.pluginApi.decode()} (v{plugin.apiVersion})")
print(f"  identifier     : {plugin.pluginIdentifier.decode()}")
print(f"  version        : {plugin.pluginVersionMajor}.{plugin.pluginVersionMinor}")
print(f"  setHost        : {'present' if plugin.setHost else 'NULL'}")
print(f"  mainEntry      : {'present' if plugin.mainEntry else 'NULL'}")

# ofxImageEffect.h:26 defines kOfxImageEffectPluginApi as
# "OfxImageEffectPluginAPI" (no trailing 'Plugin'), and ofxsImageEffect.cpp:3021
# copies it into OfxPlugin::pluginApi with apiVersion 1 (:3022).
problems = []
if plugin.pluginApi != b"OfxImageEffectPluginAPI":
    problems.append(f"pluginApi is {plugin.pluginApi!r}, expected b'OfxImageEffectPluginAPI'")
if plugin.apiVersion != 1:
    problems.append(f"apiVersion is {plugin.apiVersion}, expected 1")
if plugin.pluginIdentifier != b"com.ofxplugindeveloper.vulkaingain":
    problems.append(f"identifier is {plugin.pluginIdentifier!r}")
if plugin.pluginVersionMajor != 1:
    problems.append(f"major version is {plugin.pluginVersionMajor}")
if not plugin.setHost:
    problems.append("OfxPlugin::setHost is NULL")
if not plugin.mainEntry:
    problems.append("OfxPlugin::mainEntry is NULL")
if problems:
    sys.exit("FAIL: " + "; ".join(problems))
PY

echo
echo "OK: ${ofx_file}"
echo "    bundle: $(dirname "$(dirname "$(dirname "${ofx_file}")")")"
