# SPDX-License-Identifier: BSD-3-Clause
# One bundle path for every template (closed 2026-12-11).
#
# Before this file, each of the six templates wrote the same thirty lines: the
# architecture directory, both output-directory properties with the $<1:...>
# wrapper, the Resources/ directory, an install rule or a copy target. Six copies
# meant six places for the arch name to differ, and one already did - the
# generator template shipped a bundle in Contents/Linux-x86-64/ from a Windows
# build, which no host scans and the build reported as success.
#
# What each function owns:
#
#   ofx_bundle_layout(<target>)        arch directory, both output properties,
#                                      Contents/Resources/, the "Bundle :" line
#   ofx_bundle_install_rule(<target>)  install the whole staged bundle into
#                                      OFX/Plugins/<bundle>/ - what
#                                      `cmake --install --prefix P` writes
#   ofx_bundle_copy_target(<target>)   the install-bundle target that copies the
#                                      bundle into the host's own folder
#                                      (OFX_INSTALL_DIR, per-platform default)
#
# How a template finds this file: it walks up from its own directory until it sees
# cmake/OpenFXBundle.cmake, so the depth does not matter - templates/<name>,
# plugins/<name>, or a copy two directories deeper all read this one file.
# -DOFX_BUNDLE_MODULE=<path> overrides the search, and when neither works the
# configure stops with a message naming both. tools/check-bundles.py refuses a
# template that writes the layout itself, and --depth-probe copies every template
# to a directory depth no template here has, builds each copy and installs and
# load-checks each bundle (ONNX is named NOT RUN without ONNXRUNTIME_ROOT).

function(ofx_bundle_arch out_var)
  if(WIN32)
    set(_arch "Win64")
  elseif(APPLE)
    set(_arch "MacOS")
  elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "^(aarch64|arm64|armv8.*)$")
    # A Linux bundle on ARM is not a Linux-x86-64 bundle; the wrong directory
    # builds fine and no host scans it, which is the platform version of writing
    # Win64 binaries into Linux-x86-64.
    set(_arch "Linux-aarch64")
  else()
    set(_arch "Linux-x86-64")
  endif()
  set(${out_var} "${_arch}" PARENT_SCOPE)
endfunction()

function(ofx_bundle_layout target)
  ofx_bundle_arch(_arch_dir)
  set(_bundle "${target}.ofx.bundle")
  set(_arch_path "${CMAKE_BINARY_DIR}/bundle/${_bundle}/Contents/${_arch_dir}")
  # Both properties are set because a MODULE target goes to
  # LIBRARY_OUTPUT_DIRECTORY under Ninja but to RUNTIME_OUTPUT_DIRECTORY under
  # the MSVC generators. $<1:...> stops a multi-config generator from appending
  # /Release, which a host would not find either.
  set_target_properties(${target} PROPERTIES
    PREFIX ""
    SUFFIX ".ofx"
    OUTPUT_NAME "${target}"
    LIBRARY_OUTPUT_DIRECTORY "$<1:${_arch_path}>"
    RUNTIME_OUTPUT_DIRECTORY "$<1:${_arch_path}>")
  file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/bundle/${_bundle}/Contents/Resources")
  # The two names the CMakeLists.txt files use after this call - the arch
  # directory for an install rule, and the bundle name for a message or a copy.
  set(_ofx_arch_dir "${_arch_dir}" PARENT_SCOPE)
  set(_ofx_bundle_arch_dir "${_arch_path}" PARENT_SCOPE)
  set(PLUGIN_BUNDLE "${_bundle}" PARENT_SCOPE)
  message(STATUS "Bundle     : ${CMAKE_BINARY_DIR}/bundle/${_bundle}")
endfunction()

function(ofx_bundle_install_rule target)
  # `_ofx_arch_dir` arrives only through PARENT_SCOPE from ofx_bundle_layout; an
  # empty one means the bundle layout never ran, and an install of the wrong
  # shape would still succeed.
  if(NOT _ofx_arch_dir)
    message(FATAL_ERROR "ofx_bundle_install_rule(${target}): call ofx_bundle_layout(${target}) first")
  endif()
  # Install the whole staged bundle, not only the module: Contents/Resources
  # (models, licence texts) and the sibling runtime libraries or provider files
  # are what make the bundle loadable outside the build tree. install(DIRECTORY)
  # runs at install time, so files a build target copied into the staged bundle
  # (the ONNX runtime, its provider) travel with it.
  install(DIRECTORY "${CMAKE_BINARY_DIR}/bundle/${target}.ofx.bundle/"
    DESTINATION "OFX/Plugins/${target}.ofx.bundle")
endfunction()

function(ofx_bundle_copy_target target)
  # The folder a host scans, per platform. Host behaviour, not a build fact, so
  # it is a cache variable a user can point elsewhere.
  if(WIN32)
    set(_default "$ENV{COMMONPROGRAMFILES}/OFX/Plugins")
  elseif(APPLE)
    set(_default "/Library/OFX/Plugins")
  else()
    set(_default "/usr/OFX/Plugins")
  endif()
  set(OFX_INSTALL_DIR "${_default}" CACHE PATH "Host OFX plugin directory")
  add_custom_target(install-bundle
    COMMAND "${CMAKE_COMMAND}" -E copy_directory
            "${CMAKE_BINARY_DIR}/bundle/${target}.ofx.bundle"
            "${OFX_INSTALL_DIR}/${target}.ofx.bundle"
    COMMENT "Installing ${target}.ofx.bundle into ${OFX_INSTALL_DIR}"
    DEPENDS ${target})
endfunction()
