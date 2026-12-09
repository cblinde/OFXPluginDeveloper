cmake_minimum_required(VERSION 3.21)

project(minimal-cuda-ofx LANGUAGES CXX)

set(PLUGIN_TARGET "MinimalCudaGain")
set(PLUGIN_BUNDLE "${PLUGIN_TARGET}.ofx.bundle")

option(OFXPLUGIN_ENABLE_CUDA "Compile the CUDA render path (requires the CUDA Toolkit)" ON)
option(OFXPLUGIN_CUDA_STATIC_RUNTIME "Link cudart statically instead of dynamically" OFF)
# The failing twin of references/cuda-streams-and-memory.md §2: a build whose render() waits on the host's
# stream, which the spec forbids and the contract harness's probe must catch. It is
# not a shipping configuration - the default build has no such line compiled in.
option(OFXPLUGIN_SYNC_HOST_STREAM
  "Negative control: make render() wait on the host's stream, so the contract probe must catch it" OFF)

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
function(ofx_component_missing)
  # Every argument belongs in the message. Taking one parameter silently dropped
  # the fallback sentence the CUDA-missing call passes as a second argument, so
  # the warning said what was missing but not what the configure did next.
  string(JOIN " " text ${ARGN})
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

# CUDA 13.0's host_config.h stops at _MSC_VER 1950 - MSVC 14.50, the default
# toolset of Visual Studio 18 - and a Visual Studio generator cannot be pointed
# at an older toolset from here: CMake hands .cu files to NVIDIA's MSBuild
# customisations, which take the newest toolset in the instance. `-T
# version=14.44.35207` is rejected as an invalid version specification (measured),
# and `-DCMAKE_VS_PLATFORM_TOOLSET_VERSION` leaves CMake without a C++ compiler.
# The pin lives in build.bat, which therefore builds CUDA with Ninja and calls
# vcvars64 -vcvars_ver. A hand-written cmake command has no such pin, so it fails
# here with the reason instead of in nvcc with an invitation to
# -allow-unsupported-compiler.
if(MSVC AND OFXPLUGIN_ENABLE_CUDA AND MSVC_VERSION GREATER 1944 AND
   CMAKE_GENERATOR MATCHES "Visual Studio")
  message(FATAL_ERROR
    "MSVC ${MSVC_VERSION} (${CMAKE_CXX_COMPILER_VERSION}) is newer than CUDA 13 "
    "accepts (14.44): host_config.h rejects it and nvcc stops at the first .cu, "
    "and a Visual Studio generator always takes the newest toolset in the "
    "instance. Build with build.bat, which pins 14.44 through vcvars64, or "
    "configure with Ninja inside `vcvars64.bat -vcvars_ver=14.44`, or pass "
    "-DOFXPLUGIN_ENABLE_CUDA=OFF for the CPU path.")
endif()

# ---------------------------------------------------------------------------
# 1. OpenFX headers + C++ Support library
# ---------------------------------------------------------------------------
option(OFXPLUGIN_REQUIRE_SDK_COMMIT
  "Fail the configure when the OpenFX SDK checkout has no readable commit (release builds)" OFF)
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
    "(include/ofxImageEffect.h not found). Point it at the 'openfx' directory "
    "of a git clone, or at Support/Developer/OpenFX/OpenFX-1.4 shipped inside "
    "DaVinci Resolve.")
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

# The Support library is compiled straight into the plugin module. Building it
# as a separate static library works too, but compiling the sources into the
# module removes any chance of a non-PIC object ending up in the .ofx.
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
# 2. CUDA detection (optional by design: the plugin keeps a CPU path)
# ---------------------------------------------------------------------------
# enable_language(CUDA) itself initialises CMAKE_CUDA_ARCHITECTURES with the
# compiler's default, so AFTER that point `if(DEFINED CMAKE_CUDA_ARCHITECTURES)`
# is always true and a curated default list silently never applies (which made
# nvcc build for its legacy default and emit a deprecated-architecture warning).
# Capture the user's choice first: a -DCMAKE_CUDA_ARCHITECTURES=... from the
# command line is already visible here, an auto-initialised value is not.
set(OFXPLUGIN_USER_CUDA_ARCHS "${CMAKE_CUDA_ARCHITECTURES}")

