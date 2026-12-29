# Testing: the layers, cheapest first

L0-L10, what each proves and cannot prove, the failure-injection table, and what this repository actually runs.

<!-- TESTING_STRATEGY.md lines 1-955 -->
## Testing OFX plug-ins

How to test an OFX plug-in well enough to ship it, in the order that catches
failures cheapest-first. This is the "how"; [`checklists.md`](checklists.md)
is the "did you". Every mechanism below is either demonstrated by a test in this
repository (with its measured output) or described with the exact API it needs —
and where nothing here can test it, the section says so instead of implying
coverage.

**The one structural fact to internalise:** an OFX plug-in can be tested in two
very different ways.

| Without a host | Only with a host |
|---|---|
| The maths, packing, tiling, formats | Viewer path vs render-to-file path |
| Registration and ABI (dlopen, exports, struct fields) | Real thread scheduling and `abort()` timing |
| Error codes for bad input | Host image lifetime, caching and refcounting |
| Concurrency of your own state | Crash blacklisting, project save/reload, undo |
| Memory safety, UB, leaks | Per-host quirks (RoD, proxies, colour management) |
| Performance of everything except host calls | Whether the effect looks right on real footage |

A product needs both columns. Most plug-ins that fail in the field pass the left
column perfectly and never ran the right one.

---

## Contents

