# purzbeats/purzos-ofx — backlog row 125 review

Read-only review of <https://github.com/purzbeats/purzos-ofx> at commit
`a7adb40f5be5c5c26afdfed08de3b5ce6ec4990c` (2026-07-10). No build, test or
render was run: this is a source review. No code is copied into this project.

## Repository and licence

- **64 plugins** in one repository; each is a single `.cpp` sharing
  `common/purzfx.hpp` for the deterministic maths (`README.md:3-10`). The target
  list is 64 `add_ofx_plugin` calls (`CMakeLists.txt:81-168`), matching the 64
  effect `.cpp` files.
- **Plugin source is MIT** (`LICENSE:1-3`). The OpenFX SDK it builds against is
  **BSD-3-Clause**, cloned at build time and not redistributed in the source
  tree (`THIRD-PARTY.md:3-6`); binaries statically link the OpenFX Support
  library and ship its notice (`THIRD-PARTY.md:8-12`). The embedded 8x8 font is
  public domain (`THIRD-PARTY.md:49-52`; the notice is present).
- A binary release therefore carries a real third-party notice, not only the MIT
  text. This is a pattern to copy for any bundle that statically links Support.

## Architecture

- One effect per `.cpp`: an `OFX::ImageProcessor` subclass, an
  `OFX::ImageEffect` subclass and one `mDeclarePluginFactory`. `Bit Crush` is
  the compact example: processor `bitcrush/bitcrush.cpp:14-50`, effect
  `:52-101`, factory `:103-127`.
- The shared header holds only reusable maths and OFX boilerplate: clamp/lerp/
  smoothstep (`common/purzfx.hpp:28-39`), deterministic hash functions
  (`:41-64`), value noise (`:66-78`), colour conversions (`:80-115`), the
  normalized source sampler (`:118-150`) and `describeStd`/`defineStdClips`
  (`:152-178`).
- Registration is per module through `getPluginIDs`; `Bit Crush` registers
  `org.purzos.bitCrush` (`bitcrush/bitcrush.cpp:124-127`). The grouping is
  `purzOS` in the shared descriptor (`common/purzfx.hpp:154-155`).
- The trade-off is duplication around that helper. The bit-depth dispatch switch
  is repeated in every effect, e.g. `bitcrush/bitcrush.cpp:91-98`,
  `chromatic/chromatic.cpp:80-87`, `halation/halation.cpp:181-194`. That is one
  small block copied 64 times; it is a drift risk, not a correctness bug today.
- Every plugin is a separate `.ofx` module and statically links the same Support
  library (`CMakeLists.txt:25-31`, `:42-50`; `THIRD-PARTY.md:8-12`). The
  isolation is good for independent release, but it duplicates Support code
  across 64 binaries. Good for a suite this size only if binary size/compile time
  is acceptable; it is not measured here.

## Render and addressing

- `Src::init` caches the source bounds and dimensions
  (`common/purzfx.hpp:124-127`). `Src::at` clamps absolute coordinates and
  calls `getPixelAddress` for every sample (`:129-135`); `atWrap` wraps into the
  bounds (`:136-140`); `bilin` makes four `at` calls per output pixel
  (`:142-149`).
- The render loops are direct and easy to audit: destination row pointer once per
  row, then a per-pixel source read, e.g. `bitcrush/bitcrush.cpp:27-45`,
  `chromatic/chromatic.cpp:24-39`, `halation/halation.cpp:91-135`.
- Row orientation is handled where it matters: `Bit Crush` converts to top-down
  for a coordinate hash (`bitcrush/bitcrush.cpp:31`), `Video Feedback` does the
  same for its nearest-neighbour taps (`feedback/feedback.cpp:59`), while
  `Halation` says its symmetric blur needs no conversion
  (`halation/halation.cpp:9-11`).
- **Tiles are an explicit per-effect decision, with a reason.** Per-pixel effects
  enable tiles (`bitcrush/bitcrush.cpp:105`, `chromatic/chromatic.cpp:94`);
  whole-frame effects disable them and say why
  (`feedback/feedback.cpp:183`, `halation/halation.cpp:215`). This is the right
  shape and worth copying.
