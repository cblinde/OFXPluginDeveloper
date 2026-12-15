cmake_minimum_required(VERSION 3.21)

project(onnx-inference-ofx LANGUAGES CXX)

set(PLUGIN_TARGET "OnnxInference")
set(PLUGIN_BUNDLE "${PLUGIN_TARGET}.ofx.bundle")

option(OFXPLUGIN_BUNDLE_ONNX_RUNTIME
  "Copy libonnxruntime next to the .ofx so the bundle is self-contained" ON)

# ---------------------------------------------------------------------------
# 1. OpenFX headers + Support library (same policy as the CUDA template)
# ---------------------------------------------------------------------------
option(OFXPLUGIN_REQUIRE_SDK_COMMIT
  "Fail the configure when the OpenFX SDK checkout has no readable commit (release builds)" OFF)

# ---------------------------------------------------------------------------
# Release builds: fail instead of skipping
#
# The templates degrade on purpose - a machine without a CUDA toolkit still
# configures the CPU path, and a bundle that asked for the CUDA provider
# configures with a warning when the provider is not where the search looked.
# That is right for a developer, and wrong for the build that produces a release:
# the log is green, the artifact is smaller, and nobody notices until a user
# reports that the device path never ran. openfx-io has the same switch
# (OFX_IO_REQUIRE_ALL); this is the copy of that idea for one template.
#
#   cmake -S . -B build -DOFXPLUGIN_REQUIRE_ALL=ON
#
# With it on, every place below that would warn about a component this build
# asked for stops the configure instead. What it does not do: turn on components
# nobody asked for - OFXPLUGIN_ENABLE_CUDA=OFF and
# OFXPLUGIN_BUNDLE_CUDA_PROVIDER=OFF are still honest ways to build a CPU-only
# bundle, and REQUIRE_ALL does not complain about either.
# ---------------------------------------------------------------------------
option(OFXPLUGIN_REQUIRE_ALL
  "Fail the configure instead of warning when a component this build asked for is missing (release/packaging builds)" OFF)

# One place for the choice, so a caller reading a log sees the same sentence from
# every template that uses it.
function(ofx_component_missing text)
  if(OFXPLUGIN_REQUIRE_ALL)
    message(FATAL_ERROR
      "${text}\n"
      "  OFXPLUGIN_REQUIRE_ALL=ON: this build asked for the component, so a "
      "configure that skips it would produce an artifact that is missing what "
      "the build was for. Drop the option that asked for it, or set "
      "-DOFXPLUGIN_REQUIRE_ALL=OFF if a partial build is what you want.")
  else()
    message(WARNING "${text}")
  endif()
endfunction()

set(OFX_SOURCE_DIR "" CACHE PATH "Existing openfx checkout; leave empty to fetch OFX_Release_1.5.1")

if(NOT OFX_SOURCE_DIR)
  include(FetchContent)
  # SOURCE_SUBDIR names a directory with no CMakeLists.txt, so MakeAvailable
  # populates the checkout without adding OpenFX's own project (which builds
  # its samples) to this build. It is also the non-deprecated replacement for
  # FetchContent_Populate() on CMake 3.30+ (CMP0169).
  FetchContent_Declare(openfx
    GIT_REPOSITORY https://github.com/AcademySoftwareFoundation/openfx.git
    GIT_TAG        OFX_Release_1.5.1
    GIT_SHALLOW    TRUE
    GIT_PROGRESS   TRUE
    SOURCE_SUBDIR  cmake/do-not-build)
  FetchContent_MakeAvailable(openfx)
  # CACHE ... FORCE, not a plain set: the cache entry is what the test
  # runners read the include directory from (onnx-inference-ofx's test.bat
  # greps OFX_SOURCE_DIR:PATH out of CMakeCache.txt, and the others take it
  # from the environment), and a plain set leaves that entry empty, so a fetched
  # checkout looked like no checkout at all - measured on windows.yml's suites
  # job, ONNX template, "no OFX_SOURCE_DIR in build\CMakeCache.txt".
  set(OFX_SOURCE_DIR "${openfx_SOURCE_DIR}" CACHE PATH
      "Existing openfx checkout; leave empty to fetch OFX_Release_1.5.1" FORCE)
endif()

if(NOT EXISTS "${OFX_SOURCE_DIR}/include/ofxImageEffect.h")
  message(FATAL_ERROR
    "OFX_SOURCE_DIR='${OFX_SOURCE_DIR}' is not an openfx checkout "
    "(include/ofxImageEffect.h not found).")
endif()

# ---- which SDK commit is this, exactly? -------------------------------------
# The fetch asks for tag `OFX_Release_1.5.1`, and a tag is a name, not a commit:
# it can be moved, and a shallow fetch records nothing about it. The headers and
# the Support sources that end up inside the .ofx are the thing a bug report has
# to be reproducible against, so the commit is read here, printed, written beside
# the build output and handed to a release configure that refuses to guess.
set(OFX_SDK_COMMIT "")
if(EXISTS "${OFX_SOURCE_DIR}/.git")
  execute_process(
    COMMAND git -C "${OFX_SOURCE_DIR}" rev-parse HEAD
    OUTPUT_VARIABLE _ofx_sdk_commit
    OUTPUT_STRIP_TRAILING_WHITESPACE
    ERROR_QUIET
    RESULT_VARIABLE _ofx_sdk_result)
  if(_ofx_sdk_result EQUAL 0 AND _ofx_sdk_commit MATCHES "^[0-9a-f]+$")
    string(SUBSTRING "${_ofx_sdk_commit}" 0 12 OFX_SDK_COMMIT)
  endif()
endif()
if(OFX_SDK_COMMIT)
  message(STATUS "OpenFX SDK: ${OFX_SDK_COMMIT} from '${OFX_SOURCE_DIR}'")
  file(WRITE "${CMAKE_BINARY_DIR}/openfx-sdk-commit.txt"
       "${OFX_SDK_COMMIT} ${OFX_SOURCE_DIR}\n")
elseif(OFXPLUGIN_REQUIRE_SDK_COMMIT)
  message(FATAL_ERROR
    "OFXPLUGIN_REQUIRE_SDK_COMMIT=ON but '${OFX_SOURCE_DIR}' has no .git to read a "
    "commit from. A release has to say which SDK it was built against: use a "
    "checkout, or drop the option for a build that only has to compile.")
else()
  message(STATUS
    "OpenFX SDK: commit unknown - '${OFX_SOURCE_DIR}' is not a git checkout. The "
    "build is fine; a bug report against it cannot name the headers it used.")
endif()

file(GLOB OFX_SUPPORT_SOURCES CONFIGURE_DEPENDS
  "${OFX_SOURCE_DIR}/Support/Library/*.cpp")

# OfxGetPlugin answers with whatever `OFX::ofxPlugs[nth]` happens to hold, and that
# vector is indexed unchecked: measured on this tree, an out-of-range index returned
# a non-null pointer for both nth = 1 on a one-plugin binary and nth = -1, and a
# host is allowed to walk one past the count. OFX requires NULL for any index the
# binary does not have (references/cmake-and-linking.md section 3.6). The SDK is
# vendored and pinned, so instead of editing the checkout - a silent fork nobody
# diffs - the configure generates that one translation unit with the guard added
# and the glob above leaves the original out.
set(OFXPLUGIN_ENTRY_GUARD "ON" CACHE BOOL
    "Answer OfxGetPlugin with NULL outside [0, count); OFF only shows the contract test fail")
set(_ofx_support_sources "")
set(_ofx_entry_source "")
foreach(_source IN LISTS OFX_SUPPORT_SOURCES)
  get_filename_component(_name "${_source}" NAME)
  if(_name STREQUAL "ofxsImageEffect.cpp" AND OFXPLUGIN_ENTRY_GUARD)
    set(_ofx_entry_source "${_source}")
  else()
    list(APPEND _ofx_support_sources "${_source}")
  endif()
