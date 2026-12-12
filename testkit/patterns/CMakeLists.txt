# SPDX-License-Identifier: BSD-3-Clause
#
# The plug-in pattern checks of references/debugging-and-symptoms.md §9. No OFX
# headers and no host: the rules are about the plug-in's own state, files and
# buffers, so this builds anywhere CMake and a C++17 compiler exist.
cmake_minimum_required(VERSION 3.15)
project(ofx_plugin_patterns LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(patterns_test main.cpp)
if(MSVC)
  # /D_CRT_SECURE_NO_WARNINGS: the check reads USERPROFILE and HOME with getenv,
  # which MSVC flags as C4996. A test binary reading its own environment is not the
  # unsafe use that warning is for, and a warning nobody can act on must not fail a
  # build (/WX is on so a real warning does).
  target_compile_options(patterns_test PRIVATE /W4 /WX /D_CRT_SECURE_NO_WARNINGS)
else()
  target_compile_options(patterns_test PRIVATE -Wall -Wextra -Werror)
endif()
