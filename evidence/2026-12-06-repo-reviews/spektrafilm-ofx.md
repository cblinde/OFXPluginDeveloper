# spektrafilm-ofx — read-only review

Reviewed `https://github.com/chaert-s/spektrafilm-ofx` at commit
`86476afc5b077de77e2278e3658d1ba9309892a1` (2026-07-06, “simplify readme”),
shallow-cloned to `.validation/repos/spektrafilm-ofx`. This is engineering
evidence only: no code was copied, built, or run, and no host was involved.

## Repository and licence

The source is **GPL-3.0** (`LICENSE.txt:1`). The root also carries a separate
official-binary notice: official binaries are distributed under that notice,
while the source stays GPL-3.0 (`Legal/SPEKTRAFILM_OFX_LICENSE.txt:6-14`).
Exported LUTs are the sharp exception — they “may not be sold, resold,
sublicensed, repackaged for sale” or distributed as standalone/paid LUT or
preset products (`Legal/SPEKTRAFILM_OFX_LICENSE.txt:30-35`).

**Decision:** this repository cannot contribute code to this BSD-3-Clause tree.
It can inform a clean-room design review, but no source, shader or data file may
be vendored, and no LUT-export behaviour should be copied without a licensing
decision. That is a blocker for adoption, not for reading.

## Architecture

This is a native OFX plug-in, not an OFX Support-library plug-in: it fetches the
raw C suites itself (`src/SpektraFilmPlugin.cpp:5191-5200`) and dispatches every
action by string comparison (`:5205-5245`). The module exposes one plug-in and
one Filter context (`:5169-5188`), with one source clip and one RGBA output clip
(`:4870-4877`). It defines three flavours in one build — `spektrafilm_flow`,
`spektrafilm`, and `spektrafilm_dev` (`CMakeLists.txt:838-840`).

The implementation is monolithic. `src/SpektraFilmPlugin.cpp` is 5,280 lines,
the Vulkan renderer is 7,859 lines, and the Metal renderer is 6,479 lines. That
single file mixes parameter declaration, presets, clipboard I/O, LUT export,
host lifecycle, image views and render dispatch (`src/SpektraFilmPlugin.cpp:143`,
`:2021-2251`, `:3201-3960`, `:4763-4870`). The strong part is the backend
seam: `Renderer` is a small abstract interface (`src/SpektraRenderer.h:107-123`),
and each platform returns one through `createNativeRenderer()`
(`src/SpektraVulkanRenderer.cpp:7855`, `src/SpektraMetalRenderer.mm:3849`).

## Colour/spectral pipeline

The colour work is genuinely a film simulation, not a generic grade. The
parameter model has process mode, 25 input colour spaces, film stock, paper,
printer density, HDR/SDR output roles, DIR couplers, halation, diffusion,
grain and scanner stages (`src/SpektraParameters.h:7-94`,
`src/SpektraFilmPlugin.cpp:4930-5020`). The render diagnostics name the
paths `halationPath`, `cameraDiffusionPath`, `printDiffusionPath`, `dirPath`,
`productionGrainPath`, `grainSynthesisPath`, `finalPostProcessPath`,
`scannerTextureIntermediates`, and `halationGroupedTail`
(`src/SpektraRenderer.h:76-84`), so the shader sequence is not a single
gain kernel.

The build generates the large tables rather than committing them: profile
curves, profile counts, the Hanatos spectral LUT and output gamut compression
are produced by `tools/generate_profile_curves.py` from `Resources/data`
(`CMakeLists.txt:149-207`), with a separate parity generation against archived
profiles (`CMakeLists.txt:210-228`). The Vulkan stage copies ten compiled
compute shaders into the harness/bundle (`CMakeLists.txt:1031-1068`): copy,
format convert, film exposure, curve develop, print/scan, halation, diffusion,
DIR, scanner post and grain.

The tests do catch one real colour hazard: the SDR encode must use the analytic
sRGB, gamma and ProPhoto branches rather than sampling a uniform encode LUT,
because the LUT derivative breaks near zero (`tests/test_sdr_transfer_encode.py:114-127`,
`:137-159`). That is a useful regression idea even though the test only reads
source text.

## Render and addressing

