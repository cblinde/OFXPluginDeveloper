# Packaging, bundle layout and install

Where the host looks on disk, the four architecture directories, RPATH, licence texts and the install step.

<!-- BUILD_PLAYBOOK.md lines 294-323 -->
<!-- SKILL.md lines 405-536 -->
## 1. What the host looks for on disk

`templates/minimal-ofx/build.sh` produces:

```
ReferenceGain.ofx.bundle/
  Contents/
    Linux-x86-64/
      ReferenceGain.ofx
    Resources/
```

[V for the produced tree.] The `Contents/<arch>` naming and the plugin-directory
search paths (`/usr/OFX/Plugins`, `C:\Program Files\Common Files\OFX\Plugins`,
`/Library/OFX/Plugins`) are host behaviour, not something the build can prove
here [I — see [`host-resolve.md`](host-resolve.md)].
`Resources/` is optional [I].

The bundle also carries obligations a build log cannot show. If it ships a
model, a font or a tokenizer table, the licence text for each belongs in
`Contents/Resources` beside it — "in the repository" is not "in the bundle".
Copy the ledger as a `POST_BUILD` step with
`${CMAKE_COMMAND} -E copy_if_different`, after the asset copies, and warn
(`message(WARNING)`) instead of failing when it is absent, so a source tree
without the ledger still builds. A field-tested detector shipped 385 MB of
AGPL-3.0 and research-only weights and had its notice file only in the
repository root **[B]**.

---

## 2. Build and packaging standards

**Bundle layout.** Hosts scan `NAME.ofx.bundle/Contents/<ARCH>/NAME.ofx`, where
`ARCH` is `Win64`, `Win-arm64ec`, `Linux-x86-64`, `Linux-aarch64` or `MacOS`. The
file must end in `.ofx` on every platform and the **stem must match the bundle
name**: `MinimalCudaGain.ofx.bundle/Contents/Win64/MinimalCudaGain.ofx`.

**All six templates take this layout from one file.** `cmake/OpenFXBundle.cmake` owns the
architecture directory, the output properties and the install rule or copy target, so the
stem rule above is implemented once; `tools/check-bundles.py` refuses a template that
writes it again and installs and load-checks every built bundle. A template finds the
module by walking up from its own directory, so a copy at another depth still builds,
and `--depth-probe` builds and loads a copy of every template, not just the reference
one
([`bundle-path.log`](../evidence/2026-12-11-bundle/bundle-path.log)).

**The layout is checked, not just described.** `testkit/check-ofx-artifact.bat`
walks up from the `.ofx` it was handed and asserts the four things a host reads
but a link table cannot show: the directory above the binary is one of the
architecture names above, its parent is `Contents`, the bundle ends in
`.ofx.bundle`, and no directory under `Contents` starts with `@` (the scan skips
those). `Info.plist` is required for a `MacOS` bundle and refused in any other,
because a host on Windows or Linux never reads it. Measured on 2026-11-27 against
four doctored bundles: `Contents/Win65/` and a stray `Contents/Info.plist` and a
`Contents/@cache/` each fail with their own line, and a `.ofx` checked outside a
bundle prints `layout: skipped` instead of inventing a verdict.

**What ships is part of the bundle.** The architecture directory decides whether
a host finds the module; the files beside it decide whether it works and whether
you may ship it. One list drives the copies, the dropdown labels and any generated
header — runtime under the loader's name, every model the UI offers, fonts,
tokenizer tables, and the **licence text for each third-party item** — so a model
cannot be offered and missing, and an unlisted file is removed and named in the
build log. Copy the licence ledger with `POST_BUILD` +
`${CMAKE_COMMAND} -E copy_if_different`, after the asset copy and before stale-file
cleanup, and make a missing ledger a `message(WARNING)` so a source tree without
it still builds. A bundle of AGPL weights that installs and renders without its
notice has shipped for eight builds in a field-tested plug-in **[B]**.

**The model is a third-party item of its own, with its own licence.** The
licence gate above is usually written for the code and the runtime; the weights
are commonly the largest file in the bundle and frequently under a different
licence from the code that loads them (Apache-2.0 weights shipped inside an MIT
plug-in, for instance), and Apache-2.0 requires its notice to travel with a
redistribution. Add the model's licence text to the same ledger the runtime uses,
and make the check fail on a `.onnx` (or `.engine`) in `Contents/Resources` with
no licence file beside it - the most commonly forgotten notice is the one the
check does not look for. `testkit/check-ofx-artifact.bat` enforces it for Windows
bundles: the text has to sit beside the weights and be named `<stem>-LICENSE*` or
`<stem>.LICENSE*`, so `model.onnx` is covered by `model-LICENSE.txt` or
`model.LICENSE.txt`, and a bundle that ships the weights without either fails
with the model's name and the path it expected. A bundle with no model in
`Contents/Resources` is not asked for one (**[V]**, the four failures and passes
in [`model-licence-gate.log`](../evidence/2026-11-30-windows/model-licence-gate.log)).

**Staging is transactional, and every failure is named.** A bundle assembled by
copying files into the final folder has one bad state between the first copy and
the last: a directory a host can load, that is missing a runtime file, and that
crashes on the first frame instead of failing to load. `tools/stage-bundle.ps1`
takes a manifest of files, an ordered list of source folders, a target and the
licence path, and does five things a `Copy-Item` loop does not: it picks the
first source that has **every** manifest file and the licence (a skipped source is
printed with the file it lacks), copies into `<target>.staging` and verifies each
copy by SHA-256, refuses a `cudnn64_<n>.dll` whose `<n>` is not the generation the
build imports (`found cudnn64_8.dll, this build imports cudnn 9`), falls through to
the next complete source when one loses a file between the check and the copy, and
swaps the staging directory into place with a rename, so a failure leaves the
previous target exactly as it was, and restores a `<target>.previous` left behind by
a run that was killed between the two renames before it does anything else. The
licence is checked per source, never copied from a path that is assumed, and the
copied text is hash-compared like every other file ([`stage-bundle.log`](../evidence/2026-11-30-windows/stage-bundle.log),
25 checks: `tools/stage-bundle-test.ps1`). **What it does not do:** it is not wired
into the template builds, which copy a handful of files with CMake, and it says
nothing about whether a host loads the result - that is `check-ofx-artifact.bat`
and `verify-bundle.bat`.

**A bundled ONNX Runtime raises the bundle's glibc floor.** The 2.17 baseline in
[`cmake-and-linking.md`](cmake-and-linking.md) §5 belongs to the bundle the
repository builds itself: on 2026-11-26 `tools/check-glibc.sh --max 2.17` found
`GLIBC_2.14` in `ReferenceGain.ofx` and `MinimalCudaGain.ofx`, but `GLIBC_2.32`
in `OnnxInference.ofx` and `GLIBC_2.28` in the `libonnxruntime.so.1` beside it
([`check-glibc.log`](../evidence/2026-11-26-linux/check-glibc.log)). The runtime
is prebuilt for a newer baseline and this container's libstdc++ adds to it, so an
inference bundle cannot be shipped to a CentOS 7 host: check the bound you
target with the same command, and treat "glibc 2.17" as a property of a bundle,
not of the repository. `./run-tests.sh` enforces the bound per bundle — 2.17 for
the reference and CUDA plug-ins, 2.32 for the inference bundle — and
`GLIBC_MAX_MINIMAL_OFX`, `GLIBC_MAX_MINIMAL_CUDA` and `GLIBC_MAX_ONNX` override a
bound when another platform is the target.