endforeach()
if(_ofx_entry_source)
  file(READ "${_ofx_entry_source}" _ofx_entry_text)
  string(REPLACE "\r\n" "\n" _ofx_entry_text "${_ofx_entry_text}")
  set(_ofx_entry_needle [=[EXPORT OfxPlugin* OfxGetPlugin(int nth)
{
  init();
]=])
  string(FIND "${_ofx_entry_text}" "${_ofx_entry_needle}" _ofx_entry_at)
  if(_ofx_entry_at EQUAL -1)
    message(FATAL_ERROR
      "OFXPLUGIN_ENTRY_GUARD: OfxGetPlugin in '${_ofx_entry_source}' is not the "
      "shape this guard was written against. Update the needle here rather than "
      "ship an unchecked entry point.")
  endif()
  string(CONCAT _ofx_entry_guard "${_ofx_entry_needle}" [=[
  // Generated by this configure (OFXPLUGIN_ENTRY_GUARD; references/cmake-and-linking.md
  // section 3.6): OFX requires NULL for an index this binary does not have, and the
  // body below indexes the vector unchecked, so a host asking for one past the count
  // used to get whatever pointer sat there.
  if (nth < 0 || nth >= static_cast<int>(OFX::plugIDs.size())) {
    return nullptr;
  }
]=])
  string(REPLACE "${_ofx_entry_needle}" "${_ofx_entry_guard}" _ofx_entry_text "${_ofx_entry_text}")
  set(_ofx_entry_generated "${CMAKE_CURRENT_BINARY_DIR}/ofx-entry/ofxsImageEffect-guarded.cpp")
  file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/ofx-entry")
  file(WRITE "${_ofx_entry_generated}" "${_ofx_entry_text}")
  # The copy lives outside Support/Library, so the private header it includes from
  # its own directory has to come from the include path instead.
  set_source_files_properties("${_ofx_entry_generated}" PROPERTIES
    INCLUDE_DIRECTORIES "${OFX_SOURCE_DIR}/Support/Library")
  list(APPEND _ofx_support_sources "${_ofx_entry_generated}")
endif()
set(OFX_SUPPORT_SOURCES ${_ofx_support_sources})

# ---------------------------------------------------------------------------
# 2. ONNX Runtime
# ---------------------------------------------------------------------------
# The tarball and the pip wheel disagree about layout: the tarball is
# <root>/include + <root>/lib, while the wheel keeps the headers and the .so
# under onnxruntime/capi. Accept either by looking for the header in both
# places, and fail with a message that says what to download.
set(ONNXRUNTIME_ROOT "" CACHE PATH
  "ONNX Runtime root: contains include/onnxruntime_cxx_api.h and lib/libonnxruntime.so")

if(NOT ONNXRUNTIME_ROOT AND DEFINED ENV{ONNXRUNTIME_ROOT})
  set(ONNXRUNTIME_ROOT "$ENV{ONNXRUNTIME_ROOT}")
endif()

# find_path and find_library cache their answer, so pointing ONNXRUNTIME_ROOT at
# a different runtime in an existing build tree kept the old paths: the configure
# step printed the previous root's include directory and the build then failed
# with "onnxruntime_cxx_api.h: No such file or directory". Switching from the CPU
# package to the GPU one is exactly that move, so drop any cached answer that is
# not under the current root and search again. ONNXRUNTIME_DLL is the same trap
# for the bundle: the copy step kept pulling the previous root's onnxruntime.dll
# while the headers came from the new one.
#
# The test is containment, not a prefix. A cached .../ort-gpu/include/... starts
# with ".../ort", so a bare string(FIND) let a root of .../ort keep the GPU
# runtime's header path: the configure then printed the old include directory as
# if it belonged to the new root and succeeded. Only the root itself, or a real
# child (root followed by the separator), counts as still valid.
if(ONNXRUNTIME_ROOT)
  # One spelling per path before comparing: cache entries use forward slashes,
  # and a root typed with a trailing separator would never match its children.
  file(TO_CMAKE_PATH "${ONNXRUNTIME_ROOT}" _ort_root)
  string(REGEX REPLACE "/+$" "" _ort_root "${_ort_root}")
  # Windows paths are case-insensitive and CMake's comparisons are not: .../ORT
  # and .../ort name one directory, and comparing them as strings dropped a
  # cached answer that was still right and paid for a second search (measured:
  # CMAKE_FIND_DEBUG_MODE printed the find_path/find_library run for a root whose
  # only difference was letter case). Linux and macOS stay case-sensitive here,
  # because there those two spellings are two directories.
  if(WIN32)
    string(TOLOWER "${_ort_root}" _ort_root)
  endif()
  foreach(_ort_cached ONNXRUNTIME_INCLUDE_DIR ONNXRUNTIME_LIBRARY ONNXRUNTIME_DLL
                      _test_cuda_onnxruntime_providers_cuda.dll
                      _test_cuda_onnxruntime_providers_shared.dll)
    if(DEFINED ${_ort_cached})
      file(TO_CMAKE_PATH "${${_ort_cached}}" _ort_value)
      if(WIN32)
        string(TOLOWER "${_ort_value}" _ort_value)
      endif()
      string(FIND "${_ort_value}" "${_ort_root}/" _ort_at)
      if(NOT _ort_at EQUAL 0 AND NOT "${_ort_value}" STREQUAL "${_ort_root}")
        # Said out loud: a cached answer that disappears without a line here is
        # the kind of configure-time surprise that costs an hour.
        message(STATUS "Dropping cached ${_ort_cached}: it is not under ONNXRUNTIME_ROOT")
        unset(${_ort_cached} CACHE)
        unset(${_ort_cached})
      endif()
    endif()
  endforeach()
  unset(_ort_root)
endif()

find_path(ONNXRUNTIME_INCLUDE_DIR
  NAMES onnxruntime_cxx_api.h
  HINTS "${ONNXRUNTIME_ROOT}/include" "${ONNXRUNTIME_ROOT}/onnxruntime/capi"
  NO_DEFAULT_PATH)

find_library(ONNXRUNTIME_LIBRARY
  NAMES onnxruntime
  HINTS "${ONNXRUNTIME_ROOT}/lib" "${ONNXRUNTIME_ROOT}/onnxruntime/capi"
  NO_DEFAULT_PATH)

# Windows loads the runtime instead of linking it, so only the headers (and the
# DLL, checked where it is bundled) are required there. Other platforms link it.
if(NOT ONNXRUNTIME_INCLUDE_DIR)
  message(FATAL_ERROR
    "ONNX Runtime not found under ONNXRUNTIME_ROOT='${ONNXRUNTIME_ROOT}'.\n"
    "  Expected include/onnxruntime_cxx_api.h\n"
    "  (Windows: plus bin/onnxruntime.dll when bundling; the .lib is not used).\n"
    "  CPU build: https://github.com/microsoft/onnxruntime/releases -> "
    "onnxruntime-linux-x64-<ver>.tgz\n"
    "  or point ONNXRUNTIME_ROOT at the directory of a pip wheel:\n"
    "    pip download --no-deps onnxruntime -d /tmp/ort && cd /tmp/ort && "
    "unzip -q onnxruntime-*.whl\n"
    "  (a pip wheel ships the .so but not the headers; take them from the same "
    "release tag)")
elseif(NOT WIN32 AND NOT ONNXRUNTIME_LIBRARY)
  message(FATAL_ERROR
    "ONNX Runtime library not found under ONNXRUNTIME_ROOT='${ONNXRUNTIME_ROOT}'.\n"
    "  Expected lib/libonnxruntime.so (or onnxruntime/capi/ in a pip wheel).")
endif()

message(STATUS "ONNX Runtime include: ${ONNXRUNTIME_INCLUDE_DIR}")
if(WIN32)
  message(STATUS "ONNX Runtime library: not linked (loaded from beside the .ofx)")
else()
  message(STATUS "ONNX Runtime library: ${ONNXRUNTIME_LIBRARY}")
endif()

# ---------------------------------------------------------------------------
# 3. The plug-in module
# ---------------------------------------------------------------------------
set(OFXPLUGIN_OWN_SOURCES
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Plugin.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/AiCore.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/ModelRunner.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Preset.cpp")
add_library(${PLUGIN_TARGET} MODULE
  ${OFXPLUGIN_OWN_SOURCES}
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Plugin.h"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/AiCore.h"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/ModelRunner.h"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Preset.h"
  ${OFX_SUPPORT_SOURCES})

# ---------------------------------------------------------------------------
# 2.1 Warnings are errors for this template's own sources
# ---------------------------------------------------------------------------
# The Support library is vendored, pinned and not ours, so it stays at the
# compiler's default level: a warning this repository cannot fix must not fail a
# build. Everything under src/ is ours, so it builds at the strictest level and
# stops at the first warning. The SDK's headers are included as SYSTEM for the
# same reason - an unreferenced parameter inside ofxsProcessing.h is not a defect
# this repository can act on.
#
# Measured 2026-11-30, /W4 with no /WX first: 12 warnings, every one of them
# C4996 on std::getenv, all in template sources (0 in the minimal plug-in). They
# are gone because the reads moved to src/Environment.h, which returns a
# std::string instead of a pointer into the CRT's block - not because the warning
# was switched off (evidence/2026-11-30-windows/warnings-as-errors.log).
set(OFXPLUGIN_WARNINGS_AS_ERRORS "ON" CACHE BOOL
    "Compile this template's own sources at /W4 /WX (-Wall -Wextra -Werror)")
if(OFXPLUGIN_WARNINGS_AS_ERRORS)
  if(MSVC)
    set_source_files_properties(${OFXPLUGIN_OWN_SOURCES} PROPERTIES
      COMPILE_OPTIONS "/W4;/WX")
  else()
    set_source_files_properties(${OFXPLUGIN_OWN_SOURCES} PROPERTIES
      COMPILE_OPTIONS "-Wall;-Wextra;-Werror")
  endif()
endif()

target_include_directories(${PLUGIN_TARGET} PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/src")

target_include_directories(${PLUGIN_TARGET} SYSTEM PRIVATE
  "${OFX_SOURCE_DIR}/include"
  "${OFX_SOURCE_DIR}/Support/include"
  "${OFX_SOURCE_DIR}/Support/Library"
  "${ONNXRUNTIME_INCLUDE_DIR}")

target_compile_features(${PLUGIN_TARGET} PRIVATE cxx_std_17)
# The warning level is section 2.1 above, and it is per source on purpose: this
# template's own translation units compile at /W4 /WX (-Wall -Wextra -Werror),
# the vendored Support library and the ORT headers do not. A target-wide level
# here would either be overridden for those files or turn someone else's warning
# into a failed build.
# Windows must NOT link the import library. An import is resolved by module
# base name, and the loader searches the executable's directory first: in a host
# that ships its own onnxruntime.dll (Resolve 21 ships 1.13 next to
# Resolve.exe) the bundled 1.20 is never opened, GetApi(ORT_API_VERSION) returns
# null and the first ORT call access-violates. ModelRunner loads a private copy
# (onnxruntime-ofx.dll) at first use instead; ORT_API_MANUAL_INIT stops the C++
# wrapper from calling GetApi before that.
if(WIN32)
  target_compile_definitions(${PLUGIN_TARGET} PRIVATE ORT_API_MANUAL_INIT)
else()
  target_link_libraries(${PLUGIN_TARGET} PRIVATE "${ONNXRUNTIME_LIBRARY}")
endif()
target_link_libraries(${PLUGIN_TARGET} PRIVATE ${CMAKE_DL_LIBS})

set_target_properties(${PLUGIN_TARGET} PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_EXTENSIONS OFF)

# Hide everything but the two mandated entry points. Two OFX plug-ins in one
# host process each link their own copy of the Support library; without this,
# `nm -D` shows a few thousand symbols and the loader can bind one plug-in's
# symbols to the other's.
set_target_properties(${PLUGIN_TARGET} PROPERTIES
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON)

# Resolve the runtime from beside the module and never from a build-machine
# path. The token is platform-specific: dyld knows @loader_path and treats
# $ORIGIN as a literal directory name, while ELF loaders know $ORIGIN and not
# @loader_path. Windows has neither rpath nor RUNPATH; the DLL beside the .ofx
# is found by the loader's own search, so setting either there is a no-op.
if(APPLE)
  set_target_properties(${PLUGIN_TARGET} PROPERTIES
    BUILD_WITH_INSTALL_RPATH ON
    INSTALL_RPATH "@loader_path")
elseif(UNIX)
  set_target_properties(${PLUGIN_TARGET} PROPERTIES
    BUILD_WITH_INSTALL_RPATH ON
    INSTALL_RPATH "$ORIGIN")
endif()

# One bundle path for all six templates: cmake/OpenFXBundle.cmake owns the
# architecture directory, the output properties and the install side
# (see tools/check-bundles.py). A template that writes any of them itself
# is refused by tools/check-bundles.py.
# The shared bundle module is found by walking up from this file, so a template at
# any depth - templates/<name>, plugins/<name>, or a copy three directories deeper -
# reads the same cmake/OpenFXBundle.cmake. There is no absolute path and no assumed
# depth here, and -DOFX_BUNDLE_MODULE=<file> overrides the search (section 4 of
# cmake-and-linking.md).
if(NOT DEFINED OFX_BUNDLE_MODULE)
  set(_ofx_walk "${CMAKE_CURRENT_LIST_DIR}")
  while(TRUE)
    if(EXISTS "${_ofx_walk}/cmake/OpenFXBundle.cmake")
      set(OFX_BUNDLE_MODULE "${_ofx_walk}/cmake/OpenFXBundle.cmake")
      break()
    endif()
    get_filename_component(_ofx_up "${_ofx_walk}" DIRECTORY)
    if(_ofx_up STREQUAL _ofx_walk)
      break()
    endif()
    set(_ofx_walk "${_ofx_up}")
  endwhile()
endif()
if(NOT EXISTS "${OFX_BUNDLE_MODULE}")
  message(FATAL_ERROR
    "cmake/OpenFXBundle.cmake was not found above '${CMAKE_CURRENT_LIST_DIR}'; "
    "pass -DOFX_BUNDLE_MODULE=<path to cmake/OpenFXBundle.cmake>")
endif()
include("${OFX_BUNDLE_MODULE}")
ofx_bundle_layout(${PLUGIN_TARGET})
ofx_bundle_install_rule(${PLUGIN_TARGET})


if(ONNXRUNTIME_LIBRARY)
  get_filename_component(_onnx_dir "${ONNXRUNTIME_LIBRARY}" DIRECTORY)
else()
  set(_onnx_dir "${ONNXRUNTIME_ROOT}/lib")
endif()
if(WIN32)
  # The Windows package puts the import library in lib/ and the DLL in bin/.
  # Copying ${ONNXRUNTIME_LIBRARY} under the name onnxruntime.dll would produce
  # a file the loader rejects - a bundle that looks complete and fails at load.
  # Resolved here rather than in the bundling block below: the test executable
  # needs the same DLL beside it even when OFXPLUGIN_BUNDLE_ONNX_RUNTIME is OFF.
  # Not cached across configures: the value depends only on ONNXRUNTIME_ROOT,
  # and a cached hit from a previous root is exactly the stale-DLL failure the
  # root-change cleanup above exists to avoid.
  unset(ONNXRUNTIME_DLL CACHE)
  find_file(ONNXRUNTIME_DLL NAMES onnxruntime.dll
    HINTS "${ONNXRUNTIME_ROOT}/bin" "${ONNXRUNTIME_ROOT}/lib" "${_onnx_dir}"
    NO_DEFAULT_PATH)
endif()

if(OFXPLUGIN_BUNDLE_ONNX_RUNTIME)
  # Runtime only: no execution provider is bundled here, because none can be
  # built or tested on this machine. A shipping plug-in adds
  # onnxruntime_providers_cuda and the DLLs it imports (cuDNN, cuBLAS/cuBLASLt,
  # cuFFT, cudart) to the same directory, requests the provider first and falls
  # back to this CPU session - references/onnx-and-tensorrt.md section 4, which also has
  # the size budget (2.4-2.7 GB) and the error 1114/126 traps.
  #
  # Ship the file name each platform's loader actually looks for; the branches
  # below say why that name differs.
  if(WIN32)
    if(NOT ONNXRUNTIME_DLL)
      message(FATAL_ERROR
        "OFXPLUGIN_BUNDLE_ONNX_RUNTIME=ON but no onnxruntime.dll under "
        "ONNXRUNTIME_ROOT='${ONNXRUNTIME_ROOT}' (looked in bin/ and lib/).")
    endif()
    set(_onnx_copy "${ONNXRUNTIME_DLL}")
    # A private name, not "onnxruntime.dll": LoadLibrary matches an already
    # loaded module by base name, so even a full path to the bundled copy would
    # return the host's runtime. ModelRunner.cpp loads this exact name from the
    # module directory; keep the two in sync.
    set(_onnx_bundled_name "onnxruntime-ofx.dll")
  elseif(APPLE)
    # dyld records an install name of @rpath/libonnxruntime.<version>.dylib and
    # @loader_path resolves it only if the file keeps that name. find_library()
    # usually returns the unversioned symlink, so resolve it first: copying it
    # as the Linux SONAME produces a bundle whose lookup cannot succeed.
    get_filename_component(_onnx_real "${ONNXRUNTIME_LIBRARY}" REALPATH)
    get_filename_component(_onnx_bundled_name "${_onnx_real}" NAME)
    set(_onnx_copy "${_onnx_real}")
  else()
    # Linux: the binary records NEEDED libonnxruntime.so.1 (the SONAME), so ship
    # exactly that name. Globbing libonnxruntime.so* would copy the symlink and
    # its target, which is how a bundle quietly doubles in size.
    set(_onnx_copy "${ONNXRUNTIME_LIBRARY}")
    set(_onnx_bundled_name "libonnxruntime.so.1")
  endif()
  # A target that always runs, not POST_BUILD on the plug-in: POST_BUILD fires on
  # relink, so re-pointing ONNXRUNTIME_ROOT at a package with the same file names
  # left the old runtime in the bundle until something relinked (third feedback
  # pass, section 8.6; `packaging-and-install.md` §2). `copy`, not
  # `copy_if_different`: that one compares timestamps, so a package unpacked
  # earlier than the last build leaves the previous package's DLLs in place - a
  # 1.32.0 provider stayed in a bundle the configure line reported as 642 MB of
  # 1.20.1 (measured 2026-11-27). VERBATIM keeps the generator expression literal.
  add_custom_target(onnx_stage_runtime ALL
    COMMAND "${CMAKE_COMMAND}" -E copy
            "${_onnx_copy}"
            "$<TARGET_FILE_DIR:${PLUGIN_TARGET}>/${_onnx_bundled_name}"
    COMMENT "Bundling ONNX Runtime next to the .ofx as ${_onnx_bundled_name}"
    VERBATIM)
  add_dependencies(onnx_stage_runtime ${PLUGIN_TARGET})
endif()

# ---------------------------------------------------------------------------
# 3b. CUDA execution provider (optional; off by default)
# ---------------------------------------------------------------------------
# The session asks for the CUDA provider before it is created
# (ModelRunner::AppendCudaProvider) and falls back to the CPU session. What
# makes that request succeed on a user's machine is packaging, not code: the
# provider and everything it imports has to sit beside the .ofx, because the
# host process resolves those imports there and nowhere else. This option copies
# them; leave it OFF for a CPU-only bundle.
#
# Cost, measured on one RTX 3060 / CUDA 12 machine (**[V]** since 2026-11-27, the
# sizes and the renders alike):
#   * onnxruntime_providers_cuda alone: 642.5 MiB, and 597 MiB of that is
#     .nv_fatbin - 775 kernels (155 each for sm_60/61/70/75/80) plus PTX, so the
#     number is NVIDIA's fat binary, not this plug-in's code (10.6 MiB of .text);
#   * with cuDNN 9 + cuBLAS/cuBLASLt 12 + cuFFT + cudart: a 2.4-2.7 GB bundle.
# That is a product decision - one download for everyone - not a build trick.
#
# The two load failures this block exists to avoid:
#   * 1114 (DllMain could not initialise): a plug-in that LoadLibrary()s
#     onnxruntime_providers_cuda itself. Its DllMain needs the mailbox that only
#     the ORT core sets, so it fails when preloaded; ORT loads it beside the core
#     by itself. Never preload the provider - preload the imports below, if
#     anything.
#   * 126 (ERROR_MOD_NOT_FOUND): the provider is present but one of its imports
#     is not. It imports cuFFT even for a model with no FFT in it, so a bundle
#     missing libcufft/cufft64_*.dll refuses to load with nothing in the host UI
#     to explain it. Missing files therefore produce a warning that names the
#     consequence.
#
# Windows caveat, and it is the reason this option is not simply "turn it on":
# the core runtime is shipped as onnxruntime-ofx.dll (see section 3) so that the
# host's own onnxruntime.dll cannot win the base-name match. A provider DLL
# still imports "onnxruntime.dll" by that exact name, so on a host that has ORT
# loaded (Resolve 21 ships 1.13) the provider binds to the host's runtime and the
# mismatch in references/onnx-and-tensorrt.md section 4 comes back. On Windows the honest
# arrangements are a sidecar process for the GPU runtime, or a host that does not
# preload ORT - not a rename. On Linux the core keeps its SONAME, so the copy
# below is consistent and unaffected.
set(OFXPLUGIN_LICENCE_DIRS "" CACHE STRING
  "Directories to search for the licence texts the runtime packages do not keep beside their libraries - NVIDIA's CUDA EULA and the cuDNN SLA; semicolon-separated. Needed when OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON, because check-ofx-artifact refuses a bundle that ships onnxruntime_providers_cuda without one")

option(OFXPLUGIN_BUNDLE_CUDA_PROVIDER
  "Copy onnxruntime_providers_cuda and the CUDA libraries it imports next to the .ofx (Linux and Windows; macOS warns and skips)" OFF)
option(OFXPLUGIN_CUDA_FROM_HOST
  "Copy only the CUDA provider and its shared library: use the host's cuDNN/cuBLAS/cuFFT/cudart instead of shipping copies (Linux and Windows)" OFF)
set(OFXPLUGIN_CUDA_RUNTIME_DIRS "" CACHE STRING
  "Extra directories to search for the CUDA provider and its imports (semicolon-separated)")

if(OFXPLUGIN_CUDA_FROM_HOST AND NOT OFXPLUGIN_BUNDLE_CUDA_PROVIDER)
  message(WARNING
    "OFXPLUGIN_CUDA_FROM_HOST=ON without OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON: no "
    "provider is copied, so the switch has nothing to apply to.")
endif()

if(OFXPLUGIN_BUNDLE_CUDA_PROVIDER)
  if(APPLE)
    message(WARNING
      "OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON has no effect on macOS: CUDA is not "
      "available there and OFX hosts expose Metal/OpenCL instead. The session "
      "will keep falling back to the CPU.")
  else()
    if(NOT OFXPLUGIN_BUNDLE_ONNX_RUNTIME)
      message(WARNING
        "OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON while OFXPLUGIN_BUNDLE_ONNX_RUNTIME=OFF: "
        "the provider would be copied without the runtime it registers itself "
        "with. Enable both, or neither.")
    endif()

    # Search order: what the caller names, then the usual CUDA layouts, then the
    # ONNX Runtime root - a -gpu package keeps the providers in bin/ or lib/.
    set(_cuda_dirs ${OFXPLUGIN_CUDA_RUNTIME_DIRS})
    foreach(_env CUDA_PATH CUDA_HOME CUDNN_HOME)
      if(DEFINED ENV{${_env}})
        list(APPEND _cuda_dirs "$ENV{${_env}}/bin" "$ENV{${_env}}/lib64" "$ENV{${_env}}/lib")
      endif()
    endforeach()
    list(APPEND _cuda_dirs
      "${ONNXRUNTIME_ROOT}/bin" "${ONNXRUNTIME_ROOT}/lib"
      "/usr/local/cuda/bin" "/usr/local/cuda/lib64"
      "/usr/lib/x86_64-linux-gnu" "/usr/lib/aarch64-linux-gnu")
    list(REMOVE_DUPLICATES _cuda_dirs)

    # First file matching any of the given patterns in any search directory.
    # A function, so each call gets its own loop variables.
    function(ofx_pick_cuda_file out_var)
      foreach(_pattern IN LISTS ARGN)
        foreach(_dir IN LISTS _cuda_dirs)
          if(NOT IS_DIRECTORY "${_dir}")
            continue()
          endif()
          file(GLOB _hits "${_dir}/${_pattern}")
          if(_hits)
            list(GET _hits 0 _hit)
            set(${out_var} "${_hit}" PARENT_SCOPE)
            return()
          endif()
        endforeach()
      endforeach()
      set(${out_var} "" PARENT_SCOPE)
    endfunction()

    if(WIN32)
      set(_provider_patterns onnxruntime_providers_cuda.dll)
      set(_shared_patterns onnxruntime_providers_shared.dll)
      # cuDNN 9 is one dispatcher (cudnn64_9.dll) plus components it loads by base
      # name (cudnn_graph64_9.dll, cudnn_ops64_9.dll, ...). The provider imports
      # only the dispatcher, so a glob for that one file produced a bundle that
      # exits 127 inside the provider - a crash, not the CPU fallback the label
      # promises. Every component in the same directory travels.
      set(_cudnn_patterns cudnn*64_*.dll)
      set(_cublas_patterns cublas64_*.dll)
      set(_cublaslt_patterns cublasLt64_*.dll)
      set(_cufft_patterns cufft64_*.dll)
      set(_cudart_patterns cudart64_*.dll)
    else()
      set(_provider_patterns libonnxruntime_providers_cuda.so)
      set(_shared_patterns libonnxruntime_providers_shared.so)
      set(_cudnn_patterns libcudnn.so.*)
      set(_cublas_patterns libcublas.so.*)
      set(_cublaslt_patterns libcublasLt.so.*)
      set(_cufft_patterns libcufft.so.*)
      set(_cudart_patterns libcudart.so.*)
    endif()

    ofx_pick_cuda_file(_cuda_provider ${_provider_patterns})
    ofx_pick_cuda_file(_cuda_shared ${_shared_patterns})
    # A list, because cuDNN is not one file on Windows. Linux keeps one entry: the
    # SONAME chain resolves the rest from the directory the .so sits in.
    set(_cuda_cudnn_list)
    if(WIN32)
      foreach(_dir IN LISTS _cuda_dirs)
        if(IS_DIRECTORY "${_dir}")
          file(GLOB _cudnn_hits "${_dir}/${_cudnn_patterns}")
          list(APPEND _cuda_cudnn_list ${_cudnn_hits})
        endif()
      endforeach()
      list(REMOVE_DUPLICATES _cuda_cudnn_list)
    else()
      # cuDNN 9 on Linux is also more than one file: the dispatcher and its
      # component libraries (libcudnn_ops, libcudnn_graph, ...). Take every
      # SONAME-style file (one major component after .so) so the provider's
      # dlopen calls find the components, not only the dispatcher.
      foreach(_dir IN LISTS _cuda_dirs)
        if(IS_DIRECTORY "${_dir}")
          file(GLOB _cudnn_hits "${_dir}/libcudnn*.so.*")
          foreach(_hit IN LISTS _cudnn_hits)
            get_filename_component(_hit_name "${_hit}" NAME)
            if(_hit_name MATCHES "^libcudnn.*\\.so\\.[0-9]+$")
              list(APPEND _cuda_cudnn_list "${_hit}")
            endif()
          endforeach()
        endif()
      endforeach()
      list(REMOVE_DUPLICATES _cuda_cudnn_list)
      if(NOT _cuda_cudnn_list)
        ofx_pick_cuda_file(_cudnn_hit ${_cudnn_patterns})
        if(_cudnn_hit)
          list(APPEND _cuda_cudnn_list "${_cudnn_hit}")
        endif()
      endif()
    endif()
    if(_cuda_cudnn_list)
      set(_have_cudnn TRUE)
    else()
      set(_have_cudnn FALSE)
    endif()
    ofx_pick_cuda_file(_cuda_cublas ${_cublas_patterns})
    ofx_pick_cuda_file(_cuda_cublaslt ${_cublaslt_patterns})
    ofx_pick_cuda_file(_cuda_cufft ${_cufft_patterns})
    ofx_pick_cuda_file(_cuda_cudart ${_cudart_patterns})

    # ---- which CUDA major does this provider want? -------------------------
    # The host answers this question at load time, with error 1114 and nothing in
    # its log that names the file. The names of the provider's imports are ASCII
    # inside the binary (`cublas64_12.dll` / `libcublas.so.12`), so a string scan
    # answers it here: a host that ships CUDA 12 refuses a provider that imports
    # cuBLAS 13, and this line is the only place that says so before a render.
    # Measured 2026-11-26 and 2026-11-27: the 1.20.1 provider imports cuBLAS 12,
    # which Resolve 21.2 ships and loads; the 1.32.0 provider imports cuBLAS 13,
    # so it loads only in a process that can resolve that major. On a machine
    # with the CUDA 13 toolkit on PATH it did load and run in Resolve, which is
    # not Resolve's own stack accepting 13 - a Resolve-only install has no
    # cublas64_13.dll and fails with 1114.
    set(_provider_cuda_major "")
    if(_cuda_provider)
      foreach(_cuda_major_pattern "cublas64_[0-9]+\\.dll" "libcublas\\.so\\.[0-9]+")
        if(NOT _provider_cuda_major)
          file(STRINGS "${_cuda_provider}" _cuda_major_hit
               REGEX "${_cuda_major_pattern}" LIMIT_COUNT 1)
          if(_cuda_major_hit)
            string(REGEX MATCH "cublas64_[0-9]+|libcublas\\.so\\.[0-9]+"
                   _cuda_major_token "${_cuda_major_hit}")
            if(_cuda_major_token)
              string(REGEX REPLACE ".*[._]" "" _provider_cuda_major "${_cuda_major_token}")
            endif()
          endif()
        endif()
      endforeach()
    endif()
    if(_provider_cuda_major)
      message(STATUS
        "CUDA provider bundle: the provider imports cuBLAS ${_provider_cuda_major}. "
        "A host must resolve CUDA ${_provider_cuda_major} or it refuses the plug-in "
        "at load (error 1114, the DLL initialisation routine failed). Pairs measured "
        "here: 1.20.1 -> cuBLAS 12, which Resolve 21.2.0.5 ships; 1.32.0 -> cuBLAS 13, "
        "which it does not - that one loads only if CUDA 13 is on the search path. "
        "Check a built bundle with "
        "tools/check-runtime.py <root> --require-cuda-major <host major>.")
    endif()

    if(NOT _cuda_provider)
      ofx_component_missing(
        "OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON but no onnxruntime_providers_cuda was "
        "found in: ${_cuda_dirs}. Nothing is copied: the session keeps falling "
        "back to the CPU. A GPU build needs the -gpu package of ONNX Runtime, or "
        "set OFXPLUGIN_CUDA_RUNTIME_DIRS to the directory that has it.")
    endif()

    # Missing imports are a warning, not an error: a source tree without a CUDA
    # runtime still has to configure. The message names the load error it causes.
    function(ofx_warn_missing_cuda label found)
      if(NOT ${found})
        ofx_component_missing(
          "OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON: ${label} not found in "
          "${_cuda_dirs}. onnxruntime_providers_cuda imports it, so a bundle "
          "without it fails with error 126 (module not found) instead of "
          "reporting a missing file.")
      endif()
    endfunction()
    ofx_warn_missing_cuda("onnxruntime_providers_shared" _cuda_shared)
    # A provider-only bundle needs nothing beside the provider: the host's stack
    # is what its imports resolve to, so a missing CUDA file here is the point,
    # not a warning.
    if(NOT OFXPLUGIN_CUDA_FROM_HOST)
      ofx_warn_missing_cuda("cuDNN (libcudnn / cudnn*64_*.dll)" _have_cudnn)
      ofx_warn_missing_cuda("cuBLAS (libcublas / cublas64_*.dll)" _cuda_cublas)
      ofx_warn_missing_cuda("cuBLASLt (libcublasLt / cublasLt64_*.dll)" _cuda_cublaslt)
      ofx_warn_missing_cuda("cuFFT (libcufft / cufft64_*.dll)" _cuda_cufft)
      ofx_warn_missing_cuda("CUDA runtime (libcudart / cudart64_*.dll)" _cuda_cudart)
    endif()

    # Provider-only bundle (F30). A host that ships CUDA has its own cuDNN,
    # cuBLAS, cuFFT and cudart loaded before the first render, and Windows resolves
    # an import by base name: our copies would be a second module under a name the
    # host already owns, of whatever minor version we shipped (F26, F32). Shipping
    # none of them removes the possibility instead of guarding against it - the
    # provider imports whatever the host has. The bundle is ~60 % smaller too.
    #
    # The runtime guard in ModelRunner is still what makes the full bundle behave
    # on such a host; this option is the packaging answer, not a substitute.
    if(OFXPLUGIN_CUDA_FROM_HOST)
      # Named from the provider, not from a hard-coded 12: a 1.32.0 provider in a
      # provider-only bundle needs cuBLAS 13, and the message used to promise a
      # CUDA 12 host that the host would then be refused by.
      if(_provider_cuda_major)
        set(_host_cuda "cuBLAS/cuBLASLt ${_provider_cuda_major} and the CUDA "
                       "${_provider_cuda_major} runtime")
      else()
        set(_host_cuda "the CUDA stack its imports name")
      endif()
      message(STATUS
        "CUDA provider bundle: provider only (OFXPLUGIN_CUDA_FROM_HOST=ON). The "
        "host must supply cuDNN 9, ${_host_cuda} and cuFFT; the bundle ships "
        "none of them, so it cannot create a second copy of a base name the host "
        "has loaded.")
      set(_cuda_cudnn_list "")
      set(_cuda_cublas "")
      set(_cuda_cublaslt "")
      set(_cuda_cufft "")
      set(_cuda_cudart "")
    endif()

    # ---- does the copied cuBLAS match what the provider imports? -----------
    # Two ways to get a bundle that cannot load: a provider from one ORT package
    # and cuBLAS from another toolkit directory, or a stale
    # OFXPLUGIN_CUDA_RUNTIME_DIRS in the cache pointing at the other CUDA major.
    # Both produce a bundle whose filenames look right; this is the line that
    # notices, and it costs no extra copy.
    if(_provider_cuda_major AND _cuda_cublas AND NOT OFXPLUGIN_CUDA_FROM_HOST)
      string(REGEX MATCH "cublas64_([0-9]+)|libcublas\\.so\\.([0-9]+)"
             _cuda_copied_match "${_cuda_cublas}")
      if(_cuda_copied_match)
        string(REGEX REPLACE ".*[._]" "" _cuda_copied_major "${_cuda_copied_match}")
        if(NOT _cuda_copied_major STREQUAL _provider_cuda_major)
          ofx_component_missing(
            "CUDA provider bundle: the provider imports cuBLAS "
            "${_provider_cuda_major}, but the cuBLAS copied beside it is "
            "${_cuda_copied_major} (${_cuda_cublas}). Every configure that "
            "changes the CUDA major needs a fresh build directory or a corrected "
            "-DOFXPLUGIN_CUDA_RUNTIME_DIRS: the option is cached and is searched "
            "first, so the core and the provider can come from different "
            "packages and the bundle still looks complete.")
        endif()
      endif()
    endif()

    # Copy under the name each library already has: the provider's import table
    # holds those names, so a rename here would be the same failure the core's
    # private name exists to avoid - only with no way for ORT to find it.
    set(_cuda_bytes 0)
    set(_cuda_count 0)
    set(_cuda_files "${_cuda_provider}" "${_cuda_shared}" ${_cuda_cudnn_list}
                    "${_cuda_cublas}" "${_cuda_cublaslt}" "${_cuda_cufft}"
                    "${_cuda_cudart}")
    # One entry per file the bundle will hold, decided by its NAME - because that
    # is what the copy uses as the target. The known way to get two: a caller
    # directory spelled differently from one the search adds itself (`.../bin` vs
    # `.../BIN`, which are one directory on Windows), so each glob returns the same
    # library under a second path string. copy_if_different skipped the repeat, the
    # count did not: passing `.../LIB;.../BIN` made the same configure report 26
    # files, 2115 MB for a bundle that holds 16 CUDA files and 1540 MB, and that
    # number is what a size decision is made on. A plain path de-duplication is
    # not enough here - the two strings differ.
    set(_cuda_unique)
    set(_cuda_names)
    foreach(_cuda_entry IN LISTS _cuda_files)
      if(NOT _cuda_entry)
        continue()
      endif()
      get_filename_component(_cuda_entry_name "${_cuda_entry}" NAME)
      set(_cuda_key "${_cuda_entry_name}")
      if(WIN32)
        string(TOLOWER "${_cuda_key}" _cuda_key)
      endif()
      list(FIND _cuda_names "${_cuda_key}" _cuda_already)
      if(_cuda_already EQUAL -1)
        list(APPEND _cuda_names "${_cuda_key}")
        list(APPEND _cuda_unique "${_cuda_entry}")
      endif()
    endforeach()
    set(_cuda_files "${_cuda_unique}")
    foreach(_file IN LISTS _cuda_files)
      if(NOT _file)
        continue()
      endif()
      get_filename_component(_name "${_file}" NAME)
      file(SIZE "${_file}" _size)
      math(EXPR _cuda_bytes "${_cuda_bytes} + ${_size}")
      math(EXPR _cuda_count "${_cuda_count} + 1")
      # Same rule as the runtime above: an always-run target, so a provider that
      # changed on disk is staged without waiting for a relink (section 8.6).
      add_custom_target(onnx_stage_cuda_${_cuda_count} ALL
        COMMAND "${CMAKE_COMMAND}" -E copy "${_file}"
                "$<TARGET_FILE_DIR:${PLUGIN_TARGET}>/${_name}"
        COMMENT "Bundling ${_name} for the CUDA execution provider"
        VERBATIM)
      add_dependencies(onnx_stage_cuda_${_cuda_count} ${PLUGIN_TARGET})
    endforeach()
    if(_cuda_count GREATER 0)
      # Say the size at configure time: the number is the reason this is a
      # product decision and not a default.
      math(EXPR _cuda_mb "${_cuda_bytes} / 1048576")
      message(STATUS
        "CUDA provider bundle: ${_cuda_count} file(s), ${_cuda_mb} MB")
    endif()
  endif()
else()
  # A rebuild with the provider switched off must not keep what a previous
  # configure copied: the bundle would still load CUDA, the session would run on
  # the device from a CPU-only root, and the exact CPU golden would then fail by
  # a rounding the label cannot show. Measured 2026-12-06: a tree built against
  # the CUDA package and reconfigured against the CPU one kept all 16 CUDA
  # files, reported a CUDA label, and failed `render matches the golden` by one
  # code value at 0.301947 vs 0.301947 (psnr 162.9 dB).
  #
  # Pruned by the names this template copies when the option is on, in both the
  # Windows (`cudnn64_9.dll`) and the POSIX (`libcudnn.so.9`) spelling, and by
  # nothing else: the runtime under its private name, the .ofx and a file nobody
  # here wrote stay. The NVIDIA notices go with the libraries they cover, because
  # a CPU-only bundle that ships them claims terms for files it does not carry.
  # A fresh tree has none of these files, so this is a no-op there.
  set(_stale_files)
  foreach(_pattern IN ITEMS
      "cudnn*" "cublas*" "cublasLt*" "cufft*" "cudart*"
      "libcudnn*" "libcublas*" "libcublasLt*" "libcufft*" "libcudart*"
      "onnxruntime_providers_*")
    file(GLOB _stale_hits "${_ofx_bundle_arch_dir}/${_pattern}")
    if(_stale_hits)
      list(APPEND _stale_files ${_stale_hits})
    endif()
  endforeach()
  file(GLOB _stale_notices
       "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/Resources/NVIDIA-*")
  if(_stale_notices)
    list(APPEND _stale_files ${_stale_notices})
  endif()
  if(_stale_files)
    # Deduplicated before the count: `cublas*` and `cublasLt*` are two globs
    # for one file, and the first run of this block said 19 for the 18 it
    # removed (measured 2026-12-06).
    list(REMOVE_DUPLICATES _stale_files)
    list(LENGTH _stale_files _stale_count)
    file(REMOVE ${_stale_files})
    message(STATUS
      "CUDA provider bundle: OFF - removed ${_stale_count} stale file(s) a "
      "previous configure copied, so this bundle ships what this configuration "
      "asked for and not what the last one did")
  endif()
endif()

# ---------------------------------------------------------------------------
# 3b. Licence texts the bundle owes
# ---------------------------------------------------------------------------
# A shipped bundle carries ONNX Runtime's MIT notice and, with NVIDIA's
# libraries, their EULA and SLA (packaging-and-install.md section 2 says what the
# terms ask for). The build copied binaries and no text at all, so the shipper
# had to remember both. This copies whatever licence file lies beside what was
# copied, into Contents/Resources, and names it in the configure log.
#
# A configure, not a POST_BUILD: the texts do not depend on a successful compile,
# and a configure that is run on a machine without a CUDA toolkit still has to
# say what its bundle would be missing.
#
# ONNX Runtime's own MIT text is committed in `licenses/` and copied from there
# first. That is the fix for a hole the first version of this block had: a release
# zip unpacked into include/ and bin/ keeps its LICENSE in the package root, and a
# bare tree such as a four-directory unpack has none at all - the log then read
# "none found beside the runtime" and the bundle shipped MIT code with no notice.
# The text is MIT, so committing it is allowed, and it makes the ONNX side of the
# ledger independent of how the runtime was unpacked.
set(_licence_resources
  "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/Resources")
set(_licence_onnx_dirs "${CMAKE_CURRENT_SOURCE_DIR}/licenses")
if(ONNXRUNTIME_ROOT)
  list(APPEND _licence_onnx_dirs "${ONNXRUNTIME_ROOT}")
  # The package root above bin/: a release zip keeps its texts there.
  get_filename_component(_onnx_parent "${ONNXRUNTIME_ROOT}" DIRECTORY)
  if(_onnx_parent AND NOT _onnx_parent STREQUAL "${ONNXRUNTIME_ROOT}")
    list(APPEND _licence_onnx_dirs "${_onnx_parent}")
  endif()
endif()
set(_licence_nvidia_dirs)
foreach(_dir IN LISTS _cuda_dirs)
  get_filename_component(_parent "${_dir}" DIRECTORY)
  list(APPEND _licence_nvidia_dirs "${_dir}" "${_parent}")
endforeach()
# Where the terms are that no package ships: NVIDIA's CUDA EULA and the cuDNN
# SLA come with the installer, not beside the libraries, so a bundle that ships
# the provider has to be told where they are. Without this the configure warns
# and the artifact check refuses the bundle - which is the gate working, but the
# user needs a way to satisfy it that does not involve turning the gate off.
if(OFXPLUGIN_LICENCE_DIRS)
  foreach(_ld IN LISTS OFXPLUGIN_LICENCE_DIRS)
    # A -D from build.bat arrives with Windows separators, and a glob built from
    # them matches nothing: normalise before the search, not after it fails.
    file(TO_CMAKE_PATH "${_ld}" _ld)
    list(APPEND _licence_nvidia_dirs "${_ld}")
  endforeach()
endif()
set(_licence_dirs ${_licence_onnx_dirs} ${_licence_nvidia_dirs})
list(REMOVE_DUPLICATES _licence_dirs)
set(_licence_log)
set(_licence_onnx_count 0)
set(_licence_nvidia_count 0)
foreach(_dir IN LISTS _licence_dirs)
  if(NOT IS_DIRECTORY "${_dir}")
    continue()
  endif()
  # The prefix is a guess from where the file was found, not a statement about
  # its owner: two files called LICENSE would otherwise overwrite each other,
  # and the text inside is what decides what it covers.
  if(_dir IN_LIST _licence_onnx_dirs)
    set(_licence_prefix "ONNXRuntime-")
  else()
    set(_licence_prefix "NVIDIA-")
  endif()
  # Both spellings of the notices file: NVIDIA's wheels write THIRD_PARTY_NOTICES,
  # ONNX Runtime's release zip writes ThirdPartyNotices.txt.
  file(GLOB _hits
    "${_dir}/LICENSE*" "${_dir}/LICENCE*" "${_dir}/NOTICE*"
    "${_dir}/ThirdParty*" "${_dir}/THIRD_PARTY*" "${_dir}/EULA*")
  foreach(_hit IN LISTS _hits)
    if(IS_DIRECTORY "${_hit}")
      continue()
    endif()
    get_filename_component(_name "${_hit}" NAME)
    # A text, not merely a name that starts with LICENSE: globbing the package root
    # above bin/ swept up `licence-build.log` from a scratch directory once, because
    # Windows matches LICENCE* without regard to case or extension.
    get_filename_component(_ext "${_hit}" EXT)
    if(_ext AND NOT _ext MATCHES "^\.(txt|md|rst|html?)$")
      continue()
    endif()
    string(REGEX REPLACE "[^A-Za-z0-9._-]" "-" _name "${_name}")
    file(SIZE "${_hit}" _size)
    configure_file("${_hit}" "${_licence_resources}/${_licence_prefix}${_name}"
                   COPYONLY)
    list(APPEND _licence_log "${_licence_prefix}${_name} (${_size} bytes, from ${_dir})")
    if(_dir IN_LIST _licence_onnx_dirs)
      math(EXPR _licence_onnx_count "${_licence_onnx_count} + 1")
    else()
      math(EXPR _licence_nvidia_count "${_licence_nvidia_count} + 1")
    endif()
  endforeach()
endforeach()
if(_licence_log)
  list(LENGTH _licence_log _licence_count)
  message(STATUS "Licence texts in Contents/Resources: ${_licence_count} file(s)")
  foreach(_licence_line IN LISTS _licence_log)
    message(STATUS "  ${_licence_line}")
  endforeach()
endif()

# One text per bundled library, checked rather than hoped for. A shipper cannot
# see a missing notice in a listing that looks complete, which is how eight builds
# shipped without one; both conditions below can only be false when this build
# puts the library in the bundle, so they stop the configure instead of printing a
# line nobody reads. NVIDIA's EULA cannot be committed here - it comes with the
# toolkit - so that arm only fires when the provider DLLs are actually bundled.
if(NOT _licence_onnx_count GREATER 0)
  message(FATAL_ERROR
    "ONNX Runtime binaries are in this build but no licence text reached "
    "Contents/Resources. templates/onnx-inference-ofx/licenses/ONNXRuntime-LICENSE.txt "
    "is part of the source tree, so this means the file was removed or renamed "
    "(packaging-and-install.md section 2).")
endif()
if(OFXPLUGIN_BUNDLE_CUDA_PROVIDER AND NOT _licence_nvidia_count GREATER 0)
  # A warning, not a failure: NVIDIA's EULA and the cuDNN SLA come with the
  # installer, not beside the libraries, so no configure can find them and failing
  # here would only teach people to pass a flag. The bundle is refused later, by
  # testkit/check-ofx-artifact, which is the gate that stands in front of shipping.
  ofx_component_missing(
    "OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON ships NVIDIA's runtime libraries and no "
    "LICENSE/NOTICE/ThirdParty/EULA file was found beside the CUDA directories "
    "(${_licence_nvidia_dirs}). Name a directory that holds the CUDA Toolkit EULA "
    "and the cuDNN SLA with -DOFXPLUGIN_LICENCE_DIRS=<dir> (semicolon-separated "
    "for several); until then the build completes but "
    "testkit/check-ofx-artifact.bat refuses the bundle, because it ships "
    "onnxruntime_providers_cuda without their terms "
    "(packaging-and-install.md section 2).")
endif()

# ---------------------------------------------------------------------------
# 4. Tests: the host harness needs the runtime, not the OFX library
# ---------------------------------------------------------------------------
enable_testing()
add_executable(ai_pipeline_test
  "${CMAKE_CURRENT_SOURCE_DIR}/test/ai_pipeline_test.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/AiCore.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/ModelRunner.cpp"
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Preset.cpp")
target_include_directories(ai_pipeline_test PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/src"
  "${ONNXRUNTIME_INCLUDE_DIR}")
target_compile_features(ai_pipeline_test PRIVATE cxx_std_17)
if(MSVC)
  target_compile_options(ai_pipeline_test PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/W3>)
else()
  target_compile_options(ai_pipeline_test PRIVATE -Wall -Wextra)
endif()
if(WIN32)
  target_compile_definitions(ai_pipeline_test PRIVATE ORT_API_MANUAL_INIT)
else()
  target_link_libraries(ai_pipeline_test PRIVATE "${ONNXRUNTIME_LIBRARY}")
endif()
target_link_libraries(ai_pipeline_test PRIVATE ${CMAKE_DL_LIBS})
# A GPU root carries the provider next to its runtime, and the harness is only
# a CUDA session when that DLL is beside the module: ModelRunner preloads the
# provider from its own folder, not from PATH, and a folder without one is the
# silent CPU fallback the label then has to report (references/onnx-and-tensorrt.md §5). Copy it
# when the root has one; a CPU root has none, which is not an error - the
# harness prints the CPU label and the CUDA mode refuses it.
if(WIN32)
  foreach(_test_cuda_file onnxruntime_providers_cuda.dll onnxruntime_providers_shared.dll)
    # Same trap as ONNXRUNTIME_DLL: find_file caches, and the cache entry is not
    # part of the root-change cleanup. Search fresh from the current root.
    unset(_test_cuda_${_test_cuda_file} CACHE)
    find_file(_test_cuda_${_test_cuda_file} NAMES ${_test_cuda_file}
      HINTS "${ONNXRUNTIME_ROOT}/bin" "${_onnx_dir}" NO_DEFAULT_PATH)
    if(_test_cuda_${_test_cuda_file})
      add_custom_command(TARGET ai_pipeline_test POST_BUILD
        COMMAND "${CMAKE_COMMAND}" -E copy
                "${_test_cuda_${_test_cuda_file}}"
                "$<TARGET_FILE_DIR:ai_pipeline_test>/${_test_cuda_file}"
        COMMENT "Copying ${_test_cuda_file} next to ai_pipeline_test.exe")
    endif()
  endforeach()
endif()
# Windows resolves an import from the executable's own directory first, then
# System32, then PATH. Copy ours beside the .exe under the private name
# ModelRunner loads, for the same reason the bundle carries it: the build
# directory is the only place this test is meant to run from.
if(WIN32 AND ONNXRUNTIME_DLL)
  add_custom_command(TARGET ai_pipeline_test POST_BUILD
    # `copy`, not `copy_if_different`: that one compares timestamps, so pointing
    # ONNXRUNTIME_ROOT at a package unpacked earlier than the last build leaves
    # the previous package's DLLs in place - a 1.32.0 provider stayed in a bundle
    # the configure line reported as 642 MB of 1.20.1 (measured 2026-11-27).
    COMMAND "${CMAKE_COMMAND}" -E copy
            "${ONNXRUNTIME_DLL}"
            "$<TARGET_FILE_DIR:ai_pipeline_test>/onnxruntime-ofx.dll"
    COMMENT "Copying onnxruntime-ofx.dll next to ai_pipeline_test.exe")
endif()
# The executable's NEEDED entry is the SONAME, libonnxruntime.so.1, but a
# runtime root can ship only the unversioned libonnxruntime.so - the NuGet
# package does. An rpath to that directory cannot satisfy the SONAME, so the
# test links, then dies with "libonnxruntime.so.1: cannot open shared object
# file". Stage the runtime beside the executable under the SONAME and put
# $ORIGIN on the build rpath; ${_onnx_dir} stays first for roots that do carry
# the versioned file. macOS is left alone: dyld resolves the install name
# embedded in the dylib, not a fixed SONAME, so there is nothing to rename.
if(UNIX AND NOT APPLE)
  add_custom_command(TARGET ai_pipeline_test POST_BUILD
    # `copy`, not `copy_if_different`: that one compares timestamps, so pointing
    # ONNXRUNTIME_ROOT at a package unpacked earlier than the last build leaves
    # the previous package's DLLs in place - a 1.32.0 provider stayed in a bundle
    # the configure line reported as 642 MB of 1.20.1 (measured 2026-11-27).
    COMMAND "${CMAKE_COMMAND}" -E copy
            "${ONNXRUNTIME_LIBRARY}"
            "$<TARGET_FILE_DIR:ai_pipeline_test>/libonnxruntime.so.1"
    COMMENT "Staging libonnxruntime.so.1 next to ai_pipeline_test")
  set_target_properties(ai_pipeline_test PROPERTIES
    BUILD_RPATH "${_onnx_dir};\$ORIGIN")
elseif(APPLE)
  # No INSTALL_RPATH override here: CMake's build-tree rpath is what lets ctest
  # (and a plain ./ai_pipeline_test) find libonnxruntime before anything is
  # installed or bundled.
  set_target_properties(ai_pipeline_test PROPERTIES
    BUILD_RPATH "${_onnx_dir}")
endif()
add_test(NAME ai_pipeline
  COMMAND ai_pipeline_test "${CMAKE_CURRENT_SOURCE_DIR}/models")

# Preset buttons and the hidden precision control through the shared fake host.
# The test does not link the plug-in; it loads the built module at run time, the
# way a host does. It needs the shared testkit sources by path in this repository.
set(_testkit_dir "${CMAKE_CURRENT_SOURCE_DIR}/../../testkit")
if(EXISTS "${_testkit_dir}/fake_host.cpp")
  add_executable(preset_host_test
    "${CMAKE_CURRENT_SOURCE_DIR}/test/preset_host_test.cpp"
    "${_testkit_dir}/fake_host.cpp")
  target_include_directories(preset_host_test PRIVATE
    "${_testkit_dir}"
    "${OFX_SOURCE_DIR}/include")
  target_compile_features(preset_host_test PRIVATE cxx_std_17)
  if(MSVC)
    target_compile_definitions(preset_host_test PRIVATE _CRT_SECURE_NO_WARNINGS)
  else()
    target_compile_options(preset_host_test PRIVATE -Wall -Wextra)
  endif()
  target_link_libraries(preset_host_test PRIVATE ${CMAKE_DL_LIBS})
  add_dependencies(preset_host_test ${PLUGIN_TARGET})
  add_test(NAME preset_host
    COMMAND preset_host_test "$<TARGET_FILE:${PLUGIN_TARGET}>"
            "${CMAKE_CURRENT_SOURCE_DIR}/test/presets/reference.preset")
endif()

# ---------------------------------------------------------------------------
# 5. Install
# ---------------------------------------------------------------------------
ofx_bundle_copy_target(${PLUGIN_TARGET})

message(STATUS "OFX plugin : ${PLUGIN_TARGET}")