# Was that cached value put there by the user (-D, a preset, ccmake) or by
# enable_language()? CMake stores a user value as an UNINITIALIZED cache entry -
# 3.31 with the "No help, variable specified on the command line." help string,
# 4.x with the variable's documentation - and its own initialisation as a STRING
# whose help is "CUDA architectures". Both versions were checked; read this
# before enabling the language, which is when the distinction disappears.
set(OFXPLUGIN_CUDA_ARCHS_USER_SET FALSE)
if(DEFINED CACHE{CMAKE_CUDA_ARCHITECTURES})
  get_property(_ofx_archs_cache_type CACHE CMAKE_CUDA_ARCHITECTURES PROPERTY TYPE)
  get_property(_ofx_archs_cache_help CACHE CMAKE_CUDA_ARCHITECTURES PROPERTY HELPSTRING)
  if(_ofx_archs_cache_type STREQUAL "UNINITIALIZED" OR
     _ofx_archs_cache_help MATCHES "command line")
    set(OFXPLUGIN_CUDA_ARCHS_USER_SET TRUE)
  endif()
endif()

if(OFXPLUGIN_ENABLE_CUDA)
  include(CheckLanguage)
  check_language(CUDA)
  if(CMAKE_CUDA_COMPILER)
    enable_language(CUDA)
    find_package(CUDAToolkit REQUIRED)
    # Remember nvcc's own default list once. CMAKE_CUDA_ARCHITECTURES is a CACHE
    # variable that enable_language() initialises, so on every configure after the
    # first it is already set and looks exactly like a user choice. Without this
    # marker, an incremental rebuild of a clean-configured tree silently shrank
    # the binary to nvcc's legacy default (measured here: 75 only, everything
    # else dropped, no warning) - which is the failure the comment above claims
    # to prevent.
    #
    # Three cases, because recording the wrong value here is what made an
    # explicit -DCMAKE_CUDA_ARCHITECTURES=90 disappear:
    #   no value      enable_language() just wrote nvcc's default -> record it
    #   value, not -D a tree from before the marker existed -> the value is
    #                 nvcc's default, so record it and let the curated list
    #                 apply again; a STATUS line says so
    #   value from -D no default to compare with -> record nothing, section 4
    #                 keeps the choice
    # A tree configured by the version of this file that recorded a -D value as
    # the default carries a marker equal to that value; only a clean reconfigure
    # (or unsetting OFXPLUGIN_COMPILER_DEFAULT_ARCHS) clears it.
    if(NOT DEFINED OFXPLUGIN_COMPILER_DEFAULT_ARCHS)
      if(NOT OFXPLUGIN_USER_CUDA_ARCHS)
        # No value at all: what enable_language() just wrote is nvcc's default.
        set(OFXPLUGIN_COMPILER_DEFAULT_ARCHS "${CMAKE_CUDA_ARCHITECTURES}"
            CACHE INTERNAL "nvcc's default architecture list, used to detect an unset user choice")
      elseif(NOT OFXPLUGIN_CUDA_ARCHS_USER_SET)
        # A value is cached but no marker exists: this tree was configured before
        # the marker existed (or before CUDA was enabled in it). enable_language()
        # wrote that value, so it is nvcc's default - adopt it as the marker and
        # let the curated list apply. Without this an upgraded tree would keep
        # building sm_52, with nvcc's deprecation warning as the only clue.
        set(OFXPLUGIN_COMPILER_DEFAULT_ARCHS "${OFXPLUGIN_USER_CUDA_ARCHS}"
            CACHE INTERNAL "nvcc's default architecture list, used to detect an unset user choice")
        message(STATUS
          "CUDA architectures: cached '${OFXPLUGIN_USER_CUDA_ARCHS}' was not given on the "
          "command line, so it is nvcc's default; the curated list applies. "
          "Pass -DCMAKE_CUDA_ARCHITECTURES=... to choose explicitly.")
      endif()
      # else: a -D value with no marker to compare against. Section 4 keeps it.
    endif()
  else()
    ofx_component_missing(
      "OFXPLUGIN_ENABLE_CUDA=ON but no CUDA compiler was found."
      "Building the CPU-only render path and the plugin will not advertise CUDA.")
    set(OFXPLUGIN_ENABLE_CUDA OFF)
  endif()