- **`renderScale` is used where a parameter is a pixel size.** Examples:
  `halation/halation.cpp:174` (blur radius), `scanlines/scanlines.cpp:83`
  (line height), `bloom/bloom.cpp:140` (blur radius), `dither/dither.cpp:171`
  (cell size). Effects whose parameter is normalized to the frame width instead
  derive it from the bounds: `twirl/twirl.cpp:71-77`, `fisheye/fisheye.cpp:71-77`,
  `chromaticaberration/chromaticaberration.cpp:71-77`. That distinction is also
  worth copying: scale pixel units; do not scale fractions.
- **No region-of-interest declaration.** `common/purzfx.hpp:153-178` is the
  shared descriptor and contains no `getRegionsOfInterest`/`getRegionOfDefinition`
  override; a repository-wide search returns none. Whole-frame effects rely on
  `setSupportsTiles(false)` instead of asking for the pixels they need. That is
  correct for a full-frame glow, but it means every whole-frame effect reads the
  full source and allocates full-frame buffers even when the output window is
  small.
- **The hot-path cost is per-sample addressing, not arithmetic.** `Src::at`
  clamps and calls `getPixelAddress` for every read (`common/purzfx.hpp:129-135`).
  `bilin` does that four times (`:142-149`), so `Twirl` pays four lookups per
  output pixel (`twirl/twirl.cpp:36`), and `Video Feedback` pays one per tap
  (`feedback/feedback.cpp:68-84`). The maths is cheap; the address calculation
  and bounds handling dominate the inner loop. This is the clearest CPU
  optimization idea in the repository.

## CPU/GPU strategy

- **CPU-only, deliberately.** The project is C++ only (`CMakeLists.txt:1-27`), and
  every effect derives from `OFX::ImageProcessor` and writes host pointers
  (`bitcrush/bitcrush.cpp:14-50`). A repository-wide search finds no CUDA,
  OpenCL or Metal source, no GPU clip property and no GPU render descriptor.
- There is no host-name sniffing and no GPU capability advertised, which keeps
  the host behaviour simple and portable. The cost is that 64 effects at 4K are
  CPU work; no throughput or proxy measurement is committed.
- `describeStd` sets `setSupportsMultiResolution(true)` (`common/purzfx.hpp:163`)
  and every effect gets the proxy scale, but only effects with a pixel-size
  parameter consume `renderScale` (for example `halation/halation.cpp:174`).
  Normalized effects are scale-invariant by construction
  (`twirl/twirl.cpp:71-77`), which is a good pattern.
- `setHostFrameThreading(false)` is set in the shared descriptor
  (`common/purzfx.hpp:162`), and **no effect declares
  `setRenderThreadSafety`**: a search across all `.cpp` files returns zero.
  The per-instance state is mostly local to a render, but there are mutable
  member buffers in e.g. `HalationProcessor` (`halation/halation.cpp:43-48`), so
  whether the host may call one instance concurrently is unproven. This is a
  measurement task, not a claim of a bug.

## Parameters and host handling

- Parameters are flat `Int`/`Double`/`Choice` descriptors with labels, ranges and
  defaults, e.g. `bitcrush/bitcrush.cpp:108-119` (six parameters) and
  `chromatic/chromatic.cpp:97-112` (five). A search finds no
  `defineGroup`/`setParent`; 64 effects show a flat list. That is acceptable
  for five parameters, weak for the analog/CRT effects with more.
- Animation is read at the render time with `getValueAtTime`, consistently:
  `bitcrush/bitcrush.cpp:74-79`, `feedback/feedback.cpp:133-139`,
  `halation/halation.cpp:168-172`. This is the correct pattern and avoids
  current-value reads.
- Temporal state is a deterministic function of the frame, not a random seed:
  `bitcrush/bitcrush.cpp:81-88` derives the held state from
  `floor(args.time)/hold + seed`; `feedback/feedback.cpp:141-142` adds
  `spin * args.time` to the angle. The README's deterministic claim
  (`README.md:12-14`) matches the code: no `rand()` appears in the sampler
  (`common/purzfx.hpp:32-64`).
- Host handling is capability-based only: `describeStd` adds Filter and General
  contexts and three bit depths (`common/purzfx.hpp:153-160`), the clips accept
  RGB/RGBA (`:169-177`), and no host name is inspected. Good.
- All 64 effects advertise multi-resolution and only RGB/RGBA; no alpha-only or
  single-channel path is declared (`common/purzfx.hpp:157-177`). That is a
  deliberate scope, but a host with a single-channel matte cannot use these.

## Tests

- **There are no tests.** `CMakeLists.txt:1-168` has no `enable_testing` or
  `add_test`, and a search for `ctest`, Catch2 or GoogleTest over the repository
  returns zero. There is no test source directory.
