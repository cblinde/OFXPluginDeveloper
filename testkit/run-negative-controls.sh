#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# Proves that contract_test detects faults instead of merely passing.
#
# Thirty-five controls are fed to the same harness the templates use. Three are
# separate broken plug-ins (stub_bad_status.c answers describe with ReplyDefault,
# stub_bad_type.c declares the wrong parameter type, and stub_sequence.c built
# with -DTIME_BLIND reads its gain at the current settings instead of at the
# frame's time). The rest are one stub built several ways: plain or internally
# tiled with the declared context read or ignored, a global effect that declares
# no context at all, a label that is never written and one that is, a mark in
# the four pointer layouts, a clip property that is re-read or cached, and one
# row written past the render window, which only the destination's canary bytes
# can see.
# Five more are the three failure-injection cases of references/testing-layers.md §11: a module registering two
# plug-ins (the same two exports either way, so the host has to ask by index), a
# device allocation that fails (the answer is kOfxStatGPUOutOfMemory plus a line
# saying so, and the fault is silence with the wrong status), and a shipped library
# that is present but unloadable (the module loads while it is intact and is refused
# once it is not). stub_cuda_alloc.c simulates the allocation - no CUDA runtime is
# linked - so these run with no device; a real failing cudaMalloc stays with the CUDA rows.
#
# The script succeeds only if every broken build exits non-zero *and* names the
# assertion, and every context-reading build passes. Those pairs are what make
# `--roi-context` and `--roi-context-tolerance` self-verifying: without the
# ignored build a check could be satisfied by any plug-in, and without the
# honoured build it could be unsatisfiable. The tiled pair covers the tolerance
# variant without needing the ONNX template's model or bundle.
#
# ../run-tests.sh runs this after the template suites, and its Windows
# counterpart - run-negative-controls.bat, the same thirty-five controls built with
# MSVC - after them on that platform. Both exit 0 when every fault is caught, so
# neither turns a green run red; run-tests.sh skips this stage by name when no C
# compiler is installed rather than pretending it ran. Run it directly to read
# the full harness output for one control:
#
#   testkit/run-negative-controls.sh [/path/to/openfx]
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
OPENFX="${1:-${OFX_SOURCE_DIR:-${ROOT}/.ofx-ref}}"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

BIN="${TMP}/contract_test"
"${HERE}/build-contract-test.sh" "${BIN}" "${OPENFX}"
INC="${OPENFX}/include"

cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/bad_status.ofx" "${HERE}/negative-controls/stub_bad_status.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/bad_type.ofx" "${HERE}/negative-controls/stub_bad_type.c"
# The temporal pair: the same multiply, one decision apart. The default build
# reads gain at the frame's time; -DTIME_BLIND reads the current value, which is
# what a still-only harness cannot tell apart from the aware build.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/sequence_ok.ofx" "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/sequence_blind.ofx" -DTIME_BLIND "${HERE}/negative-controls/stub_sequence.c"
# The picture half of the temporal pair: the plug-in fetches the source at t-1 and
# at t and writes their mean, which is only right if the host served two different
# frames. -DNEIGHBOURS -DTIME_BLIND asks for the current frame twice.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/neighbours.ofx" -DNEIGHBOURS "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/neighbours_blind.ofx" -DNEIGHBOURS -DTIME_BLIND \
   "${HERE}/negative-controls/stub_sequence.c"
# The fallback branch: the same neighbour read, with a fallback when the host
# refuses the older frame. The same stub without it must fail under
# --temporal-fallback, so the pass is the flag's doing.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/neighbours_fallback.ofx" -DNEIGHBOURS -DNEIGHBOURS_FALLBACK \
   "${HERE}/negative-controls/stub_sequence.c"
