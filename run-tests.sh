#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# One command for the whole host-side test story of this repository:
#
#   ./run-tests.sh
#
# It checks the documentation, builds every template, and then runs, for each
# one, the unit/image tests,
# the bundle and memory checks, and the dlopen + fake-host contract test:
#
#   templates/minimal-ofx/test/run-tests.sh        (build + artifact + contract)
#   templates/minimal-generator-ofx/test/run-tests.sh
#       build + artifact + contract, the binary16 conversion test and four mask
#       runs
#   templates/minimal-cuda-ofx/test/run-tests.sh
#   templates/onnx-inference-ofx/test/run-tests.sh
#   templates/minimal-opencl-ofx/test/run-tests.sh  (needs an OpenCL device)
#   templates/minimal-vulkan-ofx/test/run-tests.sh  (needs a Vulkan SDK; its
#                                                   CPU path builds without one)
#
# Environment:
#   OFX_SOURCE_DIR     openfx checkout (default: ./.ofx-ref when present,
#                      otherwise each template fetches OFX_Release_1.5.1)
#   ONNXRUNTIME_ROOT   optional: without it the ONNX template is skipped by
#                      name, not silently (see its build.sh --help)
#   CPU_ONLY=1         force the CUDA template to build its CPU path only.
#                      Independently of that, every run compiles the CPU path once
#                      into build-cpu-only and runs its checks - that configure is
#                      what windows.yml's CPU step does, and it was the one thing
#                      no local run compiled until 2026-11-28 (error C3861).
#   RUN_VALGRIND       auto | 1 | 0 (forwarded to both suites)
#   SANITIZE           e.g. address,undefined (forwarded; skips memcheck)
#   GLIBC_MAX_*        per-bundle glibc bound (defaults below; see
#                      references/cmake-and-linking.md section 5)
#
# No template here needs an OFX host application; what that leaves unproven is
# listed in references/testing-layers.md, and the GPU steps say what they need.
#
# On Windows the shell suites cannot run - nm, readelf, g++, dlopen and valgrind
# are not there - so this script dispatches to the .bat runners, which perform
# the same checks with dumpbin, cuobjdump, MSVC and LoadLibraryExW.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --keep-going: one invocation reports every template, not just the first one
# that broke. The default stays fail-fast - `set -e` ends the run at the first
# failure, which is what a question about one template wants. With the flag each
# stage runs through `run_template`, a failure is recorded and the rest still
# runs, so a full local gate does not cost one invocation per defect found.
KEEP_GOING=0
failed_stages=()

record_failure() {
  failed_stages+=("$1")
  echo "  not ok: $1" >&2
}

run_template() {
  local name="$1"
  shift
  if [[ "${KEEP_GOING}" != "1" ]]; then
    "$@"
    return
  fi
  local status=0
  if [[ "$(type -t "$1")" == "function" ]]; then
    # A shell function called in an `||` list runs with `set -e` ignored, so
    # an early failure inside run_tool_self_tests (check-bundles, for one) was
    # swallowed and the stage returned the last command's status. Run function
    # stages in a background subshell with their own `set -e` and wait for it.
    ( set -e; "$@" ) &
    wait "$!" || status=$?
  else
    "$@" || status=$?
  fi
  if [[ ${status} -ne 0 ]]; then
    record_failure "${name} (exit ${status})"
  fi
  return 0
}

# The stages whose runner does two things in a row, so that a keep-going run
# still reports them as one name.
win_onnx_stage() {
  ( cd "${ROOT}/templates/onnx-inference-ofx" &&
      cmd //c "$(cygpath -w "${ROOT}/templates/onnx-inference-ofx/build.bat")" Release ) &&
    cmd //c "$(cygpath -w "${ROOT}/templates/onnx-inference-ofx/test/test.bat")"
}

posix_build_cuda() { ( cd "${ROOT}/templates/minimal-cuda-ofx" && ./build.sh ); }
posix_build_onnx() { ( cd "${ROOT}/templates/onnx-inference-ofx" && ./build.sh ); }
posix_cpu_only() {
  ( cd "${ROOT}/templates/minimal-cuda-ofx" &&
      CPU_ONLY=1 OFXPLUGIN_BUILD_DIR="${ROOT}/templates/minimal-cuda-ofx/build-cpu-only" ./build.sh ) &&
    OFXPLUGIN_BUILD_DIR="${ROOT}/templates/minimal-cuda-ofx/build-cpu-only" \
      "${ROOT}/templates/minimal-cuda-ofx/test/run-tests.sh"
}
posix_test_minimal() { "${ROOT}/templates/minimal-ofx/test/run-tests.sh"; }
posix_test_generator() { "${ROOT}/templates/minimal-generator-ofx/test/run-tests.sh"; }
posix_test_transform() { "${ROOT}/templates/minimal-transform-ofx/test/run-tests.sh"; }
posix_test_composite() { "${ROOT}/templates/minimal-composite-ofx/test/run-tests.sh"; }
posix_test_overlay() { "${ROOT}/templates/minimal-overlay-ofx/test/run-tests.sh"; }
posix_test_cuda() { "${ROOT}/templates/minimal-cuda-ofx/test/run-tests.sh"; }
posix_test_onnx() { "${ROOT}/templates/onnx-inference-ofx/test/run-tests.sh"; }
posix_test_vulkan() { "${ROOT}/templates/minimal-vulkan-ofx/test/run-tests.sh"; }

# Every exit of a keep-going run goes through here, after the summary has been
# printed: the recorded failures are the report, and the exit code says red.
keep_going_exit() {
  local code="$1"
  if [[ ${#failed_stages[@]} -eq 0 ]]; then
    exit "${code}"
  fi
  echo >&2
  echo "keep-going: ${#failed_stages[@]} stage(s) failed:" >&2
  local stage
  for stage in "${failed_stages[@]}"; do
    echo "  FAILED ${stage}" >&2
  done
  echo "keep-going: every other stage ran - that is the point of the flag." >&2
  exit 1
}

# The three decisions the plan and the run share. A second copy of these
# conditions would drift from the run, and --dry-run would then describe a run
# that does not exist.
plan_onnx() {
  if [[ -n "${ONNXRUNTIME_ROOT:-}" ]]; then echo 1; else echo 0; fi
}

plan_vulkan() {
  if [[ -n "${VULKAN_SDK:-}${VULKAN_INCLUDE_DIR:-}" || "${OFXPLUGIN_VULKAN:-ON}" == "OFF" ]]; then
    echo "ran"
  else
    echo "no-sdk"
  fi
}

plan_gpu() {
  if [[ "${CPU_ONLY:-0}" == "1" ]]; then
    echo "CPU_ONLY"
  elif ! command -v nvcc >/dev/null 2>&1; then
    echo "CPU_ONLY (no nvcc)"
  else
    echo "CUDA"
  fi
}

# ---------------------------------------------------------------------------
# Platform
# ---------------------------------------------------------------------------
# Decided here, before the plan is printed, because the plan has to describe the
# branch this machine will take: every template's ladder runs in the branch its
# platform has, and a plan that promised a suite on a platform without one
# described a run that does not exist (row 155). The generator's ladder used to
# be Windows only; linux.yml runs it now, so both branches include it.
#
# Everything in the POSIX branch wants nm, readelf, g++, dlopen and valgrind. A
# Windows developer shell has none of them, and the suite used to die at the
# first missing tool - after building the plug-in successfully - which reads as
# a broken build. The same checks are written a second time as .bat runners
# (dumpbin, cuobjdump, MSVC, LoadLibraryExW), so on Windows this command hands
# the work to them instead of failing. What is promised stays the same: every
# template built, every suite that can run on this machine run.
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW*|MSYS*|CYGWIN*|Windows_NT)
    windows=1
    ;;
  *)
    windows=0
    ;;
esac

DRY_RUN=0
for argument in "$@"; do
  case "${argument}" in
    --dry-run) DRY_RUN=1 ;;
    --keep-going) KEEP_GOING=1 ;;
    --help|-h)
      echo "usage: ./run-tests.sh [--dry-run] [--keep-going]"
      echo "  --dry-run  print the plan - which template runs in which mode, and"
      echo "             which hole the summary will name - and stop before the"
      echo "             first build. The environment is read exactly as a real run"
      echo "             reads it (ONNXRUNTIME_ROOT, VULKAN_SDK, OFXPLUGIN_VULKAN,"
      echo "             CPU_ONLY, nvcc on PATH)."
      echo "  --keep-going  run every template even when one fails, then exit non-zero"
      echo "             and name each stage that failed. The default stops at the"
      echo "             first failure."
      exit 0
      ;;
    *)
      echo "error: unknown argument '${argument}'; try --dry-run, --keep-going or --help" >&2
      exit 2
      ;;
  esac
