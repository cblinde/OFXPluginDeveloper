# Feedback for `cblinde/OFXPluginDeveloper`

From the OFX Motion Blur project, December 2026. This file is written so that
someone who has the skill repository but not this project can act on it. It
states what was built, which parts of the skill were used, what was missing, and
what to add. Every claim below names how it was checked.

## 1. What was built, and how the skill was used

A new plug-in, `com.ofxplugindeveloper.motionblur` (OFX Motion Blur), was written
from `templates/minimal-cuda-ofx` following `SKILL.md`: the layer contract (L1
ingest, L2 transfer, L3 host wrapper, L4 maths), the bundle layout via
`cmake/OpenFXBundle.cmake`, hidden symbols, `check-ofx-artifact.bat`,
`rowBytes` as signed 64-bit, RAII around `fetchImage`, no synchronisation on the
host stream, throw specific `kOfxStat*` codes, and the "verify, then claim" rule.

Environment: Windows, Visual Studio 2026 Build Tools only (toolsets 14.44 and
14.50), CUDA 13.0, CMake 4.4.4, Ninja, RTX 3060, DaVinci Resolve Studio
installed. OpenFX 1.5.1 support library, fetched from the SDK tag.

What the skill got right, measured here:

- `.bat` build with Ninja + `vcvars64 -vcvars_ver=14.44` is exactly the
  combination that works when nvcc 13 and VS 2026 meet. Without that warning the
  first hour would have been spent on "No CUDA toolset found".
- `check-ofx-artifact.bat --strict --cuda` passed first time: two exports
  (`OfxGetNumberOfPlugins`, `OfxGetPlugin`), one cubin, only allowed dependents.
- The `ofx_bundle_layout` / `ofx_bundle_copy_target` functions made the bundle
  correct without the thirty lines every template used to repeat.
- The ground rules about device pointers, `rowBytes`, and the host stream each
  prevented a class of bug that would have been silent.

## 2. The biggest gap: the skill has no temporal-effect guidance

Evidence: `references/` contains 29 documents (checked with the GitHub contents
API on 2026-12-12) and none of them covers effects that read frames other than
`time`. `SKILL.md`'s routing table has no row that matches "temporal", "shutter",
"multi-frame", "frame cache", or "motion blur". The only mention is
`setTemporalClipAccess(false)` in the templates, which teaches the opposite of
what this class of plug-in needs.

A motion-blur, retime, denoise, or optical-flow plug-in is a normal request, and
an agent following this skill has to derive all of the following from the spec.
Add a reference document, for example ``references/` (temporal-effects.md)`, with:

1. **The property is per clip, not per effect.** `ClipDescriptor::setTemporalClipAccess(true)`
   on the source clip is what permits `fetchImage(t - 1)`. OFX 1.5 also has an
   effect-level `setTemporalClipAccess`, and setting both costs nothing.
2. **What a host actually does when you ask for another frame.** It may return
   null, throw, or return the nearest frame. Every fetch must be wrapped, and
   the plug-in needs a defined fallback (this project falls back to a
   single-frame spatial proxy and says so in its status parameter).
3. **Frame handles are short-lived.** `fetchImage` returns an owned handle that
   is only valid until `releaseImage`; a cache that keeps the handle across
   `render()` calls is a dangling pointer. Cache *copies* with an explicit budget,
   or fetch per render. This project fetches per render and records the
   consequence in its backlog.
4. **Frame times are in frames, not seconds.** `args.time ± 1.0` is one frame;
   with a variable frame rate that is still what a host expects.
5. **Clip boundaries.** At frame 0 the previous frame does not exist. Decide
   between clamp (repeat the first frame), a shorter window, or a single-frame
   fallback, and write it down.
6. **`isIdentity` must not fire while the effect still integrates.** With
   `shutterAngle == 0` returning the source clip is correct; with a diagnostic
   output mode it is not.
7. **Sequence actions.** A multi-frame effect benefits from
   `kOfxImageEffectActionBeginSequenceRender` / `EndSequenceRender` to allocate
   and free its workspace once per sequence rather than once per frame.