# Host reporting controls: project resolution before createInstance and the
# source clip frame range. One build expects the right values, one the wrong
# values and must be refused; the harness checks the same values itself.
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/project_ok.ofx" \
   -DPROJECT_PROBE -DPROJECT_W=80 -DPROJECT_H=60 -DPROJECT_PAR=1.5 \
   "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/project_wrong.ofx" \
   -DPROJECT_PROBE -DPROJECT_W=64 -DPROJECT_H=48 -DPROJECT_PAR=1.0 \
   "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/range_ok.ofx" \
   -DRANGE_PROBE -DRANGE_FIRST=4.25 -DRANGE_LAST=9.5 \
   "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/range_wrong.ofx" \
   -DRANGE_PROBE -DRANGE_FIRST=4 -DRANGE_LAST=9 \
   "${HERE}/negative-controls/stub_sequence.c"
# Same source, one decision apart: clamp the filter taps to the published
# source bounds (the context the plug-in asked for) or to the window it was
# told to render.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_ignored.ofx" -DIGNORE_CONTEXT "${HERE}/negative-controls/stub_roi_context.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_honoured.ofx" "${HERE}/negative-controls/stub_roi_context.c"
# The same two decisions again, with the stub tiling internally: -DTILED splits
# the window into 32-pixel cores, so dropping the context now shows up at a
# boundary the whole-frame render does not have. This is the pair behind
# --roi-context-tolerance, which the ONNX template exercises only with its own
# bundle.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_spatial.ofx" -DSPATIAL_FALSE "${HERE}/negative-controls/stub_roi_context.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_tiled_ignored.ofx" -DTILED -DIGNORE_CONTEXT \
   "${HERE}/negative-controls/stub_roi_context.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_tiled_ok.ofx" -DTILED "${HERE}/negative-controls/stub_roi_context.c"
# And the label control: the same stub declares the read-only `provider` label,
# gives it a default, and never writes it. If the harness accepted a default as
# proof, every plug-in that declared the label would pass without running.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_no_label.ofx" -DNO_LABEL "${HERE}/negative-controls/stub_roi_context.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_label_ok.ofx" -DWITH_LABEL "${HERE}/negative-controls/stub_roi_context.c"
# And the other half of --roi-context: a global effect answers
# GetRegionsOfInterest with the region it was asked about, and the harness has to
# skip the "cropped window must differ" half instead of failing it.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_global.ofx" -DROI_SELF "${HERE}/negative-controls/stub_roi_context.c"
# And the clip-property pair: the stub writes what it read from the source
# clip's `mediaID` into a label. Re-reading it passes; caching the first answer
# on the clip handle must fail, which is the invalidation bug the handover names.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/clip_echo.ofx" -DCLIP_ECHO "${HERE}/negative-controls/stub_roi_context.c"
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/clip_stale.ofx" -DCLIP_ECHO_ONCE "${HERE}/negative-controls/stub_roi_context.c"
# And the drawing control: a box filter plus one mark at a fixed image position,
# so the four pointer-origin/stride layouts stop being a claim in a README.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/roi_mark.ofx" -DDRAW_MARK "${HERE}/negative-controls/stub_roi_context.c"
# And the canary control: the same box filter, then one whole row past the last
# row of the render window. Nothing inside the buffer changes, so only the 0xa5
# guard bytes either side of the destination allocation can see it - which is the
# property the guard exists for, and the one an ASan-less platform has no other
# way to check.
cc -shared -fPIC -std=c99 -I "${INC}" \
   -o "${TMP}/dst_past_window.ofx" -DPAST_WINDOW "${HERE}/negative-controls/stub_roi_context.c"
# The failure-injection stubs (references/testing-layers.md §11). The two-factory build is stub_sequence.c
# with a second registration; the allocation pair is one source one decision
# apart; the shipped library is a real shared object beside the module that is
# replaced with a file that is not one.
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/two_factories.ofx" \
   -DTWO_FACTORIES "${HERE}/negative-controls/stub_sequence.c"
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/cuda_alloc.ofx" \
   "${HERE}/negative-controls/stub_cuda_alloc.c"
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/cuda_silent.ofx" -DSILENT \
   "${HERE}/negative-controls/stub_cuda_alloc.c"
