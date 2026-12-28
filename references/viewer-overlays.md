# Viewer overlays inside the host (`OverlayInteractV1`)

A viewer overlay is interactive: the host draws it over the image in the
viewer and sends it pen events. It is not an image overlay drawn into the
frame - that subject is [`onnx-template.md`](onnx-template.md) §1 and
[`pixel-formats-and-pitch.md`](pixel-formats-and-pitch.md). Everything below
comes from an external project's run on Resolve Studio 21.2.2.9 on Windows
(2026-12-28 feedback, **[B]**) unless it names the OFX header. Nothing in this
repository has built or run an overlay yet.

---

## 1. Registration and drawing

- **Register the overlay only when the host supports it.** In the factory's
  `describe()`, call `desc.setOverlayInteractDescriptor(new ...)`. The C++
  Support library registers the interact only when the host reports
  `kOfxImageEffectPropSupportsOverlays`. The base class is
  `OFX::OverlayInteract`; the usual helper is
  `OFX::DefaultEffectOverlayDescriptor<Descriptor, Interact>`. Override
  `draw(const OFX::DrawArgs&)`, `penDown`, `penMotion` and `penUp` with
  `OFX::PenArgs`.
- **The host needs an explicit overlay mode.** In Resolve, select the clip
  with the plug-in and choose **View > Viewer Overlay > Open FX Overlay** (or
  the viewer mode menu below the viewer). A new project had the mode off, and
  another overlay mode replaces it. Do not assume selecting the clip shows the
  guide. The guide is drawn only in the viewer, never in the rendered output.
- **Use OpenGL and declare the dependency.** The Windows build used
  `find_package(OpenGL REQUIRED)` and linked `OpenGL::GL`; the artifact check
  must allow `OPENGL32.dll`. On Windows that is a system DLL, not a runtime
  redistributable. Save and restore OpenGL state (`glPushAttrib` /
  `glPopAttrib`), disable the depth test, enable straight-alpha blending, and
  draw in canonical image coordinates. Do not read back host framebuffers.
- **Get the bounds from the source clip.** `getRegionOfDefinition(time)` gives
  the canonical image rectangle. Place the centre at the middle of those
  bounds, and size a ring as a fraction of the smaller dimension (0.34 in the
  project that measured this). Draw the ring, ticks and centre cross from those
  canonical values, and return the same bounds for the output RoD so the
  viewer and the render agree.

## 2. Coordinates, pixel scale and directions

- **`kOfxInteractPropPixelScale` is canonical units per screen pixel, not
  pixels per canonical unit.** Divide canonical pen deltas by
  `pixelScale.x/y` to get screen pixels, and multiply screen-pixel constants
  (the project used a 6 px tick, an 8 px centre-cross half-size and a 9 px ring
  hit margin) by the scale. The first version multiplied the pen delta instead
  of dividing it, and movement was badly over-sensitive. For hit tests and
  screen angles use one common pixel scale, for example the average of x and
  y, and check the rate and hit margin at a real viewer size rather than a
  1:1 image.
- **Canonical OFX coordinates have +Y up; screen pixels have +Y down.** Every
  angle and direction sign depends on this. A roll ring that measured
  `atan2(dy, dx)` in canonical coordinates and added the delta to the angle
  turned the cube counterclockwise for a clockwise drag. The clockwise screen
  angle is `atan2(-dy, dx)` (or the delta is negated). Derive the sign from
  the camera basis and check it visually in the host.
- **Make direct manipulation follow the pointer.** For a camera direction
  `(sin(yaw) cos(pitch), sin(pitch), cos(yaw) cos(pitch))`, the orbit gesture
  used `yaw -= dxScreen * rate` and `pitch -= dyCanonical * rate`, at 0.25
  degrees per screen pixel: dragging right decreased Yaw and dragging down
  increased Pitch, so the object moved right and down with the pointer. A roll
  ring adds the clockwise angle delta to Roll. A numeric test alone missed a
  wrong direction, because the numbers changed at the expected size; compare
  before and after frames or screenshots as well.
