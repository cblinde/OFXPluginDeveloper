# External feedback, 2026-12-28: what was checked here, and what it changed

One review arrived: [`SKILL_FEEDBACK.md`](SKILL_FEEDBACK.md), from an OpenFX
temporal filter built with this skill on DaVinci Resolve Studio 21.2.2.9
(Windows 11, RTX 3060, 2026-12-27/28). It is kept verbatim. Everything below
about **this** tree was checked here before it was written; the review's host
observations are external evidence and keep the grade **[B]**.

## 1. Confirmed, and written down in this pass

| Subject | What this tree had before | Where it is now |
|---|---|---|
| Premultiplied output for Resolve/Fusion | the premultiplication rules said what to read, not what a filter with alpha below 1 must declare or write | [`colour-and-alpha.md`](../../references/colour-and-alpha.md) §1: write premultiplied RGBA and declare `setOutputPremultiplication(OFX::eImagePreMultiplied)`; multiply RGB by the final alpha at the end of every renderer; expect premultiplied values in tests; the opacity-slider symptom |
| Parameter writes in `render()` | one line in [`ofx-lifecycle-and-threads.md`](../../references/ofx-lifecycle-and-threads.md) §2 about no param writes on another render thread, and one pattern line in [`debugging-and-symptoms.md`](../../references/debugging-and-symptoms.md) §9 | [`ofx-lifecycle-and-threads.md`](../../references/ofx-lifecycle-and-threads.md) §2: never write any parameter from `render()`, a read-only label included; the allowed callbacks; the Resolve Fusion smart-cache correlation; [`host-resolve.md`](../../references/host-resolve.md) §2.12 diagnostic recipe; [`debugging-and-symptoms.md`](../../references/debugging-and-symptoms.md) §9 rule; [`checklists.md`](../../references/checklists.md) §3 A8 |
| Temporal frames from the current frame and range normalisation | [`temporal-effects.md`](../../references/temporal-effects.md) §2 said a range must start at the current frame, nothing about merging `args.time` with sample times or abnormal clip ranges | [`temporal-effects.md`](../../references/temporal-effects.md) §2: always include `args.time`, sort and deduplicate and merge consecutive frames; reject non-finite/huge ranges, handle `[0, 0]` and fractional bounds with `ceil(min)`/`floor(max)`; an optional length parameter for a Fusion MediaIn source range; §6: skip slices before the clip's first frame instead of clamping them; §9 records that the fake host has no clip-range setter yet; §10 items 10-11 |
| Cross-frame caches in a host | [`performance-model.md`](../../references/performance-model.md) §2.8 owned cache keys for derived products and the four-render check, with no host-specific facts | [`performance-model.md`](../../references/performance-model.md) §2.8: never key on `OfxImagePropUniqueIdentifier`, Fusion sends no upstream change events, start without a cross-frame cache or keep it off by default behind one interface, per-render duplicate reuse is separate, complete key, safe invalidation, fetch-count tests |
| Resolve page project size and output resolution | [`host-resolve.md`](../../references/host-resolve.md) §2.1 said never assume the page; nothing on `getProjectSize()` differing between Edit and Fusion pages or the `AllowResize` switch | [`host-resolve.md`](../../references/host-resolve.md) §2.1: Edit renders destination bounds at the timeline resolution; a single-clip Fusion composition reports the source size as project size; a connected clip's RoD is honoured only with **Use plugin RoD for output size** on; resample to destination bounds |
| Host-scan proof without a script | [`resolve-automation.md`](../../references/resolve-automation.md) §14.5 and [`host-resolve.md`](../../references/host-resolve.md) §2.5 had the log line and the cache paths | [`resolve-automation.md`](../../references/resolve-automation.md) §14.5 and [`host-resolve.md`](../../references/host-resolve.md) §2.5: `OFXPluginCacheV2.xml` lists the binary with `status="0"` and the plug-in id, and `davinci_resolve.log` carries `OpenFX | INFO | ... | OFX: loading <plugin-id>` |
| Start mode on Windows, teardown, video clips, ExportFrame cache | [`tests/resolve/README.md`](../../tests/resolve/README.md) documented `--gui` and that `-nogui` timed out, but the opening path still led with `-nogui`; teardown and `ExportFrame` cache notes were missing | [`resolve-automation.md`](../../references/resolve-automation.md) top and [`tests/resolve/README.md`](../../tests/resolve/README.md) "Start mode on Windows": prefer the UI start, read the host log; §14.8: close and delete the project before quitting, a killed run leaves the project folder; §14.6: any video clip works, `MarkIn`/`MarkOut` are timeline frame numbers; §15.6: repeated exports can come from the timeline cache, change another input to force a render, `maxDimension` was exercised |
| Viewer overlays (`OverlayInteractV1`) | no coverage: the only overlays in the tree were drawn into the frame | new [`viewer-overlays.md`](../../references/viewer-overlays.md): registration and `kOfxImageEffectPropSupportsOverlays`, Resolve's Open FX Overlay mode, OpenGL and `OPENGL32.dll`, `kOfxInteractPropPixelScale` units, the +Y-up canonical against +Y-down screen sign, anchoring a gesture at pen-down, `setValue` instead of `setValueAtTime`, hit testing, and the real-host test steps |
| Computer-use UI automation | [`resolve-automation.md`](../../references/resolve-automation.md) §17 had the MCP Fusion recipe, no computer-use pitfalls | [`resolve-automation.md`](../../references/resolve-automation.md) §17.6: downscaled window screenshots, fresh desktop captures, UIA for top menus and desktop clicks for popups, click/drag results need independent confirmation, never automate the user's open app |
| Static MSVC runtime and redistributable imports | the allowlist meant nothing was said in the docs | [`packaging-standards.md`](../../references/packaging-standards.md) §1 and [`testkit/README.md`](../../testkit/README.md) §1: `MSVCP140*`/`VCRUNTIME140*`/`ucrtbase` imports mean the user needs the Visual C++ Redistributable; `CMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded$<$<CONFIG:Debug>:Debug>` gives a module importing only `KERNEL32.dll` |
| Attribution of copied test helpers | [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md) covered fetched dependencies, not files copied out | [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md): the test helpers are this repository's BSD-3-Clause code with an SPDX line; a copy keeps the notice in the project's third-party notices |
| Contract harness arguments | [`testkit/README.md`](../../testkit/README.md) showed a full context name in an example and described skipped blocks, with no warning about short names or the bare skip count | [`testkit/README.md`](../../testkit/README.md): `--context` takes the full OFX name, and the skipped names are printed beside a skip count |