`render()` reads the host’s render window from
`kOfxImageEffectPropRenderWindow` (`src/SpektraFilmPlugin.cpp:4813-4818`), but
`fetchImageView()` reads `kOfxImagePropBounds`, pixel depth, components,
`kOfxImagePropRowBytes` and `kOfxImagePropData` (`:941-945`). It accepts only
four-component images with a known half/float depth; otherwise it returns
`kOfxStatErrFormat` (`:947-956`). `describe()` declares only half and float
(`:5177-5178`), only RGBA on both clips (`:4873`, `:4876`), no multiple clip
depths (`:5181`) and no host tiling (`:5182`).

The `getRegionOfInterest` implementation is the strongest addressing pattern
here: it maps the host ROI through the enlarger transform, expands by the
estimated source radius, clamps the result to the source region of definition,
and publishes it on `OfxImageClipPropRoI_Source`
(`src/SpektraFilmPlugin.cpp:4773-4804`). That is the right shape for any
spatial effect whose kernel reads outside the output window.

There is no host-GPU buffer handover on the Vulkan path. The renderer stages the
source into a Vulkan buffer and copies it back (`src/SpektraVulkanRenderer.cpp:3787-3845`,
`:4568-4724`), and in tiled mode it uploads the full frame before tiling
(`:7557-7569`). That is safe but is not zero-copy, and the diagnostics expose
the upload and copy cost (`:4568`, `:4724`).

## CPU/GPU strategy

Windows and Linux are **Vulkan-only**: CMake selects `SPEKTRAFILM_USE_VULKAN`
and the only factory returns `VulkanRenderer`
(`CMakeLists.txt:14-27`, `src/SpektraVulkanRenderer.cpp:7855`). If Vulkan is
unavailable, `VulkanRenderer::render()` publishes “Vulkan is not available on
this system.”, records the error and returns false (`:7801-7810`); the plug-in
`render()` turns that into `kOfxStatFailed` (`src/SpektraFilmPlugin.cpp:4851-4855`).
There is no CPU renderer on Windows or Linux — the CPU loop is not a fallback
here.

macOS is Metal-only via `createNativeRenderer()`
(`src/SpektraMetalRenderer.mm:3849`); `MetalRenderer::render()` returns false
when Metal is unavailable (`:3860-3866`). The Metal host-buffer entry point
wraps the host’s `MTLBuffer` objects and then calls the normal render path
(`:6394-6476`). The plug-in’s `probeMetalGpuBufferRender()` is the only host
GPU-buffer path, and it is gated to Apple builds
(`src/SpektraFilmPlugin.cpp:1009-1120`, `:4820-4827`). On failure it reports
`kOfxStatGPURenderFailed`, which lets the host decide whether to re-render;
the plug-in itself does not have a CPU fallback.

The renderer is per-instance cached (`src/SpektraFilmPlugin.cpp:873-892`) and
the whole render is behind `rendererMutex` (`:4846`). That makes one render per
instance, and `RendererDiagnostics::renderSerialized` records it
(`src/SpektraRenderer.h:75`; `src/SpektraVulkanRenderer.cpp:7435`). However,
`describe()` never declares `kOfxImageEffectPropRenderThreadSafety`
(`src/SpektraFilmPlugin.cpp:5169-5188`), so a host relying on the OFX default
does not get an instance-safe promise, and the mutex is not tested under two
concurrent renders.

The Vulkan backend is shared across renderer instances and is reference-counted
(`src/SpektraVulkanRenderer.cpp:1980-1995`); on a device-loss error the
renderer rebuilds the shared backend for the next render rather than requiring a
host restart (`:7837-7844`). That is a good resilience pattern, but no test in
this repository drives a real device loss.

## Parameters and host handling

The plug-in defines thirteen parameter groups and hundreds of parameters in one
`describeInContext` (`src/SpektraFilmPlugin.cpp:4870-5020`), caches each handle
at instance creation (`:3896-3960`), and changes parameter visibility and
enablement in response to other parameters (`:1197-1388`). It reads animated
values with `paramGetValueAtTime` throughout the render-parameter reader
(`:1625-1780`), so animation is structurally supported.

That is also the maintenance bill: presets, defaults snapshots, clipboard text
and LUT export all live in the same file (`:2021-2251`, `:3201-3599`,
`:3808-3890`), and the parameter metadata table is hand-written
(`:143-640`). A host author reading only `describe()` sees a very large
parameter page; a reviewer has to read 5,280 lines to know what a parameter
does.

## Tests