## 3. The GPU dispatch contract does not fit multi-frame effects

`templates/minimal-cuda-ofx` routes through `OFX::ImageProcessor`, whose
`processImagesCuda()` contract is "you own the destination and the source for
this window". A temporal effect needs up to three images plus a workspace, and
the processor's `process()` has no place to carry them without globals - which
the skill's own "no static CUDA state" rule forbids.

What worked instead (worth documenting as a second pattern, or as a paragraph in
the streams document): derive from `OFX::ImageEffect`, keep an opaque workspace
handle per instance, read `args.isEnabledCudaRender` and `args.pCudaStream`
directly, and call one `extern "C"` launcher that owns the whole per-frame
pipeline. The plugin then still satisfies every L1-L4 rule, and the CPU path is a
separate function with the same maths. An agent that only reads the template will
try to force three frames through `setSrcImg()`.

## 4. A compile/link trap the skill does not name

`Kernel.cuh` declares launchers with C linkage, but the skill does not say that
the *definitions* must repeat it. Writing the definitions inside `namespace mb`
without `extern "C"` compiles cleanly and then fails at link with
`unresolved external symbol "MbRenderCuda"` - the declaration and the definition
are different functions. This cost a build cycle here.

Suggested additions:

- One sentence in the streams/linking document, plus a line in
  `BUILD_PLAYBOOK.md`: "repeat `extern "C"` on the definition, or the whole
  launcher is an internal C++ symbol".
- A check in `testkit/check-ofx-artifact` or the template's test: assert the
  launcher name appears in the static library or object symbols. The artifact
  check only looks at the final module's exports and its cubins, so it cannot see
  a launcher that was never linked in - the module simply fails to link, or, if
  the launcher is dead-code eliminated, silently does nothing.

## 5. `std::max` in device code

`int step = std::max(1, radius / 2);` inside a `__global__` function is a
constexpr host function call and nvcc rejects it without
`--expt-relaxed-constexpr`. The skill's CUDA guidance does not mention it. Either
add the flag to the template's CUDA options or add the one-line workaround
(`radius / 2 > 1 ? radius / 2 : 1`). It is a five-minute fix once you know the
message, and an hour when you do not.

## 6. The testkit found a real bug, then blocked the run on a wrong assumption

First, the harness was more useful than expected and deserves saying so: it
loaded a plug-in it had never seen, described it, created two instances,
rendered, and unloaded twice. It found a real defect on the second run: the
plug-in created a CUDA workspace in its constructor and passed it to the backend
whenever it existed, instead of only when `args.isEnabledCudaRender` was true.
The fake host never enables CUDA, so host pointers went to kernels and the render
returned `kOfxStatFailed` (an illegal access underneath). That is `SKILL.md`
ground rule 1 doing its job. A suggestion: make this a named check rather than a
side effect of the render - "CPU-only render must not use the device" - so the
report says what was violated.

Second, the harness cannot be run unmodified against a spatially aware effect.
`contract_main.cpp` around line 1974 requires
`kOfxImageEffectPropNoSpatialAwareness == "true"` from every plug-in. A blur, a
denoise, a distortion and any other neighbourhood effect must answer `"false"`;
answering `"true"` is a promise that the result at a pixel does not depend on
its neighbours, and a host is then entitled to drop spatial context. With the
honest answer the run stops at that check on the first cycle, so the 100+ later
checks (second instance, thread safety, unload cycle) never execute.

Worked around here with `--reject-property kOfxImageEffectPropNoSpatialAwareness`,
which exercises the guard path and lets the cycle finish - 106 checks, 0 failed -
but that is a workaround, not the intended path. Add a `--spatial-aware` flag
that flips the expected value (and leave the default as it is for pointwise
effects).

## 7. Smaller notes

- **Routing table.** Add "reads other frames / temporal / shutter / motion blur"
  and "needs more than one input image" rows; both currently route to a document
  that does not exist.