- The only automated workflow is a **tag/manual release build**
  (`.github/workflows/release.yml:11-15`). It clones OpenFX, configures and builds
  on three platforms (`.github/workflows/release.yml:41-53`), then stages and
  uploads a zip (`:57-77`). There is no test step between build and package.
- The README's "Tested in DaVinci Resolve and Natron" (`README.md:35`) is a
  claim without a committed harness, golden frame or log. The previews under
  `assets/` are screenshots, not regression fixtures (`README.md:42-52`).
- What is therefore untested: bit depth (8/16/float), RGB vs RGBA, alpha
  preservation, proxy/renderScale, tiled vs whole-frame, animated parameters,
  hash determinism across machines, negative controls, and 4K memory/time. The
  release build proves compilation on three platforms only, not pixels.
- This is the sharpest problem in the repository: 64 effects and one release
  workflow, but no test that can fail on a wrong pixel.

## Build/package

- CMake 3.16, C++17 (`CMakeLists.txt:1-9`); OpenFX is expected as a sibling
  `openfx/` directory (`CMakeLists.txt:19`) that the user must clone themselves
  (`.gitignore:1-4`). There is no `FetchContent`, version pin or hash; the build
  is not reproducible from the repository alone.
- One static Support library (`CMakeLists.txt:25-31`), then one module and one
  `.ofx.bundle` per effect (`:42-56`); the architecture directory is selected
  per OS (`:33-40`) and macOS gets an `Info.plist` (`:58-77`). The bundle layout
  is conventional and useful.
- `build.ps1` configures on first run and builds Release (`build.ps1:25-32`); its
  `-Install` switch appends the bundle directory to the user `OFX_PLUGIN_PATH`
  without overwriting existing entries (`:34-41`), matching the README's no-admin
  install route (`README.md:29-33`). Good pattern.
- The script is Windows-tuned: it probes specific CMake and Visual Studio paths
  (`build.ps1:14-22`), while the README claims Windows, macOS and Linux
  (`README.md:3-5`) and the release workflow drives CMake directly on all three
  (`release.yml:45-53`). The script is not the cross-platform entry point.
- The release job builds and zips the bundles with `README.md`, `LICENSE` and
  `THIRD-PARTY.md` (`release.yml:57-64`), then attaches them to the GitHub
  release (`:66-77`). There is no `install` target or artifact check.
- 64 statically linked Support copies are not measured for size or build time;
  `THIRD-PARTY.md:8-12` acknowledges the static link but the repository does not
  report a binary inventory.

## Patterns worth adopting

1. **One deterministic maths header, no `rand()`.** `common/purzfx.hpp:32-64`
   keeps hashes and noise in one place; `README.md:12-14` states the render-farm
   contract. This is directly applicable to any effect that needs noise.
2. **Tile support as an explicit per-effect decision with a comment.** Per-pixel
   effects enable tiles (`bitcrush/bitcrush.cpp:105`), whole-frame effects disable
   them (`feedback/feedback.cpp:183`, `halation/halation.cpp:215`). This is better
   than a blanket flag and is easy to review.
3. **Scale pixel-size parameters by `renderScale`, leave normalized parameters
   normalized.** `halation/halation.cpp:174` and `scanlines/scanlines.cpp:83`
   scale pixels; `twirl/twirl.cpp:71-77` derives its radius from the frame width.
   This is the right multi-resolution discipline.
4. **Read animated parameters at render time.** `getValueAtTime` is used
   consistently (`bitcrush/bitcrush.cpp:74-79`,
   `feedback/feedback.cpp:133-139`); no current-value shortcut.
5. **Install through `OFX_PLUGIN_PATH`, not Program Files.**
   `build.ps1:34-41` appends without admin; `README.md:29-33` documents it.
6. **Ship the third-party notice with the binary.** `THIRD-PARTY.md:1-12` and
   `release.yml:57-64` are a working example of satisfying the OpenFX BSD
   binary-redistribution clause.
7. **One CMake helper for one module.** `CMakeLists.txt:42-79` is a compact,
   readable way to build many independent effects, even if 64 is too many for this
   tree. The shape is worth copying for two or three effects.

## Patterns to reject

1. **No tests and no PR/push CI.** `CMakeLists.txt:1-168` has no test target;
   `.github/workflows/release.yml:11-15` runs only on tags/manual, and only
   builds (`:41-53`). A regression is found by a user, not by CI.