endif()

# ---------------------------------------------------------------------------
# 3. The plugin module
# ---------------------------------------------------------------------------
set(OFXPLUGIN_OWN_SOURCES
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Plugin.cpp")
add_library(${PLUGIN_TARGET} MODULE
  ${OFXPLUGIN_OWN_SOURCES}
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Plugin.h"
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
    # /EHsc: MSVC 14.44 (VS 18 BuildTools) warns C4530 on a try/catch in
    # Plugin.cpp without it, and /WX turns that warning into the build's only
    # error (measured 2026-12-05, Ninja generator); the VS generator sets it.
    set_source_files_properties(${OFXPLUGIN_OWN_SOURCES} PROPERTIES
      COMPILE_OPTIONS "/W4;/WX;/EHsc")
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
  "${OFX_SOURCE_DIR}/Support/Library")

target_compile_features(${PLUGIN_TARGET} PRIVATE cxx_std_17)
set_target_properties(${PLUGIN_TARGET} PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_EXTENSIONS OFF)

# Hide everything except the two exported entry points (the third — setHost — is
# a field of the OfxPlugin struct, not an export; the Support library does not
# define OfxSetHost at all, see references/cmake-and-linking.md §3.6). This is not cosmetic:
# every OFX plugin statically links its own copy of the Support library, so with
# default visibility two plugins loaded into the same host process export the
# same mangled symbols and the dynamic loader silently binds one plugin's
# OFX::PropertySet to the other's. On Linux that produces crashes that only
# happen when a *second* plugin is installed. Verified: `nm -D` then shows only
# OfxGetNumberOfPlugins and OfxGetPlugin.
set_target_properties(${PLUGIN_TARGET} PROPERTIES
  CXX_VISIBILITY_PRESET hidden
  # CUDA_VISIBILITY_PRESET is a SEPARATE property. Without it the .cu translation
  # unit is compiled with default visibility and every extern "C" launcher in
  # Kernel.cu becomes an exported dynamic symbol, which defeats the point above
  # (verified: nm -D showed 5 T symbols instead of 2).
  CUDA_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON)

# Never bake an absolute toolkit path into the shipped .ofx. The bundle then
# resolves a libcudart placed next to it, and otherwise falls back to the host's
# own CUDA runtime. (Default behaviour recorded the build machine's toolkit
# path, e.g. /tmp/cuda-stage/.../lib64, in RUNPATH.) The token is
# platform-specific: dyld needs @loader_path and treats $ORIGIN as a literal
# directory; ELF loaders need $ORIGIN.
if(APPLE)
  set_target_properties(${PLUGIN_TARGET} PROPERTIES
    BUILD_WITH_INSTALL_RPATH ON
    INSTALL_RPATH "@loader_path")
elseif(UNIX)
  set_target_properties(${PLUGIN_TARGET} PROPERTIES
    BUILD_WITH_INSTALL_RPATH ON
    INSTALL_RPATH "$ORIGIN")
endif()

# Hosts look for the binary by exact name inside Contents/<arch>/, so the
# extension must be ".ofx" and the prefix must be empty on every platform.
#
# Which of the two properties CMake honours for a MODULE target depends on the
# platform AND the generator: on Windows/Ninja the module is written to
# LIBRARY_OUTPUT_DIRECTORY, while the MSVC generators use RUNTIME_OUTPUT_DIRECTORY.
# Setting both to the same, platform-correct path removes the difference. Before
# that, `build.bat` on Windows produced
#   Contents/Linux-x86-64/MinimalCudaGain.ofx
# which is a bundle no host ever scans - the build reported success.
#
# The $<1:...> wrapper is load-bearing: multi-configuration generators append
# /Release or /Debug to a plain output directory, and a host will not find the
# binary there. A generator expression suppresses that suffix.
if(WIN32)
  set(_ofx_arch_dir "Win64")
elseif(APPLE)
  set(_ofx_arch_dir "MacOS")
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "^(aarch64|arm64|armv8.*)$")
  # A Linux bundle on ARM is not a Linux-x86-64 bundle, and naming it that way
  # is the same silent failure as writing Win64 binaries into Linux-x86-64: the
  # build succeeds and no host scans the directory.
  set(_ofx_arch_dir "Linux-aarch64")