- **Multiple input clips.** The templates only show one source clip plus an
  output. An optional second clip (`ClipDescriptor::setOptional(true)`) has its
  own rules: it may be absent, its bounds may differ, and its depth may not be
  the depth you declared. A short "optional clips" section would help.
- **Debug output modes.** A `ChoiceParam` that switches the render to a
  diagnostic view (flow, weights, masks) is the fastest way to debug a temporal
  effect. It also interacts with `isIdentity`, as noted above. Worth a pattern.
- **Disabled string parameters.** The template uses a disabled `StringParam` as
  a device label. It works in the harness, but some hosts refuse `setValue` on a
  disabled parameter; the skill's debugging section should say to catch that
  exception (this project does).
- **Verification the skill can now cite.** Building a temporal effect with this
  skill produced: a clean `/W4 /WX` build with MSVC 14.44, two exports, one
  cubin, a CUDA-vs-CPU mean absolute difference of 0.00000 on five correctness
  checks, and 102 fake-host contract checks with 0 failed. That is a usable data
  point for the skill's `verification-status.md`.
- **The `OfxGetPlugin` bounds guard is in the template's CMake but not in
  `SKILL.md`.** The SDK answers `ofxPlugs[nth]` without a bounds check, and the
  contract test asks for one past the end first. An agent that copies the source
  layout but not the CMake block fails that check immediately (measured here:
  "FAIL OfxGetPlugin(count) is NULL"). Move the explanation into
  `BUILD_PLAYBOOK.md` and name it in the template's build section.

## 8. What was not verified

- One GPU, one driver, one CUDA version. The skill's own backlog already records
  the same limit.
- No ONNX Runtime, so the model-integration half of the skill was read but not
  exercised.
- No GUI session: every Resolve run was `-nogui`, so the viewer, the parameter UI
  and the interactivity of the effect are unseen. §9 covers what the scripted
  host did prove.

## 9. The real host run (2026-12-12): four traps worth a page in the skill

Resolve Studio 21.2.1.7 rendered this bundle for 240 frames on the CUDA path,
through `OFX_PLUGIN_PATH` only. `docs/HOST_TEST.md` in this project has the full
record. The traps, in the order they cost time:

1. **A killed harness leaves a Resolve that owns the script server.** A Resolve
   left behind by a timed-out run keeps answering nothing: a new `Resolve.exe`
   starts, `scriptapp("Resolve")` returns `None`, and the next harness waits out
   its entire timeout against a host that is up but mute. The skill's
   `resolve_api.kill_tree` exists for this, but nothing tells the reader that the
   *first* thing a failed run needs is `taskkill /IM Resolve.exe /T /F`. The
   prescribed sequence should be: kill the tree, verify none is left, start.
2. **`SelectAllFrames=False` with integer `MarkIn`/`MarkOut` wrote exactly one
   PNG.** A harness that renders "frames 20-22" that way grades one frame and
   reports three. Measured twice, on a 48-frame clip. Either the keys need
   timecode strings or the request needs `SelectAllFrames=True`; the skill should
   say which, because the current `set_png_output` passes them as integers and is
   documented as working.
3. **An OFX effect object in Resolve has no parameter access.** Measured:
   `GetIsEnabled`, `SetIsEnabled`, `GetIndex`, `SetIndex`, `GetInfo`,
   `GetFusionComp`. Every host-side test therefore runs at the parameters the
   descriptor defaults to. The skill's `resolve-automation.md` says this in one
   line; it deserves its own subsection, because it decides what a host test can
   claim: apply/bypass/reload are testable, a parameter sweep is not.
4. **Pixels do not say which backend rendered them.** The skill recommends a
   status parameter, which a scripted host cannot read either. What worked was a
   one-line trace to a file named by an environment variable
   (`MB_PLUGIN_LOG`): `render ok: CUDA | subframe-flow | samples 16 | cuda
   requested 1, workspace 1, stream yes | prev 1 next 1 ...`. That single line is
   the difference between "it rendered" and "it rendered on the GPU". The skill's
   `check-ofx-artifact` proves the binary *contains* device code; only the
   plug-in's own log proves the code *ran*.