There is one automated test file, `tests/test_sdr_transfer_encode.py`, and it is
a source-text test: it asserts tokens in `tools/generate_profile_curves.py`
(`tests/test_sdr_transfer_encode.py:90-110`), asserts branch ordering in the
Metal shader (`:114-127`) and the Vulkan shaders (`:137-159`), and asserts that
the Vulkan renderer appends transfer parameters to the encode buffer
(`:162-170`). It does not render an image, create an OFX instance, or compare a
GPU frame with any reference.

There is no CTest registration: the CMake file adds harness executables
(`CMakeLists.txt:859`, `:866`, `:873`) but no `enable_testing()` or `add_test()`;
a grep for both returns no match. The Windows build script only builds and
optionally launches harnesses (`build_windows.ps1:1-20`, `:50-80`), and the PnP
documents describe a manual parity/performance harness, not a test gate
(`PnP/Parity/README.md:1-3`).

**Sharpest test gap:** there is no fake OFX host, no lifecycle test, no
render-window/RoI test, no device-loss test, and no Vulkan-vs-CPU parity run.
The one test proves source text, not that the plug-in renders. That is the
opposite of this repository’s contract harness, and it is why the repo can look
well-tested in a README while the actual render path is unexercised.

## Build/package

The build is not standalone: the README says to put the project under Andrea’s
spektrafilm repository at `OFX/SpektraFilm` (`README.md:48-49`). CMake’s default
OFX root is `${CMAKE_CURRENT_SOURCE_DIR}/third_party/openfx`
(`CMakeLists.txt:140`), and the clone has no `third_party/` directory, so a fresh
standalone clone must set `OFX_HEADER_DIR` or `SPEKTRAFILM_OFX_ROOT` before it
can configure. On Windows/Linux, `find_package(Vulkan)` is required
(`CMakeLists.txt:137`), and configure also requires `numpy`, `scipy` and
`colour-science` (`:88-99`).

The three plugin flavours are built from one target function
(`CMakeLists.txt:838-840`); the public ZIP packager copies only
`spektrafilm` and `spektrafilm_flow` and explicitly refuses `spektrafilm_dev`
in the public release (`tools/package_windows_release.ps1:132-142`). The Windows
installer elevates itself and copies both public bundles into
`CommonProgramFiles\OFX\Plugins` (`tools/windows_install/install.bat:13-18`,
`:49-66`), removing old bundles first. That is a normal desktop installer, but
it means release installation cannot be exercised in a non-elevated CI process.

## Patterns worth adopting

1. **Generated tables with a separate parity build.** The profile curves,
   spectral LUT and gamut compression are build outputs from checked-in data,
   not opaque committed blobs (`CMakeLists.txt:181-207`), and the parity build
   regenerates them from archived profiles (`:210-228`). This is the pattern
   worth copying for any future curve or LUT data: one generator, two data sets,
   deterministic build output.
2. **Small renderer interface, platform factories.** `Renderer` is only
   `isAvailable`, `lastError`, `lastDiagnostics`, `releaseTransientResources`
   and `render` (`src/SpektraRenderer.h:107-123`), with one factory per platform
   (`src/SpektraVulkanRenderer.cpp:7855`, `src/SpektraMetalRenderer.mm:3849`).
   That is a better seam than five unrelated template renderers.
3. **Rich diagnostics.** The renderer records per-pass and per-tile timings,
   upload/copy bytes, scratch/static allocations, transient budget, backend
   generation, no-copy flags and the selected paths
   (`src/SpektraRenderer.h:12-105`), and the Vulkan path fills them
   (`src/SpektraVulkanRenderer.cpp:4568-4724`, `:7435-7436`). This tree’s
   `MCOFX_PATH_LOG` only records the path and window; a pass/timing record is
   the next useful step.
4. **RoI expansion and clamping.** `getRegionOfInterest` maps the enlarger
   transform, adds the estimated kernel radius, clamps to the source RoD and
   publishes the source RoI (`src/SpektraFilmPlugin.cpp:4773-4804`). That is
   directly reusable as a design pattern for any spatial kernel.
5. **Backend-loss recovery.** The Vulkan renderer identifies a device-loss
   error, marks the backend lost and recreates the shared backend for the next
   render (`src/SpektraVulkanRenderer.cpp:7837-7844`). Our CUDA templates have
   no equivalent recovery path; this is worth a test before any copy.
6. **Host-buffer path where the host offers it.** On macOS, the plug-in wraps
   host `MTLBuffer`s and renders into them (`src/SpektraFilmPlugin.cpp:1009-1120`;
   `src/SpektraMetalRenderer.mm:6394-6476`). The Windows/Linux Vulkan path
   cannot do this because OFX has no Vulkan host-buffer property, so it stages
   instead (`src/SpektraVulkanRenderer.cpp:3787-3845`). Adopt the host-buffer
   pattern only where the API exposes it.