else()
  set(_ofx_arch_dir "Linux-x86-64")
endif()
set(_ofx_bundle_arch_dir "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/${_ofx_arch_dir}")

set_target_properties(${PLUGIN_TARGET} PROPERTIES
  PREFIX ""
  SUFFIX ".ofx"
  OUTPUT_NAME "${PLUGIN_TARGET}"
  LIBRARY_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}>"
  RUNTIME_OUTPUT_DIRECTORY "$<1:${_ofx_bundle_arch_dir}>")

# A default that is not a passthrough, for the same reason as the CPU template
# (references/resolve-automation.md §14.10): a host may skip render() entirely
# when the effect reports identity, and the Resolve scripting API cannot set an
# OFX parameter afterwards. The harness therefore builds the value in:
#   cmake -S . -B build -DGAIN_DEFAULT=2.0
set(GAIN_DEFAULT "1.0" CACHE STRING
    "Default gain for the CUDA plug-in (1.0 = passthrough)")
target_compile_definitions(${PLUGIN_TARGET} PRIVATE GAIN_DEFAULT=${GAIN_DEFAULT})

# The analysis pass has the same lever, for the same reason: the scripting API
# cannot set an OFX parameter, so a host run that needs CPU_CUDA_HYBRID builds
# the default in:
#   cmake -S . -B build -DANALYSIS_DEFAULT=1
set(ANALYSIS_DEFAULT "0" CACHE STRING
    "Default for the analysis pass (0 = off, 1 = on)")
target_compile_definitions(${PLUGIN_TARGET} PRIVATE ANALYSIS_DEFAULT=${ANALYSIS_DEFAULT})

# Bundle scaffolding (Resources/ is optional but hosts that read icons want it)
file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}/Contents/Resources")