5. **A motion-blur sample is allowed to differ from its sharp pixel - that is the blur.**
   The first attempt at rejecting wrong samples compared the sample's colour with the
   sharp pixel and dropped every sample that differed. It removed the hostile bleed
   and the *whole streak* with it: a band pixel is a partial mix by construction, so
   it differs more the further the sample travelled. The criterion has to grow with
   the travel, or it is a high-pass filter with a nice comment. Related trap: a fixed
   distance window ("apply the test only below 1.5 px") fails both ways - it ignores
   a 17 px sample on a static object and a 24 px sample beside the leading edge.
6. **Test the motion, not the colour.** What separated the wrong samples was their
   *direction*: the static bar carried -23 px/frame while the object it sampled
   moved +24, and the sample position fell outside the frame where the clamp handed
   back the edge colour. Both are structural and cheap; neither needs a threshold
   tuned per scene.
7. **A host left running blocks the next run silently.** `scriptapp("Resolve")`
   answers `None` and the harness waits out its whole timeout, twice in one session.
   Kill, confirm none is left, then launch - and keep the trace file across the
   analysis run, or the numbers lose their evidence.
8. **The plug-in's trace is the only proof of *what* it rendered.** Printing the
   backend was not enough. The trace line now carries the shutter angle, the
   shutter in frames, the sample count, the curve and the phase
   (`shutter 180.0 deg (0.5000 frame), samples 16, curve 0, phase 1`), because a
   scripted host cannot set or read a parameter, so the *default* values are what
   a host test actually grades. A skill that recommends "log the backend" should
   recommend logging the settings that change the picture as well.
6. **Give the fake host a CUDA mode that a `--strict` artifact check understands.**
   The testkit's `build-contract-test.bat ... cuda` produced a harness that hands
   over device pointers and a stream and passes 106 checks, but nothing in the
   skill's happy path runs it: the documented contract command is the CPU one, so
   the CUDA path stays unproven until the reader discovers the fourth argument.
   Make `--cuda` part of the standard two-command verification, with the expected
   number of checks next to it.

What the host also confirmed, and the skill can now cite:

- `OFX_PLUGIN_PATH` is enough: Resolve scanned the bundle, listed it as
  `Open FX/OFX Plugin Developer/OFX Motion Blur`, and `AddEffect("ofx", id)`
  applied it to a timeline item. No install step is needed for a host test.
- The template's render loop is correct across 240 frames: no crash on unload, no
  black frame, `Complete` on every job, and a closed project reopening with the
  effect still applied.
- A CUDA render inside a host is **bit-reproducible**: three passes including one
  after a project reload gave a mean absolute difference of exactly 0. That is a
  strong regression signal for the device path and cheap to assert.
- One defect the fake host cannot catch: with a real moving object, a patch of
  reversed flow in low-texture background paints a detached ghost copy of the
  object. It is a flow-quality problem, not a contract problem, but it is only
  visible in a host render, so the skill's verification section should say that a
  fake host proves the *contract* and a real host proves the *picture*.
- Debugging aid that paid for itself: dump the estimated flow for named frames
  (`MB_DUMP_FLOW` + `MB_DUMP_FRAMES` here) and read it next to the rendered PNG.
  The ghost was traced to a -15 px/frame vector in three minutes once the field
  was on disk, after an hour of guessing from pixels. Dump the neighbour frames'
  luma with the vectors: a wrong vector and a wrong neighbour frame look the same
  in the output, and only the frames tell them apart.
- **A flow-based effect needs a real scene to be graded on.** The fake host proves
  the contract; only a host render shows that a coarse pyramid level can put a
  static background pixel on a moving object, that a thin static bar inherits its
  neighbour's motion, and that a sample which barely moves can drag in content
  that has just arrived. None of those are contract questions, and all three were
  found in rendered PNGs within one session.