- [1. The layers, cheapest first](#1-the-layers-cheapest-first)
- [2. L0: separate the maths from OFX](#2-l0-separate-the-maths-from-ofx)
- [3. L1: the artifact, exports, dlopen, struct fields](#3-l1-the-artifact-exports-dlopen-struct-fields)
- [4. L2: static conformance gates](#4-l2-static-conformance-gates)
- [5. L3: a fake host, for action-level tests](#5-l3-a-fake-host-for-action-level-tests)
- [6. L4: image correctness, goldens, references, negative controls](#6-l4-image-correctness-goldens-references-negative-controls)
- [7. L5: memory, UB and leaks](#7-l5-memory-ub-and-leaks)
- [8. L6: concurrency and the thread-safety claim](#8-l6-concurrency-and-the-thread-safety-claim)
- [9. L7: performance, measured or not claimed](#9-l7-performance-measured-or-not-claimed)
- [10. L8: the host acceptance script](#10-l8-the-host-acceptance-script)
- [11. L9: failure injection](#11-l9-failure-injection)
- [12. L10: CI and the release gate](#12-l10-ci-and-the-release-gate)
- [What this repository actually runs](test-runs-and-tools.md#1-what-this-repository-actually-runs)
- [14. Test smells: passing for the wrong reason](#14-test-smells-passing-for-the-wrong-reason)
- [15. L3b: observing a feature that leaves no trace](#15-l3b-observing-a-feature-that-leaves-no-trace)

---

## 1. The layers, cheapest first

| Layer | What it tests | Cost to build | What it catches | Here |
|---|---|---|---|---|
| **L0** core | maths, packing, tiling, formats | minutes | wrong pixels, wrong tensor layout | the templates |
| **L1** artifact | exports, dlopen, plugin struct | minutes | "plug-in does not appear", symbol leakage | the templates: `testkit/`, 3 × (110 + 136 + 160) checks, one pass per host profile (the 136 from a `CPU_ONLY=1` build, so host protocol + CPU path; the 160 are followed by 82 in the tiled-context variant) |
| **L2** static | property types, forbidden calls, bundle layout | minutes | type confusion, spec violations | `test/run-analysis.sh`, [`checklists.md`](checklists.md) §2 |
| **L3** fake host | actions, lifecycle, error codes, params | a day | wrong status codes, crashes on describe/create/render | the templates: `testkit/fake_host.*` |
| **L4** images | goldens, references, geometry matrix | a day | seams, shear, alpha loss, off-by-one | the templates |
| **L5** memory | ASan, UBSan, TSan, valgrind | an hour | UB, leaks, data races | the templates |
| **L6** concurrency | thread-safety claims | an hour | races in per-instance state | kernel reentrancy proven |
| **L7** performance | ms/frame, allocations, peak memory | a day | per-frame allocation, sync stalls | **not measured here** |
| **L8** host | real host behaviour | hours, repeatedly | everything that only a host reveals | **not possible here** |

L0–L6 run on a laptop with no GPU and no host. That is the point: build them
first, because they are the only layers you can run on every commit.

---

## 2. L0: separate the maths from OFX

The single design decision that makes a plug-in testable: **the pixel/tensor work
must not know about OFX.** In this repository that means
`templates/onnx-inference-ofx/src/AiCore.h` contains packing, tiling and
accumulation with no ONNX Runtime types at all — its header says so and points at
the test that exercises it. The CUDA template does the same for kernels:
`templates/minimal-cuda-ofx/src/Kernel.cuh` is includable by a compiler that has
never seen `cuda_runtime.h`, which is what lets `test/kernel_equivalence.cpp`
compile the *real* kernel source on the host.

Tests that follow from this:

- **Round-trip packing** on tight rows, padded rows with a non-zero window origin,
  and a negative row stride — the three OFX cases that shear a naive packer.
- **Alpha pass-through**: write RGB, assert channel 3 is unchanged.
- **Geometry matrix**: 1×1, 3×5, 7×5, 64×3, 3×48, and one large non-power-of-two
  size (1919×1081 is the classic; 1920×1080 hides every stride bug).
- **No writes outside the window**: fill the destination with a sentinel
  (`0x5a` in `kernel_equivalence.cpp`) and assert every byte outside the render
  window still holds it.

If a core function needs a host to call it, the split is wrong — fix the
interface, not the test.

---

## 3. L1: the artifact, exports, dlopen, struct fields

A plug-in that compiles can still be a module the host will not load. Three
checks, all cheap:

**Exports.** Exactly two strong (`T`) dynamic symbols, both registry functions —
and nothing else strong:

```bash
nm -D --defined-only <bundle>/Contents/Linux-x86-64/<Name>.ofx | grep ' T '
# OfxGetNumberOfPlugins
# OfxGetPlugin
```

Measured in this repository: every one of the nine templates reports exactly 2 `T` symbols (the generator's `build.bat` checks the same two exports).
Removing the visibility block from `templates/minimal-cuda-ofx/CMakeLists.txt`
and rebuilding CPU-only reported **663**, because the statically linked Support
library's symbols become visible. That is the failure mode the rule exists to
prevent.

Visibility attributes do not reach **weak template instantiations**: the same
builds also export five weak `W` helpers in `MinimalCudaGain`, six in
`OnnxInference` and five in `ReferenceGain` (`std::vector<OFX::ContextEnum>`'s
`_M_realloc_insert`, …). They are 7–8 defined dynamic symbols, not 2. They cannot
interpose a strong definition, but they are not intended exports either. The
reference plug-in pins the export list with a linker version script
(`templates/minimal-ofx/exports.map`), after which `nm -D --defined-only` has
exactly two rows — see `cmake-and-linking.md` §3.5.

**dlopen and enumeration.** Twenty lines, and it catches the whole class of
"file is in the right place but the host never lists it":

```c
void* h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
int (*n)(void) = dlsym(h, "OfxGetNumberOfPlugins");
OfxPlugin* (*g)(int) = dlsym(h, "OfxGetPlugin");
/* assert n() == 1; then for each plugin assert: */
/*   api == "OfxImageEffectPluginAPI", apiVersion == 1,                */
/*   pluginIdentifier is reverse-DNS and stable,                       */
/*   pluginVersionMajor/Minor are what you intended,                   */
/*   setHost != NULL && mainEntry != NULL                              */
```

On Windows the same twenty lines are `LoadLibraryExW` + `GetProcAddress`, and the
path is built in the same translation unit (`#ifdef _WIN32`), not in a second
copy of the checks:

```c
HMODULE h = LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
int (*n)(void) = (int (*)(void))GetProcAddress(h, "OfxGetNumberOfPlugins");
OfxPlugin* (*g)(int) = (OfxPlugin* (*)(int))GetProcAddress(h, "OfxGetPlugin");
/* same assertions; FreeLibrary instead of dlclose */
```

`LOAD_WITH_ALTERED_SEARCH_PATH` is the Windows equivalent of `$ORIGIN`: it makes
the loader look next to the `.ofx` first, which is how a plug-in finds a runtime
it ships. Measured externally: the ported harness drove a Windows bundle through
the whole protocol with 0 failures **[B]**
([`field-evidence.md`](field-evidence.md) §5).

The `OfxPlugin` fields are the ones a host reads before it calls anything
(`api`, `apiVersion`, `pluginIdentifier`, `pluginVersionMajor`,
`pluginVersionMinor`, `setHost`, `mainEntry`). A null `setHost` or `mainEntry`
means the plug-in will never receive an action.

**Struct field order.** `OfxPlugin` and `OfxHost` are C structs passed across the
ABI; a mismatch is a crash at load, not a compile error. Add a `static_assert` on
`sizeof(OfxPlugin)` if you generate bindings by hand (the Rust template's
approach, if it ever ships, needs exactly this).

**Unload.** Call `dlclose` and re-`dlopen`. Static destructors, cached sessions
and thread-local state all run there; a crash at unload looks like "the host
crashes on quit" to a user.

**Built here.** `testkit/contract_main.cpp` is the shipped version of this
recipe, and the templates run it against the binary their own `build.sh`
produced — it does not link the plug-in, it `dlopen`s it:

```bash
./run-tests.sh        # builds the templates, then runs every suite below
# per template, the step is:
testkit/build-contract-test.sh /tmp/contract_test <openfx-checkout>
/tmp/contract_test build/bundle/<Name>.ofx.bundle/Contents/Linux-x86-64/<Name>.ofx \
  --id com.ofxplugindeveloper.minimalcudagain \
  --param gain:double --param gainAlpha:double --clip Source --clip Output \
  --identity --set gain=2.0 --not-identity-after-set --byte-dst-rejected \
  --concurrency-param gain
```

Measured per host profile (§5), and different per route - §13's table has both
rows. Linux `.sh` route, 2026-11-26: **118 checks, 0 failed** for `ReferenceGain`,
**144** for `MinimalCudaGain`, **168** for `OnnxInference`, plus **90** for the
tiled-context run (`tileSize=16`, `--roi-context-tolerance 0.02`). Windows `.bat`
route, 2026-11-30: **124**, **168** and **154**, the last followed by a 156-check
shipped-model pass and an 88-check tiled pass, because that runner splits them
into steps of their own. Within a route the count is identical for every profile:
the profile changes what the plug-in is told about the host, not what the harness
asks it to do. Three profiles give **354** (118 × 3), **432** (144 × 3) and
**504** (168 × 3) on Linux, **372** (124 × 3), **516** (172 × 3) and **462**
(154 × 3) on Windows - plus, since 2026-11-28, the CUDA runner's 104-check typo
run and, since 2026-12-01, its 128-check hybrid run, which is what turns its
Windows row into **748**; the reference template's
Windows runner adds a fourth 124-check pass with
both capability writes refused (the strict-host paragraph below), which is why its
Windows total is **592** once the 96-check install run is counted - the row in
[`runtime-comparison.md`](runtime-comparison.md) §1. The Windows 172 belong to the
CUDA template's contract, which now also renders RGBA16F and RGBA8; since
2026-12-01 the harness hands it a device pointer and a stream as well
(`--cuda --cuda-stream`), which is the two checks per profile the label assertion
adds - 170 to 172 - and the same 172 on a bundle built with `nvcc` on `PATH`. On a
`CPU_ONLY=1` build, whose launcher symbol and cubin are absent by construction (the build
prints `CUDA launchers: none found (CPU-only build)`, the suite prints `PTX check
skipped: nvcc not on PATH`): not one of those checks was computed by a CUDA
kernel, so they verify the host protocol and
the CPU path of the CUDA template and leave the GPU path **[I]** until
`test/gpu-kernel-test.cu` runs on hardware (§13). The
checks are: the two export symbols; `pluginApi`, `apiVersion`, non-empty
`pluginIdentifier` (stable across a second load), `pluginVersionMajor/Minor`;
non-null `setHost`/`mainEntry`; then a whole `describe → describeInContext →
createInstance → isIdentity → render → destroyInstance → unload` sequence run
**twice in one process**, each time followed by `dlclose`; and finally the
multi-instance block from §8 — a second live instance with a different
parameter value, and one render thread per instance compared against its own
settings.

`--concurrency-param gain` is what makes that last block able to prove isolation:
it gives instance *n* its own `gain`, so pixels that used a neighbour's value fail
by the difference, not by a crash. Without the flag the block still runs, but can
only compare instances that were configured identically.

**A finding from building it, worth knowing before you copy the loop:** the OFX
1.5.1 Support library's `unloadAction()`
(`.ofx-ref/Support/Library/ofxsImageEffect.cpp:2015`–`:2016`) does
`gEffectDescriptors.find(id)` and dereferences the iterator **without checking
for `end()`**. A host that unloads a plug-in it never described therefore crashes
*inside the library*, not in the plug-in. The harness always describes first, and
a second cycle must be a full cycle — `load → describe → … → unload` — not just
`load → unload`. That crash was observed here (SIGSEGV at `mainEntryStr`) before
the second cycle was made complete.

---

## 4. L2: static conformance gates

These are grep-level checks that catch spec violations before any runtime. They
cost seconds and they are the only defence against some classes of bug.

| Gate | Check | Why |
|---|---|---|
| Property types | every descriptor `…Supported` read with `propGetString`; every per-render `…Enabled` with `propGetInt` | the strings/ints split is the most common type confusion ([`reference-projects.md`](reference-projects.md) §3.2) |
| No device-wide sync | `grep -rn cudaDeviceSynchronize src/` returns nothing | forbidden by `ofxGPURender.h:610` |
| No tight-stride assumption | `grep -rn "width \* 4 \* sizeof" src/` returns nothing | shear on padded rows |
| No `stdout` | `grep -rn "printf\|std::cout" src/` (except test code) | invisible in a GUI host |
| Bundle layout | bundle folder, binary stem and `.ofx` suffix agree | host scans that exact path |
| `RUNPATH` | `readelf -d` shows `$ORIGIN`, no build-machine path | plug-in fails on another machine |
| Capability guard | every `setSupportsCudaRender(true)` inside `#ifdef` | advertising what you did not build |

`test/run-analysis.sh` runs cppcheck and `shellcheck -x --severity=style` over its own template — the
output of a full run is [`analysis.log`](../evidence/2026-11-26-linux/analysis.log), and the OpenCL
template's one accepted cppcheck finding is quoted in
[`checklists.md`](checklists.md) rather than left in it.
sources and the scripts, not the repository. Five templates have one as of
2026-11-27, and `static-analysis` in `linux.yml` runs every one of them - the
Vulkan script was the one the job's list had not picked up. A
missing tool is reported as skipped rather than clean: the run ends
`static analysis: incomplete - N tool(s) ran, M skipped`, and
`REQUIRE_ANALYSIS=1` turns that into a failure. The gate list as a whole is
[`checklists.md`](checklists.md) §2.

---

## 5. L3: a fake host, for action-level tests

Everything below L3 tests functions. A **fake host** tests the plug-in as the host
sees it: `setHost` → `load` → `describe` → `describeInContext` → `createInstance`
→ `render` → `destroyInstance` → `unload`. It is the highest-value thing you can
build after the core tests, and it needs no application.

The API is small and fully specified in the headers:

| Piece | Where | Notes |
|---|---|---|
| `OfxHost` — `host` + `fetchSuite` | `.ofx-ref/include/ofxCore.h:42` | the only thing `OfxSetHost` receives |
| `kOfxPropertySuite` / `OfxPropertySuiteV1` | `.ofx-ref/include/ofxProperty.h:18`, `:23` | 8 functions; the first field is `propSetPointer` (`:38`), in declaration order |
| `kOfxImageEffectSuite` / `OfxImageEffectSuiteV1` | `.ofx-ref/include/ofxImageEffect.h:1484`, `:1490` | starts with `getPropertySet` (`:1503`); you need ~10 of these for a render test |
| `kOfxMemorySuite`, `kOfxMessageSuite` | `ofxMemory.h:12`, `ofxMessage.h:14` | a plugin that allocates or logs will fetch these |

What a minimal fake host must do:

1. Own a `std::map<std::string, value>` per property set — enough to answer the
   `propGet*` calls your `describe()` and `render()` make, and to record what you
   set.
2. Return suites from `fetchSuite(host, name, version)` by name and version,
   returning `nullptr` for anything unknown — **and assert that the plug-in copes
   with `nullptr`**, because some hosts do not provide every suite.
3. Create an effect handle, call `mainEntry(handle, kOfxActionDescribe, …)` and
   verify the parameters and clips you declared.
4. Fabricate two images (source and destination) as your own buffers with a
   chosen bounds, render window, `rowBytes` and `kOfxImagePropData`, then call
   `kOfxImageEffectActionRender` and compare pixels.
5. Assert the **status code** for every failure path: unsupported pixel depth,
   null clip, missing parameter, bad model path. A plug-in that returns
   `kOfxStatOK` on failure is invisible in a host.
6. Publish the properties the Support library validates **at load**, before the
   plug-in is asked for anything, because a missing one is reported as a plug-in
   failure and names no property. The set an OFX 1.4 plug-in may read: on the
   host, `kOfxPropType` = `kOfxTypeImageEffectHost`, name and label,
   `kOfxPropAPIVersion`, `kOfxPropVersion`, `kOfxPropIsBackground`,
   `kOfxImageEffectHostPropIsBackground`,
   `kOfxImageEffectPropSupportedComponents`,
   `kOfxImageEffectPropSupportedContexts`,
   `kOfxImageEffectPropTemporalClipAccess`,
   `kOfxImageEffectPropSupportsStrChoiceAnimation`,
   `kOfxParamHostPropMaxParameters`, `kOfxParamHostPropMaxPages` and
   `kOfxParamHostPropPageRowColumnCount`; on each instance,
   `kOfxImageEffectPropPluginHandle`, `kOfxPropIsInteractive` and
   `kOfxImageEffectInstancePropEffectDuration`; on each image and render,
   `kOfxImageEffectPropPixelDepth`, `kOfxImageEffectPropComponents`,
   `kOfxImageEffectPropPreMultiplication` and `kOfxImageEffectPropRenderScale`.
   `testkit/fake_host.cpp` now publishes every property in that list: the
   paged-layout numbers and the StrChoice pair on the host, the plugin
   handle and the effect duration on each instance, `kOfxPropIsInteractive`
   in the render and isIdentity arguments, and the image properties it
   already carried. The contract suite asserts them from the plug-in's side,
   through the property suite rather than through the harness's own
   bookkeeping ("host publishes the properties a probing plug-in reads",
   [`host-properties.log`](../evidence/2026-11-30-windows/host-properties.log)).
   Six host builds in an external project failed in six different
   suites before the list existed, each message naming the plug-in rather than
   the property
   ([`skill-feedback-sam3.txt`](../evidence/2026-11-30-feedback/skill-feedback-sam3.txt) G1)

What a fake host cannot prove, and must not be credited with: real host image
lifetimes and caching, real thread scheduling, host-specific RoD/proxy behaviour,
colour management, and anything GPU (a fake host has no device pointers).

**One host shape is not "the host".** For a long time the harness presented one
shape - `supportsTiles=1`, `supportsMultiResolution=1`, `temporalClipAccess=1` -
and every plug-in was therefore only ever seen by a host that could tile. Real
hosts disagree, and the disagreement is dumped: `openfx-misc`'s
`README-hosts.txt` records Resolve Lite 16 as API 1.4 with `supportsTiles=0`, and
Nuke 10 as API 1.2 with tiles and temporal access. Three profiles now present
three shapes:

| `--host-profile` | API | tiles | multi-resolution | temporal access | background | from |
|---|---|---|---|---|---|---|
| `nuke` (default) | 1.2 | 1 | 1 | 1 | 0 | the dumped Nuke 10 shape: a full host with a UI |
| `resolve` | 1.4 | 0 | 0 | 0 | 0 | the dumped Resolve Lite 16 shape: no tiles, and the free version has no temporal access either |
| `natron` | 1.5 | 1 | 1 | 1 | 1 | `NatronRenderer`: a background renderer, `kOfxImageEffectHostPropIsBackground=1`, no UI to talk to |

Every suite runs the contract once per profile, because OFX allows one host per
process - `OfxSetHost` ignores every call after the first, so the second shape is
a second process, not a second flag. Only the capabilities the plug-in reads
change; every window, RoI and pixel check is the same in every run, because a
host with `supportsTiles=0` still renders a window smaller than the frame when
its own region of definition is smaller. A run prints which shape it presented,
and the harness asserts that every property the shape carries reached the
property set - the four booleans and the API version - before it judges anything
else: a profile that half-applied would turn every later failure into a plug-in
accusation. The API version is a shape field for that reason: the dumps give
Nuke 10 1.2 and Resolve Lite 16 1.4, so a plug-in that branches on the number now
meets both instead of meeting 1.5 three times. `natron` keeps 1.5 because
`README-hosts.txt` has no dump for it - a gap in the evidence, stated rather than
filled with a guess.

**A host that refuses a property is a shape too.** A profile changes what a host
declares; `--reject-property NAME` (repeatable) changes what it *accepts*. Resolve
21.2.0.5 answers a write of `kOfxImageEffectPropCPURenderSupported` with
`kOfxStatErrUnknown`, the support library raises `PropertyUnknownToHost`, the write
propagates out of `describe()`, and the host reports `kOfxStatErrMissingHostFeature`
and creates no instance at all - in Resolve that reads "error code 4"
([`onnx-describe-resolve.log`](../evidence/2026-11-27-windows/onnx-describe-resolve.log)).
The plug-in keeps its `try`/`catch` around that write for exactly this host, and
until now no suite entered the `catch`: a fake host that stores every write cannot
distinguish a guarded capability write from one that was never guarded. The switch
closes that hole. The harness prints every name it will refuse (`host refuses a
write of …`) before the plug-in is loaded, so a typo in the list is a loud no-op
rather than a green run that tests nothing; both spellings are accepted, because
the headers say `kOfxImageEffectPropCPURenderSupported` and the property suite sees
`OfxImageEffectPropCPURenderSupported`. The two capabilities a refused host cannot
see are judged differently: `descriptor: CPURenderSupported refused by this host,
the plug-in still described` replaces the usual "the descriptor declares it" check,
since the host, not the plug-in, is why the property is absent. The reference
template's suite runs a fourth pass this way
([`strict-host.log`](../evidence/2026-11-27-windows/strict-host.log)): **118 checks,
0 failed** with both capability writes refused, while the same pass against a copy
with the guard deleted fails at **15 checks, 1 failed**, `FAIL kOfxActionDescribe:
kOfxStatErrMissingHostFeature` - the Resolve symptom reproduced in this repository.
The other four templates carry the same guard around the same two writes: `minimal-opencl-ofx` passes its own suite (118 x 3, the 29-check path test, the forced-CPU run's 94 and 38 device checks), `minimal-vulkan-ofx`, added the same day, has the identical `try`/`catch` at its capability write (`src/Plugin.cpp`, the `propSetString` for `kOfxImageEffectPropCPURenderSupported`) and its suite passes **899** checks (§13), and both remaining templates were recompiled on 2026-11-27, after the reference template's guard was repaired, so this claim rests on five builds and not two. `minimal-cuda-ofx` built with `nvcc` and put 7 cubins in the bundle ([`guard-recheck-cuda-build.log`](../evidence/2026-11-27-windows/guard-recheck-cuda-build.log)); `onnx-inference-ofx` built on its CPU path, because no `onnxruntime_providers_cuda.dll` sits beside the runtime it was pointed at ([`guard-recheck-onnx-build.log`](../evidence/2026-11-27-windows/guard-recheck-onnx-build.log)). Both builds exit 0. What that proves is that the guard compiles and the bundles link - only the reference template's fourth pass actually refuses a capability write.

**A reference per platform, a tolerance per reference.** A single
`--golden-tolerance` on the command line is one global decision, so every
platform and provider gets the same loosened rule. The harness resolves the
reference instead: `name-<platform>.ext` when that file exists (`windows`,
`macos`, `linux`, known at compile time), else `name.ext`. The bound belongs to
the reference too - `name.<fuzz>.fuzz` holds one number, read with `--fuzz cpu`
or `--fuzz cuda`, with `#` comments allowed - so the CPU reference keeps its
**exact** demand and only the reference a device cannot reproduce bit for bit
says `1e-05`. The run prints both decisions (`reference: …`, `tolerance: …
(from …)`), and the CLI flag still overrides for a one-off. A sidecar that
cannot be parsed is an error, not a quiet fallback to exact.

**The comparator has its own test.** A check is not trusted until it has been
seen failing on a defect it exists to catch, so `testkit/selftest-compare.sh
[.bat]` runs the truth table against the same function the render check uses:
identical passes; a sub-LSB pixel fails exact and passes `1e-5`; a large
deviation fails even a loose bound; every pixel just under the bound passes and
just over fails; a reference of the wrong size is a categorical failure; NaN or
infinity fails at any bound; a reference corrupt at one pixel must fail; the
platform variant wins over the generic file; the sidecar supplies the bound; the
CLI overrides it. Neutering the comparator (returning "identical" always) makes
seven of the thirteen cases fail - that run is the negative control, logged in
`../evidence/2026-11-25-windows/selftest-compare.log` and repeated by
`./run-tests.sh`.

**`SUITE_THREADS=random`.** Every suite passes `--concurrency-threads` to the
harness (4 by default). With `SUITE_THREADS=random` it draws 1-4 per run, the
way FATE's `threads=randomN` does: not for determinism, but so that a race has
to show up in some run rather than in the one configuration someone hard-coded.

The Windows run that exercised the mode against its default is [`opencl-suite-threads.log`](../evidence/2026-11-27-windows/opencl-suite-threads.log).

**Layout is a bound, not a pixel value.** "The frame changed" is satisfied by an
overlay that is mirrored, clipped or drawn outside the area you meant, which is
exactly how a full-page card reached a host upside down while every OFX check was
green **[B]**. Assert where ink may *not* be: it stays inside the panel, both
columns carry ink (one clipped column passes a single "something was drawn"
check), nothing crosses the right edge, and a small canvas takes its short
branch. Give the harness a **size** as well: `contract_test --src/--golden
/--size WxH` renders at the size you name, because every size-dependent feature
— a label at the frame edge, a wrapped readout, a full-page overlay — is
otherwise only ever exercised at the default 64×48 image. A 1280×720 help page
auto-shrunk into 320×240 is correct behaviour that hides the layout bug.

**Built here: `testkit/`.** The SDK does not give you a host — `.ofx-ref/Support/`
contains the plug-in-side library, the sample plug-ins and `PropTester`, which is
itself a plug-in (it builds via `add_ofx_plugin`). So the host was written, once,
and the templates share it rather than each carrying a copy.

### 5.1 What is in it

| File | Lines | What it is |
|---|---|---|
| `testkit/fake_host.h` | public API | `FakeHost` plus the image options (padding, negative pitch, byte destination, an inset source region of definition) |
| `testkit/fake_host.cpp` | ~3,000 | the five suites + message suite, the object model (descriptor, instance, clips, parameters, images), and the host-stream probe of `cuda-streams-and-memory.md` §2 |
| `testkit/contract_main.cpp` | ~2,950 | the checks and the loader (`dlopen`/`LoadLibraryExW`); `contract_cli.cpp/.h` holds `Spec` and argument parsing, `contract_metrics.cpp/.h` the golden comparison and metrics |
| `testkit/build-contract-test.sh` | ~50 | compiles the harness modules and `contract_main.cpp` into one binary; finds headers from the template's `CMakeCache.txt` |
| `testkit/negative-controls/` | 6 stubs + 1 twelve-way | deliberately broken plug-ins that prove the harness fails, plus one ROI stub built plain or internally tiled with the context read or ignored, twice more for the label check (`-DNO_LABEL` never writes it, `-DWITH_LABEL` does), once that draws a mark (`-DDRAW_MARK`), and once that answers `GetRegionsOfInterest` with the request itself (`-DROI_SELF`, a global effect), and once that answers `NoSpatialAwareness` with `false` (`-DSPATIAL_FALSE`, the only build that passes the descriptor check with `--spatial-aware`). The third stub is the temporal pair: `stub_sequence.c` reads gain at the frame's time, and `-DTIME_BLIND` reads the current value instead; `-DNEIGHBOURS` makes the same source fetch the frames at t-1 and t and write their mean, and `-DNEIGHBOURS -DTIME_BLIND` fetches the current frame twice. The next two are the failure injections of §11: `stub_cuda_alloc.c` fails the first device allocation the way `cudaMalloc` does and answers `kOfxStatGPUOutOfMemory` with a line (`-DSILENT` returns the wrong status and says nothing), the allocation itself simulated because no CUDA runtime is linked; `stub_bad_deps.c` imports `ofx_testkit_helper` from `library_helper.c` built beside it, so the module loads while that library does and is refused once the file is replaced with something that is not a shared object |
| `testkit/run-negative-controls.bat` | ~295 | the same thirty-five controls on Windows: `cl /LD /TC` DLLs with `/link /EXPORT` for the two entry points (a PE image exports nothing by default), the harness from `build-contract-test.bat`, and the varying source fixture written by PowerShell and size-checked; `./run-tests.sh` runs it there |
| `testkit/run-negative-controls.sh` | ~392 | builds the thirty-five controls, asserts each fault is rejected with the right message **and** that the context-reading, label-writing, clip-re-reading and time-aware builds pass while the mark build passes only in the bottom-up layouts, the clip-caching build fails on the second media id and the time-blind build's frame is bit-identical to the previous one |

Coverage, precisely: all **18** `OfxPropertySuiteV1` functions (including the `*N`
and `propGetDimension` variants), all **13** `OfxImageEffectSuiteV1` functions,
all **18** `OfxParameterSuiteV1` functions, all **9** `OfxMultiThreadSuiteV1`
functions (`multiThread` with real workers, real mutexes), both memory functions,
and `message`. `OfxProgressSuiteV1` is served and a fetch of version 2 returns
`nullptr`, so the V2-then-V1 fallback is the path under test; `fetchSuite`
returns `nullptr` for everything else — so a plug-in that fetches another
optional suite is exercised against a host that does not have it.

It drives, in one process and twice over:

```
setHost → load → describe → describeInContext → createInstance
        → isIdentity → [set parameters] → isIdentity → render
        → destroyInstance → unload → dlclose
```

and asserts, beyond status codes: the requested context appears in
`kOfxImageEffectPropSupportedContexts`; `kOfxImageEffectPluginRenderThreadSafety`
is one of the three legal values; every expected parameter exists **with the
declared type**; every expected clip exists; `isIdentity` returns the source clip
at neutral settings and `kOfxStatReplyDefault` once a setting changes the output;
`render` writes the expected pixels (a scale of the source, or a golden file); a
byte destination is rejected with `kOfxStatErrUnsupported`; and a render window
the source region of definition does not cover is rejected with
`kOfxStatErrValue` instead of dereferencing the `nullptr` that
`Image::getPixelAddress()` returns outside the bounds, and the destination is
compared pixel for pixel across that rejected render, so a plug-in that writes
part of the frame and still reports an error fails the test. The write side is
checked the same way: a destination region of definition that does not cover the
window is refused too, and the plug-in must leave every pixel alone — otherwise
the frame would be written outside the buffer the host handed over, which no
host can detect afterwards.

The region-of-interest question is asked and answered too. `--roi-expand N`
sends `kOfxImageEffectActionGetRegionsOfInterest` for a region inside the frame
and for the frame itself, then requires the source RoI to be the requested
region grown by `N` and clamped to the source region of definition. A plug-in
that answers `kOfxStatReplyDefault` — it never reported a region — fails the
first check by name, because a silently shrunken RoI costs pixels at the frame
border and nothing else notices.

A rectangle is a promise about pixels, so `--roi-context` tests the pixels. It
renders the whole frame, then a window inset by three pixels, and requires the
overlap to be **bit-identical** to the whole-frame render: the plug-in said which
neighbours it reads and the host handed them over, so the arithmetic has to reach
the same result. It then repeats that window against a host that ignores the
declaration (`FakeHost::setSourceCroppedToWindow`, which publishes the source
cropped to the window), and requires the same pixels to **differ** — otherwise
the first comparison could pass without anything outside the window ever being
read. Measured: without the declaration honoured the first difference sits at
pixel (3,3), the window's own border.

This runs twice. With the plug-in's default tile size the window goes through the
model in one pass and the comparison is exact. The second run sets `tileSize=16`,
so the same 64×48 window goes through `RunTiled` and the frame is assembled from
overlapping data rects whose disjoint cores are stitched; there the check is a
**bound**, `--roi-context-tolerance 0.02`, because the model's own per-tile
arithmetic need not group a neighbourhood in the same order as the whole-frame
call, and bit-equality is not something the harness can promise by construction.
The bound is justified by measurement on this model, not by taste: with `halo=2`
the tiled render deviates by **0** from the whole-frame render (the cores are
disjoint and agree bitwise when the halo covers the receptive radius),
and with the context gone — `halo=0`, or a host that supplies only the window —
by **0.1875**. 0.02 sits an order of magnitude below the failure and at the same
threshold `onnx-template.md` §1 uses for the halo ladder, so a plug-in
that drops its context fails the tiled run too rather than sneaking under a loose
bound.

### 5.2 How to reuse it for your own plug-in

1. Copy `testkit/` into your repository (it is self-contained; it needs only the
   OFX headers and `-ldl`).
2. Build it: `testkit/build-contract-test.sh out/contract_test /path/to/openfx`.
3. Call it from your test script with your own expectations:

```bash
out/contract_test out/MyPlugin.ofx \
  --id com.example.myplugin --version 1.0 \
  --param gain:double --param mode:string \
  --clip Source --clip Output \
  --identity --set gain=2.0 --not-identity-after-set --byte-dst-rejected
```

4. For an image effect whose output you can compute independently, add
   `--src input.bin --golden expected.bin --size 640x480` (planar float32,
   3 channels). The render is then compared bit-for-bit against a file the
   plug-in did not produce.
5. Edit the expectations when your declarations change — that edit is the point:
   a parameter that silently changes type is exactly the bug the harness exists
   to catch.

### 5.2.1 A model that produces objects: compare per instance, never by union

A segmentation or matte model is asked a per-object question, and the cheapest
check answers a different one. The feedback behind the matte case in §6 had a matte
covering 99.8 % of every frame: the *union* of all instances agreed with the
reference almost perfectly while the per-query masks were wrong, and a "100 % of
pixels changed" assertion passed the run. Union IoU is also the statistic most
easily satisfied by accident - merge two touching instances and the union is
byte-identical.

`tools/compare-instances.py` is the gate shape that can fail. Its golden is JSON
(`{"frame": [w, h], "instances": [{"id", "score", "mask"}]}` with one 8-bit PGM
per instance, paths relative to the file), so a dump from a training framework
fits as long as those fields exist. It reports the union *alongside* the
per-instance numbers, and fails on: a frame mismatch, a different instance count,
an instance below `--iou`, and a produced mask with no counterpart. Matching is by
best IoU with ties broken by id, so swapping two instances is not an error while
losing one is.

Its six self-test cases are the point: identical sets pass, two instances merged
into one fails while the union stays 1.0000, a duplicated mask fails on the count
with every IoU at 1.0000, a one-pixel shift passes at 0.8889, a swap passes, and a
two-thirds-missing instance fails at 0.3750 (**V**,
[`../evidence/2026-12-01-windows/instance-iou.log`](../evidence/2026-12-01-windows/instance-iou.log)).
What it does not have is a real reference dump: none exists in this repository,
and the inference template's output is a frame rather than a set of masks, so the
tool is a gate waiting for a model whose head produces instances - it is not wired
into any suite, and nothing here claims a segmentation model was verified.

### 5.3 Proof that it can fail

A harness that has only ever passed is untested. Sixteen controls, run by
`testkit/run-negative-controls.sh`, with `testkit/run-negative-controls.bat` as
the Windows counterpart. `./run-tests.sh` runs each on its own platform as the
last stage before the summary, and names the skip when no C compiler is present.
Both exit 0 only when every fault is caught, so the expected failures are
asserted rather than left to turn a run red:

```
--- negative control: describe returns kOfxStatReplyDefault ---
  ok 14 - kOfxActionLoad
  FAIL kOfxActionDescribe: kOfxStatReplyDefault
  contract_test: 15 checks, 1 failed
  caught (exit 1) with: FAIL kOfxActionDescribe: kOfxStatReplyDefault

--- negative control: parameter declared with the wrong type ---
  ok 19 - param 'gain' declared
  FAIL param 'gain' type: OfxParamTypeInteger (expected OfxParamTypeDouble)
  contract_test: 20 checks, 1 failed
  caught (exit 1) with: FAIL param 'gain' type: OfxParamTypeInteger (expected OfxParamTypeDouble)

--- negative control: declared context region ignored by render ---
  ok 25 - roi context: whole-frame render
  ok 26 - roi context: destination is readable
  ok 27 - roi context: render of an inset window
  FAIL roi context: the inset window matches the whole frame bit for bit:
       max deviation 0.201604 at pixel (60,3) channel 1: 0.475372 vs 0.273769,
       which the exact check does not allow
  contract_test: 28 checks, 1 failed
  caught (exit 1) with: FAIL roi context: the inset window matches the whole frame bit for bit

--- negative control: declared context region honoured by render ---
  ok 61 - roi context: the inset window matches the whole frame bit for bit
  ok 62 - roi context: render of the same window without a context region
  ok 63 - roi context: without a context region the same window differs
  contract_test: 66 checks, 0 failed
  passed, as a plug-in following the pattern must

--- negative control: internally tiled render ignores the declared context ---
  ok 25 - roi context: whole-frame render
  ok 26 - roi context: destination is readable
  ok 27 - roi context: render of an inset window
  FAIL roi context: the inset window stays within the tolerance of the whole frame:
       max deviation 0.375716 at pixel (31,31) channel 2: 0.920962 vs 0.545246
       (tolerance 0.020000)
  contract_test: 28 checks, 1 failed
  caught (exit 1) with: FAIL roi context: the inset window stays within the tolerance of the whole frame

--- negative control: internally tiled render honours the declared context ---
  ok 61 - roi context: the inset window stays within the tolerance of the whole frame
  ok 62 - roi context: render of the same window without a context region
  ok 63 - roi context: without a context region the same window leaves the tolerance
  contract_test: 66 checks, 0 failed
  passed, as a plug-in following the pattern must

--- negative control: label parameter declared and never written ---
  ok 23 - kOfxImageEffectActionRender
  FAIL label parameter 'provider' = "CPU (declared, never written)": the plug-in
       never wrote it; what is shown is the declared default, which is not
       evidence that anything ran
  contract_test: 24 checks, 1 failed
  caught (exit 1) with: FAIL label parameter 'provider' =

--- negative control: label parameter written by the plug-in ---
  ok 24 - label parameter 'provider' = "CPU (stub, written by render)"
  ok 52 - label parameter 'provider' = "CPU (stub, written by render)"
  contract_test: 52 checks, 0 failed
  passed, as a plug-in following the pattern must

--- negative control: mark drawn in a bottom-up frame arrives where the frame says ---
  ok 28 - overlay mark at (24,8)
  contract_test: 64 checks, 0 failed
  passed, as a plug-in following the pattern must

--- negative control: mark drawn into a top-down frame is mirrored ---
  FAIL overlay mark at (24,8): the mark is at the mirrored row: the rasteriser
       assumed the pointer's first row is the frame's top
  contract_test: 28 checks, 1 failed
  caught (exit 1) with: FAIL overlay mark at (24,8)

negative controls: every fault detected, the pattern still passes, harness is not a rubber stamp
```

The ROI pairs are the interesting ones, because a single build could not prove
either: the same C stub (`stub_roi_context.c`) applies a 3×3 box filter and
differs only in whether it clamps its taps to the published source bounds or to
the render window. Built with `-DIGNORE_CONTEXT` it must fail the bit-for-bit
check at the window's own border; built as is, it must pass the whole harness.
With `-DTILED` the stub splits the window into 32-pixel cores and gives each two
pixels of context, so the same difference now shows up at a tile boundary inside
the window and must fail the tolerance check (`--roi-context-tolerance 0.02`,
measured 0.3757 against the bound). All four runs use a generated, varying source
fixture — over the harness's default constant colour a box filter has no seam to
find and the controls would pass for the wrong reason.

The first stub answers `kOfxActionDescribe` with `kOfxStatReplyDefault`; the
second declares `gain` as `OfxParamTypeInteger`. Neither is caught by a compiler
and neither crashes — only reading the status code and the declarations catches
them, which is the difference between this layer and L0.

### 5.4 What the fake host still cannot prove

1. **The multi-resolution and tile protocol.** It never sets
   `kOfxImageEffectPropTilesRoD` and never slices a render window, so a
   `setSupportsTiles(true)` path is untested here.
2. **Clip preferences and host scheduling.** `getClipPreferences` and per-clip
   depths/PARs are not exercised; `multiThread` runs real workers (up to four),
   which is a host-shaped pool rather than a scheduler, and the worker threads
   of `renderConcurrently` start together by construction rather than with a
   host's scheduling. Concurrent renders of
   **different instances** are exercised (§8); the same instance from several
   threads is only run for a plug-in that declares `eRenderFullySafe`.
3. **How a real host reports errors.** The message suite only records strings —
   nothing here proves an error reaches a user. The progress suite now records
   the bar, its updates and both stop paths (§5), but that is the suite contract
   against a fake host, not a real host's Cancel button or abort timing.
4. **A real host's sequence.** The fake host keys a numeric parameter and reads
   it at `kOfxPropTime` (§11's time-blind control is what proves the read), but
   no host application has been driven across more than one frame: `tests/resolve/`
   renders a single still. What Resolve or Nuke does with an animated parameter
   over a frame range is still an inference from OFX, not a run.

---

## 6. L4: image correctness, goldens, references, negative controls

Three independent techniques, in increasing order of value:

**Committed goldens with provenance.** `templates/onnx-inference-ofx/models/`
holds a 611-byte ONNX model and a 36 KB golden generated by the Python ONNX
Runtime (`tools/make-testmodels.py`). The test needs no network, no Python and no
download; the provenance is in the generator, so the golden is not a copy of the
code under test. Measured: the C++ path is **bit-identical** to that golden
(`max |diff| = 0`).

**A reference implementation you can argue with.** The CUDA template compares
three things: the vec4 kernel, the scalar kernel, and a plain CPU
reference loop — byte for byte, over widths 0–63 (every residue mod 4), heights
1/2/3/5, three pitches including one not 16-byte aligned, two base alignments,
and nine window origins. Measured: **3,240 emulated grid launches**
(vec4 = 1,152, scalar = 2,304), 0 failures, plus the sentinel check that nothing
outside the window was written
([`suites.log`](../evidence/2026-12-03-linux/suites.log)).

**Negative controls.** A test that cannot fail is decoration. The inference
template runs the same tiled comparison with `halo = 0` and asserts it
**disagrees** with whole-frame inference; measured deviation **0.263276**. If
that number ever drops to zero, the halo is no longer doing anything and the
positive test has stopped proving anything. Add this control to any test whose
pass condition is "A equals B".

**Metrics beyond a maximum deviation.** A pixel bound says *some* pixel moved;
it does not say how much of the image changed. The contract harness now reports
both: `--psnr-min D`, `--ssim-min D` and `--json FILE` in
`testkit/contract_main.cpp`, over exactly the two frames the byte comparison
already read, so a number and the run that produced it are the same check. PSNR
is `10·log10(peak²/MSE)` over RGB with `peak` the **larger magnitude in either
frame** (written into the report), because a highlight above 1.0 otherwise scores
against a scale the image does not use; SSIM is single-scale on luma
(0.299/0.587/0.114) with an 8×8 box window stepped 4 pixels and
`C1=(0.01L)²`, `C2=(0.03L)²` - it is not MS-SSIM and not LPIPS, and the tree has
no learned metric. `--metrics-only` relaxes the byte bound for a lossy path; the
metric bounds still apply, and a failure names its number (`golden psnr 60.172 >=
99 dB`). Three self-test cases in `--selftest-compare` keep the arithmetic
honest: an inverted frame must score a negative SSIM rather than a near-perfect
one, the same inversion still needs a finite PSNR, and a one-pixel shift must
lose SSIM without becoming a different number.

**Ten fixtures and thresholds measured, not chosen.** `tests/fixtures/` holds a
gradient, a hard edge, a 2-pixel checker, a fixed-hash noise field, a soft disc
written as premultiplied colour, a premultiplied ramp, an 8.0 highlight, six
wide-gamut blocks, a 37×23 image of `0/1/65504/6e-8/-1`, and a 37×23 ramp with
one zero column - planar RGB floats, the same format `--src`/`--golden` read, with
`manifest.json` and a SHA-256 per file and `tools/make-fixtures.py` (`--check`
re-derives and compares) as their provenance, the way the ONNX golden beside its
generator works. `tools/check-fixtures.py` runs the matrix against
`tests/fixtures/thresholds.json`: each floor is the **tighter of two measured
losses** for that fixture - an 8-bit round trip and a twice-applied 3×3 box -
truncated to whole decibels (SSIM added only where that path actually lost SSIM),
and the file records both measurements, a `witness` flag and a sentence saying
why. Measured 2026-12-04: gradient 58 dB against a 54.47 blur, edge 78 against
24.49, texture 60 against 8.60, noise 58 against 13.93, transparent 61 against
52.03, premultiplied 59 against 56.42, HDR 33 against a 26.83 8-bit round trip,
wide gamut 18 (the 8-bit path is lossless there), extreme 9 against 7.78, odd 59
against 25.17 - nine of the ten floors have a degradation that scores below them,
which is what makes each a check rather than a number. The matrix passes 10/10
on an identity render, fails `hdr` and `extreme` when the measured 8-bit path is
the reference, and `--psnr-min 99` fails with its measured 60.172: before the
change all three flags were `unknown argument` and the same comparison printed
a pixel index and nothing else ([`before.log`](../evidence/2026-12-04-fixtures/before.log),
[`after.log`](../evidence/2026-12-04-fixtures/after.log)). What it does not
prove: the reference is RGB, so transparency is carried as the colour a
compositor hands over rather than as a fourth channel; the fixtures are a CPU
identity render, so no GPU-versus-CPU or model-output path is bounded yet; and a
universal threshold stays rejected (`competitive-analysis.md` §9) - the floors
differ by more than 60 dB between classes. In CI the `bench` job builds the
harness and runs the matrix on every push (run `47363196788`, job `145145931148`:
ten rows, `10 fixture(s) within their recorded floors`,
[`ci-bench.log`](../evidence/2026-12-04-fixtures/ci-bench.log)).

**Extended metrics and material (backlog row 167).** `tools/check-fixtures.py
--compare DST REF` compares raw planar RGB/RGBA and PFRAME files: MAE, RMSE,
PSNR, SSIM, per-channel R/G/B/A values, alpha error against opaque 1.0, boundary
error, integer-shift alignment and temporal delta with `--prev` / `--prev-reference`.
Limits come from `tests/fixtures/extended-thresholds.json` (`identity`,
`quantise8-gradient-32x24`, `quantise8-hdr-32x24`), with measured values beside
outward-rounded limits, and the command accepts `--metrics-thresholds` and
`--profile`. The contract harness JSON also reports MAE, RMSE, per-channel and
alpha metrics. `tools/make-fixtures.py --extended DIR [--large]` writes generated
material for odd sizes, alpha, 8/16-bit depth, HDR, padded PFRAME rows, partial
windows, alignment, boundary, temporal flicker and 4K/8K frames; the large frames
are generated and size-checked, not metric-measured. The self-test has 32 cases
with a seeded failure for each metric; `--compare` refuses to run without
`--metrics-thresholds` and a profile; measured thresholds are committed in
`extended-thresholds.json`. Host-rendered and GPU/device frames remain untested
here. Evidence: [`checks.log`](../evidence/2026-12-29-parallel/checks.log).

Additional cases worth covering:

| Case | Assertion |
|---|---|
| Alpha | channel 3 unchanged after render |
| Identity | neutral params return the source clip and no render work |
| Determinism | same input twice → byte-identical output |
| Odd sizes | 1×1, 3×5, 7×5, 64×3, 3×48, 1919×1081 |
| Padded / flipped | padded `rowBytes`; negative `rowBytes` |
| Tolerance | bit-exact where the code path is identical; a written threshold + ULP budget where it is not (GPU vs CPU) |

The tolerance policy must be **written down next to the test**. "Within 1e-5" is
a decision; a bare `EXPECT_NEAR` is not. Two forms are in the tree now:
`tests/bench/cpu-baseline.json` carries its tolerance in the file, and
`tests/fixtures/thresholds.json` carries each floor beside the two measurements
it came from, so a reader can see the distribution rather than a preference.

---

## 7. L5: memory, UB and leaks

| Tool | Command | Catches | Cannot see |
|---|---|---|---|
| ASan + UBSan | `SANITIZE=address,undefined ./test/run-tests.sh` | heap overflows, use-after-free, signed overflow, misaligned access | host-visible leaks (images you never released) |
| TSan | `SANITIZE=thread ./test/run-tests.sh` | data races in your per-instance state | races inside the host |
| valgrind | `RUN_VALGRIND=1 ./test/run-tests.sh` | uninitialised reads, leaks, invalid frees | CUDA/GPU allocations |
| valgrind, contract | `RUN_VALGRIND=1 ./test/run-tests.sh` (step 5) | the same, but over `dlopen` + describe + render paths a unit test never reaches | allocations made by the host application |
| allocation counter | global `operator new` counter around a render | per-frame allocation (a performance bug with a memory symptom) | allocations inside a runtime you link |

Measured here: the CUDA template's suite is clean under ASan/UBSan and under
valgrind (`ERROR SUMMARY: 0 errors from 0 contexts`), for the kernel harness
**and** for the contract harness. The inference template's contract harness is
clean under ASan/UBSan (every check, no sanitizer report) and under
valgrind: `0 errors from 0 contexts`, `definitely lost: 0 bytes`,
`indirectly lost: 0 bytes`, with 15,965 bytes still reachable in 21 blocks —
that is ONNX Runtime's process-lifetime arena plus the Support library's static
descriptors, not a leak, which is why the memcheck step uses
`--errors-for-leak-kinds=definite`.

**A report from a prebuilt library is not yours to fix, but it is yours to
name.** The inference template links ONNX Runtime as a prebuilt, uninstrumented
`.so`, so TSan cannot see the handoff inside its thread pool: an allocation the
session thread makes (`operator new`, which TSan intercepts) freed on a pool
thread (`operator delete`, also intercepted) reads as a race with no frame of
this repository's code in either access, and the runtime's global mutex - locked
inside the library through libc's own entry point, unlocked through the
interceptor - reads as an unlock of an unlocked mutex. `testkit/tsan.supp` names
that one library and carries the measurement; the inference suite exports it and
prints `TSAN_OPTIONS`, so a log says what the run was allowed to ignore
([`tsan.log`](../evidence/2026-12-03-thread-sanitizer/tsan.log), whose six runs
that load the runtime print `ThreadSanitizer: Matched 1 suppressions` /
`1 mutex:libc.so.6`). The reference and CUDA suites never load the runtime, so
their runs are unsuppressed - and a race in this repository's own code is still
reported: the fake host's `Impl::clDstWritten`, written by every render worker,
was found exactly this way and is `thread_local` beside `tlsImages` now.

Two things ASan will never see, and you must test instead:

- **Host image handles.** `fetchImage()` returns an owned reference; a leaked one
  is a leak *in the host*, and the host will eventually stop rendering. Test it by
  counting fetch/release pairs in a fake host, or by watching a host's memory over
  a long playback.
- **Device memory.** Only `compute-sanitizer` (NVIDIA) or the platform equivalent
  sees that, and only for the code you actually launch.

---

## 8. L6: concurrency and the thread-safety claim

The claim and the test must match. `kOfxImageEffectPluginRenderThreadSafety`
(`ofxImageEffect.h:629`, default instance-safe) has three values, and each maps to
a test:

| Claim | What must be true | Test |
|---|---|---|
| `eRenderUnsafe` | nothing beyond one render at a time | no test needed; the host serialises |
| `eRenderInstanceSafe` | per-instance state is safe, instances are independent | N instances rendered on N threads; output byte-identical to serial |
| `eRenderFullySafe` | the **same** instance may render concurrently | all buffers keyed per render; TSan clean under that load |

The first two rows are now code, not advice. `contract_test` creates a second
instance while the first is live, gives each its own value for
`--concurrency-param`, renders both, and compares each frame with its own
settings; then it renders one frame per instance from one thread per instance
(`renderConcurrently`) and repeats the comparison, with a worker's own
source/destination images so a race found there belongs to the plug-in.
`eRenderFullySafe` selects the same instance for every worker instead. An
`eRenderUnsafe` plug-in gets a named skip, not a silent pass.

Measured here: `ReferenceGain`, `MinimalCudaGain` and `OnnxInference` (all
declaring `eRenderInstanceSafe`) pass four instances × three concurrent renders,
each frame matching its own parameter value, **0 failures**; the harness is
TSan-clean. The plug-in binaries are not TSan-instrumented in that run, so it
proves behaviour, not the absence of races. A TSan build of the reference plug-in
does report one, and it is worth knowing where: every action calls
`OFX::Log::indent()` (`ofxsImageEffect.cpp:2569`), which increments a plain global
`gIndent` (`ofxsLog.cpp:63`), so **two concurrent renders race inside the Support
library** before any plug-in code matters. The counter is cosmetic, but the claim
"instance-safe" is only as true as the library under it — a session or cache with
the same shape would be a real bug.

The check bites: a copy of the reference that multiplies by a constant instead of
reading `gain` fails `instance 0 used its own value, not its neighbour's` with
`max deviation 0.375` **[V]** — that is the shape of the bug the check exists to
catch, and the failure names the instance, not just a pixel. What it still does
not cover: a plug-in that declares `eRenderFullySafe` (no template does, so that
branch is written but unexercised here), and races in code that was not built with
TSan (see §7).

Measured at the kernel level: 6 threads running the real kernel body on
disjoint buffers, **0 failures**, TSan-clean — which is what reentrancy of a
function means. That is *not* a plug-in-level thread-safety test, and the
difference matters: a plug-in also has parameters, sessions and caches.

Two more concurrency cases a host will produce and a unit test will not:

- **Parameter mutation during render.** The host may change a parameter on the
  main thread while `render()` runs elsewhere. Reading through
  `getValueAtTime()` is the contract; cache nothing that a parameter can change.
- **Describe while idle, render while describe?** The host will not, but it *will*
  call `describe` twice and `createInstance` on several threads. A fake host can
  replay both sequences.

---

## 9. L7: performance, measured or not claimed

Rules that make a timing number mean something:

1. **Warm up.** First frames pay module load, JIT/PTX, session creation, caches.
   Report first-frame separately from steady state, never averaged together.
2. **Time the unit you name.** "ms per 1920×1080 frame" — not "fast".
3. **Report a distribution.** At least p50 and p95 over ≥100 frames; a mean hides
   the stalls that users feel.
4. **Count allocations and peak memory** alongside time; a per-frame `malloc` is
   a latency bug even when the mean looks fine.
5. **State the machine.** CPU, GPU, driver, host version, resolution, bit depth.
6. **Compare like with like.** GPU path vs CPU path on the same frames and the
   same tolerance; a GPU path that is not bit-identical needs a stated threshold.
7. **Measure on an idle machine.** A run that overlapped a `ninja` build reported
   168 ms/frame for a model that takes 45 ms: the *ratio* survived, the number did
   not (**B**). Say what else was running, or the figure is a machine's mood, not
   the plug-in's cost.

What this repository times, and where the number lives: `tools/bench-frames.py`
runs one protocol over every built bundle (one `render()` call per sample, warm-up
first, min/median/p90/p99/max), writes the raw rows as JSON beside the Markdown,
and since §9 a `linux.yml` job runs the CPU rows against the committed
ratios in `tests/bench/cpu-baseline.json`, failing a row whose ratio to 1920x1080
more than doubles. The ratios and the reasoning are in `performance-model.md`
§1; the GPU rows have no workflow and stay hand-measured, which is why the
device claims in these documents name their evidence log.

What to profile, and with what: Nsight Systems for the whole frame (is your kernel
serialised behind the host's?), Nsight Compute for the kernel itself, and
`compute-sanitizer` for correctness (slow: run it at 256×256, not 4K).

---

## 10. L8: the host acceptance script

Run this before every release, in at least two hosts, and write down the result.
It is the only layer that tests the product.

| # | Step | What it reveals |
|---|---|---|
| 1 | Plug-in appears in the expected group, with the expected name | registration, bundle layout |
| 2 | Apply to a clip; image changes | the basic render path |
| 3 | **Render to file**, not just the viewer | viewer and render paths differ in every host |
| 4 | Scrub and stop mid-render | `abort()` handling, cancellation |
| 5 | Change resolution / proxy mode | RoD, resolution-dependent code, scale handling |
| 6 | Crop and re-frame the node | window vs bounds arithmetic |
| 7 | Two instances of the plug-in at once | per-instance state, session sharing |
| 8 | Install a **second** OFX plug-in and restart | symbol visibility collisions |
| 9 | Toggle the host's GPU mode (CUDA ↔ CPU) | capability negotiation, CPU fallback |
| 10 | Save, quit, reopen the project | parameter serialisation, no required external state |
| 11 | Animate a parameter and undo/redo | `getValueAtTime`, no hidden state |
| 12 | Force a crash once, restart | the host's blacklist; know where to clear it ([`debugging-and-symptoms.md`](debugging-and-symptoms.md) §1) |

Add host-specific rows from [`host-resolve.md`](host-resolve.md)
for the hosts you actually support.

A third-party host is a different row, not another acceptance session.
`openfx-runner` (the host of §13, and `competitive-analysis.md` §5.2) is a scriptable Rust host that
loads a bundle, creates a Filter instance, renders a frame range and exits - and
nothing in this repository wrote it, so it can disagree with our assumptions.
Its job is `openfx-runner` in
[`.github/workflows/linux.yml`](../.github/workflows/linux.yml): the reference
bundle at gain 2.0 is rendered at 64x64 and the frames are decoded with OpenEXR
and compared to `tests/openfx-runner/fixtures/golden.exr` (source times two,
clipped like the host's own frame), each case against the rectangle its window,
origin and crop name. Four suites run there - `layout` (a 1028-byte row in and
1032 out, an origin of (-8,-8), a 16x16 render window, an input cropped to the
RoI), `sequence` (frames 0..8 on one thread and on four), `timers` (a per-action
table) and `messages` (a message answered `OK`, then `Failed`) - and the fifth,
`gpu`, needs a device: `windows.yml` builds that host with `--features cuda` on
every push, against the toolkit it installs (`CUDA_PATH` is how `cust` finds
it), and runs the case on any runner whose `nvidia-smi` answers - `windows-latest`
has no device, so there the compile is the coverage. Measured 2026-12-08 at
`mae 0`, with the path log reading `CUDA 64x64 stream=none`.

Measured 2026-12-08: twelve cases, every one `mae 0, max 0, alpha max 0`
([`report.json`](../evidence/2026-12-08-openfx-runner/report.json)); the bound is
`max_abs` in `tests/openfx-runner/thresholds.json`, which `run.py` reads. The
decoder is part of the finding: ffmpeg 7.1 misassembles this host's tiled EXRs -
a 64x64 frame with one white pixel decodes as 1027 of 4096 bright samples - so
the first version of this test compared two equally wrong frames and passed
([`decoder.log`](../evidence/2026-12-08-openfx-runner/decoder.log)). Reading the
samples with OpenEXR instead showed the host had been right all along. What the
run does **not** say is in that test's README: Filter context only, float RGBA/
Alpha only, one instance's handles per run, no host stream, no conformance
checking - and the host needed patches of its own before it loaded a
support-library bundle and before its CUDA path read a frame it had just
written; those are committed in `tests/openfx-runner/host.patch`, not claimed as
Resolve or Natron behaviour.

---

## 11. L9: failure injection

Most production bugs are the plug-in's behaviour when something else is wrong.
Each of these has a defined correct answer; test that you produce it.

| Injected failure | Correct behaviour |
|---|---|
| Model file missing / unreadable | log + `kOfxStatErrUnsupported` (or identity), never a crash |
| Model file corrupt | same, with the framework's message |
| Model with the wrong channel count | refuse loudly, do not silently reinterpret |
| Clip not connected | identity, or a defined constant image |
| Zero-size or negative render window | return without touching memory |
| Huge frame (8K) | refuse or process, but no overflow: widen pitches |
| NaN / Inf in input | propagate or clamp by policy; never trap |
| 16-bit input when only float is declared | `kOfxStatErrUnsupported` |
| Read-only model directory | a message, not a crash on first render |
| Host aborts mid-render | return promptly, release images |
| Sidecar/worker dies | bounded retry or clean error; host survives |
| Sidecar stalls | bounded timeout, no hang ([`ai-architectures-and-runtimes.md`](ai-architectures-and-runtimes.md) §3) |
| Device out of memory | `kOfxStatGPUOutOfMemory` |
| GPU kernel launch fails | `kOfxStatGPURenderFailed`, with a log |
| Animated parameter read at the current settings | the value at `kOfxPropTime`; a frame bit-identical to the previous one is a still, not a sequence |

The pattern behind all of them: **log what happened and return a code the host
understands.** Silence is the only wrong answer.

A stage that produces labels, a mask, a matte or a segmentation is a second
case, and a colour bar cannot see it: its output is a picture, so the suite
compares pixels and passes, while the answer the stage exists to give is wrong.
Two merge defects did exactly that - a one-step relabel that ignored a two-hop
chain, and statistics that stayed at their pre-pass values - and both survived
71 contract checks and five scenario bars. What catches them is a check that
feeds a known image and asserts the labels themselves: one per class, plus one
on a boundary between two classes. `checklists.md` §3 F is the question that
asks for it.

The last row is the one a still cannot express, and it was the fake host's own
fault until 2026-12-04: `paramGetValueAtTimeFn` took the time and dropped it
(`(void)time;`), so an animated parameter read the same at every frame. It now
keys a double parameter at 0, 1 and 2 seconds with 1, 2 and 3 and answers the
piecewise-linear value between them, and `--sequence NAME` renders that loop on
one instance and compares each frame with the source times the value at that
time. Two checks make it a test rather than a description: the second frame must
differ from the first, and the frame at 0.5 must be the source times 1.5, not a
snap to the next key. The pair of controls is what proves the check can tell the
two plugs apart - the aware build passes, the `-DTIME_BLIND` build fails with
`the two frames are bit-identical, so the time was not read`. With the old host
the *aware* build failed the same line and the blind one passed, which is what
the before run records ([`before.log`](../evidence/2026-12-04-temporal/before.log),
[`after.log`](../evidence/2026-12-04-temporal/after.log)).
Three of the rows above are now exercised rather than described, by controls in
`testkit/negative-controls/` that the negative-control runners build and run on
every push. **Device out of memory**: `stub_cuda_alloc.c` makes its first device
allocation fail and answers `kOfxStatGPUOutOfMemory` with a line saying so;
`--render-status GPUOutOfMemory` makes the harness assert that answer, and the
`-DSILENT` twin returns `kOfxStatErrUnknown` silently and is reported as a
failure (`FAIL render status: kOfxStatErrUnknown (expected
kOfxStatGPUOutOfMemory)`). The allocation is simulated - no CUDA runtime is
linked - because the row needs the plug-in's answer, not a driver; a real failing
`cudaMalloc` stays with the CUDA rows. **Two registered plug-ins**: the same
`stub_sequence.c` built with `-DTWO_FACTORIES` registers a second identifier, and
`--plugin-index N` makes the host ask by index, so a pass has to print
`module registers 2 plug-in(s): <first>, <second>` and answer for the second id;
index 0 answers with the first id and is the control. **An unloadable shipped
library**: `stub_bad_deps.c` imports a symbol from `library_helper.c` built beside
it and loads while that file is a shared object; the file is then replaced with
text, and the loader's refusal is asserted (`libhelper.so.1` on Linux, the
module and the loader error on Windows, where the loader names the module it
refused). Both runners execute all five and exit 0 only when every expected
failure was named and every passing half passed ([Windows after
run](../evidence/2026-12-04-failure-controls/after.log), [the state before
them](../evidence/2026-12-04-failure-controls/before.log)).

A fourth injected failure is a host that refuses: `tests/openfx-runner/probe/`
is a C plug-in that posts one message per render and writes the answer down,
and `openfx-runner` queues one response per call. One run answers `OK`
(`message=ok status=0`), the next `Failed` (`message=failed status=1`), and in
both the frame still equals the golden - so "the host said no and the plug-in
carried on" is a run rather than a row in the table above
([`report.json`](../evidence/2026-12-08-openfx-runner/report.json)).

The tools this ladder runs, and the table that names each one, are in
[`test-runs-and-tools.md`](test-runs-and-tools.md) §1 - that file is the move of
§13 and its owner part may grow after the split, so a tool added after the
split is named here as well: `tools/check-anchors.py` (every `path.md#anchor`
against the headings the target really has, a fence line counting as no heading,
with `--selftest`) and `tools/check-splits.py` (a split proven lossless and in
the snapshot's heading order and level, with snapshot lines intentionally
retired in `tools/doc-splits/amendments.tsv` and `--selftest`)
([`anchors.log`](../evidence/2026-12-12-anchors/anchors.log)).

`tests/openfx-runner/render-templates.py` renders the built template
bundles through `openfx-runner`: the reference, CUDA, OpenCL and Vulkan filters
at 64x64 and the generator at 64x48 match their goldens at mae 0 and max 0, and
the ONNX filter at 64x64 matches `onnx-golden.exr` produced by
`make-onnx-golden.py` at mae 1.89e-09 and max 5.96e-08 under threshold 1e-5; a
missing bundle is a FAIL, not a skip
([`render-templates.log`](../evidence/2026-12-15-backlog/render-templates.log)).
`testkit/hostile/` ships `Hostile.ofx.bundle` with three wrong-by-design
plug-ins - `identitylefthalf`, `garbageoutside` and `infinitroi` - and its
`hostile_test.cpp` checks the result each provokes through the fake host (20
checks, 0 failed,
[`hostile-test.log`](../evidence/2026-12-15-backlog/hostile-test.log));
`openfx-runner` with `crop_inputs_to_roi: true` renders the infinite-RoI plug-in
at 64x64 with mae 0 and max 0 against the source
([`hostile-openfx-runner.log`](../evidence/2026-12-15-backlog/hostile-openfx-runner.log)).
`linux.yml`'s `openfx-runner` job builds and runs both.

---

## 12. L10: CI and the release gate

| Frequency | Run |
|---|---|
| Every commit | build, L0 tests, L1 exports, L2 greps, clang-format/shellcheck |
| Every PR | the above + ASan/UBSan + cppcheck + the doc link check |
| Nightly | TSan, valgrind, the full geometry matrix, the largest frame sizes |
| Release | everything + L8 in two hosts + the bundle assertions + the release manifest (every file's SHA-256 and its licence row, `tools/bundle-manifest.py`) + a written verification status |

CI rules that keep the suite honest: no network in tests (commit the fixtures —
the 611-byte model exists for this), fixed seeds, a timeout on every test (a hang
must fail, not stall the queue), and **no test whose pass condition is "it did not
crash"**.

Seven workflows. `docs.yml` checks the documents,
their coverage against `4290e68`, the tool self-tests and the shell syntax,
`linux.yml` runs the template suites of all five (its runners install PoCL, and
a runner that still has no OpenCL device fails the run by name rather than
leaving the step green, and a `vulkan` job of its own installs Mesa's lavapipe
with the Khronos validation layer, so the Vulkan template's six steps run there
too - first green run 2026-12-02, run `46979228838`), the sanitizers over the three whose scripts carry
`SANITIZE`, and the glibc stage of every bundle,
`windows.yml` builds all nine templates with MSVC, installs a CUDA toolkit so that
the CUDA template is also compiled by `nvcc` on a runner that has no GPU (the
compile and the `cuobjdump` artifact check are gated; no kernel runs there), and
runs the contract, ONNX CPU and negative-control steps; `factory.yml` runs the
CPU-only benchmark on the self-hosted runner's labels, and `gpu-nightly.yml`
runs the CUDA and OpenCL device suites and the third-party host's CUDA case on
that runner's RTX 3060 every night; `canary.yml` asks the
newest ONNX Runtime release once a week whether the shipped model still loads,
and `package.yml` builds the release bundles on a `v*` tag with
`OFXPLUGIN_REQUIRE_ALL=ON`, so a missing component fails the release instead of
shipping a smaller bundle. The `templates` job that ran
the whole gate a second time was deleted, so a green tick has one meaning and one
runtime download.

Both `suites` jobs are green since 2026-12-03: run `47150621177` on `0b029f5`, the
`linux` job `144410738079` and the `windows` job `144410739242`, logs in
[`evidence/2026-12-03-linux/suites.log`](../evidence/2026-12-03-linux/suites.log) and
[`evidence/2026-12-03-windows/suites.log`](../evidence/2026-12-03-windows/suites.log).
The Linux job is the transcript behind the Linux row in §13 - five templates, the
negative controls (`every fault detected`), the tool self-tests (`44 checks, 0
failed`), the glibc stage of every bundle and the valgrind steps, which print
`skipped: RUN_VALGRIND=0` rather than disappearing - and the Windows job ends
`all Windows checks passed` after the MSVC builds, the `nvcc` compile and the
negative controls.

One check is in both on purpose: `check-workflows.py` reads the files these jobs
are made of, so it runs in `docs.yml` as the fast gate **and** as the first step
of `linux.yml`'s `suites` job - where the file it validates is the one whose
broken pin would stop the job from starting, and the only report would be a
`check-docs` failure for a reason nobody looking for missing suites reads. Each
run costs a second and neither downloads anything. All seven workflows carry
`permissions: contents: read` and a `concurrency` group; the push-triggered
ones cancel a superseded pull-request run and leave `main` alone, while the
nightly job queues instead of cancelling. All remote actions are pinned by
commit SHA with the tag in a trailing comment (`actions/checkout` v4.4.0,
`actions/upload-artifact` v4.6.2). `actionlint` 1.7.7 reads
`.github/workflows/*.yml` in `docs.yml`, after checking the digest of its own
tarball, and reports nothing on this tree (checked here on 2026-12-14; the
2026-11-26 check predates `factory.yml`). One thing it cannot know is a runner
label: `factory.yml` asks for the self-hosted `cuda` label, which
`.github/actionlint.yaml` declares, because actionlint reads `runs-on:` against
its own list of hosted images and calls an unknown label an error. A new custom
label has to be added there, or the `docs` job fails naming the label.

A third workflow, `canary.yml`, runs on a schedule and installs nothing pinned:
`tools/check-model-canary.py` loads the shipped model on the newest ONNX Runtime
and compares it with the committed golden. The pinned gate proves the version
this repository targets; the weekly job is what notices that the next version
changed a fusion or refused the model, which is a decision, not a revert.

The release gate itself is [`checklists.md`](checklists.md):
§1 lists the mechanical gates with their commands and, importantly, what a pass
does *not* prove; §2–§4 are the questions a reviewer signs off.

---

## 13. Where the runs and the tools live

The full run this repository takes on each platform, its counts per route,
the interpreter it chooses, the tools that run on their own and the `nvcc`
without a GPU probe are
[`test-runs-and-tools.md`](test-runs-and-tools.md) §1. This `L`-ladder stays
here because it is the layer map; §13 is the recording of what ran.

---

## 14. Test smells: passing for the wrong reason

| Smell | Why it proves nothing | Fix |
|---|---|---|
| Tiled output compared to tiled output | both sides share the bug | compare to whole-frame, and add the `halo = 0` control |
| Golden regenerated by the code under test | the test encodes the bug | generate goldens with an independent implementation (here: Python ONNX Runtime) |
| "It loads" / "it did not crash" | no assertion | assert the structure fields, the status codes, the pixels |
| CPU path compared to CPU path on a GPU build | never exercises the GPU path | assert which path ran, and fail if the expected one did not |
| One size, one frame | 1920×1080 hides stride bugs | geometry matrix (§6) |
| An overlay asserted as "the frame changed" | a mirrored, clipped or off-canvas overlay changes pixels too; a pass-through copy matches at either orientation | assert bounds and orientation at a real frame size (`--size`), with a mark that is not centred (§5) |
| Sanitizer build skipped "because it is slow" | the only check that sees UB | run it on every PR; it is seconds |
| Test disabled "flaky" without a cause | a race, usually | TSan, then fix it; flaky is a diagnosis, not a status |
| Numbers in a commit message | unreproducible within a week | a benchmark file with the command, the machine and the distribution |
| A "broken" control that passes | the control was built from a copied tree whose `build/` still held the old artefact, so CMake had nothing to rebuild — measured here while proving the instance check: the deliberately "fixed gain" plug-in passed until `build/` was deleted | copy sources only, or delete `build/` first; a negative control is only a control when the binary demonstrably changed |
| A flag that encodes an assumption nobody wrote down | `--set gain=2.0 --not-identity-after-set` checks "render == source × value, alpha unchanged", which only holds for a parameter that scales RGB alone; `templates/minimal-ofx` scales *every* channel, so passing `--set` there fails on alpha even though the plug-in is right | state the assumption beside the flag, or assert only what the spec fixes (RGB); use a separate alpha parameter when alpha is meant to be independent |
| "Declared thread-safe" treated as tested | a serial render exercises none of it, and an uninstrumented TSan run says nothing about the plug-in image | render several instances from several threads (§8), and build the plug-in with `-fsanitize=thread` to see races inside it |

## 15. L3b: observing a feature that leaves no trace

(Open feedback point F16.) A detection cache, a skipped inference, an early-out
when the model's answer has not changed: none of them shows up in pixels. The
frame is identical whether the shortcut ran or the full path did, so a golden
comparison — or any assertion on the output — is satisfied by both. These paths
need an observation the plug-in publishes, and the observation needs its own
rules, because a log line is easy to assert on and easy to assert on wrongly.

There is no cache in this repository's templates (`[I]`, design only). What does
run here (`[V]`) is the shape the rules rest on: the `provider` label publishes
an invisible fact — which execution provider the instance actually got — and
`--label-param` asserts on it, down to refusing a declared default that the
plug-in never wrote (§5.3). The contract test also already collects the plug-in's
messages (`host.messageText()`, printed under `--- plug-in messages ---`), so a
message is available to assert on; nothing asserts on it yet.

1. **The log line is the contract, not a debugging aid.** Once a test depends on
   a message, its wording, its level and its presence are test surface: write it
   down, keep it stable, and make each line identify *which* decision it reports
   (`cache hit key=...`, `inference skipped`) rather than a bare "ok". A line that
   can only be read by a human is a feature without a test; a line the test
   asserts on is exercised by the test. Deleting or rephrasing it is a test
   change, which is the point.
2. **Assert deltas, never absolute counts.** A host and a warm-up render decide
   how many times the plug-in is called, so `hits == 3` encodes the harness, not
   the plug-in. Take the count before and after the frames under test and assert
   the difference: N frames of unchanged input, N-1 hits. Pair the delta with its
   complement — with the cache disabled by a switch, the same N frames must give
   zero hits and a higher inference count — or the count alone proves only that a
   counter exists.
3. **Know the log's lifetime, and its end.** A per-instance buffer cannot show
   that a *second* instance reused the cache; a process-global logger mixes
   instances and threads, so a delta taken around one render includes other
   threads' lines. Decide which of the two the feature needs and say so. A ring
   buffer keeps the *newest* lines and drops the oldest silently, so an assertion
   on an early line passes only while little else was logged — assert on the last
   line, or size the buffer and assert that nothing was dropped.
4. **A probe in the image counts only if it belongs to one code path.** Marking
   the frame to prove the short path ran works exactly when nothing else can draw
   that mark — and then the negative control must show the mark *absent* with the
   cache bypassed. Otherwise "the frame changed" is true for any path that draws,
   which is the overlay smell in §14: the probe tests a second feature, not this
   one. Prefer the log line, and keep the pixel probe for what only pixels can
   prove.
5. **Make it a state log, not a frame log.** One line per rendered frame is a
   flushed syscall per frame — 216,000 for an hour at 60 fps — and a file largest
   exactly when a user needs to read it. Write on the first few frames of an
   instance, then only when the state or the reason changes, and let the test
   follow that shape: assert the **last** line, and add one check that renders
   twenty times and requires that neither the line count nor the byte size moved
   (**B**). That check is what keeps the rule from rotting. Compare the
   *configuration* (which filters were applied), not the composed line, whose
   numbers change every frame — otherwise "changed" is always true and the log is
   a frame log wearing a state-log comment. And when a line grows past three
   conversions, assemble it from a `std::string` instead of a long `printf`: with
   no MSVC equivalent of `__attribute__((format))`, one missing argument reads
   past the varargs and takes the host down on the first render (**B**).
6. **A file that exists is not a file the plug-in wrote.** An installer or a
   previous run leaves a file behind, so a log test that only opens it passes with
   empty content. Write the process id in the header and require it, and
   `std::remove()` the file at the start of the block so the first render is the
   one that must create it — otherwise the test counts the previous run's lines
   (**B**: `model runs +-4` from a stale file).

What this still does not establish: that the cache is *correct* (same answer as
the full path on the frame that follows a hit), only that it was taken. That
comparison is a golden test of its own, and it is the one that catches a cache
keyed on the wrong thing.

---

**Honest summary.** The layers in this document are ordered by cost. This
repository now demonstrates L0–L6 and the two layers it used to only describe:
L1 runs as `testkit/contract_main.cpp` and L3 as `testkit/fake_host.cpp`, both
against the real built binaries, with negative controls proving they can fail.
What remains genuinely unbuilt is L7 (timings), the GPU execution path, and L8
(a real host): a plug-in that has never rendered in Resolve, Nuke or Natron is
not verified, no matter how many unit and contract tests pass. That is stated in
the same terms in [`../SKILL.md`](../SKILL.md) §5 and
[`reference-projects.md`](reference-projects.md) §9.

## 16. Three assumptions a harness makes that the API does not

Each of these produced a green check on a wrong result **[B]**:

- **Environment variables set inside the host are not always the plug-in's.** A
  `SetEnvironmentVariableA` in the host process is invisible to a plug-in linked
  against its own static CRT, which takes its copy of the environment at startup.
  Export the variable from the parent process before launch; a harness that sets
  it after `LoadLibrary` proves nothing about the plug-in's own debug path.
- **"The second image fetched" is not "the output image".** A plug-in may fetch
  dst before src. Identify images by clip identity, as the host does, not by the
  order of `fetchImage` calls; this sits beside the pitch and pointer rules in
  `checklists.md` section D.
- **`0` is a value, not "not assigned".** A harness that treats zero as absent
  turns `mode = 0` into the declared default and then compares the wrong path.
  Write the default of every enum down and test the zero case explicitly.

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[B]** external evidence: a run or a report from another machine or project
- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here

## 17. A model-backed plug-in: three layers, and the golden that catches driver bugs

A plug-in whose frame comes from a model is the one case where "render it and
look" proves almost nothing: every wrong output is still a plausible page, a
plausible mask or a plausible image. Three layers, each cheap, close the cases
the eye cannot:

1. **Graph parity against the reference implementation.** Drive the exported
   ONNX graph from Python with the same greedy loop as the implementation the
   weights came from, decode the full output (not the first few tokens) and
   compare with `atol 1e-6`. This is the layer that catches a graph error: the
   softmax-to-value transpose, a wrong activation, a missing initializer.
2. **A driver golden from the reference implementation.** A small committed text
   file carrying the decoded geometry for one fixed prompt — `strokes`,
   `points`, `length`, `bbox` — produced by the reference implementation, never
   by the C++ code under test, and compared by the C++ test binary that owns the
   sampler and the rasteriser. Counts of strokes and points are exact; `length`
   is compared to about 1 %, because it depends on resampling.
3. **A raster self-test.** Geometry to pixels, once per bit depth the plug-in
   advertises, over synthetic strokes whose expected coverage is known. This is
   the layer that catches a conversion or a row-order error.

Layer 2 is the one this repository would not have written from the layers below
it, and the one that found the bug worth the whole pyramid: the C++ sampler
re-split the *prefix* tokens into words, so every second chunk repeated a word
(`The quick quick brown`). The image looked plausible, the token ids matched, and
the Python parity disagreed with nothing — the golden said 564 points where the
reference produced 513, and the exact point count is what made the discrepancy
findable at all **[B]**.

Two rules keep the layer honest. The golden is committed to the repository and
regenerated by a script that runs the reference implementation; it is never
hand-edited, because a hand-edited golden records what the code does instead of
what it should do. And the golden file says what produced it — the prompt, the
sampler settings, the model and the version — so a model upgrade that changes the
expected geometry is a deliberate change to the golden, not a mystery failure.

Where each layer sits in this document's ladder: layer 2 is L4 (§6, goldens and
their provenance) and layer 3 belongs with the depth and pitch checks there. A
Python-side parity harness is not one of L0-L10 — it runs outside the plug-in,
before there is a plug-in to test — and the right place for it is the converter
that exports the graph, as a gate that must pass before any C++ is written.

**[B]** The pyramid, the numbers and the repeated-word bug come from an external
project that built a model-backed OFX generator; the templates here run L0-L6
and do not carry a sampler, so no part of this section is a measurement of this
repository.

---

## 18. The Vulkan SDK: why the suite needs `VULKAN_SDK`, and how to remake it

`.validation/` is scratch, and `.gitignore:41` ignores it. A fresh clone therefore
has no Vulkan SDK, and `./run-tests.sh` reads exactly one condition to decide
whether `templates/minimal-vulkan-ofx` is built at all: `VULKAN_SDK` or
`VULKAN_INCLUDE_DIR` is set, or `OFXPLUGIN_VULKAN=OFF` asks for the CPU-only path
(`plan_vulkan()` in `run-tests.sh`). With none of the three it does not configure
that template: the run prints `[vulkan] no VULKAN_SDK or VULKAN_INCLUDE_DIR`, the
summary's first line counts "the Vulkan template was not built" among its holes,
and a `NOT VERIFIED: templates/minimal-vulkan-ofx` block says the counts above do
not cover it. Nothing fails. A template is simply unbuilt, and a green run that
leaves it that way says less than it looks like it says.

What the SDK supplies at configure time, and what the build must not need:

| Supplied by the SDK | Why the build needs it |
|---|---|
| `Include/vulkan/vulkan.h`, and `Include/vk_video/`, which `vulkan_core.h` includes from line 9621 | the structs and the `PFN_` types `src/VulkanGain.cpp` compiles against |
| `Bin/glslc` or `Bin/glslang` | `shaders/gain.comp` is compiled to SPIR-V during the build, and `cmake/spv-header.cmake` embeds the bytes |

| Deliberately not needed | Why |
|---|---|
| `vulkan-1.lib` | every entry point is resolved with `LoadLibraryW(L"vulkan-1.dll")` and `vkGetInstanceProcAddr`, so the artifact step asserts the import library is absent |
| the loader, the validation layers, `VK_LAYER_PATH` | the loader belongs to the driver; the layers only change what the device suite can report |
| a device | the path policy test and the contract suite run on any machine; only the device suite needs a driver, and without one it reports NOT VERIFIED rather than passing |
| the compiler at run time | the SPIR-V is inside the `.ofx`; no `.spv` ships and the compiler never does |

One variable is enough because both build scripts read the SDK's own layout:
`Include/` or `include/`, then `Bin/` for the shader compiler.
`VULKAN_INCLUDE_DIR` and `VULKAN_SHADER_COMPILER` override one input at a time,
which is what the scripts fall back to when the folder is not SDK-shaped.

### 18.1 Remake the folder from two downloads

No LunarG install is needed: the two pieces the build reads are a tagged set of
headers and one release zip. Measured 2026-12-12
([`rebuild.log`](../evidence/2026-12-12-vulkan-sdk/rebuild.log)):

```bash
sdk=.validation/vulkan-sdk
curl -LSo /tmp/vh.zip https://github.com/KhronosGroup/Vulkan-Headers/archive/refs/tags/v1.4.371.zip
curl -LSo /tmp/glslang.zip https://github.com/KhronosGroup/glslang/releases/download/16.7.0/glslang-16.7.0-windows-x86_64-release.zip
unzip -q /tmp/vh.zip -d /tmp/vh
unzip -q /tmp/glslang.zip -d /tmp/glslang
mkdir -p "$sdk/Include" "$sdk/Bin"
cp -r /tmp/vh/Vulkan-Headers-1.4.371/include/vulkan \
      /tmp/vh/Vulkan-Headers-1.4.371/include/vk_video "$sdk/Include/"
cp /tmp/glslang/bin/glslang.exe "$sdk/Bin/"
```

Four checks, each with the value measured here, so a rebuilt folder is compared
rather than trusted:

| Check | Value |
|---|---|
| `sha256sum /tmp/vh.zip` | `791a7d846705dd8e910882e9e31362eb467cb6eabe0fb0df08bf9b2ab1ba72fd` |
| `sha256sum /tmp/glslang.zip` | `33ac52645145fe2f31f4d7bd451d9b5b8843a38d43efb8945aab49cc9fe28ae1`, the hash Scoop's manifest pins for the same asset |
| `grep VK_HEADER_VERSION "$sdk/Include/vulkan/vulkan_core.h"` | `#define VK_HEADER_VERSION 371` (headers 1.4.371) |
| `"$sdk/Bin/glslang.exe" --version` | `Glslang Version: 11:16.7.0` |
| `du -sh "$sdk"` | `28M` in 51 files, out of archives of 3.4 MB and 12.7 MB |

The folder is flat on purpose: `Include/vulkan`, `Include/vk_video`, `Bin/glslang.exe`.
Anything else in the two archives is not copied, and nothing here is committed.

On Linux the same two inputs are packages, and `linux.yml`'s `vulkan` job is the
worked example: `libvulkan-dev` for the headers, `glslc` for the compiler,
`mesa-vulkan-drivers` for lavapipe and `vulkan-validationlayers` for the layers.
There the compiler is found on `PATH`, so `VULKAN_SDK` alone is enough.

### 18.2 Run the suite against it

```bash
VULKAN_SDK="$PWD/.validation/vulkan-sdk" ./run-tests.sh
# no device on the machine: build and test the CPU path, and say so
VULKAN_SDK="$PWD/.validation/vulkan-sdk" OFXPLUGIN_VULKAN=OFF ./run-tests.sh
```

On Windows the same variable reaches `build.bat`, which looks for `Include\` and
then `include\`, and for `Bin\glslc.exe` and then `glslang.exe` on `PATH`. The
capitalised folder names of a LunarG-shaped SDK and the lower-case ones of the
suite both work; that is why the folder above keeps the capital letters.

### 18.3 The two ways this folder failed, measured

1. **`glslang` and no `glslc`.** The compiler search listed
   `${VULKAN_SDK}/bin/glslc` and `${VULKAN_SDK}/Bin/glslc.exe` only, so a folder
   built from glslang's release zip printed `shader compiler <not found>`. CMake
   then found `$VULKAN_SDK/Bin/glslang.exe` through its own `HINTS`, which made a
   correct build look like a broken search. Both `glslang` spellings are now
   candidates in `build.sh`, before the `PATH` ones.
2. **An extensionless `PATH` entry.** With the folder's `Bin` on `PATH` and
   `VULKAN_SHADER_COMPILER` unset, `command -v glslang` answered
   `.../Bin/glslang` with no `.exe`, `build.sh` passed that path, and CMake's
   `EXISTS` refused it: `OFXPLUGIN_VULKAN=ON but the toolchain is incomplete: no
   shader compiler`. The shell cannot see the difference either - `[[ -e
   .../Bin/glslang ]]` is true through the Windows layer - so `build.sh` now puts
   the extension back by name on MINGW, MSYS and CYGWIN. With that fix, and
   `VULKAN_SDK` the only variable set, the same configure built
   `VulkanGain.ofx.bundle/Contents/Win64/VulkanGain.ofx` from the rebuilt folder
   ([`rebuild.log`](../evidence/2026-12-12-vulkan-sdk/rebuild.log)).

On Windows, `build.sh`'s last step still needs `nm` or `readelf` to read the
artifact, and Git Bash has neither: that step ends `FAIL: artifact verification
needs nm/readelf`, which is the reason the Windows route is
`test/run-tests.bat`. It is not a property of the SDK.

`build.sh` and `test/run-tests.bat` configure the same `build/`, and a build
folder keeps the generator and platform it was made with. A `build.sh` that let
CMake choose left a cache with a generator and no platform, and the suite that
followed died at its own build step with `generator platform: x64 / Does not
match the platform used previously`. Every `build.sh` reads its folder from the same variable, `OFXPLUGIN_BUILD_DIR`
(default `build/`), which is what `build.bat`, `testkit` and `run-tests.sh`
already honour; the printed line names the folder as `build/` when it is the
default one and in full otherwise. It gets the generator and platform pair from
one helper, `testkit/cmake-generator.sh`:
it reads `build/CMakeCache.txt` first and reuses the generator it finds, and the
platform is `-A x64` for a Visual Studio generator - the one value `build.bat`
passes. The platform is a constant on both sides on purpose: a folder configured
with another platform then stops at the configure instead of being followed into
a build the suite refuses. Both orders -
script then suite, suite then script - pass in one folder
([`shared-build-folder.log`](../evidence/2026-12-13-vulkan-config/shared-build-folder.log)).
The same pair holds for `minimal-ofx`, `minimal-opencl-ofx`,
`minimal-generator-ofx`, `minimal-vulkan-ofx` and, since 2026-12-14,
`onnx-inference-ofx` and `minimal-cuda-ofx`: each was run as
`bash build.sh Release` then
`test/run-tests.bat Release` in the folder the first script left behind, with no
deletion between them
([`same-build-folder.log`](../evidence/2026-12-13-vulkan-config/same-build-folder.log)).
The ONNX and CUDA templates were the last two scripts without the block. For
`minimal-cuda-ofx` the defect was the same one - a plain configure wrote
`CMAKE_GENERATOR_PLATFORM=` empty and the suite's `build.bat`, which passes
`-A x64`, then stopped at `Does not match the platform used previously` - and
with the block `build.sh` writes `x64`, `build.bat` accepts the folder and the
suite passes in it. What the block does not change there: on Windows the CUDA
path is `build.bat`'s, because only its Ninja branch calls `vcvars64 -vcvars_ver`
and pins the toolset nvcc 13 accepts, so a `build.sh` run that reads a Ninja
cache compiles nothing - it stops at `No CMAKE_CXX_COMPILER` in Git Bash
([`cuda-buildsh-generator.log`](../evidence/2026-12-14-windows/cuda-buildsh-generator.log)).
For the ONNX template the defect was the
same one: on an empty folder it wrote `CMAKE_GENERATOR_PLATFORM=` empty and the
suite that followed stopped at `generator platform: x64 / Does not match the
platform used previously`, while with the block it writes `x64` and both orders
pass in one folder - script then suite and suite then script, with the script
ending at its `nm` check as it always does on Windows
([`onnx-buildsh-generator.log`](../evidence/2026-12-14-windows/onnx-buildsh-generator.log)),
which `minimal-ofx`, `minimal-opencl-ofx` and `minimal-generator-ofx` repeated on
2026-12-14 with the same result - exit 0 twice each, and a cache left as
`Visual Studio 18 2026 / x64`
([`same-build-folder-2026-12-14.log`](../evidence/2026-12-14-windows/same-build-folder-2026-12-14.log)),
and in the reverse order the suite configured the folder first and `build.sh`
printed `generator from build/CMakeCache.txt: Visual Studio 18 2026 (x64)` -
the pair `build.bat` had just written - and built in it
([`suite-first.log`](../evidence/2026-12-13-vulkan-config/suite-first.log)).
It also passes `--config` to `cmake --build`, because a multi-config generator
ignores `CMAKE_BUILD_TYPE` and compiled Debug for `build.sh Release`. The runs in
both logs above link `MSVCP140.dll` and `VCRUNTIME140.dll`, and not the
`ucrtbased.dll` that named the defect in the first place.

---

## 19. Harness traps: the four that grade the harness, not the plug-in

A contract harness can be wrong in ways that look like a plug-in defect. Four
seen in this tree or in a project that used it; each one is a page of debugging
and one line to avoid.

**A parameter is set by value, never through a pointer.** OFX's parameter suite
passes `double`, `int` and `const char*` as varargs (`paramSetValue(p, 1.0)`),
and `testkit/fake_host.cpp` reads them that way; a harness built on pointers
crashes the first time a plug-in writes a parameter.

**A write reaches `changedParam` only through the host.** Setting a value and
rendering is not the same event as a host reporting the change, and a visibility
refresh runs in the notification, nowhere else. This harness sends
`kOfxActionInstanceChanged` from `FakeHost::setParam` (`fake_host.cpp:3093`), so
a scenario gets it for free; a hand-written host that sets the value alone
renders a plug-in that never saw the change.

**`kOfxActionDescribe` must answer `kOfxStatOK`, and `kOfxStatReplyDefault` is
refused on purpose.** Describe is where the parameters and clips are declared, so
"I did nothing" means none were. The contract's `bad_status.ofx` control answers
ReplyDefault to prove the check fires (`testkit/run-negative-controls.bat`);
relaxing the check to accept it turned that control green, which is how the rule
was measured rather than assumed. A hand-written host that accepts ReplyDefault
will therefore load a plug-in this tree calls broken.

**A build and a running harness cannot overlap.** A second `cmake --build`
started while the contract ran could not remove the bundle directory; the harness
then read `model file not found` and every later check failed for a reason that
did not exist. One build at a time, and a caught failure means re-running the
gate, not reading the failure **[B]**
([`SKILL_FEEDBACK.md`](../evidence/2026-12-13-feedback/SKILL_FEEDBACK.md) §4).
