cmake_minimum_required(VERSION 3.21)

# ---------------------------------------------------------------------------
# The message probe (competitive-analysis.md §5.2).
#
# A throwaway plug-in whose only job is to ask the host something it may refuse
# and to write down the time and status it was given. It is built the same way
# `tests/resolve/host-dump` is - one MODULE named <Name>.ofx with no prefix,
# laid out as `<Name>.ofx.bundle/Contents/<arch>/` - and for the same reason: it
# is C against the C API, so nothing between the action and the host can answer a
# question on the host's behalf.
#
#   cmake -S tests/openfx-runner/probe -B build/openfx-runner-probe \
#         -DOFX_SOURCE_DIR=.ofx-ref
#   cmake --build build/openfx-runner-probe --config Release
#
# The bundle is then `.../bundle/MessageProbe.ofx.bundle`.
# ---------------------------------------------------------------------------

project(message-probe LANGUAGES C)

set(PLUGIN_TARGET "MessageProbe")
set(PLUGIN_BUNDLE "${PLUGIN_TARGET}.ofx.bundle")

set(OFX_SOURCE_DIR "" CACHE PATH "Existing openfx checkout; defaults to this repository's .ofx-ref")

if(NOT OFX_SOURCE_DIR)
  get_filename_component(_ofx_repo_root "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
  set(OFX_SOURCE_DIR "${_ofx_repo_root}/.ofx-ref")
endif()

if(NOT EXISTS "${OFX_SOURCE_DIR}/include/ofxImageEffect.h")
  message(FATAL_ERROR
    "OFX_SOURCE_DIR='${OFX_SOURCE_DIR}' is not an openfx checkout "
    "(include/ofxImageEffect.h not found).")
endif()

add_library(${PLUGIN_TARGET} MODULE "src/MessageProbe.c")

target_include_directories(${PLUGIN_TARGET} SYSTEM PRIVATE "${OFX_SOURCE_DIR}/include")
target_compile_features(${PLUGIN_TARGET} PRIVATE c_std_99)

# The probe's own source is held to the same level as a template's: a warning
# here is a defect in the probe, not in the vendored SDK.
if(MSVC)
  target_compile_options(${PLUGIN_TARGET} PRIVATE /W4 /WX)
  target_compile_definitions(${PLUGIN_TARGET} PRIVATE _CRT_SECURE_NO_WARNINGS)
else()
  target_compile_options(${PLUGIN_TARGET} PRIVATE -Wall -Wextra -Werror)
endif()

set_target_properties(${PLUGIN_TARGET} PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  C_EXTENSIONS OFF)

if(WIN32)
  set(_ofx_arch_dir "Win64")
elseif(APPLE)
  set(_ofx_arch_dir "MacOS")
else()
  set(_ofx_arch_dir "Linux-x86-64")
endif()
set(_ofx_bundle_arch_dir
    "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/${_ofx_arch_dir}")

# Both output properties: a MODULE target is a RUNTIME artefact under the MSVC
# generators and a LIBRARY artefact elsewhere. $<1:...> stops a multi-config
# generator from appending /Release, which no host scans for.
set_target_properties(${PLUGIN_TARGET} PROPERTIES
  PREFIX ""
  SUFFIX ".ofx"
  OUTPUT_NAME "${PLUGIN_TARGET}"
  LIBRARY_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}>"
  RUNTIME_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}>")

file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/Resources")

message(STATUS "OFX plugin : ${PLUGIN_TARGET}")
message(STATUS "Bundle     : ${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}")