# ---------------------------------------------------------------------------
# 4. CUDA-specific wiring
# ---------------------------------------------------------------------------
if(OFXPLUGIN_ENABLE_CUDA)
  target_sources(${PLUGIN_TARGET} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/Kernel.cu")
  target_compile_definitions(${PLUGIN_TARGET} PRIVATE OFXPLUGIN_WITH_CUDA=1)
  if(OFXPLUGIN_SYNC_HOST_STREAM)
    target_compile_definitions(${PLUGIN_TARGET} PRIVATE OFXPLUGIN_SYNC_HOST_STREAM=1)
  endif()
  # CUDA::cudart_static carries its own interface link dependencies (dl, rt,
  # pthread on Linux), so no manual -lpthread is needed here. Static linking is
  # opt-in because it duplicates the runtime the host already ships, which is
  # normally undesirable but is the only option on systems without libcudart.
  if(OFXPLUGIN_CUDA_STATIC_RUNTIME)
    target_link_libraries(${PLUGIN_TARGET} PRIVATE CUDA::cudart_static)
  else()
    target_link_libraries(${PLUGIN_TARGET} PRIVATE CUDA::cudart)
  endif()

  # A user choice is the value captured before enable_language(). The marker in
  # section 2 only exists when there was none, so a user list never compares
  # equal to it; a configure check (no GPU needed) proves this selection, the
  # STATUS line and the generated --generate-code flags, not that SASS runs.
  if(OFXPLUGIN_USER_CUDA_ARCHS AND
     NOT "${OFXPLUGIN_USER_CUDA_ARCHS}" STREQUAL "${OFXPLUGIN_COMPILER_DEFAULT_ARCHS}")
    set(_ofx_cuda_archs "${OFXPLUGIN_USER_CUDA_ARCHS}")
    message(STATUS "CUDA architectures: ${_ofx_cuda_archs} (from CMAKE_CUDA_ARCHITECTURES)")
  else()
    # Turing .. Hopper is the practical floor for current post houses.
    set(_ofx_cuda_archs 75 80 86 89 90)
    if(CUDAToolkit_VERSION VERSION_GREATER_EQUAL "12.8")
      # Blackwell (RTX 50 / B100 / GB10). Requires CUDA >= 12.8.
      list(APPEND _ofx_cuda_archs 100 120)
    endif()
    message(STATUS "CUDA architectures: ${_ofx_cuda_archs} (default list)")
  endif()

  # A bare number emits BOTH real SASS and PTX, so the highest architecture
  # still JIT-compiles on GPUs newer than the build toolchain. Any target below
  # 75 makes nvcc print a deprecation warning - read that warning as "this list
  # is stale", not as noise.
  set_target_properties(${PLUGIN_TARGET} PROPERTIES
    CUDA_ARCHITECTURES "${_ofx_cuda_archs}")

  if(OFXPLUGIN_CUDA_STATIC_RUNTIME)
    set_target_properties(${PLUGIN_TARGET} PROPERTIES CUDA_RUNTIME_LIBRARY Static)
  else()
    set_target_properties(${PLUGIN_TARGET} PROPERTIES CUDA_RUNTIME_LIBRARY Shared)
  endif()

  # Cheap diagnostics worth having on every build:
  #  -warn-spills  registers spilling to local memory are a real perf cliff and
  #                the only early warning is this warning.
  # nvcc also warns about deprecated/removed architecture targets, which is the
  # signal that CMAKE_CUDA_ARCHITECTURES has gone stale.
  target_compile_options(${PLUGIN_TARGET} PRIVATE
    $<$<COMPILE_LANGUAGE:CUDA>:-Xptxas=-warn-spills>)
endif()

# ---------------------------------------------------------------------------
# 5. Install into the host's OFX plugin directory
# ---------------------------------------------------------------------------
if(WIN32)
  set(_ofx_default_dir "$ENV{COMMONPROGRAMFILES}/OFX/Plugins")
elseif(APPLE)
  set(_ofx_default_dir "/Library/OFX/Plugins")
else()
  set(_ofx_default_dir "/usr/OFX/Plugins")
endif()
set(OFX_INSTALL_DIR "${_ofx_default_dir}" CACHE PATH "Host OFX plugin directory")

add_custom_target(install-bundle
  COMMAND "${CMAKE_COMMAND}" -E copy_directory
          "${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}"
          "${OFX_INSTALL_DIR}/${PLUGIN_BUNDLE}"
  COMMENT "Installing ${PLUGIN_BUNDLE} into ${OFX_INSTALL_DIR}"
  DEPENDS ${PLUGIN_TARGET})

message(STATUS "Default gain: ${GAIN_DEFAULT}")
message(STATUS "Analysis default: ${ANALYSIS_DEFAULT}")
message(STATUS "OFX plugin : ${PLUGIN_TARGET} (CUDA ${OFXPLUGIN_ENABLE_CUDA})")
message(STATUS "Bundle     : ${CMAKE_BINARY_DIR}/bundle/${PLUGIN_BUNDLE}")

# The execution-mode policy (src/ExecutionMode.h) is a pure function over facts,
# so it is tested on a machine with no GPU and no OFX checkout: this target needs
# neither CUDA nor the Support library.
add_executable(execution_mode_test test/execution_mode_test.cpp)
target_include_directories(execution_mode_test PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
