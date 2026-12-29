# The generation workflow: phases 0-8

Moved here from `../SKILL.md` §3 on 2026-12-10, sentences unchanged: this file
owns the phase-by-phase workflow, and `../SKILL.md` §3 is now a link to it. The
numbering restarts at 1 here, so a `§` reference to this file means a section of
this file; inside `../SKILL.md` the same subject is §3.

## 1. Generation workflow

Each phase ends in a buildable state.

### Phase 0 — Decide the contract

Write down, before code:

- Plugin identifier: reverse-DNS plus name (`com.company.effectname`).
- Context: `filter` (`eContextFilter`) and/or `general`. A plug-in that invents
  the frame is `generator` (`eContextGenerator`): it declares the source clip
  optional, answers `getRegionOfDefinition` from `getProjectSize()` and returns
  `false` from every `isIdentity` (`generators.md` §1-§3).
- Pixel formats: start with `eBitDepthFloat` + `ePixelComponentRGBA`.
- Spatial: does output(x,y) depend only on input(x,y)? This decides
  `kOfxImageEffectPropNoSpatialAwareness`
  (`roi-tiling-and-render-hints.md` §2).
- Temporal: needs frames other than `time`?
- `isIdentity`: expressible? It is the cheapest optimisation you have.
- Declarations from OFX 1.5.1 that apply: CPU fallback
  (`kOfxImageEffectPropCPURenderSupported`), thumbnail behaviour
  (`kOfxImageEffectPropThumbnailRender`), colour management
  (`kOfxImageEffectPropColourManagementStyle`,
  `colour-and-alpha.md`).

If the effect needs neighbouring pixels, read
`roi-tiling-and-render-hints.md` §2 before writing the kernel: the
answer changes the architecture, not just the code.

### Phase 1 — Scaffold

Ask the machine before choosing, not after the build fails:

```bash
python3 tools/probe-env.py          # what it has; --json for the contract
```

It reports the compilers, every CUDA toolkit that actually has an `nvcc`, the
device, whether Resolve is installed and (with `--connect`) whether that Resolve
is Studio, plus the ONNX Runtime tree - and then names, per repository suite,
whether this machine can run it and which capability is missing. A template whose
capability is absent is not a template to start from; the table below is what the
probe is choosing between.

