# SPDX-License-Identifier: BSD-3-Clause
#
# The hostile bundle of testkit/hostile: three wrong-by-design filters in one
# .ofx.bundle, built on the same Support library as the templates. This is a
# host test fixture, not a template: no parameters, no installable plug-in role.

cmake_minimum_required(VERSION 3.21)
project(ofx-hostile LANGUAGES CXX)

set(OFX_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../.ofx-ref" CACHE PATH
    "openfx checkout with include/ and Support/")
if(NOT EXISTS "${OFX_SOURCE_DIR}/include/ofxImageEffect.h")
  message(FATAL_ERROR
    "OFX_SOURCE_DIR='${OFX_SOURCE_DIR}' has no include/ofxImageEffect.h. "
    "Clone OFX_Release_1.5.1 into .ofx-ref or pass -DOFX_SOURCE_DIR=<checkout>.")
endif()

file(GLOB OFX_SUPPORT_SOURCES CONFIGURE_DEPENDS
  "${OFX_SOURCE_DIR}/Support/Library/*.cpp")

add_library(Hostile MODULE
  "${CMAKE_CURRENT_SOURCE_DIR}/src/Hostile.cpp"
  ${OFX_SUPPORT_SOURCES})
target_include_directories(Hostile SYSTEM PRIVATE
  "${OFX_SOURCE_DIR}/include"
  "${OFX_SOURCE_DIR}/Support/include")
target_compile_features(Hostile PRIVATE cxx_std_17)
set_target_properties(Hostile PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_EXTENSIONS OFF
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON)
if(MSVC)
  set_source_files_properties("${CMAKE_CURRENT_SOURCE_DIR}/src/Hostile.cpp"
    PROPERTIES COMPILE_OPTIONS "/W4;/WX")
else()
  set_source_files_properties("${CMAKE_CURRENT_SOURCE_DIR}/src/Hostile.cpp"
    PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra;-Werror")
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/../../cmake/OpenFXBundle.cmake")
ofx_bundle_layout(Hostile)
ofx_bundle_install_rule(Hostile)
