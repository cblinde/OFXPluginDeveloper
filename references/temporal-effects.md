# Temporal effects: reading frames other than the one you render

A motion blur, a retime, a temporal denoise or an optical-flow effect reads the
source at times other than `args.time`. Nothing in the templates does, and every
template declares `setTemporalClipAccess(false)` - which is correct for a
whole-window filter and the opposite of what this class of plug-in needs. This
page is the other side: what the suite requires, what a host is allowed to
answer, and what this repository has actually measured.

The short version: the harness models **time** well enough to catch a plug-in
that ignores it, and it now models **frames** too, on request: with
`--temporal-neighbours` the fake host serves source frame *t* as the base frame
times *(1 + t)*, so a two-frame effect can be graded on the picture as well as on
its contract. What no run in this tree has done is grade a multi-frame effect
inside a real host.

---

## 1. What makes an effect temporal: two properties, and one action

The property is read in three places, and all three matter:

1. **The effect descriptor** - `ImageEffectDescriptor::setTemporalClipAccess(true)`
   (`ofxsImageEffect.cpp:628`).
2. **The clip** - `ClipDescriptor::setTemporalClipAccess(true)` on each clip the
   effect reads at another time (`ofxsImageEffect.cpp:409`). The OFX documentation
   is explicit that a plug-in must set it on the plugin handle **and** on the clip
   it wishes to read (`ofxImageClip.rst:163-167`).
3. **`kOfxImageEffectActionGetFramesNeeded`** is only called when the property is
   set; otherwise the host assumes the only frame needed is the current one
   (`ofxImageEffect.h:229-233`). That sentence is the whole contract: a temporal
   plug-in that forgets the property is asked for one frame, gets one frame, and
   looks correct until someone scrubs.

Setting it both ways costs nothing and is what OFX 1.5.1 expects; setting neither
is what every template here does.

**What it does not do.** The property is a request, not a promise from the host.
Section 3 is what happens when the host cannot honour it.

---

## 2. Ask for the frames you need, and start at the current one

`getFramesNeeded` fills `OfxImageClipPropFrameRange_<clip>` with pairs of times.
Every range **must start at the current frame**: a plug-in that answers
`kOfxStatReplyDefault` is then asking for exactly the current frame, which is how
the fake host initialises the property before the call
(`testkit/fake_host.cpp:2595`). A range that starts somewhere else is a range the
host is entitled to ignore.

Two habits that keep this honest:

- **Ask for the window you will actually use.** A shutter of 180° at 24 fps is
  ±0.25 frame, so the ranges are `t-0.25` to `t+0.25` and nothing wider. Asking
  for `t-2` to `t+2` on an effect that integrates a quarter frame makes the host
  fetch frames nobody reads.
- **Write the answer down where a test can read it.** The harness records what
  `getFramesNeeded` returns rather than what a host guessed
  (`FakeHost::getFramesNeeded`), so a suite can assert the range instead of
  inferring it from pixels.

---

## 3. A host may refuse, and its answer is not an error

The same property exists on the **host** descriptor, read only: "does the
application allow random temporal access to source images". A host that does not
may return null from `fetchImage`, may throw, or may hand back the nearest frame
it has. Three consequences:

- **Wrap every fetch.** An unguarded `clip->fetchImage(t - 1)` on a host that
  refuses is a throw inside `render()`, which kills the instance.
- **Have a defined fallback, and say which one you took.** A single-frame
  spatial proxy, a shorter window, or a clamp are all defensible; what is not is
  a frame that quietly changes shape depending on the host. The generator
  template's pattern is the model: one read-only `StringParam` that names what
  the render actually did (`generators.md`).
- **Read the host's answer before the render, not during it.** The instantiation
  is where a plug-in can refuse to be temporal at all, with a status the host
  shows, rather than throwing per frame.

**Per-host facts.** On Resolve, temporal and random frame access is **Studio
only**; the free version is limited (`host-resolve.md`, grade **[B]**). Nuke
and Natron declare temporal access in the dumps this tree carries, and Resolve
declares none (`references/hosts-properties.tsv`, source `testkit/fake_host.cpp`,
2026-12-11) **[B]**. So a temporal effect on Resolve Lite has to degrade, and the
degradation is a design decision, not an error path.

---

## 4. An image handle dies when the action returns