done

# The plan exists because the skip conditions are otherwise reachable only by
# installing or uninstalling a toolchain: the branch a machine does not have is
# never the one that gets checked by hand, and CI reaches only the branch its
# image has. This prints both from one machine, in a second, with no build.
if [[ "${DRY_RUN}" == "1" ]]; then
  echo "plan (nothing built, nothing run):"
  echo "  docs drift, provenance, shell, workflows   check-docs.py, check-provenance.py, check-shell.sh, check-workflows.py"
  echo "  templates emitted or held to a spec        new-template.py --check-spec, --check-fork, --selftest"
  echo "  minimal-ofx                                build, artifact, contract, install"
  echo "  minimal-generator-ofx                      build, artifact, contract, binary16, four mask runs"
  echo "  minimal-transform-ofx                      build, artifact, contract, golden shift/clamp/identity"
  echo "  minimal-composite-ofx                      build, artifact, contract, golden blend/full/identity"
  echo "  minimal-overlay-ofx                        build, artifact, contract, golden crosshair/full/identity"
  echo "  minimal-cuda-ofx                           build, artifact, contract ($(plan_gpu))"
  echo "  minimal-cuda-ofx, CPU_ONLY=1               compile + artifact + contract, no device"
  echo "  minimal-opencl-ofx                         build, artifact, contract, opencl_suite (a device, or NOT RUN)"
  if [[ "$(plan_onnx)" == "1" ]]; then
    echo "  onnx-inference-ofx                         build, contract x3, shipped model, tiling"
  else
    echo "  NOT RUN: onnx-inference-ofx                ONNXRUNTIME_ROOT is unset"
  fi
  if [[ "$(plan_vulkan)" == "ran" ]]; then
    echo "  minimal-vulkan-ofx                         six steps: path policy, contract x6 + device label, vulkan_suite"
  else
    echo "  NOT RUN: minimal-vulkan-ofx                no VULKAN_SDK or VULKAN_INCLUDE_DIR, and OFXPLUGIN_VULKAN is not OFF"
  fi
  echo "  negative controls, tool self-tests, comparator self-test"
  exit 0
fi

# Documentation is part of the deliverable: fail the run when the prose drifts
# from the tree (links, anchors, counts, duplicated measurements, provenance).
echo
echo "== docs: check-docs =="
# A project .venv comes first, so the interpreter the suite is pinned to is the
# one that runs. Then: "command -v python3" is not enough on Windows, because Git
# Bash resolves it to the Microsoft Store stub, which prints an install advert
# and exits non-zero. Ask each candidate to run, and fall back to "python".
documentation_python=""
for candidate in "${ROOT}/.venv/Scripts/python.exe" "${ROOT}/.venv/bin/python" python3 python; do
  if command -v "${candidate}" >/dev/null 2>&1 &&
     "${candidate}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then
    documentation_python="${candidate}"
    break
  fi
done
if [[ -z "${documentation_python}" ]]; then
  echo "error: python3 (or python) is required to check the documentation" >&2
  exit 2
fi
# The ONNX Runtime pin is documentation too: one `default:` in the runtime
# action, and every document that names a version path has to agree with it. It
# is one of check-docs.py's checks, so the gate cannot run the drift check and
# skip the pin.
echo
echo "== docs =="
"${documentation_python}" "${ROOT}/tools/check-docs.py"
# The inventory rules - template list, scaffold tables, reference paths, CI
# coverage and negated host claims - are shown failing on a synthetic tree before
# a clean one is credited, the same rule the other self-tests here follow.
echo
"${documentation_python}" "${ROOT}/tools/check-docs.py" --selftest

# A template is either emitted from a spec or, where the difference is a design
# change and not an identity change, held to one. --check-spec reproduces the
# reference template byte for byte; --check-fork keeps the generator's hand copy
# from drifting away from it, one file at a time.
echo
echo "== templates: emitted, or held to their spec =="
run_template "new-template --check-spec" "${documentation_python}" "${ROOT}/tools/new-template.py" --check-spec "${ROOT}/tools/template-specs/minimal-ofx.json"
run_template "new-template --check-fork" "${documentation_python}" "${ROOT}/tools/new-template.py" --check-fork "${ROOT}/tools/template-specs/minimal-generator-ofx.json"
run_template "new-template --check-fork" "${documentation_python}" "${ROOT}/tools/new-template.py" --check-fork "${ROOT}/tools/template-specs/minimal-transform-ofx.json"
run_template "new-template --check-fork" "${documentation_python}" "${ROOT}/tools/new-template.py" --check-fork "${ROOT}/tools/template-specs/minimal-composite-ofx.json"
run_template "new-template --check-fork" "${documentation_python}" "${ROOT}/tools/new-template.py" --check-fork "${ROOT}/tools/template-specs/minimal-overlay-ofx.json"
run_template "new-template --selftest" "${documentation_python}" "${ROOT}/tools/new-template.py" --selftest

# The licence and provenance claims are documentation too: `LICENSE` grants
# BSD-3-Clause, `THIRD_PARTY_NOTICES.md` says every source file declares it, and
# both say nothing was copied from the OpenFX SDK. A claim in a notices file that
# no command checks is the kind of sentence that quietly stops being true.
echo
echo "== licence and provenance =="
"${documentation_python}" "${ROOT}/tools/check-provenance.py" --self-test
"${documentation_python}" "${ROOT}/tools/check-provenance.py"

# Every tracked shell script is parsed before anything is built, so a syntax
# error in a script this run does not happen to call - a `run-analysis.sh`, the
# OpenCL `build.sh` - fails here instead of on the machine that first runs it.
# The same tool runs in docs.yml, from the same list, so CI and this cannot
# disagree about what was checked.
echo
echo "== shell syntax =="
"${ROOT}/tools/check-shell.sh"

if [[ -z "${OFX_SOURCE_DIR:-}" && -f "${ROOT}/.ofx-ref/include/ofxCore.h" ]]; then
  OFX_SOURCE_DIR="${ROOT}/.ofx-ref"
fi
if [[ -n "${OFX_SOURCE_DIR:-}" ]]; then
  if [[ ! -f "${OFX_SOURCE_DIR}/include/ofxCore.h" ]]; then
    echo "error: OFX_SOURCE_DIR='${OFX_SOURCE_DIR}' has no include/ofxCore.h" >&2
    exit 2
  fi
  export OFX_SOURCE_DIR
  echo "[ofx] using ${OFX_SOURCE_DIR}"
fi