cc -shared -fPIC -o "${TMP}/libhelper.so.1" "${HERE}/negative-controls/library_helper.c"
# The library comes after the object that needs it: Ubuntu's ld defaults to
# --as-needed and drops a library it has not yet seen a use for, which left the
# module with an undefined symbol and no NEEDED entry instead of a dependency.
cc -shared -fPIC -std=c99 -I "${INC}" -o "${TMP}/bad_deps.ofx" \
   "${HERE}/negative-controls/stub_bad_deps.c" \
   -L "${TMP}" -l:libhelper.so.1 -Wl,-rpath,'$ORIGIN' -Wl,--no-as-needed


# The harness's default source is one constant colour, and a box filter over a
# constant image has no seam to find: every window would agree no matter what
# the plug-in reads. A varying fixture is what makes the comparison mean
# something, so it is generated rather than committed.
cat > "${TMP}/make_roi_source.c" <<'EOF'
#include <stdio.h>
int main(int argc, char** argv)
{
  if (argc != 2) return 2;
  FILE* f = fopen(argv[1], "wb");
  if (!f) return 1;
  for (int c = 0; c < 3; ++c)
    for (int y = 0; y < 48; ++y)
      for (int x = 0; x < 64; ++x) {
        float v = (float)(((x * 7 + y * 13 + c * 29) % 97) / 97.0);
        fwrite(&v, sizeof v, 1, f);
      }
  fclose(f);
  return 0;
}
EOF
cc -o "${TMP}/make_roi_source" "${TMP}/make_roi_source.c"
"${TMP}/make_roi_source" "${TMP}/roi_source.bin"
ROI_ARGS=("${TMP}/roi_honoured.ofx" --id com.testkit.control.roiok
          --clip Source --clip Output --concurrency-threads 0 --roi-context
          --size 64x48 --src "${TMP}/roi_source.bin")

fail=0
run_control()
{
  local title="$1" expected="$2"; shift 2
  local output status
  output="$("${BIN}" "$@" 2>&1)"
  status=$?
  printf '\n--- negative control: %s ---\n' "${title}"
  printf '%s\n' "${output}" | sed 's/^/  /'
  if [[ ${status} -eq 0 ]]; then
    echo "  CONTROL FAILED TO FAIL: contract_test exited 0" >&2
    fail=1
    return
  fi
  if [[ "${output}" != *"${expected}"* ]]; then
    echo "  CONTROL FAILED: output does not name '${expected}'" >&2
    fail=1
    return
  fi
  echo "  caught (exit ${status}) with: ${expected}"
}

# The mirror image of run_control: a plug-in that follows the pattern has to
# pass, otherwise a check that is red for everything would look like a working
# control.
run_pass()
{
  local title="$1"; shift
  local output status
  output="$("${BIN}" "$@" 2>&1)"
  status=$?
  printf '\n--- negative control: %s ---\n' "${title}"
  printf '%s\n' "${output}" | sed 's/^/  /'
  if [[ ${status} -ne 0 ]]; then
    echo "  CONTROL FAILED: the harness rejected a plug-in that follows the pattern" >&2
    fail=1
    return
  fi
  echo "  passed, as a plug-in following the pattern must"
}