`clipGetImage`'s own documentation is unambiguous: the image handle "is only
valid for the duration of the action clipGetImage is called in" and "to be
disposed of by clipReleaseImage before the action returns"
(`ofxImageEffect.h:1601-1604`) **[V]**. A cache that keeps the handle across
`render()` calls is a dangling pointer, and the crash lands in the next frame.

So: **cache copies, with an explicit budget, or fetch per render.** The budget
is bytes per instance (`w * h * 16` for RGBA32F), and the place to state it is
the comment beside the cache and the document beside the plug-in - twenty
instances of a full-frame copy is not the same decision as one
(`performance-model.md` §2.8). The open-source temporal effect reviewed in
[`SKILL_FEEDBACK.md`](../evidence/2026-12-13-feedback/SKILL_FEEDBACK.md) fetches
per render and records the cost in its backlog, which is the honest middle: the
frame is fetched twice, and nobody pretends otherwise **[B]**.

---

## 5. Times are frames, not seconds

`args.time` and every time in `getFramesNeeded` are measured in **frames**:
`args.time - 1.0` is the previous frame whatever the project frame rate. A
variable frame rate does not change that - the host still counts in frames.
Seconds appear in one place only, the shutter: an angle of 180° at 24 fps is
`0.5` frames, and that number is what multiplies the sample positions.

The suite's own check is of this shape: `--sequence NAME` keys a gain-like
parameter at 0, 1 and 2 and renders each time, and the negative control built
with `-DTIME_BLIND` reads the current value instead - it is refused with "the two
frames are bit-identical, so the time was not read"
(`testkit/run-negative-controls.bat:163`) **[V]**. A plug-in that converts times
to seconds with the wrong frame rate passes that check and looks wrong only on a
23.976 timeline.

---

## 6. The sequence start has no neighbour

At frame 0 there is no frame -1. The decision has to be written down, because
three answers are defensible and they produce three different pictures:

- **clamp** - repeat the first frame, so the shutter window is half-wide at the
  start;
- **shorter window** - integrate only the samples that exist;
- **single-frame fallback** - the effect is the identity at the boundary.

