cmake_minimum_required(VERSION 3.21)

# ---------------------------------------------------------------------------
# The host-dump probe (backlog row 56).
#
# A throwaway OFX plug-in whose only job is to write down what the host offers
# and what it hands over: every suite name the installed SDK knows, the host
# struct's own fields, the host property set's values, and the instance
# properties the host sets before describeInContext. It is built exactly the
# way `templates/minimal-ofx` is built - one MODULE named <Name>.ofx with no
# prefix, laid out as `<Name>.ofx.bundle/Contents/<arch>/`, plus the install
# rule that writes the `OFX/Plugins` layout a host scans - but it is C against
# the C API on purpose: no C++ Support copy, no entry-point generation, nothing
# between `describe` and the host.
#
#   cmake -S tests/resolve/host-dump -B tests/resolve/host-dump/build ^
#         -DOFX_SOURCE_DIR=Z:/Tools-DEV/OFXPluginDeveloper_Local/.ofx-ref
#   cmake --build tests/resolve/host-dump/build --config Release
#
# The bundle is then `.../build/bundle/HostDump.ofx.bundle`.
# ---------------------------------------------------------------------------

project(host-dump LANGUAGES C)

set(PLUGIN_TARGET "HostDump")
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

add_library(${PLUGIN_TARGET} MODULE "src/HostDump.c")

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

install(TARGETS ${PLUGIN_TARGET}
        RUNTIME DESTINATION "OFX/Plugins/${PLUGIN_BUNDLE}/Contents/${_ofx_arch_dir}"
        LIBRARY DESTINATION "OFX/Plugins/${PLUGIN_BUNDLE}/Contents/${_ofx_arch_dir}")

message(STATUS "OFX plugin : ${PLUGIN_TARGET}")
message(STATUS "Bundle     : ${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}")