# A pass that also has to name a line: exit 0 alone would let a host that
# answered the first registered plug-in pass while it was asked for the second, and
# an allocation failure that produced the right status without a line would pass
# too. Without the line, a check could pass because it silently did something
# else - which is exactly the failure a skip is meant to prevent.
run_pass_mentioning()
{
  local title="$1" needle="$2"; shift 2
  local output status
  output="$("${BIN}" "$@" 2>&1)"
  status=$?
  printf '\n--- negative control: %s ---\n' "${title}"
  printf '%s\n' "${output}" | sed 's/^/  /'
  if [[ ${status} -ne 0 ]]; then
    echo "  CONTROL FAILED: the harness rejected a plug-in that follows the pattern" >&2
    fail=1
    return
  fi
  if [[ "${output}" != *"${needle}"* ]]; then
    echo "  CONTROL FAILED: passed without naming '${needle}'" >&2
    fail=1
    return
  fi
  echo "  passed and named: ${needle}"
}

run_control "describe returns kOfxStatReplyDefault" "FAIL kOfxActionDescribe: kOfxStatReplyDefault" \
  "${TMP}/bad_status.ofx" --id com.testkit.negative.badstatus --param gain:double

SEQ_ARGS=(--param gain:double --clip Source --clip Output --concurrency-threads 0
          --size 64x48 --sequence gain)

run_control "time-blind plug-in reads the current value, not the frame's" \
  "the two frames are bit-identical, so the time was not read" \
  "${TMP}/sequence_blind.ofx" --id com.testkit.negative.timeblind "${SEQ_ARGS[@]}"

run_pass "gain read at the frame's time follows the animation" \
  "${TMP}/sequence_ok.ofx" --id com.testkit.control.sequence "${SEQ_ARGS[@]}"

# The picture, not the parameter read: the fake host serves source frame t as the
# base frame times (1 + t), and the mean of frames t-1 and t is what the harness
# must find. A host that dropped the time of a fetch made both fetches one frame,
# which is why this half of --temporal-neighbours had nothing behind it before.
NB_ARGS=(--clip Source --clip Output --concurrency-threads 0 --size 64x48
         --temporal-neighbours)

run_pass "a temporal effect's frame is the mean of its neighbour frames" \
  "${TMP}/neighbours.ofx" --id com.testkit.control.neighbours "${NB_ARGS[@]}"

run_control "a plug-in that fetches the current frame twice" \
  "FAIL temporal: the frame at time 1.000000 is the mean of source frames 0.000000 and 1.000000" \
  "${TMP}/neighbours_blind.ofx" --id com.testkit.negative.neighbourblind "${NB_ARGS[@]}"

FB_ARGS=(--clip Source --clip Output --concurrency-threads 0 --size 64x48
         --temporal-fallback)
run_pass "a temporal effect falls back to the current frame when the host refuses older frames" \
  "${TMP}/neighbours_fallback.ofx" --id com.testkit.control.neighboursfallback "${FB_ARGS[@]}"
run_control "an unguarded neighbour fetch is refused by the host" \
  "FAIL kOfxImageEffectActionRender: kOfxStatFailed" \
  "${TMP}/neighbours.ofx" --id com.testkit.control.neighbours "${FB_ARGS[@]}"

run_pass "the project resolution reaches createInstance and matches" \
  "${TMP}/project_ok.ofx" --id com.testkit.control.projectprobe \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48 \
  --project-size 80x60 --project-par 1.5
run_control "a plug-in expecting another project size is refused" \
  "FAIL kOfxActionCreateInstance: kOfxStatFailed" \
  "${TMP}/project_wrong.ofx" --id com.testkit.control.projectprobe \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48 \
  --project-size 80x60 --project-par 1.5

run_pass "project size source reports the image size and default pixel aspect" \
  "${TMP}/project_wrong.ofx" --id com.testkit.control.projectprobe \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48 \
  --project-size source

run_pass "the source clip frame range reaches the plug-in and matches" \
  "${TMP}/range_ok.ofx" --id com.testkit.control.rangeprobe \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48 \
  --source-frame-range 4.25:9.5
run_control "a plug-in expecting another clip range is refused" \
  "FAIL kOfxImageEffectActionRender: kOfxStatFailed" \
  "${TMP}/range_wrong.ofx" --id com.testkit.control.rangeprobe \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48 \
  --source-frame-range 4.25:9.5