**The CUDA provider belongs in the same bundle.** One bundle that appends the
provider and falls back to the CPU, never a second "GPU build": the provider plus
cuDNN, cuBLAS/cuBLASLt, cuFFT and cudart, behind
`-DOFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` and `-DOFXPLUGIN_CUDA_RUNTIME_DIRS`, with a
warning per missing file because a missing import fails as **error 126**, not as a
message. Two host-facing facts:

- **Preload only what the provider imports, and only where the host does not own
  that base name.** Imports resolve by base name, so an explicit load of your
  `cudnn64_9.dll` beside Resolve's creates a second module of the same name and
  mixes two minor versions in one process. Skip **cuFFTW** entirely: the provider
  never imports it and it fails 127 next to a newer host cuFFT. Compare the loaded
  module's *path*, not its name, and report `host CUDA stack` vs `bundled CUDA` -
    remembering that both words describe what the preload saw, not where the
    provider ended up binding: a host that keeps cuDNN beside its executable
    (Resolve does) feeds a bundle that carries none
    (`../evidence/2026-11-27-windows/row19-host-cuda-bundle.log`).
- **`-DOFXPLUGIN_CUDA_FROM_HOST=ON` is the packaging answer for a host that brings
  its own CUDA**: provider and shared library only, no cuDNN/cuBLAS/cuFFT/cudart
  of ours to collide (2.8 GB → 1.1 GB in the reporter's bundle **[B]**). It needs a
  CUDA host; it does not replace the runtime guard on a full bundle.

  **Measured in Resolve Studio 21.2.0.5, 2026-11-26 - and the run says less than
  this paragraph first claimed.** Both bundles hold four files
  (`OnnxInference.ofx`, `onnxruntime-ofx.dll`, `onnxruntime_providers_cuda.dll`,
  `onnxruntime_providers_shared.dll`) and no cuDNN, cuBLAS, cuFFT or cudart of
  their own, and at run time the host's process carried `cudnn64_9.dll` from its
  own install folder and its own `onnxruntime.dll` (**[V]**,
  [`resolve-provider-only.log`](../evidence/2026-11-26-windows/resolve-provider-only.log)).
  The plug-in itself never ran in either session: the host registers each bundle,
  then fails to create a context - 19 times with the 1.32.0 package, 151 times
  with the 1.20.1 one, and `Plugin [...] is not available!!!!` besides - and the
  frame is the source (`mae 0.0`) even with `ONNX_MODEL_PATH` pointing at a
  model. So the run establishes the first half of the claim - the host supplies
  the CUDA stack, our bundle adds no second copy of a base name - and nothing
  about our provider, which no session loaded.
  On 2026-11-27 the session half closed, with the same four-file bundle and a
  provider built for CUDA 12: `poc.py` rendered 1920x1080 with the host's
  compute API on CUDA, and the plug-in's `provider` label read
  `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena kSameAsRequested,
  all nodes on CUDA)` - a CUDA session with every node on CUDA, not the CPU
  fallback, and the same label again from a clean build directory of the final
  artifact (**[V]**,
  [`resolve-onnx-provider.log`](../evidence/2026-11-27-windows/resolve-onnx-provider.log)).
  Two changes were needed: the 1.5.1 guard has to catch
  `OFX::Exception::Suite` with `kOfxStatErrMissingHostFeature` as well as
  `PropertyUnknownToHost` (this host did not answer ErrUnknown for the write),
  and the template appends its provider label to `$ONNX_PROVIDER_LOG` because
  the host's script API cannot read a parameter.
  **Decision (2026-11-27): CUDA 12 stays, and the bundle stays full.** Resolve
  Studio 21.2.0.5 is the primary target, and the package that matches it is ONNX
  Runtime 1.20.1: its provider imports cuBLAS/cuBLASLt 12, cuFFT 11, cudart 12 and
  cuDNN 9 - every one a major the host already carries - so nothing of the CUDA 13
  family has to be shipped, and a provider-only Resolve package (four files, no
  runtime of ours) would stay slim. That package is measured and it works; what
  this repository ships is still the full bundle, and deliberately: a host that
  brings no CUDA stack has nothing to bind to, and the secondary hosts do not settle
  that question either: Nuke documents a CUDA 12 stack of its own, SCRATCH
  publishes no CUDA version at all (both below). So cuDNN, cuBLAS/cuBLASLt,
  cuFFT and cudart 12 travel
  beside the provider, and the slim arrangement stays a per-deliverable option
  (`-DOFXPLUGIN_CUDA_FROM_HOST=ON` against a 1.20.1 package), to be taken up when a
  Resolve-only deliverable is commissioned.
  The 1.32.0 package is a test case, not a ship target: its provider needs
  `cublas64_13.dll` and `cublasLt64_13.dll` resolved by the process, Resolve ships
  CUDA 12, and the one run where it loaded did so because that machine had the
  CUDA 13.0 toolkit on `PATH`
  ([`onnx-provider-cuda13-deps.log`](../evidence/2026-11-27-windows/onnx-provider-cuda13-deps.log)). The CUDA major is a load-time constraint, not what separated the
  two 2026-11-26 packages: both failed before a provider could load, because
  `describe()` threw on the 1.5.1 property (measured 2026-11-27).

  **What the two secondary hosts document about their own CUDA stack ([B]).**
  Foundry lists CUDA and cuDNN among "third-party libraries included in the
  application": Nuke 17.1 carries CUDA 12.8.1 on Linux and Windows (N/A on macOS)
  and cuDNN 9.7.1, beside OpenCL 2021.7.1 and Vulkan 1.2.176.1
  ([Foundry, third-party libraries](https://learn.foundry.com/nuke/current/content/resources/index.html)).
  Its release notes ask only for an NVIDIA driver "capable of running CUDA 11.8,
  or above" - the CUDA driver ships with the NVIDIA driver, no toolkit install is
  named
  ([Nuke 17.0v2 release notes](https://learn.foundry.com/nuke/content/release_notes/17.0/nuke_17.0v2_releasenotes.html)).
  So a CUDA 12 stack is already in the Nuke process, and 12 is the major a 1.20.1
  provider imports.
  SCRATCH publishes the other shape. Its system requirements name OpenGL, OpenCL
  and the tested graphics cards, and the recommended-driver chart lists AJA,
  Bluefish, Blackmagic and RED - no CUDA toolkit anywhere; the installation page
  describes a plain MSI that puts "the SCRATCH executable application and all
  supporting .dll files" into `C:\Program Files\Assimilate\Bin64`
  ([system requirements](https://www.assimilatesupport.com/akb/KnowledgebaseArticle50921.aspx),
  [recommended drivers](https://www.assimilatesupport.com/akb/Print51023.aspx)). It
  does use CUDA - RED decompression and debayer moved onto it in 9.0
  ([Assimilate, 2019](https://www.assimilateinc.com/red-8k-realtime/)) - but which
  CUDA major it carries is not published, so nothing here says whether a
  provider-only bundle would bind in it.
  That is what keeps the full bundle: it covers SCRATCH, whose stack cannot be
  predicted, and costs Nuke only bytes it already has. Two limits on the claim:
  this is documentation, not a filesystem check - neither host is installed on
  this machine - and neither Nuke nor SCRATCH has loaded this plug-in, so
  `verification-status.md` still records no run for them.
  Back to the scripting run: its frame is a **pass-through** because no instance was created,
  not for want of a parameter: Resolve hands a script an OFX effect object with
  `GetInfo`, `GetIndex`, `GetIsEnabled`, `SetIndex` and `SetIsEnabled` and nothing
  else, so nothing can be set from the script - which this plug-in does not need,
  because it reads `ONNX_MODEL_PATH` or `Contents/Resources/model.onnx` when it is
  created. **The Fusion route is closed too**, which
  closes the last scripting door: `effect.GetFusionComp()` returns `None` for an
  effect added with `AddEffect("ofx", …)`, and a comp added to the timeline item
  (`item.AddFusionComp()`) holds only `MediaIn`/`MediaOut` - `AddTool` refuses the
  plug-in under each identifier tried, and no frame was rendered from it (**[V]**,
  [`resolve-fusion-path.log`](../evidence/2026-11-26-windows/resolve-fusion-path.log)).
  **A prepared project is not the way either, and now for a different reason.**
  Exporting before the host has saved the project writes an empty
  `<EffectFiltersBA/>`; an export taken after the host's own `Start saving
  project` line carries the effect, its stored name is the file's base name and
  `LoadProject(<base name>)` reopens it with the effect on the item (**[V]**,
  [`resolve-project-route.log`](../evidence/2026-11-26-windows/resolve-project-route.log)
  §6). What stopped the frame was the plug-in's own `describe()`: Resolve answered
  `describe failed on plugin com.ofxplugindeveloper.onnxinference, error code 4`
  and never created an instance, so the render was the source unchanged whatever
  the model path said. The write behind that answer is measured - of everything
  `describe()` sets, the host rejects only `kOfxImageEffectPropCPURenderSupported`,
  and the support library turns that `PropertyUnknownToHost` into
  `kOfxStatErrMissingHostFeature` (4). Guarded, the same host loads the bundle,
  creates the filter context and renders the model's output
  (**[V]**, [`onnx-describe-resolve.log`](../evidence/2026-11-27-windows/onnx-describe-resolve.log)).
  The model path itself no longer needs the project - `ONNX_MODEL_PATH` or a
  `Contents/Resources/model.onnx` beside the binary, which a host render then
  reports in its own label (`onnx-and-tensorrt.md` §4) - and "uses Resolve's own
  cuDNN" is not claimed here. Neither does a module
  list help settle it on its own: the host loads its own `onnxruntime.dll`, so
  `tasklist /M` names a runtime whether or not the plug-in ever created a session.

  **The provider's CUDA major is part of the bundle's contract, and it is checkable
  before a render.** The provider names its major in its imports, the Windows
  loader resolves those by base name, and a major the process cannot find
  surfaces as `Error 1114` - indistinguishable from a broken plug-in. What pairs:

  | Provider built from | imports (`dumpbin /dependents`) | loads where | fails where |
  |---|---|---|---|
  | ONNX Runtime 1.20.1 GPU package | cuBLAS/cuBLASLt 12, cuFFT 11, cudart 12, cuDNN 9 | Resolve Studio 21.2.0.5, which ships CUDA 12 | a process that offers only CUDA 13 |
  | ONNX Runtime 1.32.0 GPU package | `cublasLt64_13.dll`, `cublas64_13.dll`, `onnxruntime_providers_shared.dll`, `dxgi` | a process that can resolve CUDA 13 | a host whose only CUDA is 12 (`Error 1114`) |

  Measured 2026-11-27, and the second row is why the caveat matters: the 1.32.0
  provider-only bundle **did** load and run in Resolve on the machine it was built
  on, because the CUDA 13.0 toolkit sits on `PATH` and `cublas64_13.dll` resolves
  from there - the label read `all nodes on CUDA`, and the transcript is in
  [`resolve-onnx-provider-cuda13.log`](../evidence/2026-11-27-windows/resolve-onnx-provider-cuda13.log)
  (it had been claimed from the import table alone). That is a separate case and must
  not be read as Resolve's own CUDA stack accepting 13: on an install with only
  what Resolve ships, the same file has nothing to bind to
  ([`onnx-provider-cuda13-deps.log`](../evidence/2026-11-27-windows/onnx-provider-cuda13-deps.log)).
  The clean Resolve configuration stays 1.20.1, which needs nothing the host does
  not already carry.

  Two places say so out loud, so a failed host load is no longer the first report.
  The configure step prints `CUDA provider bundle: the provider imports cuBLAS N`
  and warns when the cuBLAS copied beside it is another major - the stale
  `OFXPLUGIN_CUDA_RUNTIME_DIRS` cache entry that once put a 1.32 provider next to
  1.20.1's core, and `cmake -E copy_if_different`, which compares timestamps and
  therefore left a 1.32.0 provider in a bundle whose configure line reported
  1.20.1's 642 MB (measured 2026-11-27; staging is `cmake -E copy` now); and
  `python3 tools/check-runtime.py <root-or-bundle>
  --require-cuda-major 12` fails a built bundle with both majors, the version
  pairing and the error the host raises. That command now runs by itself: the ONNX
  template's `build.bat` calls it on the bundle it just produced (12 unless
  `OFXPLUGIN_HOST_CUDA_MAJOR` names another host major, and skipped by name when
  the bundle carries no provider), and `windows.yml` repeats it on the runner, so
  the pairing fails a build instead of a host load. Read the major from the **provider**, not
  from the ONNX Runtime version number: the CUDA target is a property of the
  package, and a rebuilt provider can move without the version changing.

  Neither fact is visible to a fake host, which has nothing loaded and therefore
  always uses the bundle's own DLLs. The reproduction is
  `tools/host_cuda_probe.cpp`; the detail and the measured evidence are
  [`ai-architectures-and-runtimes.md`](ai-architectures-and-runtimes.md).

  The host side stopped being an argument on 2026-11-26. Compiled here and run
  against Resolve Studio 21.2.0.5's folder, the probe loads all sixteen CUDA
  DLLs that sit beside `Resolve.exe`, creates a context, and resolves every base
  name to Resolve's own file
  ([`host-cuda-probe.txt`](../evidence/2026-11-26-windows/host-cuda-probe.txt));
  the running `Resolve.exe`, listed from outside, holds seven of them plus the
  driver's `nvcuda64`
  ([`resolve-modules.txt`](../evidence/2026-11-26-windows/resolve-modules.txt)).
  So a host that owns the stack exists, it loads it before any plug-in runs, and
  `-DOFXPLUGIN_CUDA_FROM_HOST=ON` is the only shape that does not put a second
  module of the same name into its process.
- **Check the provider's import table per ORT version.** `dumpbin /dependents` on
  the provider you ship, looking for `onnxruntime.dll`. Neither the 1.20.1 nor
  the 1.32.0 provider imports it, which is what makes the `onnxruntime-ofx.dll`
  sidecar work with all 30 files beside it in the first case and 16 in the
  second **[B]**; a later provider that does import it needs the sidecar shape
  instead (`ai-architectures-and-runtimes.md` §2).

**Bundling NVIDIA's libraries is a redistribution, not a build detail.**
`-DOFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` copies four things that are not ONNX
Runtime's and not this repository's: **cuDNN 9**, **cuBLAS/cuBLASLt**, **cuFFT**
and the **CUDA runtime (cudart)**. Measured on the 1.32.0 bundle: 16 files,
1540 MB, of which ONNX Runtime contributes exactly two - the provider and
`onnxruntime_providers_shared` (**[V]**, the bundle row in
[`testing-layers.md`](testing-layers.md) §13 and its evidence log). ONNX
Runtime's GPU package **does not ship** cuDNN, cuBLAS, cuFFT or cudart at all:
those come from NVIDIA's redistributables, which is why the
build takes `-DOFXPLUGIN_CUDA_RUNTIME_DIRS` and why the missing-file warnings
name them one by one. A bundle built this way therefore carries **two licences
with different owners** - ONNX Runtime's MIT and NVIDIA's EULA - and the build
copies only the licence text that lies beside what it copies:

```
-- Licence texts in Contents/Resources: 2 file(s)
--   ONNXRuntime-LICENSE (1572 bytes, from .../ort-gpu-1.32.0)
--   NVIDIA-LICENSE (51 bytes, from .../cudnn-9.14/bin)
```

The build looks for `LICENSE*`, `LICENCE*`, `NOTICE*`, `ThirdParty*`,
`THIRD_PARTY*` and `EULA*` in three places: `templates/onnx-inference-ofx/licenses/`,
the ONNX Runtime root and the package root above it, and each directory in
`OFXPLUGIN_CUDA_RUNTIME_DIRS` with its parent. Only text-shaped names survive the
glob (no extension, or `.txt`, `.md`, `.rst`, `.html`): globbing a package root
once copied `licence-build.log` out of a scratch directory, because Windows
matches `LICENCE*` without regard to case or extension. The `ONNXRuntime-` or
`NVIDIA-` prefix records where the file was found, not what it covers - two files
called `LICENSE` would otherwise overwrite each other, and the text inside decides
what it covers.

ONNX Runtime's MIT text is committed as `licenses/LICENSE`, which is the fix for
the case that used to end in silence: a bare runtime tree (only `bin/`, `include/`,
`lib/`) carries no text at all, and a release zip keeps its notices in the archive
root rather than in the unpacked directories. Measured on such a tree:

```
-- Licence texts in Contents/Resources: 1 file(s)
--   ONNXRuntime-LICENSE (1095 bytes, from .../templates/onnx-inference-ofx/licenses)
```

Two gates hold that, and they differ on purpose. The configure **fails** when a
build that links ONNX Runtime ends with no `ONNXRuntime-` text, because the
committed file makes that impossible unless the tree lost it - measured by
moving `licenses/LICENSE` aside: exit 1 with `ONNX Runtime binaries are in this
build but no licence text reached Contents/Resources`, exit 0 with it back. NVIDIA's EULA and
the cuDNN SLA come with the toolkit installer, not beside the libraries, and no
repository may commit them, so the configure prints a warning naming the
directories it searched and `testkit/check-ofx-artifact.bat --strict` **fails the
bundle** that carries `onnxruntime_providers_cuda` without an `NVIDIA-` text. The
build still completes for development; the artifact cannot leave without its
notice. A provider bundle therefore needs the texts' location:
`-DOFXPLUGIN_LICENCE_DIRS=<dir>` (or `OFXPLUGIN_LICENCE_DIRS` for `build.bat` and
`build.sh`) names the directory that holds the CUDA EULA and the cuDNN SLA, and
the configure copies every text it finds there under the `NVIDIA-` prefix -
measured with a stand-in text in that directory: `Licence texts in
Contents/Resources: 2 file(s)` and `notices: 1 ONNX Runtime text(s), 1 NVIDIA`,
exit 0. Measured both ways on the 1.32.0 provider bundle: without the text the
checker answers `FAIL: the bundle ships onnxruntime_providers_cuda but
Contents/Resources has no NVIDIA licence text`, and with an `ONNXRuntime-` file
removed it answers `FAIL: the bundle ships ONNX Runtime but Contents/Resources
carries no notice`.

What the build cannot do is invent the text. NVIDIA's EULA is still added by hand,
and the configure line is what makes the omission visible instead of implicit. The
copy is a configure step, not a `POST_BUILD`: the texts do not depend on a
successful compile, and a configure on a machine without a CUDA toolkit has to
report the same bundle contents.

Two runtime pairs have been measured on this machine, and they differ by more
than a factor of one and a half: the same 16 files, a different CUDA generation
behind them. Both numbers are true of their pair, so quote the pair:

| Runtime beside the `.ofx` | Files | Size | Where |
|---|---|---|---|
| ONNX Runtime 1.20.1, cuDNN 9 + cuBLAS 12 + cuFFT | 16 | 2686 MB | [`testing-layers.md`](testing-layers.md) §13, [`onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log) **[V]** |
| ONNX Runtime 1.32.0, cuDNN 9 + cuBLAS 13 + cuFFT 12 + cudart 13 | 16 | 1540 MB | [`testing-layers.md`](testing-layers.md) §13, [`onnx-inference-cuda-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log), re-measured 2026-11-26 **[V]** |

Where the provider-only bundle's 642 MB sits (**[V]**, measured 2026-11-27). The
configure line reports "CUDA provider bundle: 2 file(s), 642 MB", and both halves of
that sentence are the provider itself: `onnxruntime_providers_cuda.dll` is
673,741,344 bytes and `onnxruntime_providers_shared.dll` 22,072, so 673,763,416
bytes integer-divided by 1048576 is 642. `Contents/Win64` holds exactly three DLLs -
those two plus `onnxruntime-ofx.dll`, which section 3 copies and this message does not
count - so there is no leftover CUDA runtime and no stale copy in the build directory
inflating it.

The weight is NVIDIA's fat binary, not this repository's code. The PE section table
of the shipped provider:

| Section | Bytes | Share |
|---|---|---|
| `.nv_fatbin` | 625,908,736 (596.9 MiB) | 93% |
| `.data` | 33,148,416 (31.6 MiB) | 5% |
| `.text` | 11,063,296 (10.6 MiB) | 1.6% |
| `.rdata` | 3,205,120 (3.1 MiB) | 0.5% |
| the rest (`.pdata`, `.reloc`, `.nvFatBin`, `.rsrc`) | 409,472 | 0.06% |

Inside that section sit 775 precompiled kernels - 155 each for `sm_60`, `sm_61`,
`sm_70`, `sm_75` and `sm_80`, from `cuobjdump -lelf` - plus their PTX. The same
provider file in the upstream 1.20.1 package has the same SHA-1
(`17cdf926...`, [`onnx-provider-size.log`](../evidence/2026-11-27-windows/onnx-provider-size.log)),
so the copy step adds nothing; 642 MiB is what ONNX Runtime ships for five
architectures.

That also explains the size gap to the 1.32.0 package, which is not a packaging
choice either: its provider is 186.5 MiB with 128.8 MiB of fatbin, because it carries
119 kernels for `sm_75`, `sm_80`, `sm_86`, `sm_89` and `sm_120` instead. Fewer
images, newer targets.

So the slim Resolve package is slim only against the 2.4-2.7 GB full bundle: 642 MiB
of provider, 21 KB of shared provider and 12 MB of ONNX Runtime core
(`onnxruntime-ofx.dll`, upstream's too). Nothing
in it can be dropped without giving up either an architecture or the CUDA path
itself; a genuinely small Resolve deliverable would have to come from an ONNX Runtime
built for fewer `sm_` targets, which is not what the vendor publishes.

What grows between them is NVIDIA's, not this repository's: in the 1.32.0 bundle
cuDNN's ten components are 575 MB, cuBLASLt 458 MB and cuFFT 271 MB, while ONNX
Runtime's own provider is 187 MB and its shared provider 0.02 MB. The 2.4-2.7 GB
budget in [`onnx-and-tensorrt.md`](onnx-and-tensorrt.md) §4 is the CUDA 12 pair
with a **[B]** provider figure; a bundle built against CUDA 13 is 1.5 GB, and a
reader who takes 2686 MB for the current build over-reserves by 1.1 GB.

What NVIDIA's terms actually grant (**[B]**, the two agreements, not a lawyer's
reading):

| Document | What it says about this bundle |
|---|---|
| [CUDA Toolkit EULA](https://docs.nvidia.com/cuda/eula/index.html) | grants the right to *"distribute those portions of the SDK that are identified in this Agreement as distributable, as incorporated in object code format into a software application"*, and Attachment A names this bundle's files: `cudart`, `cublas`, `cublasLt`, `cufft` - *"including certain variations of these files that have version number or architecture specific information embedded in the file name"*, which is what makes `cudart64_13.dll` a redistributable rather than an unnamed derivative. `cufftw.dll` is on the list too; the provider never imports it, so the bundle does not carry it |
| Distribution requirements, same document | the application *"must have material additional functionality, beyond the included portions of the SDK"*; the distributable portions *"shall only be accessed by your application"*; and the terms you distribute under must be consistent with the EULA and protect NVIDIA's IP |
| [cuDNN SLA](https://docs.nvidia.com/deeplearning/cudnn/latest/reference/eula.html) | same shape, naming the libraries explicitly: *"the following portions of the SDK are distributable under the Agreement: the runtime files .so and .dll"* |

Three consequences for whoever ships such a bundle:

- **The plug-in has to be the application, and the host is the process.** "Material
  additional functionality" is about what the end user gets, not about the file
  count: a bundle that is only NVIDIA's runtime plus a passthrough would not meet
  it, and an effect that computes something is exactly the case the grant exists
  for. The requirement that the distributable portions *"shall only be accessed by
  your application"* is the one a host complicates - the DLLs sit inside the host's
  process and the host may load its own copy first, which is the collision case the
  bullets above describe. That is an argument for
  `-DOFXPLUGIN_CUDA_FROM_HOST=ON` beyond size.
- **The notice NVIDIA asks for is narrower than people assume.** The quoted EULA
  notice - *"This software contains source code provided by NVIDIA Corporation."* -
  is required for modifications and derivative works of **sample source code**.
  Redistributing the runtime DLLs unmodified is covered by the distribution grant
  above, not by that sentence. Copying the EULA into the bundle is the safe habit
  and the one to follow; claiming the sentence itself is mandatory would be wrong.
- **Version pinning becomes a licence fact.** Replacing `cudnn64_9.dll` with the
  host's cuDNN 9.x changes which vendor build the user runs; a bundle that pins
  its own is reproducible, and the EULA's consistency requirement is what makes
  the pinning worth stating in the release notes rather than in a build script.

None of this is in the OFX specification, which says nothing about licences,
signing or redistribution - the loader is the operating system and the terms come
from the vendor (**[I]**, from the spec reading in §1). What this repository does
and does not do:

- `THIRD_PARTY_NOTICES.md` names ONNX Runtime's MIT obligation and, since this
  section existed without it, the CUDA row there said the bundle never carries a
  CUDA runtime - true for the templates before the provider bundle, false for
  every `BUNDLE_CUDA_PROVIDER=ON` build. The row now states both cases.
- **The build copies the licence texts it can find, and says which it could
  not.** Section 3b of `templates/onnx-inference-ofx/CMakeLists.txt` globs
  `LICENSE*`, `NOTICE*`, `ThirdParty*` and `EULA*` beside `ONNXRUNTIME_ROOT` and
  beside every CUDA directory it searched, copies each hit into
  `Contents/Resources` under an `ONNXRuntime-` or `NVIDIA-` prefix and prints the
  count, the names and the sizes at configure time. When it finds none it prints
  what to add by hand instead of failing the build. What it cannot supply is the
  text no package ships - NVIDIA's EULA comes with the installer - so a release
  still records the library versions in its notes: the configure prints the file
  count and size, not the versions.
- **The copied-line claim is checked, not asserted.** `tools/check-provenance.py`
  compares every line of 45 characters or more in this tree against the fetched
  OpenFX SDK and allows only a written-down list of API idioms; it also fails a
  tracked source file without its `SPDX-License-Identifier`. Measured 2026-11-27:
  51 matches, six distinct lines, all six on the list, 0 problems (**[V]**).
- **Nothing here has been reviewed by a lawyer, and no NVIDIA redistribution
  agreement beyond the public EULA exists in this repository.** The table above is
  a summary of two public documents with links, not advice.

**One thread budget per node.** An inference plug-in may hold several sessions
inside a host that holds several instances of the node. Build every session
through one `MakeSessionOptions(threads)` helper, make the intra-op count a
parameter whose default is what the plug-in already did, remember the value each
session was created with, and print it in the status label in **both** provider
modes — the label is the only evidence the setting reached the session
(`--label-param` asserts it). It is a CPU-path control: measured on one RTX 3060
it changed nothing under CUDA **[B]** (`onnx-and-tensorrt.md` §4).

**Install locations.**

| Host | Windows | Linux |
| --- | --- | --- |
| Resolve / Nuke / SCRATCH / Natron | `%COMMONPROGRAMFILES%\OFX\Plugins` | `/usr/OFX/Plugins` |
| User-local | `OFX_PLUGIN_PATH` (semicolon-separated) | `OFX_PLUGIN_PATH` (colon-separated) |

**Code signing is not in the spec, and it is not in this repository either.**
Neither macOS notarisation nor Windows Authenticode appears in the OFX
specification or in the packaging rules: the loader is the operating system, and
it has its own opinion about a plug-in the user just downloaded. What a user
meets, and what belongs next to a release:

- **macOS.** An unsigned, quarantined `.ofx.bundle` is refused on first load;
  `openfx-misc` tells users to run `xattr -dr com.apple.quarantine` on the bundle,
  which is a workaround, not a distribution strategy. The path is a Developer ID
  signature with the hardened runtime plus a notarisation ticket, and the bundle
  lives inside the host's process, so the host's own signature does not cover it
  (**[B]**, Apple's notarisation guide and the reference project's install
  notes).
- **Windows.** Authenticode (`signtool sign /fd sha256 /tr ... /td sha256`) is what
  keeps SmartScreen from calling a fresh download "unrecognised". An unsigned
  `.ofx` still loads, so the cost is user trust rather than a refused load
  (**[B]**, Microsoft's SignTool reference); a host that enforces signed plug-ins
  turns that into a load failure, and no such host has been tested here.
- **More than one binary inside the bundle.** A universal macOS bundle needs each
  slice signed, and a bundle that ships DLLs or `.so` files next to the `.ofx`
  needs those signed as well if the platform's loader checks them (**[I]**).
- **Not verified here:** nothing in this repository is signed or notarised, it
  holds no certificate, and no run has passed through a release channel. The two
  platform paragraphs are the operating systems' rules, not observations of a
  bundle.

**Firewall your symbols.** Set `CXX_VISIBILITY_PRESET hidden`,
`CUDA_VISIBILITY_PRESET hidden` and `VISIBILITY_INLINES_HIDDEN ON`. The CUDA one is
separate and easy to miss: `CXX_VISIBILITY_PRESET` does **not** apply to the `.cu`
translation unit, so every `extern "C"` launcher stays exported. Measured on this
template: without `CUDA_VISIBILITY_PRESET` 5 `T` symbols, with it 2 **[V]**; the
version script then removes the weak `std::` helpers as well.

Every plugin statically links its own Support library. With default visibility,
two plugins in one host process export identical mangled symbols and the loader
binds one plugin's `OFX::PropertySet` to the other's; the symptom is a crash that
appears only when a *second* plugin is installed.

Visibility is an ELF mechanism. Under MSVC both presets are no-ops and the export
set comes from the Support library's `OfxExport` (`__declspec(dllexport)`), which
still yields exactly two exported names, verified with `dumpbin /exports` on a
built Windows bundle **[B]** ([`evidence`](field-evidence.md) §3);
`exports.map` is guarded by `if(UNIX AND NOT APPLE)` for the same reason.

**CUDA runtime linkage.** Default to `CUDA::cudart` (shared): the host already has
a GPU stack. `cudart_static` removes the load-time dependency but gives each
plug-in its own runtime instance, and mixing the two in one process is undefined
(`cmake-and-linking.md` §6).

On **Windows with CUDA 13**, do not claim a `cudart64_*.dll` import without
checking: `dumpbin /dependents` on a built template lists KERNEL32, MSVCP140,
VCRUNTIME140 and the UCRT, no CUDA runtime DLL, while the device code is present
(seven cubins) and the module loads. The runtime resolves through the hybrid
runtime and the string in the image is `cudart_hybrid64.dll` **[B]**
([`evidence`](field-evidence.md) §3). The portable statement is "device
code present, runtime resolved at load"; the import list is what a host depends on.

The artifact checks enforce that list instead of printing it: since 2026-12-05
`testkit/check-ofx-artifact.bat` and `scripts/check-artifact.sh` accept the
system C/C++ runtime and the UCRT's `api-ms-win-*` stubs, plus the runtimes this
repository bundles (`onnxruntime*`, `cudart64_*`, `nvinfer*`, `cublas*`, `cudnn*`,
`cufft*` on Windows; libc, libm, libpthread, libdl, librt, libgcc_s,
libstdc++, ld-linux, libcudart.so.* and libonnxruntime.so.* on ELF), and fail
any other dependency at its name. A bundle whose runtime is beside the `.ofx`
resolves it through RUNPATH, not through a `NEEDED` path. The Windows half ran
on the five built bundles (**[V]**,
[`../evidence/2026-12-05-review/artifact/windows-dependents.log`](../evidence/2026-12-05-review/artifact/windows-dependents.log));
the POSIX half was exercised with a stub `readelf` (**[V]**,
[`../evidence/2026-12-05-review/artifact/posix-stub.log`](../evidence/2026-12-05-review/artifact/posix-stub.log))
and no real ELF bundle has run it here (**[U]**).

**Architecture targets.** `CMAKE_CUDA_ARCHITECTURES` defaults to
`75;80;86;89;90` plus `100;120` when the toolkit is ≥ 12.8. A bare number emits
SASS **and** PTX, so the newest architecture still JITs on newer hardware. CUDA
13.0 removed offline compilation and library support below `sm_75` (Maxwell,
Pascal, Volta); Turing is the floor, and an nvcc deprecation warning means the
list is stale.

The CMake trap has two halves. `enable_language(CUDA)` initialises
`CMAKE_CUDA_ARCHITECTURES` itself, so a project default guarded by
`if(NOT DEFINED ...)` never runs. Capturing the variable before
`enable_language()` fixes only the first configure: the value is then cached, so
the second configure keeps nvcc's single architecture — measured: `-- CUDA
architectures: 75` and one `--generate-code`, where a clean configure had seven
**[B]** ([`evidence`](field-evidence.md) §3). The template records nvcc's
default once in an internal cache variable, only on a configure that saw no user
value, and treats a differing cached value as a user choice; a tree configured
before that marker existed is handled by reading the cache entry before
`enable_language()` and treating `UNINITIALIZED` as a `-D` value. Checked on CMake
3.31.6 and 4.4.5. A configure proves the selection only — the STATUS line and the
`--generate-code` flags. Whether the cubin loads is a host question, and whether
the kernel runs needs hardware.

**Do not bake the toolkit path into the bundle.** By default CMake records the
`cudart` directory in `RUNPATH`. The template sets `INSTALL_RPATH` with
`BUILD_WITH_INSTALL_RPATH ON`, so the `.ofx` resolves a `libcudart` beside it and
otherwise uses the host's runtime. The token is platform-specific: `$ORIGIN` for
ELF, `@loader_path` for dyld (`cmake-and-linking.md` §5); the wrong one builds fine
and cannot resolve at load.

**MSVC.** The CUDA host compiler must use the same runtime library as the rest of
the binary; CMake propagates it. Do not hand-add `-Xcompiler /MD` to a Debug build
(it must be `/MDd`).

**Separable compilation.** Only when device functions cross `.cu` files; then also
set `CUDA_RESOLVE_DEVICE_SYMBOLS ON`.

**`cmake --install` writes the layout the host scans.** The reference template
carries an `install(TARGETS ...)` rule, so `cmake --install build --prefix P`
writes `P/OFX/Plugins/ReferenceGain.ofx.bundle/Contents/<arch>/ReferenceGain.ofx`
- the same path a host looks along in §1, whether `P` is `/usr`, `/Library` or
`%COMMONPROGRAMFILES%`. Both `RUNTIME` and `LIBRARY DESTINATION` are given on
every platform because a `MODULE` target is a `RUNTIME` artefact under MSVC and a
`LIBRARY` artefact elsewhere: a Windows-only `RUNTIME` line configures and then
fails with `install TARGETS given no LIBRARY DESTINATION for module target`, and
an `if(WIN32)`/`else()` pair that names one each is the same mistake with more
lines.

The rule exists because the build tree is not an install, and the test exists
because nothing said so. `templates/minimal-ofx/test/run-tests.sh` (step `[4/5]`)
and `run-tests.bat` (step `[4/4]`) install into a throwaway prefix, then load and
render from the installed copy: a resource that only the build directory wrote, a
path relative to the build tree, or an RPATH that still points into `build/` all
survive a build-tree run and fail this one. Measured on Windows, 2026-11-27
([`install-load.log`](../evidence/2026-11-27-windows/install-load.log)): the
installed copy loads, renders and passes **90 checks, 0 failed**, and the runner
deletes the prefix afterwards. The other templates have no install rule yet, so
their bundles are still copied by hand - stated here rather than implied by the
rule existing in one place.

---

### Finding a bundled file at run time

The bundle decides where a file is; the plug-in has to find it again from a
working directory it does not control. `kOfxPluginPropFilePath` names the
plug-in's own file and is the obvious anchor, but not every host sets it, so a
plug-in that reads only that property works in the host it was tested in and
falls back to nothing anywhere else **[B]**. The anchor that needs no host is the
address of a function in the module.

```cpp
// Windows: the module that holds this function - not the process's main module.
HMODULE module = nullptr;
GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                   GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                   reinterpret_cast<LPCWSTR>(&resourceDirectory), &module);
wchar_t buffer[MAX_PATH];
DWORD n = GetModuleFileNameW(module, buffer, MAX_PATH);  // UTF-16
// strip everything after the last '\\', then append "\\..\\..\\Resources\\<name>"
```

On Linux and macOS the same question is one call,
`dladdr(reinterpret_cast<void*>(&resourceDirectory), &info)`, and the answer is
`info.dli_fname`. Resolve `../../Resources/<name>` against that directory and
pass the result through `std::filesystem` so the `..` is collapsed before the
path reaches a host log.

Three details, each of which costs a debugging session:

- **The module path is UTF-16 on Windows.** `GetModuleFileNameW` and
  `GetModuleHandleExW` speak `wchar_t`; convert once, at the boundary
  (`std::filesystem::path(buffer)`, or `WideCharToMultiByte`), and keep the rest
  of the code in one encoding. A `std::string` built from the wide buffer with a
  cast compiles and produces one character from every two bytes.
- **Order the lookups, and say which one answered.** Module address first, then
  the host's `kOfxPluginPropFilePath` when it is set, then the working directory
  only as a last resort - and write the winner into the plug-in's label or its
  log. "It works on my machine" is usually the working-dir branch, and a label
  that reads `model from Contents/Resources` against one that reads `model from
  cwd` ends the argument in one screenshot. A missing file is an error with the
  path in the message, not a silent fallback to a default.
- **`dladdr` moved into `libc` in glibc 2.34**, so a plain call raises the
  bundle's `GLIBC_2.x` floor with it; `cmake-and-linking.md` §6 has the 2.2.5
  binding the inference template needed, and `dl_iterate_phdr` as the alternative
  where the old version is not wanted at all.

The inference template is the working example: `ModelRunner` resolves its model
this way, with `ONNX_MODEL_PATH` and the host property ahead of the working
directory ([`onnx-and-tensorrt.md`](onnx-and-tensorrt.md) §4). Nothing in this
section was measured on another host here - the recipe is **[I]** from the API
and **[B]** from the project that hit the property that was not set.

### The packaging build in CI

A bundle that ships must not be a developer build that happened to be green:
`-DOFXPLUGIN_REQUIRE_ALL=ON` turns every "this build asked for the component and it
is not here" into a configure error, and `.github/workflows/package.yml` is the
caller that sets it. The job runs on a `v*` tag or by hand, on `windows-latest`:

- `minimal-cuda-ofx`, built by `build.bat` with the toolkit's `nvcc` on `PATH`
  (`OFXPLUGIN_ENABLE_CUDA=ON`), then `check-ofx-artifact.bat --cuda --strict`,
  which reads the device code back with `cuobjdump`. The switch reaches the
  configure because `build.bat` forwards `OFXPLUGIN_REQUIRE_ALL` from the
  environment - a job that called `cmake` itself would lose the Ninja + vcvars pin
  that the `.cu` compile needs.
- `onnx-inference-ofx`, CPU-only **by declaration**
  (`OFXPLUGIN_BUNDLE_CUDA_PROVIDER=OFF`): the job fetches ONNX Runtime's CPU
  package, so asking for the provider would be a configure error, and a component
  nobody asked for is not missing. A provider bundle needs the GPU package or the
  runtime from the host, plus NVIDIA's redistribution texts; that is a packaging
  decision this job does not make. Since 2026-12-06 the bundle is CPU-only
  **by the copy step as well**: the configure prunes the 16 CUDA files and two
  NVIDIA notices that a previous configure on the same `build/` copied (measured
  on a switch from the provider root), so a cached build directory cannot ship a
  provider this job did not ask for.
- both caches are read back (`OFXPLUGIN_REQUIRE_ALL:BOOL=ON`), so a forwarding bug
  in either `build.bat` is named with its template instead of hiding.
- after the upload, the negative control: the same `build.bat` with
  `OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` must fail the configure with
  `OFXPLUGIN_REQUIRE_ALL=ON: this build asked for the component ...` and the
  provider's name in the log. A configure that succeeds there would mean the
  release build can still ship a bundle missing what it was built for.

`run-tests.sh` does not grow the switch. Its contract is to report `NOT VERIFIED`
and keep going on a machine without a runtime, which is what the developer loop
needs; the job is where a missing component is a failure. Two settings, two
audiences, one CMake option.

Replayed on this machine on 2026-12-02 before the workflow was written (**[V]**,
[`../evidence/2026-12-02-windows/packaging-job.log`](../evidence/2026-12-02-windows/packaging-job.log)):
both bundles build and pass their artifact check (exit 0), both caches carry
`OFXPLUGIN_REQUIRE_ALL:BOOL=ON`, and the negative control exits 1 with
`OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON but no onnxruntime_providers_cuda was` and the
switch's own sentence. `run-tests.bat` and `test.bat` were run again afterwards
without the switch and are unchanged: 172 x 3 + 128 + 104 checks for the CUDA
template, 154 x 3 + 156 + 88 (2 skipped) for the inference one. What the job does
not prove stays what `windows.yml` already says: no kernel ran, no provider
loaded, no host rendered - the runner has no GPU and no host.

## 3. The release manifest: every file, its hash and its licence

A bundle that loads is not a bundle whose download can be checked. `tools/bundle-manifest.py`
writes the list a release verification starts from - every file under the bundle
with its size and SHA-256 - and attaches the licence row each one answers to in
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md):

```bash
tools/bundle-manifest.py create NAME.ofx.bundle --out NAME.json --sums NAME.sha256
tools/bundle-manifest.py verify NAME.ofx.bundle --manifest NAME.json
tools/bundle-manifest.py --selftest
```

**Licences are rules, not a hand-written table.** A file that matches no rule is
an error, so a new runtime, a stray DLL or a model dropped into `Contents/Resources`
cannot enter a release without someone deciding what it is: `create` names the
file and exits 1. The rule's `notice` key has to exist as a row in
`THIRD_PARTY_NOTICES.md`, which is what makes the manifest point into the ledger
instead of keeping a second copy that can drift - remove the ONNX Runtime row and
`create` refuses the bundle that ships `onnxruntime-ofx.dll`. The rules today:
`.ofx` is this repository's BSD-3-Clause code with the OpenFX SDK compiled in,
`*onnxruntime*.dll`/`.so*`/`.dylib` and its `ONNXRuntime-LICENSE` are MIT beside the
module, and anything else is a question. The Linux name is not the Windows one:
`Contents/Linux-x86-64/libonnxruntime.so.1`, and the first CI run of the gate
failed on exactly that - `no licence rule, so its licence is a question nobody
answered` - which is the rule doing its job. The fix was a rule, not a whitelist
entry for that one path.

**It runs where the bundles are built.** `./run-tests.sh` creates and then verifies
a manifest for every bundle it produced, in a temporary directory - the bundle is
never modified, because the release artifact is what `package.yml` builds, not
what a developer run leaves - and `package.yml` writes `release-manifests/*.json`
and `*.sha256` beside the bundles it uploads. Measured on 2026-12-03 from the
Windows build tree **[[V]**](../evidence/2026-12-03-bundle-manifest/manifest.log):
`ReferenceGain` 1 file / 130 048 bytes, `MinimalCudaGain` 1 / 308 736,
`OpenCLGain` 1 / 151 552, `OnnxInference` 3 / 12 635 751 (the module, the runtime
and its licence), each `create`d and then `verify`d with `0` exit; a copied
`MinimalCudaGain` bundle with one `extra.dll` planted in `Contents/Win64` fails
`verify` with `Contents/Win64/extra.dll: present but not in the manifest` and exit
1, and the self-test's nine cases cover the same defects plus a manifest that
lost its licence column, a ledger missing the runtime's row, and the Linux
runtime's own file name being labelled.

**In CI it runs on the bundles the job just built.** The `suites` job of
`linux.yml` (run `47182637974`, job `144525839064`, on `e04cdc8`) prints the stage's
own lines: `ReferenceGain`, `MinimalCudaGain`, `OpenCLGain` and `OnnxInference`
each created and then verified, `1`, `1`, `1` and `3` file(s), and the self-test
`9 case(s), 0 failed` - including the planted `helper.dll` it must reject
([`manifest-ci.log`](../evidence/2026-12-03-bundle-manifest/manifest-ci.log)).
`package.yml` carries the same step for a release build and writes
`release-manifests/*.json` and `*.sha256` beside the uploaded bundles.

**What it does not prove.** That the plug-in works (the suites), that it is
complete for a host (the build's `OFXPLUGIN_REQUIRE_ALL` and the artifact check),
or that a hash matches what a user downloaded - only the downloader's own `verify`
run can say that. It also says nothing about a bundle's *contents* being the right
ones: a build that silently left out a component produces a manifest of what it
did build, which is why the completeness question stays with the build's switch.

## 4. Install, uninstall and the did-it-load check

A build folder is not a plugin folder, and a host that cannot load a plug-in usually
says nothing: Resolve skips a plug-in whose last load crashed or hung before the next
start, and Nuke loads every bundle in its default folder whether or not it was built
for Nuke (**[B]**, `improvement-backlog.md` row 149's sources). `tools/ofx-install.py`
answers both halves - the copy into the folder a host scans, and the line that says
whether the module loads. Measured on 2026-12-11 against the reference bundle
([`install-check.log`](../evidence/2026-12-11-install/install-check.log)).

```bash
python3 tools/ofx-install.py install   build/bundle/ReferenceGain.ofx.bundle --into "C:/Program Files/Common Files/OFX/Plugins"
python3 tools/ofx-install.py check     --into "C:/Program Files/Common Files/OFX/Plugins"
python3 tools/ofx-install.py uninstall --into "C:/Program Files/Common Files/OFX/Plugins"
```

On Linux the default folder is `/usr/OFX/Plugins`, on macOS `/Library/OFX/Plugins`
[I - see `host-resolve.md`]; `--into` takes any folder, so a per-host folder such as
`/usr/OFX/Nuke` works the same way.

**`install` refuses what a host would not find.** It checks the rules of section 2
before it copies - the bundle ends in `.ofx.bundle`, `Contents/` exists, one
architecture directory from the list, the module's stem equals the bundle's - and
writes `.ofx-install.json` in the target folder with every file it copied. It goes
through a `.installing` directory and a rename, so a failed copy leaves the previous
bundle in place, and `--force` is required to replace one already there.

**A file staged into a bundle comes from a target that always runs.** A
`POST_BUILD` step hangs off one target, so it fires when that target relinks and not
when the staged file's content changes: a docs-only edit left a stale instructions
file inside a bundle and nothing noticed (**B**, section 8.6). Both staging steps in
`templates/onnx-inference-ofx/CMakeLists.txt` are `add_custom_target(... ALL)` with
`add_dependencies` on the plug-in now, and `tools/check-docs.py`'s
`check_staging_runs_always` refuses a `POST_BUILD` step that copies into a bundle.

**An upgrade mirrors the binary folder and merges the data folder.** `Contents/<arch>`
is exactly what the build produced, so a module the new bundle no longer ships must
not survive the install: the installed `Contents/<arch>` is replaced, not merged.
`Contents/Resources` is not the build's property - a user's converted assets live
there - so an upgrade copies the bundle's files over and keeps anything else,
printing `kept N file(s) in Contents/Resources that the bundle does not ship`. A
reinstall that only added and overwrote would leave a stale module installed
forever, which is the `robocopy /E` failure the third feedback pass reported
(**B**, [`SKILL_FEEDBACK.md`](../evidence/2026-12-10-feedback/SKILL_FEEDBACK.md)
section 8.7). Measured 2026-12-12: a corrupted installed module comes back as the
bundle's bytes and a user file in Resources survives, in one check
([`install-check.log`](../evidence/2026-12-12-installer-mirror/install-check.log)).

**`uninstall` removes exactly what the record lists**, not a guess from the bundle
name, and refuses with `nothing installed: no .ofx-install.json in <dir>` when the
folder was populated some other way - a folder it did not write to is a folder it
does not empty.

**`check` is the did-it-load diagnostic.** It reads the folder the way a host does:
each `*.ofx.bundle`, the architecture directory and the module stem, then it loads
the module and calls `OfxGetNumberOfPlugins` and `OfxGetPlugin` - the first two
entry points every host calls - and prints the identifiers it got back:

```
loaded ReferenceGain.ofx.bundle: 1 plug-in(s): com.ofxplugindeveloper.referencegain
NOT LOADED: nothing installed in ...: no *.ofx.bundle, so a host has nothing to scan
NOT LOADED: ReferenceGain.ofx.bundle: does not load: [WinError 193] %1 is not a valid Win32 application
```

The layout is also caught: `Contents/Win65/`, a module whose stem differs from the
bundle's, or no module at all each print `NOT LOADED:` with that reason and exit 1.
Every refusal is a line, which is the point - the state this replaces is a host that
shows nothing and a user with nothing to read.

`tools/check-install.py` is the harness, and `run-tests.sh` runs it: nine checks that
reject an emptied folder and a module that is not a library, pass a real install, a
load and an uninstall, and reinstall over an installed tree - a corrupted module
must come back as the bundle's bytes while a user file in `Contents/Resources`
stays. It reads the verbs from the tool's own usage line, so deleting `check` fails
the harness instead of leaving a green run.

**What none of this proves.** No host scanned that folder here. `check` says the
module loads and carries the API a host calls first; whether the host lists it is a
host run (`testkit/verify-bundle.bat` tiers 1 to 3). The default folders are host
behaviour, not something this repository can measure.

---

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here