- **Measure the streak, do not eyeball it.** The useful measurement here was the
  distance the change reaches before and behind the object on its own row, the
  number of untouched pixels inside that stretch, and whether a changed blob
  touches the streak. It turned "looks blurry" into 9.8 px vs 5.9 px, then 6.0 vs
  5.31 after the fixes.

## What the last three rounds of host renders taught (measured)

* **A neighbour that does not exist is not evidence of motion. A neighbour that
  exists and looks identical is evidence of stillness.** The static gate here read
  "if a previous frame exists and both neighbours look like the current one, then
  nothing moved". At the sequence start there is no previous frame, so the gate
  never ran, and the estimator's invented 24 px/frame at a *static* object went
  straight to the gather: a 19 px band on two frames whose source frames are
  identical. A skill that ships a temporal gate must say what the gate does with a
  missing neighbour - treat it as unchanged, not as unknown.
* **A checker must know where the object is at the shutter times, not only at t.**
  The first all-frames checker allowed changes only inside the object's span in the
  sharp frame. For a leaving object that flags a physically correct exit streak:
  the object is gone at frame 44, but at t-0.25 it still covers the last six
  columns. Derive the span from the object's measured speed and width at t-0.25 and
  t+0.25, and say in the report that no tolerance was widened.
* **The blur may only mix in a colour that is reachable beside the pixel.** A
  sample's luma must exist within the shutter's reach of the pixel in the sharp
  frame. This is what removed the object's colour from the right-hand edge after
  the object had left, and it is cheap: 13 loads per sample.
* **Negative result worth recording: do not force or mirror the "unchanged side".**
  Forcing the displacement towards an unchanged neighbour to zero, or mirroring the
  other side into it, is the obvious fix for a static object next to a moving one.
  Measured: it costs the moving object's own blur. ForwardSplat fell to 0.0050 mean
  difference, the engine test failed, and a host render went from 5 flagged frames
  to 10. The inside of a moving object is unchanged towards the next frame, so the
  rule cannot tell it from a static one. Reject the *sample* instead, in the gather.
* **Sequence of measured host renders is worth keeping as a table.** This feature
  went 5 flagged frames -> 3 (fixed span derivation) -> 2 (reachability) and the
  numbers are what showed which change worked. Eyeballing the PNGs did not.

## Two traps that cost the most time in the last round

* **A hard-coded window buffer plus a new radius is a silent crash.** The median that
  ends both estimators used `float mx[25]` (radius 2). Raising the radius to 4 wrote
  81 entries: the CUDA kernel corrupted its stack, the host half overflowed likewise,
  and the test executable exited with **no output at all** (status 127). There was no
  error message to read. If a radius becomes a constant that callers may change, the
  buffer must be derived from it, and the skill should say so where it says "median
  filter radius".
* **A crashed run leaves a project open, and then `CreateProject` says no.** After a
  hard kill, `CreateProject("MBProof")` returned `False` with no other symptom, which
  reads exactly like a broken host. Close the current project first, then use a name
  no earlier run can have (the harness now uses `MBProof<pid>`). That one line turned
  a dead host into a working run.
* **Repeated `taskkill /F` leaves Resolve mute.** Five host runs in a row worked.
  After several forced kills of a busy host, Resolve starts (2.3 GB resident) and
  never answers `scriptapp("Resolve")`; every run then waits out its 600 s timeout.
  A normal restart of Resolve fixes it. The harness should report "host did not
  answer" quickly rather than at the end of the timeout, and the skill should warn
  that a forced kill is not a benign way to clean up between runs.

## A mechanism that looked right and measured worse

Weighting the Lucas-Kanade normal equations by each pixel's own temporal derivative
is the textbook answer to "content that does not change carries no motion
information". It was implemented in both backends and measured in the host twice:

* whole pyramid: 4 of 60 frames flagged, mean streak 9.0 / 8.1 px (was 1 flagged and
  6.36 / 5.19 px without it);
* finest level only: 2 of 60 flagged, 5.58 / 4.61 px.