run_control "parameter declared with the wrong type" "FAIL param 'gain' type: OfxParamTypeInteger (expected OfxParamTypeDouble)" \
  "${TMP}/bad_type.ofx" --id com.testkit.negative.badtype --param gain:double

run_control "declared context region ignored by render" \
  "FAIL roi context: the inset window matches the whole frame bit for bit" \
  "${TMP}/roi_ignored.ofx" --id com.testkit.negative.roiignored \
  --clip Source --clip Output --concurrency-threads 0 --roi-context \
  --size 64x48 --src "${TMP}/roi_source.bin"

run_pass "declared context region honoured by render" "${ROI_ARGS[@]}"

# The spatial half: the same box filter answers NoSpatialAwareness "false". With
# --spatial-aware the cycle must pass, and the thumbnail comparison must be
# skipped rather than demanded - a hint that asks a neighbourhood effect to leave
# its neighbourhood out cannot be satisfied bit for bit. Without the flag the
# same build must be refused by name, so the pass above is the flag's doing.
SPATIAL_ARGS=("${TMP}/roi_spatial.ofx" --id com.testkit.control.spatialfalse
              --clip Source --clip Output --concurrency-threads 0 --roi-context
              --spatial-aware --size 64x48 --src "${TMP}/roi_source.bin")

run_pass_mentioning "spatial effect passes the cycle with --spatial-aware" \
  "thumbnail render produces the same frame as a full render (NOT RUN: --spatial-aware)" \
  "${SPATIAL_ARGS[@]}"

run_control "spatial effect refused when the run did not ask for one" \
  'FAIL descriptor declares NoSpatialAwareness: "false"' \
  "${TMP}/roi_spatial.ofx" --id com.testkit.control.spatialfalse \
  --clip Source --clip Output --concurrency-threads 0 --size 64x48

run_pass_mentioning "global effect declares no context" \
  "second half skipped - the plug-in declares no context region" \
  "${TMP}/roi_global.ofx" --id com.testkit.control.globalroi \
  --clip Source --clip Output --concurrency-threads 0 --roi-context \
  --size 64x48 --src "${TMP}/roi_source.bin"

TILED_ARGS=(--clip Source --clip Output --concurrency-threads 0
            --roi-context-tolerance 0.02 --size 64x48 --src "${TMP}/roi_source.bin")

run_control "internally tiled render ignores the declared context" \
  "FAIL roi context: the inset window stays within the tolerance of the whole frame" \
  "${TMP}/roi_tiled_ignored.ofx" --id com.testkit.negative.roiignoredtiled \
  "${TILED_ARGS[@]}"

run_pass "internally tiled render honours the declared context" \
  "${TMP}/roi_tiled_ok.ofx" --id com.testkit.control.roioktiled "${TILED_ARGS[@]}"

LABEL_ARGS=(--clip Source --clip Output --concurrency-threads 0
            --size 64x48 --src "${TMP}/roi_source.bin")

run_control "label parameter declared and never written" \
  "FAIL label parameter 'provider' = " \
  "${TMP}/roi_no_label.ofx" --id com.testkit.negative.nolabel \
  --label-param provider "${LABEL_ARGS[@]}"

run_pass "label parameter written by the plug-in" \
  "${TMP}/roi_label_ok.ofx" --id com.testkit.control.labelok \
  --label-param provider "${LABEL_ARGS[@]}"

CLIP_ARGS=(--clip Source --clip Output --concurrency-threads 0
           --size 64x48 --src "${TMP}/roi_source.bin"
           --label-param "mediaId=take1" --clip-prop mediaID=take1
           --clip-prop-change mediaID=take2)

run_pass "clip property change reaches a plug-in that re-reads it" \
  "${TMP}/clip_echo.ofx" --id com.testkit.control.clipecho "${CLIP_ARGS[@]}"