## 2. Already covered by this tree, so no document change

- **The Fusion scripting route.** [`resolve-automation.md`](../../references/resolve-automation.md) §17 (2026-12-20) and §15.5 already give `item.GetFusionCompByIndex(1)`, `comp.FindTool(...)`, `tool.GetInput(...)` and `tool.SetInput(...)`, and say the Edit/Color-page `Effect` has no generic parameter getter or setter.
- **The generic contract test does not grade `getFramesNeeded` ranges or
  temporal fetches.** [`temporal-effects.md`](../../references/temporal-effects.md) §9 says this, and the review's request for fake-host controls is backlog row 158 rather than a change here.
- **`--set` and `FakeHost::pressParam`.** The fake host already sends
  `kOfxActionInstanceChanged` through `pressParam` ([`testkit/README.md`](../../testkit/README.md)).
- **The harmless `vswhere` warning.** [`build-contract-test.bat`](../../testkit/build-contract-test.bat) in this tree has no such message: the `vswhere` block runs only when the file exists and sets `VSINSTALL` silently, so there is nothing to silence here.
- **Caching, CUDA argument validation and CPU threading advice.** The general
  rules were already in [`performance-model.md`](../../references/performance-model.md), [`cuda-streams-and-memory.md`](../../references/cuda-streams-and-memory.md) and [`hardening-and-crash-safety.md`](../../references/hardening-and-crash-safety.md); the host-specific cache rules are the new part, written into §2.8. The detailed GPU-argument and staging-event review points were not turned into new sections in this pass.
- **"Remove caching" and documentation-audit checklists.** These are process
  reminders from that project; no owning document asked for them here.

## 3. New backlog rows from this review

| Row | Subject | Owner |
|---|---|---|
| 156 | A small reusable `render_one.py` render script and a `finish()` teardown helper | [`tests/resolve/README.md`](../../tests/resolve/README.md) |
| 157 | Default the UI start on Windows, default `connect()` to Resolve's log path, fail fast on the handshake failure line | [`tests/resolve/README.md`](../../tests/resolve/README.md), [`resolve-automation.md`](../../references/resolve-automation.md) §14 |
| 158 | Fake-host temporal/clip-range/cache controls: refuse older frames, clip frame range, project size, fetch log, `getFramesNeeded` checks | [`testkit/README.md`](../../testkit/README.md), [`temporal-effects.md`](../../references/temporal-effects.md) §9 |
| 159 | Contract harness short context names and a hint beside the skip count | [`testkit/README.md`](../../testkit/README.md) |
| 160 | Optional `--no-runtime-dlls` artifact check | [`cmake-and-linking.md`](../../references/cmake-and-linking.md), [`testkit/README.md`](../../testkit/README.md) |

## 4. What ran, and what did not

Run on 2026-12-28, this machine:

| Check | Command | Result |
|---|---|---|
| Documentation gate | `python tools/check-docs.py` | run before commit; the result is in the commit message **[V]** |
| Documentation anchors | `python tools/check-anchors.py` | all resolve **[V]** |
| Split registry | `python tools/check-splits.py` | every moved line in one place **[V]** |

Not run: any host session, any build, any template ladder. Every host statement
from the review is the other project's measurement and stays **[B]**; the only
new tree facts are the documents and the ledger/backlog updates.