What is **not** defensible is treating a missing neighbour as evidence of
motion. That is the trap the external review measured: its static gate read "if
a previous frame exists and both neighbours look like the current one, nothing
moved", so at the sequence start the gate never ran and the estimator invented
24 px/frame on a static object, which painted a 19 px band over two identical
frames **[B]** (`SKILL_FEEDBACK.md`, "What the last three rounds of host renders
taught"). A missing neighbour means **unchanged**, not **unknown**.

---

## 7. `isIdentity` must not fire while the effect still integrates

`isIdentity` is the cheap short circuit: answer with a clip and the host skips
the render entirely. For a temporal effect the answer is only true when the
effect really does nothing to the picture:

- a shutter angle of 0 and no diagnostic mode is the identity, and saying so is
  correct and fast;
- a diagnostic output (flow, weights, masks) is **not** the identity even at
  shutter 0, because the picture differs;
- a temporal effect that will integrate must never answer with its source clip,
  whatever the neighbouring frames look like.

The contract checks the two shapes separately: `--identity` requires the source
clip, `--non-identity` requires the absence of it, and a plug-in that answers the wrong one fails by name (`testkit/README.md`) **[V]**.

---

## 8. Sequence actions, and the GPU path that does not fit

Two things change when the effect spans frames:

- **`kOfxImageEffectActionBeginSequenceRender` / `EndSequenceRender`** exist so
  a plug-in can allocate its workspace once per sequence instead of once per
  frame, and free it again. They are optional for a host, so the render path must
  still work when they never arrive.
- **`OFX::ImageProcessor` does not fit.** Its `processImagesCuda()` contract is
  "you own the destination and the source for this window", and a temporal effect
  needs up to three images plus a workspace. Forcing them through `setSrcImg()`
  is where a global appears, and `SKILL.md`'s rule against static CUDA state
  forbids it. The pattern that works is the one the review describes: derive from
  `OFX::ImageEffect`, keep an opaque workspace per instance, read
  `args.isEnabledCudaRender` and `args.pCudaStream` directly, and call one
  `extern "C"` launcher that owns the whole per-frame pipeline - with the same
  maths in a CPU function beside it **[B]**
  (`SKILL_FEEDBACK.md`, section 3). Every layer rule of
  [`cmake-and-linking.md`](cmake-and-linking.md) and
  [`cuda-streams-and-memory.md`](cuda-streams-and-memory.md) still applies; what
  changes is who owns the window.

**Extra time-related properties to decide on.** `setRenderTwiceAlways` exists for
fielded images (`ofxsImageEffect.h:424-425`): decide it deliberately, because a
temporal effect that renders each field twice at different times doubles its own
cost. `kOfxImageEffectPropThumbnailRender` asks for a cheap render: do not run a
24-sample integration on a 208×117 thumbnail (`roi-tiling-and-render-hints.md`
§2).

---

## 9. What this repository has run, and what it has not

| Check | What it proves | Status |
|---|---|---|
| `contract_test … --sequence gain` | the harness keys a parameter at 0, 1 and 2 and the render reads the frame's time; the time-blind control is refused (`the two frames are bit-identical`) | **[V]**, the twenty-eight negative controls, run 2026-12-13 |
| the same run's first check | the plug-in's descriptor declares **no** temporal access. It is what lets a suite say "this plug-in is not temporal" as a fact | **[V]**, `contract_test` check "sequence: descriptor declares no temporal access" |
| `--host-profile nuke\|resolve\|natron` | the host's own temporal-access answer changes with the profile (Nuke and Natron 1, Resolve 0), so a plug-in that branches on it meets both shapes | **[V]** in `testkit/fake_host.h`, recorded in `hosts-properties.tsv` |
| a second frame from the source clip | `FakeHost::setSourceTimeScale` makes the source a sequence: `clipGetImage` honours its time argument and serves frame *t* as the base frame times *(1 + t)*, one image per time, because a plug-in holds two at once. `--temporal-neighbours` then grades the picture: frames 0 and 1 must average to the source times 1.5, and the control that fetches the current frame twice is refused (`max deviation 0.375` against a 1e-6 bound) | **[V]**, `testkit/run-negative-controls.bat` 2026-12-13, controls `com.testkit.control.neighbours` and `com.testkit.negative.neighbourblind` |
| a sequence longer than two frames, and the sequence-start rule | **nothing**: the host serves any time, but no control reads three frames or a missing neighbour, so `clamp`, `shorter window` and `single-frame` (§6) are unwritten choices, not measured ones | not available |
| a multi-frame effect in a host | **nothing**: no host in this tree has rendered an effect that reads another frame | **[U]**, see `verification-status.md` |

**So the honest claim a plug-in built from this page can make** is: its contract
holds, its time handling is checked, and a two-frame integration is graded on the
picture and on the frames it asks for. Anything wider - more samples, a missing
neighbour at the sequence start, motion estimation - is unmeasured until a host
renders a sequence. What a host render proves, and what it cannot, is
[`debugging-and-symptoms.md`](debugging-and-symptoms.md) §5.

---

## 10. The list to tick before a temporal plug-in is called done

1. The effect **and** every clip it reads at another time declare temporal clip
   access.
2. `getFramesNeeded` answers ranges that start at the current frame, and no wider
   than the effect uses.
3. Every fetch is guarded, and the fallback is named in a parameter the user can
   read.
4. Image handles die at the end of the action: the cache holds copies, with a
   stated byte budget.
5. Times are frames; the shutter converts once, with the project frame rate.
6. The sequence start has a written rule, and a missing neighbour counts as
   unchanged.
7. `isIdentity` fires only when the effect does nothing - never while it
   integrates, and never in a diagnostic mode.
8. Begin/end sequence render allocate and free the workspace, and the render path
   works when they never arrive.
9. The GPU path keeps its workspace per instance and reads
   `args.isEnabledCudaRender` and `args.pCudaStream` itself.
10. The report says which of these a check measured and which a host render
    would still have to prove.

---

## Provenance labels

**[V]** verified in this repository by the file or command named beside it;
**[I]** inferred from a header or from documented behaviour; **[B]** external
evidence, not measured here; **[U]** not measured anywhere. The rules come from
the OFX 1.5.1 headers and reference documentation in `.ofx-ref/`, from this
tree's harness, and from [`SKILL_FEEDBACK.md`](../evidence/2026-12-13-feedback/SKILL_FEEDBACK.md),
an external review of a temporal CUDA effect with a Resolve Studio run behind it.
