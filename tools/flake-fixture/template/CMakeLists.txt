# A fixture, not a template to copy: the factory refuses a specification whose
# template has no CMakeLists.txt, and this file is that presence and nothing
# else. build.bat does the work, and it builds the reference template's plug-in
# on the first run and fails on the second, so one task's two runs disagree and
# the benchmark's flake gate has something real to refuse.
cmake_minimum_required(VERSION 3.20)
project(flake_fixture NONE)