| Effect | Start from | Why that one |
| --- | --- | --- |
| CPU-only pixel maths | `templates/minimal-ofx/` | smallest host-loadable module; no CUDA, no model |
| A generator, with no source clip to copy | `templates/minimal-generator-ofx/` | generator context, optional source clip, RoD from the project, top-down row mapping with a golden that fails on a flip, and a canvas-size parameter pair |
| A whole-pixel shift or clamped coordinate map (transform category) | `templates/minimal-transform-ofx/` | integer offset parameters, source-coordinate clamp at edges, identity and shift/clamp goldens, three host profiles and a fork spec that `new-template.py --check-fork` holds to its parent; no temporal access and no pixel arithmetic |
| A constant-colour blend over the source (compositing category) | `templates/minimal-composite-ofx/` | an `opacity` parameter including identity at 0, RGB blend with alpha preserved, blend/full/identity goldens, a failing unblended control and a fork spec held to the reference layout; one source clip only, no multi-layer compositing |
| A pointwise overlay such as a crosshair (overlay category) | `templates/minimal-overlay-ofx/` | enabled, thickness and intensity parameters, identity when disabled, alpha preserved, crosshair/full/identity goldens and a failing unchanged-source control |
| CUDA path with CPU fallback | `templates/minimal-cuda-ofx/` | stream contract, pitch arithmetic and `DeviceGuard` already correct |
| OpenCL path, host queue or its own device | `templates/minimal-opencl-ofx/` | `cl_mem`/image2d lifetime, queue ordering and the no-device fallback are written; the host's queue is the fast path when `opencl=1`, and with `opencl=0` (a CUDA-mode host) the plug-in opens its own context and queue, copies in and out, and loads its kernel from `%TEMP%\ofxplugin-opencl-cache`; `opencl-backend.md` has the gate table and the refusals |
| Vulkan compute with no host property | `templates/minimal-vulkan-ofx/` | own instance, device and queue; host-visible and device-local staging paths with their barriers; the unload-safe device lifetime is written; the path is six gates in `src/VulkanMode.h`, `OFXPLUGIN_VULKAN_MODE=cpu|gpu|vulkan` forces one (`vulkan` is `gpu`'s synonym), and the policy is tested without a device; `vulkan-compute.md` says when a GPU round trip is the wrong tool |
| ONNX model per frame | `templates/onnx-inference-ofx/` | session, packing, tiling, goldens; CUDA EP first, CPU fallback (`onnx-template.md` §1) |
| Model whose output is not an image | `templates/onnx-inference-ofx/` for session and packaging only | `ModelRunner` requires out shape == in shape; the head decoder is yours |

The same choice, with what each template is *not* for and what it costs, is in
README's "What each template is for"; this table is the short form.

When generating a new plugin, emit it from a spec instead of copying a template
and renaming it by hand:

```bash
python3 tools/new-template.py --spec tools/template-specs/saturate-ofx.json --out plugins/<youreffect>
python3 tools/new-template.py --verify tools/template-specs/saturate-ofx.json
```

The generator substitutes the bundle name, the plug-in identifier, the label and
the `describe()` text into the parent's committed bytes, and refuses to emit any
file that still names the parent. Copy `tools/template-specs/saturate-ofx.json`,
change `slug`, `target`, `display_name`, `identifier` and `description`, and point
`parent` at the template whose structure you want - `templates/minimal-cuda-ofx/`
for the CUDA layer split and the stream, pitch and device code,
`templates/onnx-inference-ofx/` for everything a model adds. `--check-spec`
regenerates the reference template and compares it with the committed bytes;
`--verify` builds the emitted template, runs its parent's ladder, and fails when
the artifact's dynamic imports name a CUDA, OpenCL or Vulkan library - so a
CPU-only template refuses a GPU dependency instead of asking for one in a
sentence. Then write the pixel work in `Plugin.cpp`.

### Phase 2 — Describe

`describe()` sets what the plugin can do; `describeInContext()` defines clips and
params. Keep them separate; fetch no image and read no param value in either.

Mandatory in `describe()`: supported contexts, bit depths, tiling and
multi-resolution flags, thread safety, GPU capability flags, and any 1.5.1
declaration from Phase 0. Mandatory in `describeInContext()`: the source clip
(`kOfxImageEffectSimpleSourceClipName`) and output clip
(`kOfxImageEffectOutputClipName`), each with
`addSupportedComponent(OFX::ePixelComponentRGBA)`.

### Phase 3 — Params

Every param needs `setLabels`, `setScriptName`, `setHint`, `setDefault`, and a
sensible range. `setDoubleType(OFX::eDoubleTypeScale)` makes a slider instead of a
number box. Group related params with `defineGroupParam` + `setParent`, and add
every param to a page with `page->addChild`.

`setRange` is the clamp; `setDisplayRange` is the slider. A grade that cannot
exceed 1.0 is a bug.

**OFX has no file parameter.** A font, a LUT, a model or an asset path arrives as
a `StringParam` with a bundled fallback, never as a file chooser the host owns.
`StringParamDescriptor::setFilePathExists` is a hint to the host's chooser only;
it does not make the value a file, and a host may ignore it. Resolve the path
against the module's own directory before the parameter's value, and say in the
hint which one wins (`packaging-standards.md` §1).

### Phase 4 — Host wrapper

```cpp
std::unique_ptr<OFX::Image> dst(_dstClip->fetchImage(args.time));  // owned
std::unique_ptr<OFX::Image> src(_srcClip->fetchImage(args.time));  // owned

processor.setDstImg(dst.get());      // borrowed
processor.setSrcImg(src.get());      // borrowed
processor.setGPURenderArgs(args);    // selects CUDA / CPU inside ImageProcessor
processor.setRenderWindow(args.renderWindow);
processor.process();
```

`setGPURenderArgs` is what makes `OFX::ImageProcessor` call `processImagesCuda()`
instead of `multiThreadProcessImages()`. Omitting it means the CUDA path never
runs and nobody notices, because the CPU path still produces a correct image.

### Phase 5 — Kernel

- Boundary check against the **image bounds**, not the render window.
- Pitch in bytes, signed 64-bit, applied through `char*` arithmetic.
- Base pointers already offset to the render window (host-side).
- `__restrict__` on both pointers; no atomics; no shared memory unless measured.
- `dim3(16,16)` to start; grid rounded up.
- `cudaGetLastError()` checked immediately after the launch.
- No `cudaDeviceSynchronize()` in the kernel; the host wrapper synchronises the
  stream it used (rule 4).

### Phase 6 — Build

Linux: `./build.sh` → `build/bundle/<Name>.ofx.bundle/Contents/Linux-x86-64/<Name>.ofx`
Windows: `.\build.bat` → `build\bundle\<Name>.ofx.bundle\Contents\Win64\<Name>.ofx`

Verify the artifact, not the intent:

```bash
find build/bundle -name '*.ofx' -type f
nm -D --defined-only <bundle>/Contents/Linux-x86-64/<Name>.ofx | grep ' T '
```

The requirement is **two exported entry-point names**, `OfxGetNumberOfPlugins`
and `OfxGetPlugin` - plus `OfxSetHost`, which is legal and optional and which
`cmake-and-linking.md` §3.6 describes; the templates here do not
define it, so two is what they export, and an artifact check accepts a third
only when it is `OfxSetHost` (any other third fails it). Total dynamic-symbol count depends on
the build: `-fvisibility=hidden` alone still exports five weak `std::` helpers
(measured: 7 symbols **[V]**); the version script in
`templates/minimal-ofx/exports.map` removes those too, to 2. A count of 5 `T`
means `CUDA_VISIBILITY_PRESET` is missing (`cmake-and-linking.md` §3.5).

The build scripts have three rules of their own, because a script that reports
success without checking the artifact is not a passing build: name the artifact
path in **one** variable at the top (bundle name, target name and output
directory all derive from it); call `%SystemRoot%\System32\findstr.exe` by full
path, because Git-for-Windows' `find` shadows `cmd`'s and walks the whole disk;
and `exit /b 1` when the artifact check fails
(`toolchain-failures.md` §1).

Then prove the fallback still builds where no toolkit exists:

```bash
templates/minimal-cuda-ofx/test/run-cpu-only.bat
```

It asks for the CUDA path with `CMAKE_CUDA_COMPILER=NOTFOUND`, so a configure
that finds a compiler is not the one under test. It fails on a `.cu` file in the
build graph, a CUDA import or launcher symbol, or a Device label other than
`CPU_ONLY`, then renders one CPU frame. `windows.yml` runs it before the toolkit
is installed.

### Phase 7 — Install and smoke test

Copy the bundle into the host's plugin directory (`packaging-and-install.md`
§1), start the host, then:

1. Does the plugin appear under the expected group?
2. Apply it: does the image change as expected?
3. Set the neutral value: does `isIdentity` short-circuit the render?
4. Switch the host's GPU mode (CUDA ↔ CPU/OpenCL) and repeat.
5. Render to file, not just to the viewer — many bugs only appear in the render
   path.

### Phase 8 — Debug and profile

`debugging-and-symptoms.md` §1. The host-visible channel is
`setPersistentMessage`, not `printf` and not
`OFX::Log::print` (which writes a file only in a `DEBUG` build).

For what a render actually did, set `MCOFX_RENDER_LOG` and read one record per
render: path, window, `passes`, `srcCopied`, `dstCopied`, `uploaded`, `tiles`,
`overlap`, `allocs`. `templates/minimal-cuda-ofx` writes it, and
`testkit/contract_main.cpp` compares the last record with the frame it asked for;
`--selftest-render-log` covers the parser, and a plug-in that declares no record
is skipped by name.