The reason is structural: a flat interior then has no equation of its own, so its
motion comes entirely from the boundary through the pyramid, and the band - which is
exactly the boundary's neighbourhood - pays for it. The skill should say that the
data term is what holds a band together, so it may not be removed wholesale; a
region-level (object-level) estimate is the safer way to make a thin static object
stand still.

## Waiting: state, never a guessed duration

Every wait in a host harness should be a bounded poll on something the host reports,
with a timeout that raises and names the state. This project now does that in one
helper (`poll_until`) with four call sites: the scripting API answering,
`IsRenderingInProgress()` going false, the process leaving the task list, and the
process exit after `Quit()` (a real blocking wait). The only `time.sleep` left is the
poll spacing inside that helper.

Two things made this worth enforcing rather than remembering:

* A guessed sleep is silently wrong in both directions. A 240 s wait for a render
  that takes 300 s fails with a confusing "0 frames measured"; a 240 s wait for one
  that takes 40 s burns four minutes per attempt.
* The timeout message is the diagnosis. "No scripting answer within 600 s" does not
  tell a reader whether the host was mute or slow; naming the state and the poll
  count does. It is worth writing the message first and the loop second.

`tools/check_waits.py` is a 60-line guard that scans the repository for `time.sleep`,
`Start-Sleep`, `timeout /t` and `ping -n`, allows only the one call inside the poll
helper, and exits non-zero with file and line. Skills that ship a host harness should
ship that guard with it.
## Hardening: the rules that keep a host alive

A plug-in is native code in the host's process, so one bad read or write is a host
crash. OpenFX's own `SECURITY.md` states the rule: plug-ins and hosts must validate the
pointers, image data and property values they get across the suite. The worst documented
example is `gyroflow-plugins` issue 64: the plug-in released a GPU queue it did not own,
and 31 of the host crashes in 24 days traced to that one line. The rules below are the
ones that were checked here, with the way each was checked.

| Rule | Why it matters | How it was checked |
| --- | --- | --- |
| No C++ exception may cross the C entry point | an exception through `extern "C"` is undefined behaviour, usually an immediate host crash | the OFX Support entry catches `Exception::Suite`, `HostInadequate`, `PropertyUnknownToHost`, `std::bad_alloc`, `std::exception` and `...`, and returns a status; a plug-in that writes its own `OfxPlugin` table has no such net and must add one |
| Never free or reset anything the host owns (stream, queue, context, image buffer) | the host keeps using it; the crash lands later in host code, so the plug-in is never suspected | the render uses the host stream and frees only its own allocations |
| An optional clip that cannot be fetched is not an error | on Resolve `fetchClip` on an optional clip can throw in the filter context; the throw kills the instance and the effect never loads | wrap the fetch, keep the clip null, and test pointer and `isConnected()` at render |
| A row stride that cannot hold one row is refused, not trusted | every row walk then leaves the buffer | `abs(pitch) >= width * bytesPerPixel`, **per view** |
| The stride bound is per depth: 8 bytes per pixel for half, 16 for float | a half image checked against 16 bytes is refused as if it were broken | a legal half image returned `kOfxStatGPURenderFailed` until the bound became per view; contract 112 checks, 0 failed after the fix |
| The base pointer comes from `getPixelAddress(bounds.x1, bounds.y1)` | `getPixelData()` ignores a signed stride and an image whose bounds do not start at zero, so a windowed or bottom-up frame is walked off its buffer | contract 104 checks, 0 failed, with `--negative-pitch`, `--image-origin top`, `--image-origin bottom` and the two combined |
| Do not change parameter UI in the constructor | Resolve builds an instance per render, without the UI parameters; the throw aborts construction and the host reports "No parameter is exposed to user" | the constructor only fetches handles |
| Requiring the render window to equal the frame is a capability limit, and must fail with a status | a partial write into a host buffer is worse than a refusal | `--src-bounds-inset` and `--dst-bounds-inset` both end in a clean status, not a crash |