# A missing ONNX Runtime skips one template, it does not abort the run. The
# reference and CUDA plug-ins need nothing, and exiting here meant a machine
# without ONNX Runtime never tested them at all.
#
# Skipping is not the same as passing, and the difference has to survive the
# log: this template's Windows build was broken for months while every run
# printed "all suites passed" and exited 0, because nothing failed - the
# template simply never ran. Three rules follow: the summary says what did NOT
# run, a CI run fails unless the hole is accepted explicitly, and the skip is
# never counted as a suite that passed.
onnx=1
if [[ "$(plan_onnx)" == "0" ]]; then
  onnx=0
  echo "[onnx] ONNXRUNTIME_ROOT is unset: templates/onnx-inference-ofx will NOT be built or tested"
  echo "       Point it at a directory with include/onnxruntime_cxx_api.h and"
  echo "       lib/libonnxruntime.so (see templates/onnx-inference-ofx/build.sh --help)."
fi

# The Vulkan template has a third shape: with a Vulkan SDK it builds the device
# path, with OFXPLUGIN_VULKAN=OFF it builds and tests the CPU path and reports the
# device step as NOT VERIFIED, and with neither it cannot build at all. The last
# case is a named hole, not a red run - a machine without an SDK has not failed
# the template. It is not enforced in CI the way ONNX and OpenCL are, because the
# workflow builds it in a job that installs the SDK.
vulkan="ran"
if [[ "$(plan_vulkan)" == "no-sdk" ]]; then
  vulkan="no-sdk"
  echo "[vulkan] no VULKAN_SDK or VULKAN_INCLUDE_DIR: templates/minimal-vulkan-ofx"
  echo "         will NOT be built. Set VULKAN_SDK, or OFXPLUGIN_VULKAN=OFF to"
  echo "         build its CPU path only."
fi

# The CUDA template runs in one of two modes, and the summary has to say which.
# CPU_ONLY=1 asks for the fallback path on purpose, and a machine without nvcc
# ends up there anyway; in neither case does a kernel run, so no summary line may
# claim one did. Same rule as the ONNX skip above: a hole is named, not rounded up
# to "passed".
gpu_mode="$(plan_gpu)"
if [[ "${gpu_mode}" == "CPU_ONLY (no nvcc)" ]]; then
  # build.sh exits 2 when asked for CUDA and there is no nvcc, by design; the
  # single command must still work on a machine without a toolkit.
  export CPU_ONLY=1
fi