## Patterns to reject

1. **GPL-3.0 source and restrictive LUT terms.** No code, shader or data can
   be copied into this BSD-3-Clause tree (`LICENSE.txt:1`;
   `Legal/SPEKTRAFILM_OFX_LICENSE.txt:10-14`, `:30-35`). A clean-room design
   review is the most this repository permits.
2. **One 5,280-line host file and a 7,859-line renderer.** Parameter schema,
   preset handling, clipboard, LUT export, lifecycle and render dispatch in one
   file (`src/SpektraFilmPlugin.cpp:143-3960`) is a maintenance and review
   burden this tree should not copy. The separate `Renderer` seam is the part
   worth keeping; the file layout is not.
3. **Hidden environment switches.** `SPEKTRAFILM_VULKAN_COPY_PASS`
   (`src/SpektraVulkanRenderer.cpp:7814`), `SPEKTRAFILM_VULKAN_DEVICE_INDEX`
   (`:1609`) and similar flags change the rendered path without a host-visible
   parameter or a report line. Development switches are fine when the path log
   names them; they are not fine as undocumented production behaviour.
4. **A narrow clip contract sold as general.** The plug-in accepts only RGBA
   half/float (`src/SpektraFilmPlugin.cpp:5177-5182`, `:956`), has no multiple
   clip depths, and declares no host tiling. Any future “works in Resolve/Nuke”
   claim has to repeat those limits, not just the effect name.
5. **No declared render-thread safety.** The render is behind a per-instance
   mutex (`src/SpektraFilmPlugin.cpp:4846`) yet `describe()` sets no
   `kOfxImageEffectPropRenderThreadSafety` (`:5169-5188`). That may be safe, but
   it is an untested contract; do not copy the mutex without a two-instance test.
6. **No automated render test.** One source-text pytest file
   (`tests/test_sdr_transfer_encode.py:162-170`), no CTest, no fake host and no
   GPU parity run. This is the largest confidence gap in the repository.
7. **Internal tiling presented as host tiling.** The `gpuRenderTiling` parameter
   selects `LegacyFullFrame` or `Tiled` (`src/SpektraParameters.h:73-76`;
   `src/SpektraFilmPlugin.cpp:1778`), but `describe()` sets
   `kOfxImageEffectPropSupportsTiles = 0` (`:5182`). It is an internal tile
   strategy, not a host tiling capability.

## Concrete follow-ups

- **P1 — Add a render diagnostics record to this tree.** Start with pass count,
  source/output copy milliseconds, upload bytes, tile count and tile overlap,
  appended where `MCOFX_PATH_LOG` currently writes the path. The Vulkan
  renderer’s `RendererDiagnostics` is the reference shape
  (`src/SpektraRenderer.h:42-105`; `src/SpektraVulkanRenderer.cpp:4568-4724`).
- **P1 — Add a host-free RoI test.** Model the enlarger mapping, expansion and
  clamp at `src/SpektraFilmPlugin.cpp:4773-4804`, then assert that an output
  window larger than the source is clipped and that a shifted ROI never reads
  outside the source RoD. This needs no GPU.
- **P2 — Add a generated-data check.** If this tree grows any curve or LUT
  table, use the build-time generator plus parity-input split from
  `CMakeLists.txt:181-228`, with a `--check` mode so a generated table cannot
  drift from its inputs.
- **P2 — Add a no-device failure test.** Exercise `VulkanRenderer::render`
  when Vulkan is unavailable and require a clear failure, not a black frame
  (`src/SpektraVulkanRenderer.cpp:7801-7810`). The current code has the error
  path; the repository has no test for it.
- **P2 — Decide render-thread safety explicitly.** Either keep the per-instance
  mutex and do not advertise instance-safe renders, or test two concurrent
  instances and then set `kOfxImageEffectPropRenderThreadSafety`. Do not copy
  the mutex without that decision (`src/SpektraFilmPlugin.cpp:4846`,
  `:5169-5188`).
- **P3 — Consider a small renderer interface for this tree.** The `Renderer`
  seam (`src/SpektraRenderer.h:107-123`) is the right direction, but adopting
  it across the CUDA, OpenCL and Vulkan templates is a larger refactor and
  should wait until a parity harness exists.