Suggested home in the skill: a new ``references/` (hardening-and-crash-safety.md)`, linked
from ground rules 5, 9 and 10 and from `references/debugging-and-symptoms.md` under
"host crash".

## Measuring: a reference that runs the same code, and a mean that hides a line

**A reference that runs the same code is not a reference.** The effect has six methods;
four estimate motion themselves and ignore an injected constant vector clip. The "truth"
render, made with a known constant vector, therefore contains the same estimation for
those four methods. Comparing method 0 of the run with method 0 of the truth run read
**0.0000 over 180 x 170 pixels** and could not have failed. Only the method that consumes
the injected vectors is a reference; against that method the real numbers were a largest
gap of 0.039 and 12 pixels that stepped more than 0.05 beyond it.

Rule for the skill: say which method a reference image must come from, and require that
the reference differ from the code under test in exactly one variable. A comparison whose
two sides share the estimator measures nothing.

**A mean hides a one-column line.** A correction applied per pixel agreed on average yet
left a step where two neighbouring pixels decided differently: a **0.196 jump in one
column**, which reads as a line in the frame. The useful metric is the *extra step*,
`|out[x+1] - out[x]| - |ref[x+1] - ref[x]|` per column, plus a count of columns above a
threshold such as 0.05. After making the decision once per region the jump was gone from
that row, and 12 pixels remained in an 80 x 170 band, worst 0.067.

Rule for the skill: a value that must not change across a boundary is decided once per
connected region, not per pixel. Label 4-connected runs, require a minimum run (8 px here)
and a small spread of the deciding quantity (20 degrees of edge normal), take the median
of the per-pixel proposals, and apply it once per run. Then measure the step, not the mean.

## Harness pollution: three cheap mistakes, one wrong number

- **A harness that sizes its own copies from the stride under test never reaches the
  plug-in.** The bad stride fails inside the harness, so the check grades the harness and
  the plug-in guard is untested. Allocate device buffers yourself and call the launcher
  directly for that case.
- **An expected-failure case can poison the next one.** A copy made with a short pitch
  left a pending CUDA error that the *next* job's stage check reported, so an unrelated
  CPU-versus-CUDA parity check failed at 0.628. Clear `cudaGetLastError()` after a
  deliberate failure, and consume the error at the top of the launcher.
- **Separate "refused" from "failed".** Give a refusal its own status (a value status,
  not a GPU failure) so a test can assert it, and so a log says "the host handed a bad
  stride" instead of "the GPU failed".

Measured after this round: engine 65 results, 0 failed; contract 112 checks, 0 failed on
the CPU mock and on the CUDA mock, and 104 on a single depth, each with a negative stride
and with either image origin.

## Correction to section 6

`testkit/contract_main.cpp` (lines around 1974) now tolerates a *refused*
`NoSpatialAwareness` write: the check passes when the property is refused and the
descriptor keeps its default. So a spatially aware plug-in no longer aborts the cycle
with `--reject-property`. The default path still requires `"true"`, so the workaround is
still needed and a `--spatial-aware` flag that expects an honest `"false"` is still the
right fix.