# The line above the list. It names every hole the list then spells out: a run
# that skipped the ONNX template and the GPU step must not be summarised as if
# only one thing was missing.
summary_headline() {
  local holes=() text="" i
  [[ "${onnx}" == "1" ]] || holes+=("one template was not built")
  [[ "${vulkan:-ran}" == "ran" ]] || holes+=("the Vulkan template was not built")
  [[ "${gpu_mode}" == "CUDA" ]] || holes+=("the GPU step did not run")
  for ((i = 0; i < ${#holes[@]}; i++)); do
    if ((i > 0)); then
      if ((i == ${#holes[@]} - 1)); then text+=" and "; else text+=", "; fi
    fi
    text+="${holes[i]}"
  done
  if [[ -z "${text}" ]]; then
    echo "all suites passed, every template that was built:"
  else
    echo "all suites that ran passed, but ${text}:"
  fi
}

# A run that claims to cover everything is only allowed to stay green without
# the template when a human says so. CI defines CI=true, GitHub Actions
# GITHUB_ACTIONS, Azure Pipelines TF_BUILD and Buildkite BUILDKITE; any of them
# turns the skip into a failure, because that is where a silently unbuilt
# template hid.
in_ci() {
  [[ -n "${CI:-}${GITHUB_ACTIONS:-}${TF_BUILD:-}${BUILDKITE:-}" ]]
}

# The block a reader sees before the counts, so "all suites passed" is never the
# last word while one template was skipped.
report_skipped_onnx() {
  [[ "${onnx}" == "0" ]] || return 0
  echo
  echo "------------------------------------------------------------------"
  echo "NOT VERIFIED: templates/onnx-inference-ofx"
  echo "  ONNXRUNTIME_ROOT is unset, so nothing in that template was built or"
  echo "  tested: not its build, not its host contract, not its ai_pipeline test."
  echo "  The counts above do not cover it."
  echo "  Close it with: ONNXRUNTIME_ROOT=/path/to/onnxruntime ./run-tests.sh"
  echo "------------------------------------------------------------------"
}

# The Vulkan template, when the machine had no SDK to build against.
report_skipped_vulkan() {
  [[ "${vulkan:-ran}" == "ran" ]] && return 0
  echo
  echo "------------------------------------------------------------------"
  echo "NOT VERIFIED: templates/minimal-vulkan-ofx"
  echo "  There was no Vulkan SDK to configure against, so nothing in that"
  echo "  template was built or tested: not its path policy, not its bundle,"
  echo "  not its contract test, not the device suite. The counts above do not"
  echo "  cover it."
  echo "  Close it with: VULKAN_SDK=/path/to/sdk ./run-tests.sh"
  echo "------------------------------------------------------------------"
}

# The OpenCL template's suite, when the machine had no device to hand over.
report_skipped_opencl() {
  [[ "${opencl:-ran}" == "no-device" ]] || return 0
  echo
  echo "------------------------------------------------------------------"
  echo "NOT A PASS: templates/minimal-opencl-ofx - NOT VERIFIED"
  echo "  No OpenCL platform or device: the plug-in was built and its artifact"
  echo "  checked, and the suite exited 77 without rendering anything through a"
  echo "  queue. The counts above do not cover its device path, so this run is not"
  echo "  evidence that the device path works."
  echo "  Close it with: apt install pocl-opencl-icd libpocl2-common"
  echo "------------------------------------------------------------------"
}

# The GPU half of the CUDA template, when it was not exercised. It runs on the
# CPU fallback path, which is a real result - just not a kernel result.
report_skipped_gpu() {
  [[ "${gpu_mode}" != "CUDA" ]] || return 0
  echo
  echo "------------------------------------------------------------------"
  echo "NOT VERIFIED: GPU kernels (templates/minimal-cuda-ofx)"
  echo "  ${gpu_mode}: the template built and tested its CPU fallback only, so no"
  echo "  cubin was loaded and nothing ran on a device. The counts above do not"
  echo "  cover it."
  echo "  Close it with: ./run-tests.sh   (without CPU_ONLY, nvcc on PATH)"
  echo "------------------------------------------------------------------"
}

# The self-tests every route runs: five checks of a tool or a module, none of
# which needs a host, a GPU or a C compiler. The halo check hashes a file, the
# glibc one feeds a canned readelf, the Resolve ones are plain Python, and the
# fixture self-test needs one package. Written once, because both routes run the
# same list.
run_tool_self_tests() {
  echo
  echo "== halo value: the stored overlap must still belong to this model =="
  "${ROOT}/tools/measure-halo.sh" \
    "${ROOT}/templates/onnx-inference-ofx/models/test_conv.onnx" --check

  # A comparison can regress while every template stays unchanged, so the tool
  # that compares glibc versions is shown failing before it is credited.
  echo
  echo "== glibc bound self-test: the comparison must fail on a bound that is too low =="
  "${ROOT}/tools/check-glibc.sh" --max 2.17 --selftest

  # A release manifest is a gate on what ships, so it is shown refusing an
  # unlisted file before a release is credited with a clean one.
  echo
  echo "== release manifest self-test: an unlisted file must be reported =="
  "${documentation_python}" "${ROOT}/tools/bundle-manifest.py" --selftest

  # The one download CI makes is the ONNX Runtime package, and its digest is the
  # only thing that says the bytes are the ones this repository measured. The
  # pin is shown refusing a package that does not match it.
  echo
  echo "== NuGet pin self-test: a package that does not match its pin must be refused =="
  "${documentation_python}" "${ROOT}/tools/unpack-ort-nuget.py" --selftest

  # The staging step of a release bundle is PowerShell, so this one runs only
  # where PowerShell is. Its 25 checks cover a missing file, a mid-copy read
  # error, a wrong cudnn generation and a run killed between the two renames.
  echo
  if command -v powershell.exe >/dev/null 2>&1; then
    echo "== bundle staging self-test: a run killed between the renames must recover =="
    powershell.exe -NoProfile -ExecutionPolicy Bypass \
      -File "${ROOT}/tools/stage-bundle-test.ps1"
  else
    echo "== bundle staging self-test (skipped: powershell.exe is not on PATH)"
  fi

  # The diagnostic a user runs when a host shows nothing is shown refusing an
  # absent install and a module that is not a library, before a passed install is
  # credited. Its first checks read the tool's own usage line, so a deleted
  # verb fails here.
  echo
  echo "== install / uninstall / did-it-load: an empty folder and a broken module must be refused =="
  "${documentation_python}" "${ROOT}/tools/check-install.py"

  # Host quirks lived in three places - a C++ table, a document, and nowhere
  # for a host this repository never ran. The table is one place now, and the
  # gate shows a drifted row, a missing profile field and a document that
  # does not carry its own property name, before a green run is credited.
  echo
  echo "== host property table: the table, the fake-host profiles and the host documents must agree =="
  "${documentation_python}" "${ROOT}/tools/check-hosts.py"
  "${documentation_python}" "${ROOT}/tools/check-hosts.py" --selftest

  # A document split is a move, and a move and a cut look the same in a diff. The
  # registry and the frozen copies are compared line by line here, so a dropped
  # line, a duplicated one, an invented one or a heading left behind in the hub
  # fails by file and line.
  echo
  echo "== document splits: every moved line is in exactly one place =="
  "${documentation_python}" "${ROOT}/tools/check-splits.py"

  # A heading's part is part of the move, and its order and nesting are the
  # reader's only map. Two swapped headings, or one that drifted into the next
  # part, read as a rewrite; the selftest shows the rule refusing both.
  echo
  echo "== split headings: a moved heading keeps its part, its order and its level =="
  "${documentation_python}" "${ROOT}/tools/check-splits.py" --selftest

  # A link that resolves to a file but lands on no heading is the failure a
  # restructure leaves behind. The rule is the link check in check-docs; this
  # drives it and shows a broken anchor and a fence line being refused.
  echo
  echo "== markdown anchors: every path.md#anchor names a heading in the target =="
  "${documentation_python}" "${ROOT}/tools/check-anchors.py"
  "${documentation_python}" "${ROOT}/tools/check-anchors.py" --selftest

  # The generator's two ladders carry the same nine stages, written twice - once in
  # a .bat and once in a .sh. They diverged once and nothing failed, so the two
  # lists are compared here, stage by stage, before either ladder runs.
  echo
  echo "== generator ladders: the .bat and the .sh must print the same nine stages =="
  "${documentation_python}" "${ROOT}/tools/check-generator-stages.py"

  # Six plug-in rules lived only in one project's notes. Each is code with a check
  # now, and the check prints its name, so a behaviour reverted in the source
  # fails here rather than being argued about in prose.
  echo
  echo "== plug-in patterns: the choice menu, the failed render, the write target, the cache, the reader, the clamp =="
  "${documentation_python}" "${ROOT}/tools/check-patterns.py"

  # Six templates used to write the same forty lines of bundle layout. One
  # module is the copy now, and this shows that a template which drifts back
  # to its own arch directory is named, and that every built bundle still
  # installs and load-checks.
  echo
  echo "== one bundle path: every template on cmake/OpenFXBundle.cmake, every built bundle installs and loads =="
  echo "   (--depth-probe also builds a copy one directory deeper than any template here)"
  "${documentation_python}" "${ROOT}/tools/check-bundles.py" --depth-probe

  # The factory is what the benchmark scores, and a gate that can hang forever
  # is a gate a CI runner kills at its own limit. Its refusals - a blank
  # requirement, a rejected alternative with no sentence, a Generator spec
  # refused before the implementer - and its one-second timeout are shown here
  # before a green factory run is credited.
  echo
  echo "== factory self-test: a blank requirement and a hung stage must both be named =="
  "${documentation_python}" "${ROOT}/tools/factory.py" --selftest

  # A benchmark score is a comparison between models, so the arithmetic behind
  # it is shown on synthetic reports: a refusal must not match a complete run,
  # and a task that times out must be scored as unfinished, not as a loss.
  echo
  echo "== agent benchmark self-test: a refusal must not match a complete run =="
  "${documentation_python}" "${ROOT}/tools/agent-benchmark.py" --selftest

  # Parity is one declared bound per device type (testing-layers.md section 6).
  # The comparison is shown failing in both directions on synthetic frames, so a
  # bound nothing can exceed is not what the table says it is.
  echo
  echo "== parity self-test: a frame over its bound must be named per channel =="
  "${documentation_python}" "${ROOT}/tools/check-parity.py" --selftest

  # A benchmark that cannot say what a regression looks like is a table, not a
  # gate, so the comparison is shown naming a row before the threshold is
  # credited. It needs no bundle and no device.
  echo
  echo "== frame benchmark self-test: a row over its baseline ratio must be named =="
  "${documentation_python}" "${ROOT}/tools/bench-frames.py" --selftest

  # The workflows are the one part of the tree nothing here compiles: a floating
  # action tag or an indentation error otherwise surfaces in CI, after the push.
  echo
  echo "== workflow pins: a tag-pinned or malformed workflow must be reported =="
  "${documentation_python}" "${ROOT}/tools/check-workflows.py" --selftest
  "${documentation_python}" "${ROOT}/tools/check-workflows.py"

  # A dependency name is the one thing an agent can invent that a build will
  # fetch anyway, so the allowlist and its pins are gated before any build.
  echo
  echo "== dependency allowlist: an unlisted name or a short hash must be reported =="
  "${documentation_python}" "${ROOT}/tools/check-deps.py" --selftest
  "${documentation_python}" "${ROOT}/tools/check-deps.py"

  # A mutation score is the number that says whether the suites would notice a
  # changed line. The score needs a compiler and minutes, so the gate runs its
  # verdict arithmetic and its substitution, not the mutants themselves.
  echo
  echo "== mutation scoring self-test: a build failure is not a kill =="
  "${documentation_python}" "${ROOT}/tools/mutate.py" --selftest

  # A run graded inside the tree it edits can pass by editing the tree, so the
  # wrapper that hashes the tree before and after is shown refusing that.
  echo
  echo "== sandbox self-test: a run that changes the tree is not credited =="
  "${documentation_python}" "${ROOT}/tools/sandbox-run.py" --selftest

  # The bounded repair loop is shown refusing a protected test or threshold edit,
  # stopping at its attempt limit, and requiring approval for destructive work.
  echo
  echo "== bounded repair self-test: a protected edit or unapproved deletion must stop =="
  "${documentation_python}" "${ROOT}/tools/repair-loop.py" --selftest

  # The performance report aggregates only measured sources; a missing stage is
  # named, not estimated.
  echo
  echo "== performance report self-test: missing stages stay n/a =="
  "${documentation_python}" "${ROOT}/tools/performance-report.py" --selftest

  # A provider is refused by a host whose CUDA major differs, and the host's
  # report is `Error 1114` with no file named. The gate reads the major from the
  # provider's import names, so its fixtures are the 13-against-12 pair a host
  # rejects and the 12-against-12 pair it accepts.
  echo
  echo "== runtime inspection: a CUDA 13 provider must be named against a CUDA 12 host =="
  "${documentation_python}" "${ROOT}/tools/check-runtime.py" --self-test

  # The probe decides which templates and suites a machine may use, so its
  # decision table is shown failing for a missing capability before a "ready"
  # is credited.
  echo
  echo "== environment probe: a missing capability must block its suite =="
  "${documentation_python}" "${ROOT}/tools/probe-env.py" --self-test

  # A metric floor is a gate only if it can fail, so the comparison and the
  # report parser are shown on their truth table before the matrix is credited.
  # No bundle and no host: the fixtures are compared by the harness the CI job
  # builds, and this checks the arithmetic around it.
  echo
  echo "== fixture thresholds self-test: a value under its floor must be named =="
  "${documentation_python}" "${ROOT}/tools/check-fixtures.py" --selftest

  # The Resolve suite needs a host; its two host-free halves do not.
  echo
  echo "== resolve pixel checks: a uniform, black or wrong-sized frame must fail =="
  "${documentation_python}" "${ROOT}/tests/resolve/checks.py"
  echo
  echo "== resolve stale-file test: a second run in one directory must not pass =="
  "${documentation_python}" "${ROOT}/tests/resolve/test_stale_file.py"
  echo
  echo "== resolve start-retry test: a start the host kills must be retried once =="
  "${documentation_python}" "${ROOT}/tests/resolve/test_start_retry.py"
  echo
  echo "== resolve api test: UI default, host log tail, fast handshake failure =="
  "${documentation_python}" "${ROOT}/tests/resolve/test_resolve_api.py"
  echo
  echo "== resolve render-one test: validation, UI start, frame and teardown =="
  "${documentation_python}" "${ROOT}/tests/resolve/test_render_one.py"

  # The matrix has host-free halves too, and its writers are what a CI failure
  # is read from: a failed case has to be counted in JUnit and named in HTML
  # before any run of it is credited.
  echo
  echo "== resolve matrix self-test: a failed case must be counted in JUnit and HTML =="
  "${documentation_python}" "${ROOT}/tests/resolve/matrix.py" --selftest
  echo
  echo "== resolve adapter self-test: isolation refusals and the host-rendered label gate =="
  "${documentation_python}" "${ROOT}/tests/resolve/adapter.py" --selftest

  # Writing the fixtures and loading them back is a test of the tool. It imports
  # all three packages, so all three are asked for in one line - a missing one
  # would otherwise end the run inside an import traceback instead of naming the
  # hole. Past the gate the tool's exit code is the verdict.
  echo
  if ! "${documentation_python}" -c 'import numpy, onnx, onnxruntime' >/dev/null 2>&1; then
    echo "== test fixtures (skipped: numpy, onnx or onnxruntime is not installed)"
    return 0
  fi
  echo "== test fixtures: synthetic models must load and match their shapes =="
  "${documentation_python}" "${ROOT}/tools/make-testmodels.py" --out "${ROOT}/build/test-fixtures"

  # The VRAM model is written with its weights in a second file, so the load
  # that is worth checking is the one with that file moved away: a model that
  # still loads without it would make the tool's own check worthless.
  echo
  echo "== VRAM model: a model without its weights file must not load =="
  "${documentation_python}" "${ROOT}/tools/make-vram-model.py" --selftest
}

summary_tool_tests() {
  echo "  halo value check                (models/test_conv.onnx)"
  echo "  glibc bound self-test           (tools/check-glibc.sh --selftest)"
  if command -v powershell.exe >/dev/null 2>&1; then
    echo "  bundle staging self-test        (tools/stage-bundle-test.ps1)"
  else
    echo "  NOT RUN: bundle staging         (powershell.exe is not on PATH)"
  fi
  echo "  install / uninstall / load check (tools/check-install.py)"
  echo "  host property table              (tools/check-hosts.py, table vs profiles vs docs)"
  echo "  plug-in patterns                 (tools/check-patterns.py, testkit/patterns)"
  echo "  generator ladders agree          (tools/check-generator-stages.py)"
  echo "  document splits lossless         (tools/check-splits.py, tools/doc-splits)"
  echo "  split heading order and level    (tools/check-splits.py --selftest)"
  echo "  markdown anchors resolve         (tools/check-anchors.py)"
  echo "  one bundle path, install + load (tools/check-bundles.py --depth-probe)"
  echo "  factory self-test               (tools/factory.py --selftest)"
  echo "  agent benchmark self-test       (tools/agent-benchmark.py --selftest)"
  echo "  parity self-test                (tools/check-parity.py --selftest)"
  echo "  dependency allowlist self-test   (tools/check-deps.py --selftest)"
  echo "  NuGet package pin self-test      (tools/unpack-ort-nuget.py --selftest)"
  echo "  mutation scoring self-test       (tools/mutate.py --selftest)"
  echo "  sandbox self-test                (tools/sandbox-run.py --selftest)"
  echo "  repair loop self-test            (tools/repair-loop.py --selftest)"
  echo "  performance report self-test     (tools/performance-report.py --selftest)"
  echo "  environment probe self-test     (tools/probe-env.py --self-test)"
  echo "  runtime inspection self-test    (tools/check-runtime.py --self-test)"
  echo "  frame benchmark self-test       (tools/bench-frames.py --selftest)"
  echo "  fixture thresholds self-test    (tools/check-fixtures.py --selftest)"
  echo "  resolve pixel checks            (tests/resolve/checks.py)"
  echo "  resolve stale-file test         (tests/resolve/test_stale_file.py)"
  echo "  resolve start-retry test        (tests/resolve/test_start_retry.py)"
  echo "  resolve matrix self-test         (tests/resolve/matrix.py --selftest)"
  echo "  resolve adapter self-test        (tests/resolve/adapter.py --selftest)"
  if "${documentation_python}" -c 'import numpy, onnx, onnxruntime' >/dev/null 2>&1; then
    echo "  test fixtures                   (tools/make-testmodels.py)"
    echo "  VRAM model self-test            (tools/make-vram-model.py --selftest)"
  else
    echo "  NOT RUN: test fixtures          (numpy, onnx or onnxruntime is missing)"
    echo "  NOT RUN: VRAM model self-test   (numpy, onnx or onnxruntime is missing)"
  fi
}

# Called after the summary, so a CI failure still carries the full result.
require_onnx_in_ci() {
  [[ "${onnx}" == "0" ]] || return 0
  in_ci || return 0
  if [[ "${ALLOW_SKIPPED_TEMPLATES:-0}" == "1" ]]; then
    echo "warning: CI without ONNXRUNTIME_ROOT, accepted by ALLOW_SKIPPED_TEMPLATES=1" >&2
    return 0
  fi
  echo "error: this is a CI run without ONNXRUNTIME_ROOT, so the" >&2
  echo "       onnx-inference-ofx template was never exercised. That is how its" >&2
  echo "       Windows build stayed broken while every run went green." >&2
  echo "       Provide ONNXRUNTIME_ROOT, or set ALLOW_SKIPPED_TEMPLATES=1 to" >&2
  echo "       accept the hole in this run on purpose." >&2
  exit 1
}

# The same rule for the fourth template: on a CI machine a missing device is a
# suite that did not run, not a machine that did its best. The block above says
# what is missing; this makes the step red, because a green tick over a device
# path nobody exercised is the reading that block exists to prevent.
require_opencl_in_ci() {
  [[ "${opencl:-ran}" == "no-device" ]] || return 0
  in_ci || return 0
  if [[ "${ALLOW_SKIPPED_TEMPLATES:-0}" == "1" ]]; then
    echo "warning: CI without an OpenCL device, accepted by ALLOW_SKIPPED_TEMPLATES=1" >&2
    return 0
  fi
  echo "error: NOT A PASS - this is a CI run without an OpenCL device, so the" >&2
  echo "       minimal-opencl-ofx suite rendered nothing through a queue. A job" >&2
  echo "       that ran it on a CPU device (pocl-opencl-icd) is the only pass." >&2
  echo "       Install one, or set ALLOW_SKIPPED_TEMPLATES=1 to accept the hole." >&2
  exit 1
}

# The platform was decided above, before the plan was printed, so --dry-run and
# the run itself read the same branch.
if [[ "${windows}" == "1" ]]; then
  echo
  echo "[platform] Windows: using the .bat runners (no nm, readelf or g++ here)"
  echo
  echo "== reference plug-in: minimal-ofx (build, artifact, contract) =="
  run_template "minimal-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-generator-ofx (build, artifact, contract, binary16, masks) =="
  # The generator's own nine-stage ladder: the binary16 conversion against the
  # F16C instruction (on a compiler without F16C the shell ladder says so and
  # compares the snippet with the independent reference), the frame in two
  # layouts with two controls that must fail, and four mask runs
  # (references/generators.md §2 and §7). The POSIX branch runs the same shell
  # ladder.
  run_template "minimal-generator-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-generator-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-transform-ofx (build, artifact, contract, golden shift/clamp/identity) =="
  run_template "minimal-transform-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-transform-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-composite-ofx (build, artifact, contract, golden blend/full/identity) =="
  run_template "minimal-composite-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-composite-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-overlay-ofx (build, artifact, contract, golden crosshair/full/identity) =="
  run_template "minimal-overlay-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-overlay-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-cuda-ofx (build, artifact, contract) =="
  run_template "minimal-cuda-ofx" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-cuda-ofx/test/run-tests.bat")" Release

  echo
  echo "== compile check: minimal-cuda-ofx with CPU_ONLY=1 =="
  # The build windows.yml does before it installs a toolkit, and the one nothing
  # local compiled until 2026-11-28: the CPU path called DeviceMemoryFreeBytes(),
  # whose declaration sits inside Kernel.cuh's OFXPLUGIN_WITH_CUDA block, so the
  # configure stopped at error C3861 while every local run - which builds the CUDA
  # path - stayed green. Its own tree (OFXPLUGIN_BUILD_DIR), because CPU_ONLY flips
  # the cache of the build beside it. What it proves: the fallback path compiles,
  # its bundle passes the artifact check without device code, and its contract
  # suite passes. What it does not: no kernel runs, no cubin is demanded, and the
  # CUDA branch of the Device label stays unproven.
  run_template "minimal-cuda-ofx CPU_ONLY=1" \
    env CPU_ONLY=1 OFXPLUGIN_BUILD_DIR="${ROOT}/templates/minimal-cuda-ofx/build-cpu-only" \
    cmd //c "$(cygpath -w "${ROOT}/templates/minimal-cuda-ofx/test/run-tests.bat")" Release

  echo
  echo "== test: minimal-opencl-ofx (build, artifact, contract, OpenCL suite) =="
  # Exit 77 means "no OpenCL device on this machine", which the runner prints
  # as NOT A PASS. It is not a build failure, so the run continues and the
  # summary carries the distinction instead of the exit code deciding it.
  set +e
  cmd //c "$(cygpath -w "${ROOT}/templates/minimal-opencl-ofx/test/run-tests.bat")"
  opencl_win=$?
  set -e

  if [[ "${onnx}" == "1" ]]; then
    echo
    echo "== build + test: onnx-inference-ofx =="
    run_template "onnx-inference-ofx" win_onnx_stage
  else
    echo
    echo "== test: onnx-inference-ofx (skipped: ONNXRUNTIME_ROOT unset) =="
  fi

  if [[ "${vulkan}" == "ran" ]]; then
    echo
    echo "== test: minimal-vulkan-ofx (build, path policy, artifact, contract, device) =="
    run_template "minimal-vulkan-ofx" \
      cmd //c "$(cygpath -w "${ROOT}/templates/minimal-vulkan-ofx/test/run-tests.bat")" Release
  else
    echo
    echo "== test: minimal-vulkan-ofx (skipped: no Vulkan SDK) =="
  fi

  echo
  echo "== negative controls: broken plug-ins must fail, the pattern must pass =="
  # Through run_template, like every suite: a bare call under `set -e` ended the
  # run at the first failure, before the summary that lists it (row 155).
  run_template "negative controls" \
    cmd //c "$(cygpath -w "${ROOT}/testkit/run-negative-controls.bat")"

  run_template "tool self-tests" run_tool_self_tests

  echo
  echo "== comparator self-test: the golden comparison must fail on a corrupt reference =="
  run_template "comparator self-test" \
    cmd //c "$(cygpath -w "${ROOT}/testkit/selftest-compare.bat")"
  echo
  echo
  echo "=================================================================="
  summary_headline
  echo "  docs drift check                (tools/check-docs.py, incl. the ONNX Runtime pin)"
  echo "  reference build + artifact      (minimal-ofx, dumpbin)"
  echo "  artifact + fake host            (minimal-ofx, minimal-cuda-ofx)"
  echo "  CPU-only compile check          (minimal-cuda-ofx with CPU_ONLY=1: compiles, no device)"
  # The ladder no other line here named: it runs on this branch, and a summary
  # that listed neither it nor the inference suite read as if two templates had
  # not been built (row 155).
  echo "  generator ladder                (minimal-generator-ofx, binary16 + four mask runs)"
  # All four templates now have a .bat runner: the OpenCL one loads its module
  # with LoadLibraryA and the driver's OpenCL.dll where the POSIX script uses
  # dlopen and libOpenCL.so.1, so the suite that used to be named "POSIX-only"
  # runs here too - against a real device, or as a named NOT A PASS when the
  # machine has none.
  if [[ "${opencl_win:-0}" == "0" ]]; then
    echo "  OpenCL device suite             (minimal-opencl-ofx, contract_test + opencl_suite)"
  elif [[ "${opencl_win:-0}" == "77" ]]; then
    echo "  NOT RUN: OpenCL device suite    (minimal-opencl-ofx: no OpenCL device)"
  else
    echo "  FAILED: OpenCL device suite     (minimal-opencl-ofx, exit ${opencl_win})"
  fi
  if [[ "${gpu_mode}" == "CUDA" ]]; then
    echo "  GPU kernels                     (as test/run-tests.bat reported above)"
  else
    echo "  NOT RUN: GPU kernels            (${gpu_mode})"
  fi
  if [[ "${vulkan}" == "ran" ]]; then
    echo "  Vulkan path + device suite      (minimal-vulkan-ofx, path policy + vulkan_suite)"
  else
    echo "  NOT RUN: minimal-vulkan-ofx     (no Vulkan SDK: set VULKAN_SDK)"
  fi
  echo "  negative controls               (testkit/run-negative-controls.bat)"
  summary_tool_tests
  echo "  comparator self-test            (testkit/selftest-compare.bat)"
  if [[ "${onnx}" == "1" ]]; then
    echo "  inference suite                 (onnx-inference-ofx, contract x3 + shipped model + tiling)"
  else
    echo "  NOT RUN: onnx-inference-ofx     (ONNXRUNTIME_ROOT unset)"
  fi
  echo "RUN_VALGRIND, SANITIZE and the glibc bound are POSIX-only: no valgrind,"
  echo "no readelf, and a PE image has no GLIBC_ version table"
  echo "=================================================================="
  report_skipped_onnx
  report_skipped_vulkan
  report_skipped_gpu
  if [[ "${opencl_win:-0}" == "77" ]]; then
    opencl="no-device"
  fi
  require_onnx_in_ci
  require_opencl_in_ci
  # 77 is "no device on this machine", which the summary already names; anything
  # else non-zero is a failed suite and has to leave the script red - which under
  # --keep-going means recorded now and reported after the summary.
  if [[ "${opencl_win:-0}" != "0" && "${opencl_win:-0}" != "77" ]]; then
    if [[ "${KEEP_GOING}" == "1" ]]; then
      record_failure "minimal-opencl-ofx (exit ${opencl_win})"
    else
      exit 1
    fi
  fi
  keep_going_exit 0
fi

# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
echo
echo "== build: minimal-cuda-ofx (${gpu_mode}) =="
run_template "build: minimal-cuda-ofx" posix_build_cuda

echo
if [[ "${onnx}" == "1" ]]; then
  echo "== build: onnx-inference-ofx =="
  run_template "build: onnx-inference-ofx" posix_build_onnx
else
  echo "== build: onnx-inference-ofx (skipped: ONNXRUNTIME_ROOT unset) =="
fi

# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------
# The reference plug-in has no GPU or model dependency, so it builds and
# verifies itself first; a failure here means the scaffold or the toolchain, not
# kernel maths.
echo
echo "== reference plug-in: minimal-ofx (build, artifact, contract) =="
run_template "minimal-ofx" posix_test_minimal

echo
echo "== test: minimal-generator-ofx (build, artifact, contract, binary16, masks) =="
run_template "minimal-generator-ofx" posix_test_generator

echo
echo "== test: minimal-transform-ofx (build, artifact, contract, golden shift/clamp/identity) =="
run_template "minimal-transform-ofx" posix_test_transform

echo
echo "== test: minimal-composite-ofx (build, artifact, contract, golden blend/full/identity) =="
run_template "minimal-composite-ofx" posix_test_composite

echo
echo "== test: minimal-overlay-ofx (build, artifact, contract, golden crosshair/full/identity) =="
run_template "minimal-overlay-ofx" posix_test_overlay

echo
echo "== test: minimal-cuda-ofx =="
run_template "minimal-cuda-ofx" posix_test_cuda

echo
echo "== compile check: minimal-cuda-ofx with CPU_ONLY=1 =="
# The same check as the Windows route: the fallback path must compile and its
# checks must pass, in a tree of its own so the CUDA build beside it keeps its
# cache. A device is not involved either way - see the Windows route's comment.
run_template "minimal-cuda-ofx CPU_ONLY=1" posix_cpu_only

# The OpenCL template asks the machine for a device, and a machine without one
# has not failed - it has not run the suite. Exit 77 is the suite's word for
# that, so it becomes a named hole below instead of a red run.
echo
echo "== test: minimal-opencl-ofx (build, artifact, OpenCL suite) =="
opencl="ran"
set +e
"${ROOT}/templates/minimal-opencl-ofx/test/run-tests.sh"
status=$?
set -e
if [[ "${status}" == "77" ]]; then
  opencl="no-device"
elif [[ "${status}" != "0" ]]; then
  if [[ "${KEEP_GOING}" == "1" ]]; then
    record_failure "minimal-opencl-ofx (exit ${status})"
    opencl="failed"
  else
    exit "${status}"
  fi
fi

echo
if [[ "${onnx}" == "1" ]]; then
  echo "== test: onnx-inference-ofx =="
  run_template "onnx-inference-ofx" posix_test_onnx
else
  echo "== test: onnx-inference-ofx (skipped: ONNXRUNTIME_ROOT unset) =="
fi

echo
if [[ "${vulkan}" == "ran" ]]; then
  echo "== test: minimal-vulkan-ofx (build, path policy, artifact, contract, device) =="
  run_template "minimal-vulkan-ofx" posix_test_vulkan
else
  echo "== test: minimal-vulkan-ofx (skipped: no Vulkan SDK) =="
fi

# ---------------------------------------------------------------------------
# glibc bound
# ---------------------------------------------------------------------------
# The floor is a property of the bundle, not of the repository. The two plug-ins
# this repository builds from its own sources target the 2.17 baseline the OFX
# SDK is built against; the inference bundle ships a prebuilt ONNX Runtime that
# needs 2.28 and, built with this container's toolchain, links 2.32 in the
# plug-in itself. Each number is a claim in references/cmake-and-linking.md
# section 5, not a slice of a newer measurement.
#
# It runs here because a hand-run check found the inference bundle above the
# 2.17 floor on 2026-11-26 while this script stayed green: a bound that only
# appears in a checklist is a bound nobody enforces. Point GLIBC_MAX_* at another
# number when you target another platform - the default is the claim, the
# override is the experiment.
# The one build-folder variable every template's build script and runner reads.
# Unset it, each template uses its own build/; set it, the gates below must read
# the same directory the builds wrote instead of a hard-coded build/bundle.
template_build_dir() {
  local name="$1"
  if [[ -n "${OFXPLUGIN_BUILD_DIR:-}" ]]; then
    echo "${OFXPLUGIN_BUILD_DIR}"
  else
    echo "${ROOT}/templates/${name}/build"
  fi
}

glibc_max_minimal="${GLIBC_MAX_MINIMAL_OFX:-2.17}"
glibc_max_cuda="${GLIBC_MAX_MINIMAL_CUDA:-2.17}"
glibc_max_onnx="${GLIBC_MAX_ONNX:-2.32}"

glibc_gate() {
  local name="$1" bound="$2"
  shift 2
  local bundle
  for bundle in "$@"; do
    if [[ ! -d "${bundle}" ]]; then
      # A keep-going run already knows why: the build stage that should have
      # produced it is in the failure list. Skipping keeps the report to one
      # entry per defect instead of one per downstream gate.
      if [[ "${KEEP_GOING}" == "1" ]]; then
        record_failure "${name}: no bundle at ${bundle}"
        continue
      fi
      echo "error: ${name}: no bundle at ${bundle}" >&2
      echo "       the build stage did not produce it, so nothing was checked" >&2
      exit 2
    fi
    echo "-- ${name}: glibc <= ${bound}"
    "${ROOT}/tools/check-glibc.sh" --max "${bound}" "${bundle}"
  done
}

echo
echo "== glibc bound: every built bundle against the floor its template targets =="
glibc_gate "minimal-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-generator-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-generator-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-transform-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-transform-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-composite-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-composite-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-overlay-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-overlay-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-cuda-ofx" "${glibc_max_cuda}" \
  "$(template_build_dir minimal-cuda-ofx)"/bundle/*.ofx.bundle
glibc_gate "minimal-opencl-ofx" "${glibc_max_minimal}" \
  "$(template_build_dir minimal-opencl-ofx)"/bundle/*.ofx.bundle
glibc_217="7"
if [[ "${vulkan}" == "ran" ]]; then
  glibc_gate "minimal-vulkan-ofx" "${glibc_max_minimal}" \
    "$(template_build_dir minimal-vulkan-ofx)"/bundle/*.ofx.bundle
  glibc_217="8"
fi
if [[ "${onnx}" == "1" ]]; then
  glibc_gate "onnx-inference-ofx" "${glibc_max_onnx}" \
    "$(template_build_dir onnx-inference-ofx)"/bundle/*.ofx.bundle
else
  echo "-- onnx-inference-ofx: NOT CHECKED (ONNXRUNTIME_ROOT unset, no bundle built)"
fi

# ---------------------------------------------------------------------------
# Artifact check, read back from the built image
# ---------------------------------------------------------------------------
# The suites each inspect their own bundle, but `scripts/check-artifact.sh` had
# no caller at all - which is how it kept an executable bit missing and a wrong
# export count for weeks while every run stayed green. It reads the artifact
# rather than the sources: the export table, the loader's dependencies, and,
# when the build had a toolkit, the device code in the image. The CUDA flag is
# passed only for a run that actually compiled one, so a CPU_ONLY build is not
# asked to prove cubins it does not have.
echo
echo "== artifact check: exports and dependents of every built .ofx =="
artifact_check() {
  local name="$1"
  local build_dir="$(template_build_dir "${name}")"
  local candidates=( "${build_dir}/bundle/"*.ofx.bundle/Contents/*/*.ofx )
  local ofx="${candidates[0]}"
  if [[ ! -f "${ofx}" ]]; then
    if [[ "${KEEP_GOING}" == "1" ]]; then
      record_failure "${name}: no .ofx under build/bundle"
      return 0
    fi
    echo "error: ${name}: no .ofx under build/bundle" >&2
    echo "       the build stage did not produce it, so nothing was checked" >&2
    exit 2
  fi
  if [[ "${name}" == "minimal-cuda-ofx" && "${gpu_mode}" == "CUDA" ]]; then
    "${ROOT}/scripts/check-artifact.sh" "${ofx}" --cuda
  else
    "${ROOT}/scripts/check-artifact.sh" "${ofx}"
  fi
}
artifact_check minimal-ofx
artifact_check minimal-generator-ofx
artifact_check minimal-transform-ofx
artifact_check minimal-composite-ofx
artifact_check minimal-overlay-ofx
artifact_check minimal-cuda-ofx
artifact_check minimal-opencl-ofx
if [[ "${vulkan}" == "ran" ]]; then
  artifact_check minimal-vulkan-ofx
fi
if [[ "${onnx}" == "1" ]]; then
  artifact_check onnx-inference-ofx
else
  echo "-- onnx-inference-ofx: NOT CHECKED (ONNXRUNTIME_ROOT unset, no bundle built)"
fi

# ---------------------------------------------------------------------------
# Release manifest
# ---------------------------------------------------------------------------
# The artifact check reads the exports; this stage reads the tree a release
# would ship. Every file's size and SHA-256 and the licence row it answers to in
# THIRD_PARTY_NOTICES.md, written and then verified against the bundle it came
# from: a component that gained a file with no licence rule fails at `create`,
# and a manifest that no longer matches the tree fails at `verify`. The bundle
# itself is untouched - the manifest lands in a temporary directory, because a
# release artifact is what package.yml builds, not what a developer run leaves.
echo
echo "== release manifest: every built bundle, created then verified =="
MANIFEST_TMP="$(mktemp -d)"
manifest_gate() {
  local name="$1"
  local build_dir="$(template_build_dir "${name}")"
  local bundle
  for bundle in "${build_dir}/bundle/"*.ofx.bundle; do
    [[ -d "${bundle}" ]] || continue
    local base
    base="$(basename "${bundle}" .ofx.bundle)"
    "${documentation_python}" "${ROOT}/tools/bundle-manifest.py" create "${bundle}" \
      --out "${MANIFEST_TMP}/${base}.json" --sums "${MANIFEST_TMP}/${base}.sha256"
    "${documentation_python}" "${ROOT}/tools/bundle-manifest.py" verify "${bundle}" \
      --manifest "${MANIFEST_TMP}/${base}.json"
    echo "-- ${name}: ${base} manifest verified against the bundle"
  done
}
manifest_gate minimal-ofx
manifest_gate minimal-generator-ofx
manifest_gate minimal-transform-ofx
manifest_gate minimal-composite-ofx
manifest_gate minimal-overlay-ofx
manifest_gate minimal-cuda-ofx
manifest_gate minimal-opencl-ofx
if [[ "${vulkan}" == "ran" ]]; then
  manifest_gate minimal-vulkan-ofx
fi
if [[ "${onnx}" == "1" ]]; then
  manifest_gate onnx-inference-ofx
else
  echo "-- onnx-inference-ofx: NOT CHECKED (ONNXRUNTIME_ROOT unset, no bundle built)"
fi
rm -rf "${MANIFEST_TMP}"

# The controls assert their own failures and exit 0 when every fault is caught,
# so running them here keeps a green run green. They need a C compiler, which a
# suite run already implies; without one the stage says so instead of vanishing.
echo
if command -v cc >/dev/null 2>&1; then
  echo "== negative controls: broken plug-ins must fail, the pattern must pass =="
  # Through run_template, so --keep-going records a broken control and still
  # prints the summary; the summary line then says FAILED, not ran (row 155).
  before_controls=${#failed_stages[@]}
  run_template "negative controls" "${ROOT}/testkit/run-negative-controls.sh"
  if [[ ${#failed_stages[@]} -eq ${before_controls} ]]; then
    negative_controls="ran"
  else
    negative_controls="failed"
  fi
else
  echo "== negative controls (skipped: no cc) =="
  negative_controls="skipped"
fi

run_template "tool self-tests" run_tool_self_tests

# The comparator's own test: the suites trust it, so it has to be shown failing
# on a corrupt reference before it is credited with passing a good one.
echo
echo "== comparator self-test: the golden comparison must fail on a corrupt reference =="
run_template "comparator self-test" "${ROOT}/testkit/selftest-compare.sh"

echo
echo "=================================================================="
summary_headline
echo "  docs drift check                (tools/check-docs.py, incl. the ONNX Runtime pin)"
echo "  comparator self-test            (testkit/selftest-compare.sh)"
summary_tool_tests
echo "  reference build + artifact      (minimal-ofx)"
echo "  unit/equivalence  (cuda)        image/golden      (cuda, inference)"
echo "  artifact + fake host (all)      memory            (all)"
if [[ "${opencl}" == "ran" ]]; then
  echo "  OpenCL device path (PoCL)       render through a real context and queue"
elif [[ "${opencl}" == "failed" ]]; then
  echo "  FAILED: OpenCL device path      (minimal-opencl-ofx, see the log above)"
else
  echo "  NOT RUN: OpenCL device path     (no OpenCL device on this machine)"
fi
if [[ "${vulkan}" == "ran" ]]; then
  echo "  Vulkan path + device suite      (minimal-vulkan-ofx, path policy + vulkan_suite)"
else
  echo "  NOT RUN: minimal-vulkan-ofx     (no Vulkan SDK: set VULKAN_SDK)"
fi
echo "  generator ladder                (minimal-generator-ofx, binary16 + four mask runs)"
echo "  transform scaffold              (minimal-transform-ofx, golden shift/clamp/identity)"
echo "  compositing scaffold            (minimal-composite-ofx, golden blend/full/identity)"
echo "  overlay scaffold                (minimal-overlay-ofx, golden crosshair/full/identity)"
echo "  glibc bound per bundle          (2.17 x${glibc_217} / 2.32, cmake-and-linking.md §5)"
echo "  artifact check per bundle       (exports, dependents, device code)"
if [[ "${gpu_mode}" == "CUDA" ]]; then
  echo "  GPU kernels                     (minimal-cuda-ofx, on the device)"
else
  echo "  NOT RUN: GPU kernels            (${gpu_mode})"
fi
if [[ "${onnx}" == "0" ]]; then
  echo "  NOT RUN: onnx-inference-ofx     (ONNXRUNTIME_ROOT unset)"
fi
if [[ "${negative_controls}" == "ran" ]]; then
  echo "  negative controls               (testkit/run-negative-controls.sh)"
elif [[ "${negative_controls}" == "failed" ]]; then
  echo "  FAILED: negative controls       (testkit/run-negative-controls.sh)"
else
  echo "  NOT RUN: negative controls      (no cc)"
fi
echo "=================================================================="
report_skipped_onnx
report_skipped_vulkan
report_skipped_gpu
report_skipped_opencl
require_onnx_in_ci
require_opencl_in_ci
keep_going_exit 0
