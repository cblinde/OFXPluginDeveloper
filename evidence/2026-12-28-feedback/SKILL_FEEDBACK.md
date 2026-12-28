# Feedback on the OFXPluginDeveloper skill

This file collects what worked, what did not, and what we wished the skill
(https://github.com/cblinde/OFXPluginDeveloper) had provided. It is written so
that it can be read without access to the project that produced it.

## Context of the use that produced this feedback

- **Project:** an OpenFX temporal filter for DaVinci Resolve. It grew from a
  first proof of concept to a plug-in with CPU and CUDA render paths, temporal
  sampling, caching (later removed) and many parameters. This file keeps only
  lessons that can help other OFX plug-ins; project-specific parameter changes
  and bug details are left out.
- **Host:** DaVinci Resolve Studio 21.2.2.9 on Windows 11, RTX 3060, installed
  on drive E: (`E:\Program Files\Blackmagic Design\DaVinci Resolve`).
- **Build:** MSVC toolset from Visual Studio 18 2026 Build Tools, CMake 4.4.4,
  "Visual Studio 18 2026" generator. OFX SDK 1.5.1, vendored locally.
- **Date:** 2026-12-27.
- **What we took from the skill:** the client contract and workflow (plan the
  OFX surface first, one hand-written host contract test plus host-free core
  tests, verify exports and load-time DLLs, make no unverified host claims),
  the test kit files (`fake_host.*`, `cl_host.h`, `contract_main.cpp`,
  `build-contract-test.bat`, `check-ofx-artifact.bat`), the bundle helper
  `OpenFXBundle.cmake`, the Resolve helpers (`resolve_api.py`,
  `output_files.py`, `decode.py`), and the references `temporal-effects.md`,
  `host-resolve.md`, `resolve-automation.md`, `tests/resolve/README.md`.

## What worked well

- **The fake-host contract harness.** `contract_main.exe <ofx> --id ...
  --context OfxImageEffectContextFilter --clip Source --clip Output --param ...
  --non-identity --size 64x48 --concurrency-threads 0 --label-param <label>`
  caught real problems early (parameter types, label output, non-identity
  flag). `--label-param` works for a read-only string parameter maintained in
  allowed callbacks, but do not add a status label just to have something for
  it to check (see "Never write parameters in render()").
- **The artifact check.** `check-ofx-artifact.bat <ofx> --strict` verified the
  bundle layout, the two exports (`OfxGetNumberOfPlugins`, `OfxGetPlugin`, the
  optional `OfxSetHost` accepted) and the load-time allowlist reliably.
- **The bundle helper.** `cmake/OpenFXBundle.cmake` produced a working
  `Contents/Win64/<Plugin>.ofx` bundle for Resolve without changes.
- **`resolve_api.py`.** `launch`, `connect`, `find_effect`, `new_project`,
  `build_timeline`, `set_timeline_size`, `set_png_output`, `render_one_frame`,
  `close_project` and `quit_resolve` all worked on Resolve 21.2.2.9. The
  comments about absolute paths for `TargetDir`, PNG codec `RGB8`, and the
  effect id being the host's own listing rather than the OFX identifier were
  accurate and saved time.
- **The guidance to keep one generic host test plus host-free core tests**
  scaled well: core, CUDA pixel, contract and temporal suites stayed buildable
  and independent of Resolve.

## Issues and recommendations

Ordered roughly by the time they cost us. Messages are quoted as observed.

### 1. `-nogui` is presented as the default Resolve start, but it failed every time here

The main workflow (skill text, `poc.py` docstring, `resolve_api.launch`
default `nogui=True`, `tests/resolve/README.md` opening paragraph) leads with
`-nogui`. In our runs:

- Launch 1 (`-nogui`): Resolve started, used about 2.4 GB, and after about
  185 s its script server refused the handshake:
  `Failed to connect to script server, retrying` (twice), then
  `RemoteApp::Connect ... - ioctlsocket(block) err 1`, `HostApp destroy`,
  `Script Server Terminated: done: 1, err: 0`. It still held TCP port 15000.
  `connect()` timed out after 200 s: `no Resolve after 200s (last error: None)`.
- Launch 2 (`-nogui`, after `kill_tree`): same handshake failure within ~30 s
  of the script-server start. Timed out again at 200 s.
- Launch 3 (with UI, `nogui=False`): connected in under a minute and rendered
  a frame. The same worked on the second run.

The skill does mention `--gui` and this failure in `poc.py` comments and in
`tests/resolve/README.md` §"`--gui` starts the host with its UI", but a reader
following the main path starts with `-nogui` and loses 7 minutes before
finding the note.

**Wishes**

- Put the start-mode guidance at the top of the Resolve automation reference
  and in `tests/resolve/README.md`: on Windows, a UI start is the reliable
  mode; `-nogui` may fail in the script-server handshake and can take minutes
  to fail.
- Make the helper or the template try the UI start first (or make `launch`
  default to `nogui=False` on Windows) and keep `-nogui` as the opt-in.
- If a handshake failure is detected in the host log (`Failed to connect to
  script server` / `ioctlsocket(block) err 1`), fail fast instead of waiting
  for the full connect timeout. `connect()` could read the host log itself
  (see issue 2) and return as soon as that line appears.

### 2. `connect()` does not read the host log unless the caller passes `host_log`

`resolve_api.connect(..., host_log=None)` reports only
`no Resolve after 200s (last error: None)`. The explanation was in the
host log (`%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\davinci_resolve.log`),
and `poc.py` does pass `host_log=host_log_path()`, but the reusable module does
not. A developer who reuses `resolve_api` directly gets an empty error and no
pointer to the log.

**Wishes**

- Let `connect()` default `host_log` to Resolve's own log path on Windows
  (and the equivalent paths on macOS/Linux).
- Include the last lines of the log in every timeout message by default.

### 3. No minimal reusable "render one frame" template

`poc.py` is 777 lines with modes (`--plan`, `--build-project`, `--project`,
`--import-project`, `--gui`, reports, kill tests). We only needed: install
bundle, start host, find effect, build a timeline from a video clip, apply
effect, render one PNG at a given frame, check size/pixels, delete the test
project, quit. We copied `resolve_api.py`, `output_files.py`, `decode.py` and
wrote our own ~150-line script.

**Wishes**

- Ship a small, documented template (for example `tests/resolve/render_one.py`)
  that takes `--bundle`, `--source`, `--effect`, `--out`, `--frame` and does
  exactly that, with the UI start and the cleanup included. It would be the
  first thing a new plug-in author runs.

### 4. Teardown leaves the test project in the project library if the caller forgets `close_project`

Our first successful run called `quit_resolve()` without
`close_project(manager, project, name)`. The test project `<ProjectName>_<pid>`
stayed in Resolve's project library on disk and had to be deleted by hand.
The helpers have `close_project`, and `new_project` cleans up duplicate names
at the start of the next run, but nothing in the render path or the templates
reminds the caller to delete at the end.

**Wishes**

- Provide one teardown helper (for example `finish(resolve, process, manager,
  project, name)`) that closes and deletes the project, then quits, and use it
  in the template from issue 3.
- State in the reference that a run killed mid-render leaves its project
  folder behind (the helper docstring says so for `new_project`, but the
  render-test section does not).

### 5. Temporal plug-ins: no ready-made host check and no way to exercise the fallback

For `getFramesNeeded` and the "host refuses older frames" path we wrote our own
fake-host test (`plugin_temporal_test.cpp`), because the generic contract test
does not look at `getFramesNeeded` ranges or at fetches at other times. That
test worked well (it serves source frames as `base * (1 + t)` and checks that
the output with several frames differs from the output with one frame). Two
gaps remained:

- The fake host always serves any requested time, so the fallback branch (host
  throws or returns null for another frame, plug-in repeats the current frame
  and reports it) could only be checked by reading the code, not by a test.
- **Correction:** Resolve scripting *can* read and set the parameters of an
  OFX tool inside a **Fusion composition**. Use
  `item.GetFusionCompByIndex(1)`, `comp.FindTool('<ToolName>')`,
  `tool.GetInput('<param>')` and `tool.SetInput('<param>', value)`. This does
  not apply to an OFX filter applied directly on the Edit or Color page: there
  the Resolve 21.2 scripting API exposes no generic GetParam or SetParam call.
  Prove temporal behaviour with fetch counts in the fake host and with
  scripted Fusion inputs plus rendered PNGs, not through labels.

**Wishes**

- Add a switch to the fake host that rejects `fetchImage` for times other than
  the current render time (throw or return null), so a temporal plug-in's
  fallback path has a real test.
- Add `getFramesNeeded` checks to the contract harness (or a `--temporal`
  mode), so a temporal plug-in does not need a third harness.
- Document both Resolve scripting routes. An OFX filter placed directly on an
  Edit/Color-page clip has no generic parameter API on 21.2, so a scripted
  test there exercises the defaults or needs a prepared project. An OFX tool
  inside a Fusion comp is scriptable with `item.GetFusionCompByIndex(1)`,
  `comp.FindTool('<ToolName>')`, `GetInput(name)` and `SetInput(name, value)`.
  Give a copy-paste recipe. Also document scripted frame export and cache
  invalidation: `item.ExportFrame(frameOffset, {'outputType': 'file',
  'filePath': path, 'maxDimension': 900})` works, and changing any input by a
  small amount forces a fresh render because repeated exports can come from
  the timeline cache. On 21.2 `TimelineItem.SetFusionOutputCache('disabled')`
  returned false and `GetIsFusionOutputCacheEnabled()` returned -1 (auto).
- The still-image wording in `poc.py` validation ("no still to build the
  timeline from", "one still image imported") hides that any video clip works.
  Say "clip" and mention that `MarkIn`/`MarkOut` are timeline frame numbers
  and that the output file name carries the timeline frame number. For a
  temporal plug-in the chosen frame must be far enough into the clip to cover
  the effect's temporal lookback window.

### 6. Host scan verification recipe is worth documenting

We confirmed that Resolve had scanned the bundle without scripting in two
places:

- `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\davinci_resolve.log`
  contains `OpenFX | INFO | ... | OFX: loading <plugin-id>`.
- `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\OFXPluginCacheV2.xml`
  lists the bundle's binary with `status="0"` and the plug-in id.

This is a quick, script-free check that the host sees the bundle. It would fit
well in `host-resolve.md` or the Resolve reference next to the install steps.

### 7. Contract harness details that cost a round trip each

- **Context argument.** `--context filter` fails `describeInContext` with
  `kOfxStatFailed` (and the plug-in is blamed); the full OFX name
  `OfxImageEffectContextFilter` works. The harness should list the accepted
  values in its usage or accept the short names.
- **"4 skipped" needs an explanation.** With `--concurrency-threads 0` the
  contract test reports `160 checks, 4 skipped, 0 failed`: render diagnostics
  (no record declared) and the multi-instance/thread checks. That is correct
  for a CPU single-instance plug-in, but a first-time reader sees "skipped"
  and worries. Print the reason and a one-line hint (for example
  "expected for a plug-in without a render record and with
  --concurrency-threads 0").
- **`build-contract-test.bat` noise.** It prints a "vswhere.exe not found"
  line on this machine before compiling, even though compilation succeeds.
  Harmless, but it looks like a failure and was reported to the user as one
  until checked.

### 8. Runtime dependency allowlist and "no redistributable" builds

Our first build used the default MSVC dynamic runtime and depended on
`MSVCP140.dll`, `VCRUNTIME140.dll` and `VCRUNTIME140_1.dll`. The artifact check
accepts these because the allowlist contains `MSVCP140*.dll` and
`VCRUNTIME140*.dll`; nothing in the check or the docs says that these names
mean "the user needs the Visual C++ Redistributable". We only changed this
after an explicit request, by setting `CMAKE_MSVC_RUNTIME_LIBRARY` to
`MultiThreaded$<$<CONFIG:Debug>:Debug>` (static `/MT` for the C/C++ runtime;
the module then imports only `KERNEL32.dll`, and the `.ofx` grew from 171 KB
to 414 KB). The check accepted the new dependency list without changes.

**Wishes**

- Note in the packaging reference and next to the allowlist that load-time
  `MSVCP140*`/`VCRUNTIME140*`/`ucrtbase` imports mean a redistributable
  requirement, and show the static-runtime setting as the way to ship a module
  with no runtime dependency.
- Optionally add a `--no-runtime-dlls` (or similar) flag to
  `check-ofx-artifact.bat` that fails when the only imports left are not
  Windows system DLLs beyond `KERNEL32.dll`/`api-ms-win-core-*`.

### 9. Attribution of copied helper files

We copied `resolve_api.py`, `output_files.py` and `decode.py` (BSD-3-Clause)
into the project's test folder. The skill says the test kit files are copied
into projects; it would help to state in one place which copied files need a
mention in the project's third-party notices and which do not.

## Summary of concrete change requests

1. Make the UI start the default (or first attempt) for Resolve on Windows;
   make `-nogui` the documented fallback.
2. Default `connect()` to Resolve's log path and fail fast on the known
   handshake failure line.
3. Ship a minimal `render_one.py` template with bundle/source/effect/frame
   arguments and automatic project cleanup.
4. Add a `getFramesNeeded` check and a "refuse older frames" switch to the
   test kit / fake host.
5. Accept short context names in the contract harness and explain expected
   skips.
6. Document the host-scan proof (log line + plugin cache XML), the
   timeline-frame behaviour, and both Resolve scripting routes: Fusion-comp
   tools via `GetFusionCompByIndex`/`FindTool`/`GetInput`/`SetInput`, and no
   generic parameter access for Edit/Color-page OFX filters on Resolve 21.2.
7. Document the static MSVC runtime option and warn about redistributable
   imports in the artifact check.
8. Remove or silence the harmless `vswhere` warning in
   `build-contract-test.bat`.
9. Document `OverlayInteractV1` viewer overlays: registration, pixel scale,
   canonical coordinates, event handling, parameter writes and real-host
   testing (see the overlay addendum below).
10. Document MCP and computer-use automation for app testing, including the
    Resolve setup script and screen-coordinate pitfalls (see the MCP addendum
    below).

## Addendum: findings from the later deep review

After the initial release we reviewed every parameter, cache, temporal fetch,
CPU/CUDA path and test/build script, and fixed the results. The lessons below
are general to OFX plug-ins and belong in the skill or its references.

### Caching in OFX hosts

- **Later outcome: the cross-frame cache was removed.** The cache below passed
  its tests and was switchable and off by default, but it still added state,
  invalidation rules and node controls that users found painful. The owner
  asked to remove all internal caching and its node controls. We removed the
  whole cross-frame cache (parameters, CPU/CUDA cache classes, planner branches,
  cache keys, generation counter and tests) and kept only per-render duplicate
  reuse. Recommendation for the skill: for a temporal plug-in whose host gives
  no reliable upstream change event, start without a cross-frame frame cache.
  If a cache is still added, keep it behind one small interface (source and
  planner only) so it can be removed without touching the CPU/CUDA renderers,
  and plan its removal in the tests and docs from the start.
- **Never key a host-side frame cache on `OfxImagePropUniqueIdentifier`.**
  Resolve changes the identifier on every render, even when the source frame is
  unchanged. A cache needs an explicit content key and an explicit refresh
  action.
- **Resolve Fusion gives no `changedParam`/`changedClip` event for upstream
  changes** (grade, retime, media swap). A persistent frame cache therefore
  needs a refresh push button. Test the button through the host action
  (`pressParam` or `SetInput` in Resolve), not only by calling the cache code.
- **If a cache is kept, make it switchable and off by default.** A cache that
  is always on hides stale-frame problems and costs memory; the cost grows with
  the number of frames and their resolution. A labeled on/off switch next to
  the refresh button lets the user opt in, and turning it off must take the
  uncached path immediately (reset the cache and skip both the CPU and CUDA
  cache lookups). Test the default-off path with fetch counts too. Weigh this
  against the simpler option of no cross-frame cache at all.
- **Handle every change reason on a push button.** Checking only
  `OFX::eChangeUserEdit` drops refresh requests from hosts or scripts that send
  another reason. Clear the cache whenever the push-button parameter changes.
- **Make the cache key complete.** Key on everything that affects the sampled
  pixels or sample times: clip frame range, any range/length/mode/count/quality
  parameter, source bounds (origin **and** size, not just width/height), and
  (CUDA) the host stream. A same-size crop with another origin otherwise
  serves stale pixels.
- **Invalidate safely around failures.** Clear a slot's `valid` flag before
  overwriting it; only set it again after a complete resample/upload. If
  texture reallocation or staging fails, reset the whole cache instead of
  leaving stale valid slots. Drop the CPU cache when the GPU path owns the
  textures, and clear caches on `purgeCaches`, `changedClip` and mode changes.
- **Testing a cache needs fetch counts.** Have the fake host record
  `fetchImage` times and assert: warm render fetches only the current frame;
  the next frame reuses all cached samples; the refresh push button, a
  clip-changed event, a range change, a geometry change or a mode switch
  refetches every sample.

### Temporal access and `getFramesNeeded`

- **Always include the current render frame in `getFramesNeeded`.** Even when
  the effect samples other frames, `render()` fetches `args.time` for the
  active frame and host image. Sending only the sample ranges can make the
  host schedule or cache the current frame incorrectly. Merge `args.time`
  with the sample frames, sort and deduplicate them, and merge consecutive
  frames into ranges.
- **Normalize clip frame ranges.** Hosts may report fractional bounds (for
  example `0..16640.9999`), the Resolve Fusion `[0, 0]` quirk, or sentinel
  values near `INT_MIN`/`INT_MAX`. Reject non-finite or huge ranges, replace
  `[0, 0]` with the effect duration when it is longer, and convert valid
  bounds to inclusive integer frames (`ceil(min)`, `floor(max)`) before
  sampling. Without this, the last sample can shift by one frame.
- **Let the user limit the temporal range to the composition.** In Resolve
  Fusion a MediaIn reports the full source range, which can be much longer
  than the composition. An optional length parameter that limits sampling to
  the chosen range makes frame-dependent effects follow the visible
  composition.
- **FakeHost needs action helpers for temporal/caching tests:** a press helper
  that accepts a change reason and a `changedClip` notification helper. Test
  `getFramesNeeded` with the exact ranges including the current frame, and
  assert the fractional-range and fusion fallback cases.

### Opacity, alpha and translucent layers

- **Separate pixel opacity from blend opacity.** If a surface threshold tests
  combined alpha (`sourceAlpha * blendOpacity`), non-active layers lose their
  surface detail as soon as blend opacity is below 1. Test the source's own
  alpha for the surface decision and apply blend opacity only during
  compositing. Mirror the rule in CPU and CUDA; test several layers at reduced
  opacity and keep an alpha-cutout case so transparent areas still use the
  volumetric path.
- Keep CPU/CUDA parity tests for translucency, alpha cutouts, thickness and
  geometric effects.

### CUDA API hardening and testing

- **Validate every C API argument before CUDA calls:** non-null context/plan,
  `segmentCount` in range, positive texture dimensions, `abs(pitch) >=
  width * 16`, destination pitch, texture size and slot bounds. Return a clear
  error instead of launching with bad geometry.
- **Lock the context while reading shared fields** (texture array, sizes,
  stream tracking). Make texture growth transactional: if allocation fails, the
  old array and size remain usable. Track streams so freeing/growing on one
  stream is ordered after work on another stream (`cudaEvent` waits, no
  `cudaDeviceSynchronize`).
- **Handle staging events.** Create/record the event safely; if an event or
  staging query fails, return `nullptr`/error instead of handing out a buffer
  that is still being read by an in-flight copy. Test reuse and growth across
  two non-default streams in both orders.
- **Device pointers and the CPU fallback.** Classify source and destination
  pointers with a CUDA pointer helper; the CPU path must reject device memory
  with `kOfxStatErrUnsupported` instead of dereferencing it. A CUDA source on
  another GPU is also an error.
- **Use `new (std::nothrow)` and correct fallback device selection in context
  creation.** Clamp output alpha to 0..1 in the GPU path to match the CPU.
- **CUDA-only tests should cover validation and streams**, not just pixels:
  invalid slot, size, pitch and count values, texture growth, staging reuse,
  multi-stream ordering, plus the pixel comparison cases.

### CPU threading and optimization

- **Reuse one worker team and scratch texture per plug-in instance.** Creating
  threads per render adds start-up cost; pass an optional shared team to the
  render entry point, keep tiny windows on the calling thread, and never use
  the same team recursively. Host image row accessors must run on the calling
  thread.
- **Hoist loop-invariant work.** Precompute line-segment bounds and slope and
  skip `sqrt` outside the line radius; hoist resample row pointers and y
  weights out of the column loop; in CUDA hoist layer-independent setup (ray
  length and inverse, basis vectors, step size, bounds) out of the per-layer
  loop. Keep arithmetic order stable and verify bit-identical CPU results with
  one, several and shared worker teams.
- **Key reused slice textures by clip role, not only by time and size.** When
  several inputs can supply slices and a slot can change which input it uses
  over time, include the source clip role in the reuse hit test. The same rule
  applies to per-render duplicate reuse after a cross-frame cache is removed.
  If a cross-frame cache exists, invalidate only the slots whose role changed;
  ignoring the role serves stale pixels.
- **Reuse repeated-time work within one render.** Frame Step 0 and duplicate
  sample times ask for the same frame repeatedly. Cache the fetched image, the
  resampled CPU texture and, on the GPU, a filled texture slot within the
  render. Keep separate reuse state per clip role and per fallback state, and
  compare the reused path pixel-for-pixel with a distinct-time render in tests.
- **Bound and document per-thread caches.** `thread_local` scratch avoids an
  allocation per slice, but it lives as long as the host render thread. Keep
  it small, reset it when sizes change, do not read it concurrently from
  worker threads, and state its memory cost in the documentation.
- Make scalar clamp helpers NaN-safe (`if (v != v) return lo;`); a NaN input
  must not propagate.

### Test and build pipeline

- **Test scripts must respect a configurable build directory** and detect
  CUDA from the CMake cache, not only from the presence of a CUDA test
  executable; otherwise a custom build dir is silently ignored or a stale
  cache disables CUDA tests.
- **Release ZIP scripts must force the project-local `dist` copy**, independent
  of a developer environment that points at the host's plug-in folder, so a
  stale bundle cannot end up in the archive.
- **The pre-commit hook should compare staged `VERSION` with `HEAD:VERSION`**
  and reject commits that do not increase it; this enforces the release rule
  mechanically.
- **If a cache is kept, measure cache on and off with the same benchmark
  binary.** Options for the clip frame range, the effect duration and a refresh
  before every frame let one benchmark run cover both paths (cache on versus
  cache pressed away) and compare frame time and pixel digest on the same
  input. When the cache is removed, remove the refresh benchmark option and
  the cache speed-up section from the docs too; do not leave old numbers that
  describe a path the build no longer has.
- **Keep documentation honest:** an abort during a render can leave already
  written pixels in the destination (only a pre-background abort leaves it
  untouched); push buttons and read-only labels cannot be keyframed; update
  test counts, bundle size and the real-host "not exercised" list with every
  change.
- When a real Resolve test edits a project, restore or clean up the project
  afterwards; Resolve may autosave it, and the installed copy in `Program
  Files` stays old until it is rebuilt and installed deliberately.

### Never write parameters in `render()`

- **OFX forbids `paramSetValue` in `render()`.** The OFX documentation allows
  parameter writes only in `createInstance`, `beginInstanceChanged`,
  `instanceChanged`, `syncPrivateData` and interact actions. A read-only
  string label is still a parameter write: calling `setValue()` on it from
  `render()` violates the same rule as writing a user parameter.
- **What we observed.** A temporal plug-in updated two read-only string labels
  at the end of every `render()`. In Resolve 21.2.2.9 with smart caching on
  and Fusion Output Cache Auto (`-1`), a Fusion composition cached nothing for
  more than 20 minutes: `CacheClip` received no `.dvcc` files, Resolve stayed
  busy on GPU and CPU with about 37 GB private memory and 10.5 GB VRAM, and
  the log had 1585 `Deferring Fusion notification while in Fusion API call`
  warnings, 119 `Timeout waiting for interop lookahead` messages and two
  `Render failed ... Last frame rendered: 240.0` / `123.0` entries. This is a
  strong correlation, not a controlled A/B proof.
- **What fixed it.** Removing the label parameters and every parameter write
  from `render()` made Resolve render the complete cache after a restart and
  reopening the project: the full set of `.dvcc` files appeared in `CacheClip`,
  the cache bar appeared on the clip, the log had zero `Deferring Fusion
  notification` and zero `Render failed` entries in that session, and the GPU
  returned to idle. The OFX plugin cache showed the new version, which
  confirms that the new bundle was loaded.
- **Guidance for the skill and the templates.**
  - Do not give a plug-in status or device label parameters that would need
    updating during `render()`. If there is no allowed callback where the
    value is known in time (Resolve sends no event after a render), omit the
    labels. Offer an opt-in debug log file named by an environment variable
    instead: it writes one line per render with the information, and it makes
    no host API calls.
  - Add a short review rule to the skill: inspect every render path for
    `setValue`, `setValueAtTime`, `setValueFromString` or `paramSetValue` and
    reject parameter writes there, including "read-only" string labels.
    Mention that `beginInstanceChanged`/`instanceChanged` are the only places
    to refresh labels, and only in response to real user edits; never update
    them from `render()`.
  - Do not verify temporal or cache behaviour through labels written in
    `render()`. Assert fetch counts, `getFramesNeeded` ranges and cache events
    in the fake host instead. The contract harness's `--label-param` option is
    only suitable for labels maintained in allowed callbacks.
  - Add a Resolve smart-cache diagnostic recipe to `host-resolve.md`: count
    `Deferring Fusion notification while in Fusion API call` and `Timeout
    waiting for interop lookahead` in `davinci_resolve.log` and check for new
    `.dvcc` files in `CacheClip`. Busy GPU/CPU with no `.dvcc` files and many
    `Deferring Fusion notification` warnings points at parameter writes or
    other host API calls from `render()`. Do not use the project's `Edited`
    marker as evidence: it was shown both before and after the fix while the
    cache worked.

## Premultiplied alpha output for Resolve/Fusion

- **Symptom.** An opacity slider looked too strong at any value above 0: low
  and high values looked almost the same, while 0 skipped the layer
  completely. Users suspected a value-scaling bug in the sliders.
- **Root cause.** The plug-in wrote straight-alpha RGBA, but Resolve/Fusion
  composites premultiplied images (a Fusion Merge foreground is premultiplied).
  With straight RGB, a layer with a very low alpha (for example 0.002) still
  contributed almost its full colour to the Merge foreground. The
  `eDoubleTypeScale` parameter type was not the cause: changing all parameters
  to plain doubles did not change the rendered picture.
- **Fix.** Keep straight-alpha blending internally, multiply RGB by the final
  alpha at the end of every renderer (CPU and GPU), and declare
  `getClipPreferences`:
  `clipPreferences.setOutputPremultiplication(OFX::eImagePreMultiplied)`.
  The transparent background stays transparent black, and opaque output is
  unchanged.
- **How to verify in Resolve.** Apply the effect inside a Fusion composition,
  set opacity through `tool.SetInput`, and export fresh frames with
  `item.ExportFrame` after changing another input slightly to bypass the
  timeline cache. Compare zero, a very low value and a high value. Before the
  fix, low and high values looked almost the same; after it, a low value shows
  only the active layer and higher values show clearly faded layers.
- **Guidance for the skill and the templates.**
  - A plug-in that outputs RGBA with alpha below 1 for Resolve/Fusion should
    output premultiplied RGBA and declare
    `setOutputPremultiplication(OFX::eImagePreMultiplied)` in
    `getClipPreferences`. Fusion Merge expects a premultiplied foreground. If
    the renderer blends in straight alpha internally, multiply RGB by the final
    alpha at the end in every renderer (CPU and GPU).
  - Unit tests for alpha output must expect premultiplied values
    (`RGB <= alpha`), not straight RGB with a separate alpha. Keep opaque
    background tests as they are; only transparent or semi-transparent cases
    change.
  - When opacity looks wrong, check the alpha contract with the host before
    changing parameter types or adding value scaling.
  - When you widen a parameter's UI range, search the core math for a matching
    clamp. Keep the OFX range and display range equal, share one constant
    between the parameter definition and the renderer, and add a unit test
    that checks a value above the old limit is not clamped.

## Addendum: Temporal frames at the clip start (Rolling Queue)

Lesson from the Video Slicer Rolling Queue mode in Resolve Studio 21.2.2.9.

- **Symptom.** At the first frame of a clip the active frame appeared on every
  slice behind the front face, filling the whole cube with the active frame.
  Older frames only appeared during playback. The user expected only the front
  (active) slice at the first frame.
- **Root cause.** Rolling Queue asks the host for `t - k * step` for every
  slice. Before the clip start those times do not exist. Some hosts clamp an
  out-of-range fetch to the first frame, and the existing fallback on a refused
  fetch repeats the current frame. Both paths therefore duplicate the first
  frame on every hidden slice.
- **Fix.** Read the clip frame range (`Clip::getFrameRange()`), compute the
  first real frame, and skip slices whose requested time is before it. Do not
  fetch them, and do not draw them. In the CPU renderer return `false` from
  `SliceSource::texture()`; in the CUDA path skip the texture fill and set the
  slot's `sliceAlpha` in `CubePlan` to 0 so the kernel skips it too. Apply the
  same rule per clip when an optional Inactive Frames input is connected. Keep
  the active slot (slot 0 in Rolling Queue) always visible.
- **Be careful with missing or single-frame ranges.** A host that does not
  report a range, or a still image, may report `[0, 0]`. Treat a one-frame
  range as unbounded unless the effect duration is longer than one frame; the
  longer duration is the Resolve Fusion case where `[0, 0]` is reported for a
  moving clip and local frame 0 is the real start. Without this guard a
  constant/short source loses slices over time and breaks time-invariance
  tests.
- **Test it in the fake host with an explicit clip range.** Set
  `setClipFrameRange("Source", 0.0, 47.0)` and check the fetch log at frame 0
  (only `0`), frame 1 (only `1` with Frame Step 2), and frame 2 (`2` and `0`),
  and compare frame 0 with a Slice Opacity 0 render (active slice only). Run
  the same checks through both CPU and CUDA paths. A real-host check for this
  clip-start fix was not run yet.

## Addendum: Optional Background input decides the output resolution

Lesson from adding a third input clip (`Background`) to Video Slicer, 2026-12-28.

- **Declaring the input.** Define the clip as optional RGBA with
  `setSupportsTiles(false)` and `setIsMask(false)` in `describeInContext()`.
  Only the clip named `Background` is the background; hosts hand optional
  clips over as unconnected until the user wires them.
- **Resolution from another clip.** To let one input's resolution decide the
  output resolution, declare `desc.setSupportsMultiResolution(true)` and
  return the Background clip's region of definition from
  `getRegionOfDefinition()` whenever it is connected. Without that clip, read
  the host's timeline resolution from `getProjectSize()`
  (`kOfxImageEffectPropProjectSize` on the effect instance) and return
  `[0, 0, w, h]`; fall back to the Source clip's RoD only when the host reports
  no valid size. Use the same bounds for the viewer overlay outline. A test
  host that honours multi-resolution sizes the output image to the render
  window (the RoD); a host that does not still gives the plug-in the fixed
  project frame size. In both cases do not assume `dst->getBounds()` equals the
  Source bounds: resample inputs to the destination bounds and compute layout
  from the destination frame.
- **Do not fetch an optional clip in the descriptor or before it is
  connected.** Check `isConnected()`; request the Background frame at the
  current render time from `getFramesNeeded()`. In `render()`, fetch it only
  when it is really needed (here: Background Alpha is 0). Cast failed fetches
  to a safe fallback (transparent background) instead of failing the render.
- **Premultiplied host images.** Host frames are premultiplied RGBA. If the
  renderer blends in straight alpha, divide RGB by alpha when loading a
  background texture and multiply the final output by alpha again. Test with
  alpha 1 and alpha 0 separately.
- **Test both render paths and both output sizes.** Add a small image (for
  example 320x180) as Background, check the RoD changes and the render
  follows the smaller frame, then render into a larger frame to exercise
  resampling on CPU and CUDA. Check alpha 1 still uses the solid Background
  Color and skips the Background fetch while the RoD still follows Background.
  A missing/refused Background frame must not fail the render.
- **Report project size in a fake host.** Set `kOfxImageEffectPropProjectSize`,
  `kOfxImageEffectPropProjectExtent`, `kOfxImageEffectPropProjectOffset` and
  `kOfxImageEffectPropProjectPixelAspectRatio` on every effect instance before
  `createInstance`, and let a test set a timeline resolution that differs from
  the Source frame (for example 1280x720 timeline with a 640x360 Source).
  Checks that the disconnected case returns the timeline RoD and frame size,
  that a connected Background still wins, and that disconnecting returns to
  the timeline resolution. Keeping the default project size equal to the image
  size avoids changing existing tests.
- **Real Resolve/Fusion check (Studio 21.2.2.9, 2026-12-28).** Measured with
  temporary logging in `getRegionOfDefinition()` and `render()`:
  - On the Edit page Resolve did not call `getRegionOfDefinition()` at all and
    rendered the effect with destination bounds equal to the timeline
    resolution (640x360 source, 1280x720 timeline -> render `dst 0,0,1280,720`).
    The Edit page output therefore always follows the timeline resolution.
  - On the Fusion page with a single-clip composition, Resolve reported
    `ProjectSize` and `ProjectExtent` both as the source clip size 640x360,
    even with the timeline at 1280x720 and even when the timeline resolution
    was set before importing the clip; the output clip RoD was also 640x360.
    The Fusion page opens a single-clip composition at the source resolution
    by design, and OFX gives the plug-in no timeline resolution there. Use a
    Fusion Clip/Fusion Composition (its project size is the timeline
    resolution) or connect a Background at the wanted size.
  - With Background connected, Fusion called `getRegionOfDefinition()`
    repeatedly and `clipGetRegionOfDefinition(Background)` returned the
    connected clip's size (320x180 from a Background generator, 1534x1184
    from a Resize node). Returning that rectangle made Fusion render the
    plug-in at `dst 0,0,320,180` or `dst 0,0,1534,1184`, but only with
    Fusion's generated **Use plugin RoD for output size** switch
    (`AllowResize`) set to 1; the switch defaults to 0 and is not a plug-in
    parameter. With it on, Background resolution works in Fusion; the final
    timeline render is still conformed to the timeline resolution by Resolve
    (Scale to Fit), so the Deliver PNG is 1280x720 even when the Fusion node
    outputs 1534x1184.
  - Do not assume `getProjectSize()` means timeline resolution in every
    Resolve page. It is the timeline resolution on Edit and in Fusion
    Clips/Compositions, but the source/comp resolution in a single-clip
    Fusion composition. State this in the README and test both project sizes
    in the fake host.

## Addendum: OpenFX viewer overlay interacts (`OverlayInteractV1`)

Lessons from adding mouse-drag rotation (Yaw, Pitch, Roll) to the Video Slicer
viewer in Resolve Studio 21.2.2.9 on Windows.

### Registration and drawing

- **Register the overlay only when the host supports it.** In the factory's
  `describe()`, call `desc.setOverlayInteractDescriptor(new ...)`; the C++
  Support library registers the interact only when the host reports
  `kOfxImageEffectPropSupportsOverlays`. The base class is
  `OFX::OverlayInteract`; the usual helper is
  `OFX::DefaultEffectOverlayDescriptor<Descriptor, Interact>`. Override
  `draw(const OFX::DrawArgs&)`, `penDown`, `penMotion` and `penUp` with
  `OFX::PenArgs`.
- **The host needs an explicit overlay mode.** In Resolve, select the clip
  with the plug-in and choose **View > Viewer Overlay > Open FX Overlay** (or
  the viewer mode menu below the viewer). A new project switched the mode off
  in our runs, and another overlay mode also replaces it. Do not assume that
  selecting the clip always shows the guide. The guide is drawn only in the
  viewer, never in the rendered output.
- **Use OpenGL and declare the dependency.** The Windows build used
  `find_package(OpenGL REQUIRED)` and linked `OpenGL::GL`; the artifact check
  must allow `OPENGL32.dll`. On Windows that is a system DLL, not a runtime
  redistributable. Save and restore OpenGL state (`glPushAttrib` /
  `glPopAttrib`), disable depth test, enable straight-alpha blending and draw
  in canonical image coordinates. Do not read back host framebuffers.
- **Get bounds from the source clip.** `getRegionOfDefinition(time)` gives the
  canonical image rectangle. Place the centre at the middle of those bounds,
  and size the roll ring as a fraction of the smaller dimension (0.34 in this
  project). Draw the ring, ticks and centre cross from those canonical values.

### Coordinates, pixel scale and directions

- **`kOfxInteractPropPixelScale` is canonical units per screen pixel, not
  pixels per canonical unit.** Divide canonical pen deltas by
  `pixelScale.x/y` to get screen pixels, and multiply screen-pixel constants
  (here: tick 6 px, centre cross half-size 8 px, ring hit margin 9 px) by the
  scale. Our first version multiplied the pen delta instead of dividing it and
  movement was badly over-sensitive. For hit tests and screen angles use a
  common pixel scale, for example the average of x and y. Verify the rate and
  hit margin against the actual viewer size, not just against a 1:1 image.
- **Canonical OFX coordinates have +Y up; screen pixels have +Y down.** This
  matters for every angle and direction sign. Our roll ring first measured
  `atan2(dy, dx)` in canonical coordinates and added the delta to Roll: a
  clockwise drag from the top tick to the right tick produced Roll -90.3 and
  turned the cube counterclockwise. Positive Roll in our camera rotates the
  image clockwise on screen, so the clockwise screen angle must be
  `atan2(-dy, dx)` (or the delta must be negated). Derive the sign from the
  camera basis and check it visually in the host.
- **Make direct manipulation follow the pointer.** For camera direction
  `(sin(yaw) cos(pitch), sin(pitch), cos(yaw) cos(pitch))`, the orbit gesture
  uses `yaw -= dxScreen * rate` and `pitch -= dyCanonical * rate`. Dragging
  right then decreases Yaw and dragging down increases Pitch, which moved the
  cube right and down with the pointer (0.25 degrees per screen pixel). The
  roll ring uses a clockwise angle delta added to Roll, so dragging clockwise
  turns the cube clockwise. The original roll bug changed the numbers at the
  expected magnitude but in the wrong direction; a numeric test alone missed
  it. Compare before/after frames or screenshots as well.
- **Keep angles inside the OFX range.** Wrap Yaw and Roll to -180..180 with a
  finite-value guard and clamp Pitch to -85..85. Guard non-finite values (the
  helpers in this project return 0) so NaN or infinite values never reach the
  host.

### Gesture state and parameter writes

- **Anchor every gesture at pen-down.** Store the starting pen position and
  starting Yaw/Pitch/Roll in `penDown`; in `penMotion`, compute from the anchor
  and the current pen position, never from accumulated deltas. Returning the
  pointer to the start then restores the starting values exactly. Write only
  the parameters that the active gesture changes: orbit writes Yaw and Pitch,
  the ring writes Roll only.
- **Decide the mode on pen-down.** Hit-test the roll ring first (with the
  9-screen-pixel margin); otherwise use orbit. Consume pen-down/motion/up only
  inside the source image bounds and return false outside, so the host can
  handle clicks elsewhere. In idle `penMotion`, update a hover highlight and
  return false; call `redrawOverlays()` after hover or drag state changes.
- **Use `setValue` (`paramSetValue`), not `setValueAtTime`, for interactive
  drags.** OFX documents `setValueAtTime` as keyframe insertion. In Resolve,
  using it from `penMotion` turned all three Inspector keyframe diamonds red
  and created keyframes at the playhead on a plain drag. Switching to
  `setValue` kept the diamonds grey, kept plain drags static and used the same
  current-value edit path as an Inspector slider. `paramSetValue` is allowed
  in interact actions; never write parameters in `render()`. Keyframed drags
  and undo were not exercised in the real host here.
- **The overlay guide is a viewer control, not an image overlay.** Do not draw
  it in the CPU or CUDA renderer. Keep the interaction math in the overlay
  class and reuse only the public parameter helpers on the effect.

### Real-host overlay testing

Unit and fake-host tests cannot exercise OpenGL drawing or Resolve's overlay
input routing. Test in a real host with a clip selected and OpenFX Overlay on:

1. Install the bundle, start Resolve with `VIDEOSLICER_PATH_LOG` pointing to a
temporary log, create a test project/timeline and apply the effect (the MCP
script below does this).
2. Select the clip with Video Slicer and enable **View > Viewer Overlay >
Open FX Overlay**. Check that the ring, ticks and centre cross appear and
scale correctly over the image.
3. Drag with known screen-pixel deltas, for example 100 px right and 40 px down.
Check Inspector values (Yaw 36.1 -> 11.1, Pitch 24.1 -> 34.1, Roll unchanged)
and the `OVERLAY penDown` / `OVERLAY penUp` path-log lines. Confirm the cube
moves in the drag direction on screen.
4. Drag the ring clockwise from the top tick to the right tick (90 degrees).
Check Roll 0 -> +90.3, Yaw/Pitch unchanged, and visually confirm the cube
turns clockwise. Confirm the keyframe diamonds stay grey after a plain drag.
5. Confirm the render path still uses CUDA in the path log, then close the
test project/instance.

Add a path-log line in `penDown`/`penUp` with mode, motion count and final
angles when the scripting API cannot read OFX parameters. Resolve 21.2 has no
generic GetParam/SetParam on an Edit-page OFX filter, so read values from
Inspector screenshots and check the plug-in's own log.

## Addendum: MCP and computer-use tools for automated app testing

This is what worked for driving Resolve Studio 21.2.2.9 on Windows during the
overlay test. The pattern is generic: use an app MCP for structured state, an
in-app test hook for internal state, and screen automation for UI-only work.

### Resolve MCP server

- The server is a device-scoped MCP server named `davinci-resolve` on the
  Windows host (`DESKTOP-0B7A1AU`; listed by `search_mcp_tools` as
  `device:<device-id>:davinci-resolve`). Tools seen: `get_resolve_status`,
  `launch_resolve`, `run_script`, `run_script_unsafe`, `get_scripting_api`,
  `search_scripting_api`, `get_scripting_docs` and `update_dctl`.
- `run_script` executes Python 3.14 with the Resolve scripting API and
  pre-injects `resolve` (the Resolve object) and `project` (the current
  project). Set `result` to return structured data; `print()` output is also
  captured. The sandbox blocks `os`, `sys`, `pathlib`, `shutil`, filesystem,
  network and process access. Use `run_script_unsafe` only when the script
  truly needs OS access; `run_script` was enough for all project/timeline setup
  here.
- `get_resolve_status`, `launch_resolve`, `get_scripting_api`,
  `search_scripting_api`, `get_scripting_docs` and `run_script_unsafe` are
  available but were not needed for this overlay run. Look up API names with
  `search_scripting_api` instead of guessing.

Minimal `run_script` setup that worked (absolute media path is required):

```python
mgr = resolve.GetProjectManager()
name = 'VideoSlicerOverlayTest'
p = mgr.LoadProject(name)
if p:
    mgr.CloseProject(p)
    mgr.DeleteProject(name)
p = mgr.CreateProject(name)
p.SetSettings({'timelineResolutionWidth': '640',
               'timelineResolutionHeight': '360'})
effects = resolve.GetEffectsList() or []
matches = [e for e in effects
           if e.get('category') == 'ofx' and e.get('name') == 'Video Slicer Cube']
pool = p.GetMediaPool()
imported = pool.ImportMedia([r'Z:\Tools-DEV\OFXVideoSlicer\build\resolve_test\source.mp4'])
tl = pool.CreateTimelineFromClips('overlay', [{'mediaPoolItem': imported[0]}])
item = tl.GetItemListInTrack('video', 1)[0]
effect = item.AddEffect('ofx', matches[0]['id'])
tl.SetCurrentTimecode('01:00:00:00')
result = {'effect': matches[0]['id'], 'added': bool(effect)}
```

- `GetEffectsList()` returns the host's own id (`Open FX/cblinde/Video
  Slicer Cube`), not the OFX identifier; pass that id to `AddEffect('ofx', id)`.
- Set the timeline resolution before importing the clip. `SetCurrentTimecode`
  is useful to recover after a stray UI click moved the playhead off the clip.
- The Resolve API cannot read or set parameters of an OFX filter applied
  directly on the Edit/Color page. Use the plug-in's `VIDEOSLICER_PATH_LOG`
  hook and Inspector screenshots for those. For a Fusion tool, the scripting
  route is `item.GetFusionCompByIndex(1)`, `comp.FindTool(...)`,
  `tool.GetInput(...)` and `tool.SetInput(...)`.
- **Quit and cleanup:** `resolve.Quit()` closed cleanly when called with the
  test project still open (about 5 s). After a script called `CloseProject`
  and `DeleteProject` first, `resolve.Quit()` left the process sitting on the
  "New Project" window; the instance we had launched was then stopped with
  `taskkill /IM Resolve.exe /T /F`. Only kill an instance you launched, never
  the user's open Resolve. Deleting a project also takes a moment to appear in
  the project manager; a stale test project left by a killed run can be closed
  and deleted at the start of the next run as in the script above.
- To launch Resolve with an environment variable for the plug-in test hook,
  start it from a background shell with `VIDEOSLICER_PATH_LOG=... ./Resolve.exe`
  in the Resolve folder. The background shell PID is not the `Resolve.exe` PID;
  find the real PID with `tasklist` or `computer_list_windows`. Wait about 25 s
  for a cold UI start, then run the MCP script. Resolve had two top-level
  windows: the project window (`DaVinci Resolve Studio - <project>`) and a
  second `Resolve` window at x=1920; use the project window id for screenshots.

### Computer-use tools and coordinate pitfalls

- Tools used: `computer_list_windows`, `computer_get_desktop_state`,
  `computer_get_window_state`, `computer_click`, `computer_drag` and
  `computer_run_steps` (plus `computer_get_window_state` UIA snapshots).
  Screenshots can be saved with `screenshot_out_file` and a fresh capture sets
  the coordinate basis for the next click/drag.
- **Window screenshots are often downscaled.** `computer_get_window_state`
  returned a 1456x783 view of a 1918x1030 native window by default. The click
  and drag tools use the latest returned screenshot as their coordinate basis.
  To avoid scaling mistakes, call `computer_get_window_state` with
  `include_accessibility_tree:false`, `max_image_dimension:0` and
  `screenshot_out_file`, then pass native window coordinates directly. Re-read
  a fresh native screenshot before every drag because another screenshot call
  changes the basis.
- **Desktop clicks need a fresh desktop capture.** `computer_get_desktop_state`
  set the basis to the 1920x1080 desktop screenshot (scale factor 1). Without
  that fresh capture a click at (637,390) was sent at screen (764,468) and
  landed on the timeline, moved the playhead and deselected the clip. After
  that, `timeline.SetCurrentTimecode('01:00:00:00')` via MCP restored the frame.
- **Desktop scope cannot be combined with `pid`/`window_id` in one
  `computer_run_steps` call.** Use separate desktop click calls, or use a UIA
  element token for in-window controls.
- **Open top menus with UIA, popup items with desktop clicks.**
  `computer_get_window_state` with `query:"View"` returned a `MenuItem "View"`
  token; `computer_click {element_token, action:"expand"}` opened the View
  menu. Popup menu items live in desktop popup windows, not in the main
  window's UIA tree. On this 1920x1080 layout the desktop coordinates were:
  View (445,18), Viewer Overlay (500,335), Open FX Overlay (780,432). Read the
  desktop screenshot to locate them; do not reuse these coordinates on another
  layout.
- **Treat `computer_click`/`computer_drag` success as unverified.** Their
  results say "effect not verified" or "unverifiable". Confirm each step with
  a fresh screenshot, Inspector value, path-log line or other independent
  observation. `computer_drag` posted drags with native window coordinates and
  `duration_ms`/`steps` work well for viewer gestures.
- **Do not automate the user's open app.** The user closed their Resolve
  project first; every UI test here ran on an instance launched for the test
  and was closed or killed afterwards.

### The general automated app-testing pattern

1. Use the app's MCP/API for deterministic setup and cleanup: project, media,
   timeline, effect, playhead time. This is more reliable than clicking menus.
2. Add an in-app test hook (here an opt-in environment-variable path log) for
   state the API cannot read, especially internal UI controls and OFX
   parameters. Log the gesture mode, start/end values and any click counts.
3. Use screenshot automation only for what the API cannot drive: enabling a
   viewer overlay mode, dragging in the viewer, confirming a guide is visible
   and checking the visual direction of rotation.
4. Verify with more than one source: Inspector values in a screenshot, path-log
   lines, before/after visual comparison and the normal render/path log. Tool
   success messages alone are not proof.
5. Clean up the app instance you started and keep the test project name
   deterministic so the next run can remove a stale copy.

## Addendum: Removing a cache, manual output size and a fused Grid kernel

Lessons from the v0.28 work on Video Slicer, including the deep review and
cleanup after the cache removal.

- **Define "remove caching" before editing.** Separate a cross-frame frame
  cache from per-render duplicate reuse and thread-local resample tables. Keep
  per-render reuse (same frame time inside one render); it is not state across
  frames. State the scope in the report so the owner can confirm it.
- **Cache removal checklist.** Delete the parameters from shared names, the
  parameter factory and every effect class; remove host overrides that existed
  only for cache invalidation (`changedClip`, `changedParam`) so empty hooks do
  not remain. Delete cache state, key logic and CUDA generational hooks; the
  CUDA renderer still fills every visible slot each render. Update benchmark
  flags, fake-host fetch counts, test counts, docs and performance sections.
  Re-run both CPU and CUDA suites because fetch expectations change.
- **Manual output resolution needs one shared helper.** For optional Output
  Width/Height overrides (0 = Automatic), use one helper for both effects'
  region of definition and overlay bounds: both 0 = automatic from connected
  Background, host project size or Source; both above 0 = exact size; one 0 =
  follow the automatic aspect ratio with rounded and clamped result. Document
  both sides correctly: a review caught swapped "with Output Width above 0"
  wording in one parameter table and a stale parameter count.
- **Fuse GPU passes only with conservative culling and targeted pixel tests.**
  Replacing per-border kernels with one fused pixel kernel must keep the same
  draw order. Build a shared candidate list per 16x16 tile with a conservative
  tile-to-rectangle distance plus a margin; validate border counts, slots and
  cell counts before launch. Add a CPU/CUDA pixel case that uses maximum border
  thickness, odd frame size, Keep Aspect Ratio, an inset window and padded row
  pitch so tile edges, 3x3 cell lookup and border candidate culling are
  exercised. Fused float math is not bit-identical to separate kernels; compare
  with stated tolerances and keep digest checks for unchanged paths.
- **Documentation audit checklist.** Compare README parameter tables with the
  actual parameter definitions (count and defaults), test counts with the
  current logs, and memory claims per effect and path (Cube CPU scratch, Grid
  CPU one texture per cell, CUDA one texture per slot). Remove descriptions of
  removed controls and benchmark flags, update stale test names and delete logs
  for removed features. Keep a historical benchmark baseline truthful: state
  which old features the measured build had and list what changed since.
- **Review cleanup.** Look for empty overrides left by removed features, stale
  indentation and unused includes. Run `git diff --check` before commit.