- **Keep angles inside the OFX range.** Wrap Yaw and Roll to -180..180 with a
  finite-value guard and clamp Pitch to -85..85. Guard non-finite values so
  NaN or infinity never reach the host.

## 3. Gesture state and parameter writes

- **Anchor every gesture at pen-down.** Store the starting pen position and
  starting parameter values in `penDown`; in `penMotion`, compute from that
  anchor and the current pen position, never from accumulated deltas. Returning
  the pointer to the start then restores the starting values exactly. Write
  only the parameters that the active gesture changes: orbit writes Yaw and
  Pitch, the ring writes Roll alone.
- **Decide the mode on pen-down.** Hit-test the roll ring first, with the
  screen-pixel margin scaled as in §2; otherwise use orbit. Consume
  pen-down, pen-motion and pen-up only inside the source image bounds and
  return false outside, so the host can handle clicks elsewhere. In idle
  `penMotion`, update a hover highlight and return false; call
  `redrawOverlays()` after a hover or drag state change.
- **Use `setValue` (`paramSetValue`), not `setValueAtTime`, for an interactive
  drag.** OFX documents `setValueAtTime` as keyframe insertion. In Resolve,
  using it from `penMotion` turned all three Inspector keyframe diamonds red
  and created keyframes at the playhead on a plain drag. Switching to
  `setValue` kept the diamonds grey, kept plain drags static and used the same
  current-value edit path as an Inspector slider. `paramSetValue` is allowed
  in interact actions; it is never allowed in `render()`
  (`ofx-lifecycle-and-threads.md` §2). Keyframed drags and undo were not
  exercised in that host.
- **The overlay guide is a viewer control, not an image overlay.** Do not draw
  it in the CPU or CUDA renderer. Keep the interaction maths in the overlay
  class and reuse only the public parameter helpers on the effect.

## 4. Real-host testing

Unit and fake-host tests cannot exercise OpenGL drawing or Resolve's overlay
input routing. Test in a real host with a clip selected and OpenFX Overlay on:

1. Install the bundle, start Resolve with the plug-in's path-log variable
   pointing at a temporary file, create a test project and timeline, and apply
   the effect (the MCP recipe in `resolve-automation.md` §17 does this).
2. Select the clip with the plug-in and enable **View > Viewer Overlay > Open
   FX Overlay**. Check that the ring, ticks and centre cross appear and scale
   correctly over the image.
3. Drag with known screen-pixel deltas, for example 100 px right and 40 px
   down. Check the Inspector values (in the measured project, Yaw 36.1 -> 11.1,
   Pitch 24.1 -> 34.1, Roll unchanged) and the `OVERLAY penDown` /
   `OVERLAY penUp` path-log lines. Confirm the object moves in the drag
   direction on screen.
4. Drag the ring clockwise from the top tick to the right tick. Check Roll
   0 -> +90.3 with Yaw and Pitch unchanged, and confirm visually that the
   object turns clockwise. Confirm the keyframe diamonds stay grey after a
   plain drag.
5. Confirm the render path still declares its device path, then close the test
   project and destroy the instance.

Add a path-log line in `penDown`/`penUp` with the mode, motion count and final
angles when the scripting API cannot read OFX parameters: Resolve 21.2 has no
generic GetParam/SetParam on an Edit-page OFX filter, so read values from
Inspector screenshots and check the plug-in's own log. The scripting route for
a tool inside a Fusion comp is `resolve-automation.md` §17.

## 5. What has not been exercised

The host run was Resolve Studio 21.2.2.9 on Windows with a renderer whose
rotation came from a camera basis; no second host, keyframed drags, undo, or
another viewer size was recorded. The unit and fake-host checks covered the
maths only, not OpenGL drawing or host input routing. Treat the directions and
pixel-scale signs above as a measured starting point to re-check visually in
the target host.

## Provenance labels

**[V]** verified in this repository - the command ran here; **[I]** inferred
from a header or documented behaviour; **[B]** external evidence, from the
2026-12-28 report in
[`SKILL_FEEDBACK.md`](../evidence/2026-12-28-feedback/SKILL_FEEDBACK.md).
Nothing in this document was run in this repository.