run_control "plug-in caches the clip property on the handle" \
  "FAIL label parameter 'mediaId' follows the clip property" \
  "${TMP}/clip_stale.ofx" --id com.testkit.negative.clipstale "${CLIP_ARGS[@]}"

MARK_ARGS=(--clip Source --clip Output --concurrency-threads 0
           --size 64x48 --src "${TMP}/roi_source.bin" --mark "24,8")

run_pass "mark drawn in a bottom-up frame arrives where the frame says" \
  "${TMP}/roi_mark.ofx" --id com.testkit.control.mark "${MARK_ARGS[@]}"
run_pass "mark drawn with a bottom-up, negative-pitch frame" \
  "${TMP}/roi_mark.ofx" --id com.testkit.control.mark --negative-pitch "${MARK_ARGS[@]}"

run_control "mark drawn into a top-down frame is mirrored" \
  "FAIL overlay mark at (24,8)" \
  "${TMP}/roi_mark.ofx" --id com.testkit.control.mark --image-origin top \
  "${MARK_ARGS[@]}"

run_control "mark drawn into a top-down, negative-pitch frame is mirrored" \
  "FAIL overlay mark at (24,8)" \
  "${TMP}/roi_mark.ofx" --id com.testkit.control.mark --image-origin top \
  --negative-pitch "${MARK_ARGS[@]}"

PAST_ARGS=(--clip Source --clip Output --concurrency-threads 0
           --size 64x48 --src "${TMP}/roi_source.bin")

run_control "a write one row past the render window" \
  "destination canary broken" \
  "${TMP}/dst_past_window.ofx" --id com.testkit.negative.pastwindow "${PAST_ARGS[@]}"

# ---- the three failure-injection cases (references/testing-layers.md §11) -------
FAILURE_ARGS=(--param gain:double --clip Source --clip Output --concurrency-threads 0
              --size 64x48)

run_pass_mentioning "a module registering two plug-ins reports both identifiers" \
  "com.testkit.control.second" \
  "${TMP}/two_factories.ofx" --plugin-index 1 --id com.testkit.control.second \
  "${FAILURE_ARGS[@]}"

run_control "index 0 does not answer for the second identifier" \
  '(expected "com.testkit.control.second")' \
  "${TMP}/two_factories.ofx" --plugin-index 0 --id com.testkit.control.second \
  "${FAILURE_ARGS[@]}"

run_pass_mentioning "a failed device allocation is answered with kOfxStatGPUOutOfMemory" \
  "cuda alloc failed: cudaErrorMemoryAllocation" \
  "${TMP}/cuda_alloc.ofx" --id com.testkit.control.cudaalloc \
  --render-status GPUOutOfMemory "${FAILURE_ARGS[@]}"

run_control "a silent allocation failure is named, not accepted" \
  "FAIL render status: kOfxStatErrUnknown (expected kOfxStatGPUOutOfMemory)" \
  "${TMP}/cuda_silent.ofx" --id com.testkit.negative.cudaallocsilent \
  --render-status GPUOutOfMemory "${FAILURE_ARGS[@]}"

# The module loads while its shipped library does, so the refusal below is the
# corruption and not a loader path that never worked: that is the pair.
run_pass "the module loads while its shipped library is intact" \
  "${TMP}/bad_deps.ofx" --id com.testkit.negative.baddeps "${FAILURE_ARGS[@]}"
printf 'this file is not a shared object\n' > "${TMP}/libhelper.so.1"
run_control "the shipped library is present but unloadable" \
  "libhelper.so.1" \
  "${TMP}/bad_deps.ofx" --id com.testkit.negative.baddeps "${FAILURE_ARGS[@]}"

echo
if [[ ${fail} -ne 0 ]]; then
  echo "negative controls FAILED: the harness does not detect the faults above" >&2
  exit 1
fi
echo "negative controls: every fault detected, the pattern still passes, harness is not a rubber stamp"
