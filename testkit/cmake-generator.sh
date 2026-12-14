#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# The generator and platform a template's build.sh configures with, so that
# build.sh and build.bat cannot ask a build folder for two different ones. The
# rule, its evidence and both orders that were run are
# references/testing-layers.md section 18.3.
#
#   build_dir="${OFXPLUGIN_BUILD_DIR:-${here}/build}"
#   . "${here}/../../testkit/cmake-generator.sh"
#   ofx_generator_args "${build_dir}" "$(ofx_build_label "${here}" "${build_dir}")"
#   cmake ... "${OFX_GENERATOR_ARGS[@]}"
#
# OFXPLUGIN_BUILD_DIR is the one variable all six templates read to move the
# folder, the same one build.bat, testkit and run-tests.sh honour.
#
# A folder is configured once and CMake refuses a later generator change, so the
# cache is read first: whichever script ran first fixes the generator for both.
# The platform is x64 for a Visual Studio generator, the one value build.bat
# passes, so a folder configured with another platform stops at the configure
# instead of being followed into a build the suite then refuses.
#
# How the folder appears in the printed line: "build" for the default one, the
# directory itself otherwise, so the line reads the same as it always has for a
# template that builds into build/.
ofx_build_label() {
  if [[ "$2" == "$1/build" ]]; then echo build; else echo "$2"; fi
}

ofx_generator_args() {
  local dir="$1" label="${2:-$1}" gen="${CMAKE_GENERATOR:-}" platform="" cached=""
  OFX_GENERATOR_ARGS=()
  if [[ -f "${dir}/CMakeCache.txt" ]]; then
    cached="$(sed -n 's/^CMAKE_GENERATOR:INTERNAL=//p' "${dir}/CMakeCache.txt" | head -1)"
    if [[ -n "${cached}" ]]; then
      gen="${cached}"
    fi
  fi
  if [[ -z "${gen}" ]]; then
    # `cmake --help` marks the default with a leading '*', then pads the line
    # with "= Generates ..." - keep the name only.
    gen="$(cmake --help 2>/dev/null | sed -n 's/^\* //p' | head -1 | sed 's/[[:space:]]*=.*//')"
  fi
  case "${gen}" in
    Visual\ Studio*) platform="x64" ;;
  esac
  if [[ -n "${cached}" ]]; then
    echo "      generator from ${label}/CMakeCache.txt: ${gen}${platform:+ (${platform})}"
  fi
  if [[ -n "${gen}" ]]; then
    OFX_GENERATOR_ARGS+=(-G "${gen}")
    if [[ -n "${platform}" ]]; then
      OFX_GENERATOR_ARGS+=(-A "${platform}")
    fi
  fi
}