2. **Per-sample `getPixelAddress` and clamp in the hot loop.**
   `common/purzfx.hpp:129-149` does it for every read and four times for a
   bilinear read; `twirl/twirl.cpp:36` and `feedback/feedback.cpp:68-84` pay it
   per output pixel. Cache a row pointer per row instead.
3. **Full-frame allocations per render with no reuse.** `Halation` allocates
   mask/tmp/prefix buffers per render (`halation/halation.cpp:84-88`) and runs
   whole-frame (`:215`); `Video Feedback` disables tiles because its taps sample
   the whole frame (`feedback/feedback.cpp:183`). Fine for 1080p, expensive at
   4K; reuse per-instance buffers or declare a bounded RoI.
4. **No render-thread-safety declaration.** The shared descriptor sets
   `setHostFrameThreading(false)` (`common/purzfx.hpp:162`) but never sets
   `setRenderThreadSafety` (`:153-168`); mutable processor buffers exist
   (`halation/halation.cpp:43-48`). Do not copy until a concurrent-render test
   proves the instance safe.
5. **Manual unpinned OpenFX clone in the source tree.**
   `CMakeLists.txt:19` expects `openfx/` and `.gitignore:1-4` tells the user to
   clone it; there is no version pin. This is not reproducible. Pin a commit or
   use a fetched dependency.
6. **64 separate modules, each statically linking Support.**
   `CMakeLists.txt:25-31` and `:42-50` produce 64 binaries with duplicated
   Support code. Adopt the helper shape, not the 64-way static duplication.
7. **Flat parameter lists with no grouping.** `bitcrush/bitcrush.cpp:108-119` and
   `chromatic/chromatic.cpp:97-112` are small enough, but the CRT/analog effects
   with more parameters need groups; a search finds no `defineGroup`/`setParent`.
8. **Duplicated bit-depth dispatch in every effect.**
   `bitcrush/bitcrush.cpp:91-98`, `chromatic/chromatic.cpp:80-87` and
   `halation/halation.cpp:181-194` repeat the same switch. Factor it into the
   shared helper and test all three depths once.
9. **`<windows.h>` in the shared header just for `NOMINMAX`.**
   `common/purzfx.hpp:13-20` pulls in the Windows header; the CMake build
   already defines `NOMINMAX` (`CMakeLists.txt:29-30`, `:47-49`). This is an
   unnecessary platform dependency in a cross-platform header.
10. **A Windows-tuned build script presented as cross-platform.**
    `build.ps1:14-22` probes specific CMake/VS paths; the README claims Windows,
    macOS and Linux (`README.md:3-5`) and the release workflow bypasses the
    script (`release.yml:45-53`).
11. **A "tested in Resolve and Natron" claim without a test.** `README.md:35`
    has no harness or log behind it; do not copy the claim, copy the test.

## Concrete follow-ups

These are proposals for the main agent; none is applied here.

1. **125.1 — host-free golden suite for three effects.** Add a contract harness
   case for `Bit Crush`, `Halation` and `Video Feedback` at 8/16/float and
   RGB/RGBA, with a deterministic hash check and a frame comparison. This turns
   the strongest patterns into something that can fail. Cost: M.
2. **125.2 — row-pointer cache and benchmark.** Add a row accessor to `Src` or
   cache source/destination rows per row; replace `getPixelAddress` in `bilin`
   and the feedback taps; measure 1080p and 4K before/after. Cost: M.
3. **125.3 — concurrent render test and render-thread-safety declaration.**
   Run two renders on one instance with and without the declaration; assert pixel
   identity; only then add `setRenderThreadSafety`. Cost: S.
4. **125.4 — reuse or bound the full-frame buffers.** Reuse Halation's mask/tmp
   buffers per instance or declare the RoI it actually needs; measure peak memory
   at 4K. Cost: M.
5. **125.5 — pin OpenFX and build/test on PR.** Replace the manual clone with a
   pinned commit and add a build step on `push`/`pull_request`, then at least one
   contract run. Cost: S/M.
6. **125.6 — factor the bit-depth dispatch and parameter groups.** Move the
   repeated switch into the shared header; add groups for the effects with more
   than six parameters. Cost: S.

The highest-value two are **125.1** and **125.2**: the repository's strongest
idea is its deterministic shared maths, and its weakest point is that no test can
prove it; the hottest inner loop is also the easiest optimization to measure.