Section 2 is still open, with one refinement: `references/` holds 41 files, 37 of them
Markdown, and ten mention "temporal" - but only as a *harness* property (the
`--host-profile` table, a stub that reads the frame's time, the negative controls). There
is still no document that says how to write an effect that reads frames other than
time, so ``references/` (temporal-effects.md)` is still the missing page.

## Handover: what an external review of this plug-in found in the skill (13 December 2026)

A read-only audit of this project produced 7 bugs, 15 risks and 13 improvements.
`docs/REVIEW_TRIAGE.md` records what was fixed and what was deferred. The items
below are the part of that audit that belongs to the skill and the testkit, not to
this project. Each one is a rule the skill states incompletely, a template that can
produce a wrong artifact, or a check the testkit cannot make.

1. **The `rowBytes` rule needs the bottom-up case spelled out.** The rule "`abs(pitch)
   >= width * bytesPerPixel`, per view" is correct, but the reviewer read "a flipped
   image is legal" and concluded that a negative pitch makes every index negative and
   reads before the buffer. In this project it does not: `data` is the first row in
   memory and `y * pitch` walks away from it, and a self-test asserts exactly that.
   Add three sentences: the data pointer is the first row in memory, not the top row;
   the bound is per depth (8 or 16 bytes); and the stride must be a whole number of
   pixels, because an implementation divides by bytes-per-pixel once (`pitch / 16`
   turns `16w + 8` into `y*w + y/2`). Ambiguity here is expensive: a careful external
   reader produced a false bug report from it.
2. **`cudaMemcpy2DAsync` refuses a negative stride.** Any template that copies a row
   region needs the second path: walk the rows one at a time when a stride is
   negative. Without it, a bottom-up frame under a CUDA render copies gigabytes or
   fails. This cost one defect here (`MbCopyCuda`).
3. **A status space may not return `cudaGetLastError()` as a failure.** 0 means
   success, so a cleared or stale-success error code tells the host that a frame was
   rendered when no workspace exists. Return a named status. The skill's own
   "throw a specific `kOfxStat*`" rule says the same thing on the host side; say it
   for the device side too.
4. **Advertise a GPU render only after a device probe.** `setSupportsCudaRender(true)`
   from the build flag means a device-less machine loads the plug-in and fails every
   frame, and the host has no way to warn the user. Probe once in `describe` and
   leave the property off when the probe fails.
5. **`cmake/OpenFXBundle.cmake` has a scope trap in `ofx_bundle_install_rule`.** It
   embeds `${_ofx_arch_dir}`, which reaches it only through `PARENT_SCOPE` from
   `ofx_bundle_layout`. Called on its own it installs into `Contents/`, where no host
   looks, and configure and build both report success - the failure the file's own
   header says it exists to prevent. Ship the `FATAL_ERROR` guard.
6. **The template's `build.bat` accepts any CONFIG and reports success without a
   bundle.** `build.bat Relase` builds an unoptimised module and exits 0; the success
   path lists the bundle directory and ignores that it is empty. Whitelist
   `Release|RelWithDebInfo|Debug|MinSizeRel` and fail when `Contents/<arch>` holds no
   `.ofx`.
7. **A default of `CUDA_ARCHS=86` produces a binary that cannot run on newer GPUs.**
   One SASS target, no PTX, so a Hopper or Blackwell host has neither code nor JIT
   input, and the artifact check still passes. Default to a list with PTX, or say
   plainly in the build document that the default is one machine's card.
8. **A fixed-point accumulation needs its numeric bound next to its scale.** `llround`
   is undefined above `2^63`, and the integer sum wraps once the weighted colour
   exceeds the plane's range. Copying the gather's `1e4` clamp into the splat on both
   backends is five lines; finding out that a highlight wrapped is a day.
9. **A region-merge stage cannot be graded by an end-to-end colour bar.** Two real
   merge defects (a one-step relabel that ignored a two-hop chain, and statistics that
   stayed at their pre-pass values) survived a 71-check suite and five scenario bars,
   because none of them asserts the label partition. A testing document should say:
   if the pipeline has a partition, a mask or a segmentation stage, give it a test of
   its own that feeds a known label image and asserts the result. Colour bars grade
   the picture; they cannot see a mislabelled merge.
10. **Recommend one external review before the host test.** The audit found six real
    defects in validation corners this suite never entered: a stride that is not a
    whole number of pixels, a sequence start with one neighbour, a half timeline in
    the bypass path, a NaN vector clip, an infinity in a splat source, and a staged
    view that failed to allocate while its original was valid. None is exotic; all
    six are inputs a real host can hand over. A read-only review cost less than
    finding them in a host crash.

What this round confirms about the skill: the layer contract, the bundle layout, the
artifact check and the "verify, then claim" rule each held up under a review that was
trying to break them. The gaps above are all in the corners - stride, depth, device
presence, build defaults - which is exactly where a template is trusted and a reader
stops thinking.
