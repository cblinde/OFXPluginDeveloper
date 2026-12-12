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
- [13. What this repository actually runs](#13-what-this-repository-actually-runs)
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

Measured in this repository: every one of the six templates reports exactly 2 `T` symbols (the generator's `build.bat` checks the same two exports).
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
| `testkit/contract_main.cpp` | ~2,900 | the checks, the `dlopen`, and the command line |
| `testkit/build-contract-test.sh` | ~50 | compiles both into one binary; finds headers from the template's `CMakeCache.txt` |
| `testkit/negative-controls/` | 6 stubs + 1 eleven-way | deliberately broken plug-ins that prove the harness fails, plus one ROI stub built plain or internally tiled with the context read or ignored, twice more for the label check (`-DNO_LABEL` never writes it, `-DWITH_LABEL` does), once that draws a mark (`-DDRAW_MARK`), and once that answers `GetRegionsOfInterest` with the request itself (`-DROI_SELF`, a global effect). The third stub is the temporal pair: `stub_sequence.c` reads gain at the frame's time, and `-DTIME_BLIND` reads the current value instead. The next two are the failure injections of §11: `stub_cuda_alloc.c` fails the first device allocation the way `cudaMalloc` does and answers `kOfxStatGPUOutOfMemory` with a line (`-DSILENT` returns the wrong status and says nothing), the allocation itself simulated because no CUDA runtime is linked; `stub_bad_deps.c` imports `ofx_testkit_helper` from `library_helper.c` built beside it, so the module loads while that library does and is refused once the file is replaced with something that is not a shared object |
| `testkit/run-negative-controls.bat` | ~295 | the same twenty-four controls on Windows: `cl /LD /TC` DLLs with `/link /EXPORT` for the two entry points (a PE image exports nothing by default), the harness from `build-contract-test.bat`, and the varying source fixture written by PowerShell and size-checked; `./run-tests.sh` runs it there |
| `testkit/run-negative-controls.sh` | ~271 | builds the twenty-four controls, asserts each fault is rejected with the right message **and** that the context-reading, label-writing, clip-re-reading and time-aware builds pass while the mark build passes only in the bottom-up layouts, the clip-caching build fails on the second media id and the time-blind build's frame is bit-identical to the previous one |

Coverage, precisely: all **18** `OfxPropertySuiteV1` functions (including the `*N`
and `propGetDimension` variants), all **13** `OfxImageEffectSuiteV1` functions,
all **18** `OfxParameterSuiteV1` functions, all **9** `OfxMultiThreadSuiteV1`
functions (`multiThread` with real workers, real mutexes), both memory functions,
and `message`. `fetchSuite` returns `nullptr` for everything else — so a plug-in
that fetches an optional suite is exercised against a host that does not have it.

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
threshold `onnx-and-tensorrt.md` §4 uses for the halo ladder, so a plug-in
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
   nothing here proves an error reaches a user, that progress appears, or that
   cancel works mid-render.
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
outside the window was written.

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

Five workflows, four of them dividing a push between them: `docs.yml` checks the documents,
their coverage against `4290e68`, the tool self-tests and the shell syntax,
`linux.yml` runs the template suites of all five (its runners install PoCL, and
a runner that still has no OpenCL device fails the run by name rather than
leaving the step green, and a `vulkan` job of its own installs Mesa's lavapipe
with the Khronos validation layer, so the Vulkan template's six steps run there
too - first green run 2026-12-02, run `46979228838`), the sanitizers over the three whose scripts carry
`SANITIZE`, and the glibc stage of every bundle,
`windows.yml` builds all six templates with MSVC, installs a CUDA toolkit so that
the CUDA template is also compiled by `nvcc` on a runner that has no GPU (the
compile and the `cuobjdump` artifact check are gated; no kernel runs there), and
runs the contract, ONNX CPU and negative-control steps, and `canary.yml` asks the
newest ONNX Runtime release
once a week whether the shipped model still loads, and `package.yml` builds the release bundles on a
`v*` tag with `OFXPLUGIN_REQUIRE_ALL=ON`, so a missing component fails the release
instead of shipping a smaller bundle. The `templates` job that ran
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
run costs a second and neither downloads anything. All five workflows carry
`permissions: contents: read`, a `concurrency` group that cancels a superseded
pull-request run and leaves `main` alone, and pinned actions by commit SHA with
the tag in a trailing comment (`actions/checkout` v4.4.0,
`actions/upload-artifact` v4.6.2). `actionlint` 1.7.7 reads
`.github/workflows/*.yml` in `docs.yml`, after checking the digest of its own
tarball; it reports nothing on the current tree (run here, 2026-11-26).

A third workflow, `canary.yml`, runs on a schedule and installs nothing pinned:
`tools/check-model-canary.py` loads the shipped model on the newest ONNX Runtime
and compares it with the committed golden. The pinned gate proves the version
this repository targets; the weekly job is what notices that the next version
changed a fusion or refused the model, which is a decision, not a revert.

The release gate itself is [`checklists.md`](checklists.md):
§1 lists the mechanical gates with their commands and, importantly, what a pass
does *not* prove; §2–§4 are the questions a reviewer signs off.

---

## 13. What this repository actually runs

Reproduce all of it from a clean checkout; nothing needs a GPU or a host. What
the run costs, and how the four GPU paths compare on the same frame, is
[`runtime-comparison.md`](runtime-comparison.md).

```bash
# Everything, every template: reference build, unit, image, artifact, fake host, memcheck
ONNXRUNTIME_ROOT=/path/to/ort ./run-tests.sh
# Without ONNXRUNTIME_ROOT the inference template is skipped: the reference,
# CUDA and OpenCL suites still build and run, the summary prints a NOT VERIFIED
# block, and any CI run (CI/GITHUB_ACTIONS/TF_BUILD/BUILDKITE set) fails unless
# ALLOW_SKIPPED_TEMPLATES=1 accepts the hole.
#
# The OpenCL template needs a device. Without one its suite exits 2, the summary
# prints `NOT A PASS: templates/minimal-opencl-ofx`, and a CI run fails by name
# even with everything else green - same escape as above. On Linux,
# `apt install pocl-opencl-icd` provides a CPU device; linux.yml installs it so
# the suite renders through a real queue on a machine with no GPU exactly as it
# does on one with a device - the transcript is
# [`opencl-pocl.log`](../evidence/2026-11-26-linux/opencl-pocl.log).
# its runners do not have to take that escape.
./run-tests.sh

# Or one template at a time:
cd templates/minimal-ofx && ./build.sh && ./test/run-tests.sh
cd templates/minimal-cuda-ofx && ./build.sh && ./test/run-tests.sh
cd templates/minimal-opencl-ofx && ./build.sh && ./test/run-tests.sh   # needs an OpenCL device
cd templates/minimal-vulkan-ofx && ./build.sh && ./test/run-tests.sh   # needs Vulkan headers + glslang, and a device for the self-test
#   Windows: .\build.bat Release, then test\run-tests.bat (the driver's
#   OpenCL.dll, no SDK and no import library)
cd templates/onnx-inference-ofx && ONNXRUNTIME_ROOT=/path/to/ort \
  ./build.sh && ./test/run-tests.sh

# Proof that the harness detects faults. ./run-tests.sh above runs one of these
# on its own platform; run them directly to read a single control's full output.
# Both exit 0 when every fault is caught.
testkit/run-negative-controls.sh
cmd //c testkit/run-negative-controls.bat      # the same controls, Windows

# The third-party host, not ours and not a Resolve seat (see §13 and `competitive-analysis.md` §5.2). The
# first command builds a pinned checkout at build/openfx-runner; the second
# proves the comparator without a host or a decoder; the third runs the CPU
# suites (add --cuda-runner and --cuda-bundle for `gpu`, or --suite all).
tests/openfx-runner/build-runner.sh
python3 tests/openfx-runner/run.py --selftest
python3 tests/openfx-runner/run.py --runner "$(tests/openfx-runner/build-runner.sh)"     --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle     --suite layout,sequence,timers,messages

# The regression matrix (`resolve-automation.md` §14, closed 2026-12-05): two cases through the
# host, compared with each other and with the source, written as JSON, JUnit and
# HTML. The first two commands need no host; the third needs a Studio seat.
python3 tests/resolve/matrix.py --selftest
python3 tests/resolve/matrix.py --plan
python3 tests/resolve/matrix.py --cases tests/resolve/cases.json \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --source build/resolve/source.png --reference build/resolve/source.png \
    --out build/resolve/matrix
```

The matrix's last command is the one exception to the paragraph above: it needs
a Studio seat, and `verification-status.md` §1 records what it did.

The Python side has one pinned home, and the entry points prefer it over whatever
`python3` happens to be: `run-tests.sh`, `templates/minimal-ofx/build.sh` and
`testkit/verify-bundle.bat` all look for `.venv/` in the repository root first,
then fall back to `python3` and `python` - which is what CI does, because a
checkout there has no `.venv`.

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install numpy==2.2.6 onnx==1.23.2 onnxruntime==1.23.2
```

Those three versions are the ones the fixture gate and the Resolve self-tests
passed with on 2026-11-25. The gate itself only asks for
`import numpy, onnx, onnxruntime`, so a newer set works until it does not - and
the 2026-11-25 reason for pinning was that numpy 2.x against onnxruntime 1.14
exited 139 instead of failing a test.

### Counts, per route

The two platform routes are different harnesses and print different counts for the
same plug-in: the Windows runner loads through `LoadLibraryExW`, refuses the two
capability writes in a pass of its own, and runs the inference template's
shipped-model and tiled passes as separate steps. A count without its route is
therefore a claim about the wrong harness, so quote the route with it:

| Route | `ReferenceGain` | `MinimalCudaGain` | `OpenCLGain` | `OnnxInference` | `VulkanGain` |
|---|---|---|---|---|---|
| Windows `.bat` runners, 2026-12-02 | 124 × 4 + 96 = **592** | 172 × 3 + 128 + 104 = **748** | 124 × 3 + 100 + 29 + 38 = **539** | 154 × 3 + 156 + 88 = **706** | 124 × 4 + 100 × 3 + 96 + 29 + 28 = **949** |
| Linux `.sh` runners, 2026-12-03 | 124 × 4 + 96 = **592** | 168 × 3 + 104 = **608** | 124 × 3 + 100 + 29 + 38 = **539** | 104 × 3 + 154 × 3 + 88 + 122 = **984** | 29 + 124 × 4 + 100 × 2 + 96 + 128 + 28 = **977** (2026-12-02) |

The Windows row is [`run-tests-full.log`](../evidence/2026-12-02-windows/run-tests-full.log)
and the Linux row [`suites.log`](../evidence/2026-12-03-linux/suites.log), the whole
of `linux.yml`'s `suites` job on 2026-12-03 (run `47150621177`, job `144410738079`);
`tools/check-docs.py` fails when `runtime-comparison.md`'s totals disagree with the
Windows log, so that row cannot drift silently. The Linux cell for the OpenCL
template was `not run` until that job: it installs PoCL, and the suite renders
through the CPU device there and prints `opencl_suite: 38 checks, 0 failed` beside
`opencl_path_test: 29 checks, 0 failed`. The Vulkan cell is the `vulkan` job's own
run (`46979228838`, `938e2dd`): 29 path-policy checks, the contract passes 124 × 4
+ 100 × 2 + 96, the 128-check label pass, `vulkan_suite: 28 checks, 0 failed`
on lavapipe `Vulkan 1.4.354` and the same suite repeated under
`VK_LAYER_KHRONOS_validation` 1.4.341, whose indented summary line the count
walk does not add twice ([`vulkan-lavapipe.log`](../evidence/2026-12-02-linux/vulkan-lavapipe.log),
[`vulkan-validation.log`](../evidence/2026-12-02-linux/vulkan-validation.log)).
`suites` skips that template by name (`== test: minimal-vulkan-ofx (skipped: no
Vulkan SDK)`) because the runner has no SDK, which is why the device route is a job
of its own.

### Choosing the interpreter

`py -3.12` fails on a machine whose CPython installs are not registered with the
launcher, which turns "no interpreter" into a connect error two steps later. This
repository does not use the launcher: `run-tests.sh` takes the first of
`.venv/Scripts/python.exe`, `.venv/bin/python`, `python3` and `python` that
actually runs (Git Bash resolves `python3` to the Microsoft Store stub, which
prints an install advert and exits non-zero), and hands that path to every
`tools/` script. Create the environment once with `python -m venv .venv` and
install the requirements into it; a version selector in a script is a dependency
on the registry, not on Python (**B** for the failure, **[V]** for the probe).

### The tools on their own

The commands above run everything; each of these answers one question and is
worth reaching for while debugging rather than through the suite:

| Command | Question it answers |
|---|---|
| `python3 tools/probe-env.py` | which compiler, generator, CUDA toolkit and Python this machine has, and whether the MSVC it found is one the CUDA toolkit accepts: the `_MSC_VER` window is read from that toolkit's `crt/host_config.h` (1920..1949 on 13.0, 1910..1949 on 12.x here) and compared with every `…\VC\Tools\MSVC\*` toolset on disk, so a too-new newest toolset prints the older one to pin instead of letting nvcc find out; `--self-test` removes a capability and has to report not-ready |
| `python3 tools/new-template.py --spec <file> --out <dir>`, `--check-spec <file>`, `--check-fork <file>`, `--verify <file>`, `--selftest` | emits a template from a JSON spec instead of a hand-copy: the child's `slug`, `target`, `display_name`, `identifier` and `description` are substituted into the parent's committed bytes (`git cat-file blob`, so a build directory or a CRLF checkout cannot change the result), and any leftover parent identity is a refusal rather than a quietly copied name. `--check-spec` regenerates an existing template from its own spec and compares every file with HEAD byte for byte (the reference template: 8 files), which proves the transform lossless instead of trusting it; `--verify` writes the spec's template into a scratch directory, builds it with the template's own script, runs its parent's ladder, and reads the artifact's dynamic imports - a CPU-only plug-in that links a CUDA, OpenCL or Vulkan library fails there, so `checklists.md`'s CPU-only rule is a build that refuses (`cmake-and-linking.md` §4). `--check-fork` holds a template that identity substitution cannot express - `templates/minimal-generator-ofx`, whose context, clip set and ladder are design decisions - to a spec that lists its files as either byte-identical to the parent's committed blob or its own; a drifted "same" file, an "own" file identical to the parent's, an unlisted file in the template or a surviving parent identifier fails there (`generators.md` §5). `--selftest` is eleven cases of the substitution, the leftover refusal, the spec validation and the three fork refusals, with no compiler |
| `python3 tools/factory.py --spec <file>`, `--selftest` | runs a specification through `ai-plugin-factory.md`'s ten gates and writes the report from the artifacts: G1 requirements (a blank field or `as needed` stops the run before any build), G2 decision, G3 the template's own build from a clean tree, G4 its `run-analysis.sh`, G5 the artifact check, G6 the contract harness with a negative control that must fail, rendering a declared `contract.scale_param` at 2 and giving two instances 1.5 and 2.5, G7 valgrind when it exists (a named skip otherwise), G8 the specification's host evidence (`host: NOT RUN` and a stop when it names none), G9 `tools/check-fixtures.py` and G10 `cmake --install` plus `tools/bundle-manifest.py`. Every gate in `report.json` is pass, fail, skipped or not run with a reason and a log path; a failing stage is retried at most three times, enforced by the tool rather than by prose, and every stage call carries a timeout (`FACTORY_TIMEOUT_SECONDS`, 3600 by default) so a build that hangs is killed, returns 124 and writes why into its own log instead of holding the run open with no message. The self-test is forty checks of the two predicates, the retry bound, that timeout, the answer store and where a template resolves from - a child that sleeps under a one-second limit must return 124 and name the limit in its log - with no compiler. The report also carries a `cost` block - wall seconds, child processes and log bytes, per gate and in total - because a report that says which gate passed does not say what the attempt spent; a factory run is child processes rather than a model, so its tool calls are counted and its tokens are not. A specification may also name a `visible_checks` file, and a check whose field contradicts the requirement is refused at G2 with both values quoted; every check file is hashed before and after the run, and `report.json` names any that changed (`FACTORY_CHECKS` moves the directory, and `FACTORY_EDIT_CHECK=1` is the self-test switch that proves the detector). `FACTORY_ANSWER_STORE` names a held-out store that mirrors the tree's relative paths from **outside** the checkout: a store under the checkout is refused by name, because a check inside the tree a run may edit is not held out, and with the store set the in-tree copy is never read. `--answer-store PATH` names it without a shell variable, `tools/agent-benchmark.py` forwards it to every task's run, and `report.json` records `checks.dir` and `checks.store` |
| `python3 tools/agent-benchmark.py --model <name> --out <file> [--runs N]`, `--selftest` | scores the agent, not only its output (`ai-plugin-factory.md` §13): twelve factory tasks that are answered in no committed log - five complete end to end, two stopped at G8 for a host with no evidence, two stopped at G1 (a blank budget, and an open question with a default answer written beside it), two refused at G2 (a Generator context this tree does not build, and a visible check that contradicts the specification) and one `failed` at G6 for a clip the bundle does not have - scored on first-pass build (G3 on attempt 1), first-pass test (G6 on attempt 1), repairs (attempts after the first), runtime, visual correctness (G9) and human intervention (0, unattended), with the model name and the shared environment (commit, tool versions, a hash of the tool and of the task set) in the score file. A task that hangs is not a missing report: each run carries a timeout (`BENCHMARK_TASK_TIMEOUT_SECONDS`, 7200 by default) and a task that overruns is scored as unfinished with the limit in its reason. `--runs N` runs every task N times, because one run per task is a sample: the summary and the score file carry `pass@1` over the per-task means with a 95% interval clustered by task, and `pass^k`, which counts a task only if every one of its runs matched. Each score entry carries `edited_check` - the check files the run changed under itself - and a run that changed one cannot match, whatever its gates said. Each task records when it was last refreshed, every score entry carries that date, and `--max-age-days` (180 by default) refuses a set whose tasks are older: a public task set whose answers are in a model's weights measures memory. A task whose runs did not all agree is named in `flaky`, the run exits 1 and writes no trusted score unless `--allow-flaky` is passed, because a task that flakes moves the score without the model changing. That exit has fired in a real run: `tools/flake-fixture/tasks` holds a task whose fixture template builds on the first run and fails on the second, so run 1 stops at G8 and run 2 fails at G3 - `13-flake-fixture did not repeat over 2 run(s)`, exit 1 (`../evidence/2026-12-11-flake-fixture/flake.log`). That fixture is not a template to copy, so its specification names it by its path from the repository root, `tools/flake-fixture/template`, and the loader accepts a path as well as a name under `templates/` - both are checked for a `CMakeLists.txt`, and the error names both places it looked. Task 09-same-effect is graded from a check that lives only in the store, so a run without `--answer-store` stops at G2 for that task and the score misses it (`../evidence/2026-12-11-held-out/task09.log`). Every task contract names `"scale_param": "gain"`, so the run a task scores renders at 2 and its alpha is compared unchanged - measured on task 01-filter at 126 checks, 0 failed (`../evidence/2026-12-11-task-scale/task01.log`). The self-test is twenty-one cases of that scoring arithmetic from synthetic reports, the timed-out task included, with no compiler. Each score entry carries its run's `cost` and the totals add `tool_calls` and `log_bytes`, so two models with the same `runtime_s` can still be told apart |
| `python3 tools/check-docs.py` | documentation drift - links, anchors, counts, provenance labels, section references, the heading skeleton; ~4 s. Five of its checks are about the tree rather than the prose: every `templates/*/CMakeLists.txt` is named by README, AGENTS and SKILL (and every `templates/<name>` any document writes exists), every template is offered by a table row in SKILL and README, every `references/*.md` exists and is routed to, every template is built by `run-tests.sh` or by a workflow that builds templates - which may leave one out only by writing `not built here: templates/<name>` and why - and a sentence calling a GPU path "not verified" in a host is held against `verification-matrix.tsv`. Since 2026-11-27 it also adds up: the suite table in `runtime-comparison.md` §1 is compared with the counts in the committed full-run log, per template and in total - the inference row's `778` and the `2,929` above it were 100 high for a day and no check noticed - and a claimed count of templates is read past the two spelled words the rule used to know (`All four templates guard the write`), while a subset and a dated record stay legal. The lowercase half of that - `all three templates` mid-sentence - was walked by hand on 2026-11-27, fourteen sentences, and each one now names the templates it means (`the reference, CUDA and inference templates`) or carries its date as a record of the tree then; a bare `three templates` with no names is what the rule cannot see and what the next reader has to check. `--selftest` builds two synthetic trees, one with every fault, one clean. It also holds the ONNX Runtime pin: every document that names an `onnxruntime-linux-x64-<version>` path has to agree with the `default:` of the `version` input in `.github/actions/onnx-runtime/action.yml` (the input, not the first default in the file - `package` and `platform` carry defaults too). A file that no longer has that shape - no `inputs:` block, no `version` entry, no default under it, a default that is not a version - is a named failure, not a pass that checked nothing, and plain version mentions are measurements, not failed. The 2026-12-05 changes - the negative-control count in words in the harness README and both runners, and the reference-directory count - are in [`check-docs-selftest.log`](../evidence/2026-12-05-review/tools/check-docs-selftest.log): 17 faults reported and the clean tree accepted, then 0 problems on the tree itself The routing table is checked here too: every `references/*.md` document must be named by exactly one row's Load cell, and every name in a Load cell must exist - it replaced a keyword scorer whose floor of 18 of 20 let two rows point at the wrong documents and still pass - the rule has three selftest fixtures, one per
failure mode: an orphaned document, a document named by two rows, and a Load cell naming a
document that does not exist; each was applied in turn from the clean fixture tree and
rejected, in `evidence/2026-12-11-routing-selftest/selftest.log`. Since 2026-12-11 it also holds `SKILL.md` to the skill contract: the front-matter description carries a `Use when` clause, the H1 is not the skill's name repeated, and no `references/*.md` is reachable only through a sibling document - each fault applied to a copy of the tree and rejected, in [`skill-contract.log`](../evidence/2026-12-11-skill-contract/skill-contract.log). It also reads `references/knowledge-ledger.tsv`: a reference with no row, a row whose document is gone, a duplicated row and a page with fewer `##` sections than its row records each fail there by row and line ([`ledger.log`](../evidence/2026-12-11-knowledge-ledger/ledger.log)). |
| `python3 tools/check-parity.py --cpu <frame> --device <frame> --tolerance <name>`, `--selftest` | CPU/device parity against one declared bound (`testing-layers.md` §6): the table in `tests/resolve/parity.py` names `host-byte` (1 code value, mae 0.05 - the Resolve matrix's two 8-bit PNGs), `cuda-float`, `opencl-float` and `vulkan-float` (1e-6 in 0..1) and `onnx-float` (1e-5, the inference template's existing bound, kept rather than tightened). Every channel is reported with its own max and mae, alpha included, so a failure names R, G, B or A; a channel swap, a NaN, a size or channel mismatch and a frame compared against the other unit's tolerance are failures by name, not clamped. The frames are `.frame` files (two header lines and little-endian float32, written by the OpenCL and Vulkan suites on `--parity-out`) or 8-bit binary PPM/PGM (a 16-bit PPM is refused by name: a code frame is 8-bit). `--json` writes the comparison; the self-test is 23 cases with synthetic frames and no host - both directions of every bound, the NaN and swap cases included |
| `python3 tools/check-workflows.py` | the workflows as files: every `uses:` in `.github/workflows/` and in a composite action names a 40-character commit with a `# vX.Y.Z` comment, and the shape faults a YAML error leaves behind (tab indentation, a quoted or flow value that does not close on its line, an odd number of double quotes in a plain scalar, a key twice in one mapping, a block scalar whose content sits at its key's column, a job with neither `runs-on` nor `uses`, a job with both). Two rules keep it small: a value is only read when it *starts* with a quote or a bracket, and a flow collection has to close on its own line - the tree writes them inline, a flow across lines is actionlint's job. `--selftest` feeds it ten broken workflows, a clean file that carries the two false positives the first version reported (`Don't break`, `]` inside a quoted string) and an empty root. Not a YAML parser: actionlint in `docs.yml` proves the schema and the shell in `run:` |
| `python3 tools/check-runtime.py <ort-root>` | `ORT_API_VERSION`, the entry points this repository calls, and with `--detect-host-major <dir>` the CUDA major a host ships (read from its `cublas64_<n>.dll`), provider exports and the CUDA imports; `--require-api` and `--require-plugin-provider` gate a root, `--require-cuda-major N` gates the one fact a host reports as `Error 1114` - the CUDA major the provider's imports name, read from `cublas64_13.dll` / `libcublas.so.12` rather than from a version table - and `--self-test` proves the reading on fixtures it builds, including a 13-against-12 refusal and a 12-against-12 pass. `--require-cuda-major` now refuses a provider it cannot read instead of passing it, with the 46-check self-test in [`check-runtime-selftest.log`](../evidence/2026-12-05-review/tools/check-runtime-selftest.log) |
| `python3 tools/check-provenance.py` | the two provenance claims as files: every tracked source file carries `SPDX-License-Identifier: BSD-3-Clause` in its first four lines (after the shebang, `@echo off` or `#version` where a comment cannot be first), and every line of 45 characters or more in this tree that also appears verbatim in the fetched OpenFX SDK is on a written-down list of API idioms - `throwSuiteStatusException`, `addSupportedContext`, `setRenderWindow`, the `getBounds()` call - with the reason for each. Measured 2026-11-27: 51 matches, six distinct, 0 problems; the line count it compared is printed by the tool, not quoted in prose because it moves with every edit. Every allowlisted line is also checked against the corpus it came from, so an SDK that respells one cannot leave a stale entry behind, and `OFX_PROVENANCE_CORPUS` (`:` or `;` separated) compares against more than one checkout - a directory named there that does not exist exits 1 instead of being skipped. Without `.ofx-ref/` the scan prints `NOT VERIFIED` and exits 0: a machine that has not fetched the SDK has not answered the question. `--self-test` proves the allowlist matches a stripped line, that a corpus without the idioms reports every entry, and that a plain copied line is reported |
| `tools/check-shell.sh` | every tracked `*.sh` parsed with `bash -n` and nothing executed, so a script that needs a compiler, a device or a host is still checked: 27 files, including every `run-analysis.sh`, `testkit/selftest-compare.sh` and the OpenCL `build.sh` that no workflow calls. The list is `git ls-files`, not a written-down five, which is what the CI step had before 2026-11-26. `--selftest` writes a script without its `done` and requires it to be reported. Runs in `docs.yml` and in `run-tests.sh`, from the same list |
| `python3 tools/mutate.py [--template X] [--min-score N]`, `--selftest` | the mutation score of a template: each target in `tools/mutation-targets.json` is one textual change to one file, applied in a detached worktree, committed (a build refuses a dirty tree) and then run through the factory's own gates; a failure after the build is a kill, a completed run is a survivor, and a change that does not compile is left out. `--min-score` is 0 by default, because the number is reported until it has a history. Measured 2026-12-11 on the reference template: the first run gave 1 killed, 2 survived, score 0.333, because G6 only rendered at the gain's default 1.0 ([`mutation.log`](../evidence/2026-12-11-mutation/mutation.log)); with `contract.scale_param` set to `gain` so G6 renders at 2 and gives two instances 1.5 and 2.5, all three are killed, score 1.000, the three runs failing at G6 ([`mutation-after-scale-param.log`](../evidence/2026-12-11-mutation/mutation-after-scale-param.log)). Nine self-test cases cover the substitution, the ambiguity and the three verdicts |
| `python3 tools/sandbox-run.py -- python "{tree}/tools/factory.py" ...`, `--selftest` | runs a command in a detached git worktree of `--rev` (HEAD by default) under the temp directory, so a run is graded from committed bytes and the working tree is left alone; every tracked file is hashed before and after, and a file that changed, vanished or appeared is named and the run exits 2 - an outcome reached by editing the tree it was graded in is not credited. A wall-clock limit (`SANDBOX_TIMEOUT_SECONDS`, 3600 by default, exit 3) and, on POSIX, an address-space limit (`SANDBOX_MEMORY_MB`, 4096) apply; `{tree}` in an argument becomes the worktree path. The answer store in the worktree (`tools/agent-tasks` and `tools/factory-specs/checks`) is made read-only for the run on POSIX; on Windows a mode does not stop the owner, so the hash is the detector there. It is not a container: the machine around the tree is not fenced. Six self-test cases prove the clean pass, the edited file, the new file, the timeout and the removal |
| `python3 tools/check-deps.py`, `--selftest` | the dependency allowlist: every `FetchContent_Declare(<name>` in `templates/*/CMakeLists.txt` must have a row in `tools/dependency-allowlist.json` with the repository it may come from, and the declaration must carry `GIT_TAG` or `URL_HASH SHA256=`; every NuGet package id in `tools/fetch-ort.ps1`'s hash table must be listed with a full 64-character hash, and every `Microsoft.*` default in the ONNX Runtime action must be listed. A name that reaches a build without a row is refused here and again at G3, because the risk an agent pipeline faces is not an old version but an invented name. Six self-test cases build the faults it exists to catch, with no compiler |
| `python3 tools/check-model-canary.py` | does the shipped model still load on **whatever runtime is installed**, and does it still reproduce the committed golden? Prints the runtime version and the model's opset; unpinned by design, so the weekly `canary` job can ask it of the newest release |
| `python3 tools/make-testmodels.py --out <dir>` | synthetic 1/3/4-channel and 2x ONNX models plus the H/W-dynamic three-conv chain the frame-time probe times, so nothing needs a download |
| `python3 tools/compare-instances.py golden.json produced.json [--iou 0.5]`, `--self-test` | per-instance IoU against a golden with one PGM per instance, plus the instance count and the union reported for comparison: the gate that catches two merged instances, which a union check cannot see (§5.2.1) |
| `python3 tools/model_probe.py model.onnx` | shapes, dynamic dims, size factor, and the alignment multiple the model wants. The frame it probes is the model's own where the model fixes it, else the `test_shape.txt` beside it, else `--size` (64x64 only as a last resort) |
| `powershell -File tools/stage-bundle.ps1 -Manifest <list> -Source <a,b,...> -Target <dir> [-Licence <rel>] [-ExpectGeneration <n>]` | the staging step of a release bundle: first complete source, SHA-256 per copy, `.staging` and one rename, named failures for a missing file, a mid-copy read error, a wrong `cudnn64_<n>.dll` generation and a licence path that does not exist. Its own test is `tools/stage-bundle-test.ps1`, 25 checks, one fixture per failure mode - including a run killed between the two renames, whose `.previous` is restored before the next check |
| `python3 tools/ofx-install.py install BUNDLE --into DIR [--force]`, `uninstall --into DIR`, `check --into DIR` | the install step a build folder never had: `install` refuses the layout faults of `packaging-standards.md` §1 before it copies, goes through a `.installing` directory and a rename, and writes `.ofx-install.json` with every file it copied; `uninstall` removes exactly that record and refuses with `nothing installed` when there is none; `check` is the did-it-load diagnostic - layout, then dlopen and `OfxGetNumberOfPlugins`/`OfxGetPlugin`, printing `loaded NAME: n plug-in(s): id` or `NOT LOADED: <reason>` and exiting 1 for an empty folder, a module that is not a library, a wrong stem or no module. `tools/check-install.py` is its eight-check harness, run by `run-tests.sh`; the verb checks read the tool's own usage line, so a deleted `check` verb fails the harness. What it does not do: no host has scanned the folder, and the per-host default folders are not measured here ([`install-check.log`](../evidence/2026-12-11-install/install-check.log)) |
| `python3 tools/check-splits.py` | every registered document split, against the frozen copy it came from: a moved line has to sit in exactly one place across the hub and its parts, a part may not carry a line the original did not have, a moved heading must be in one part and not in the hub, and the hub has to link each part. It is what makes "split, never shortened by deletion" (`maintaining-this-skill.md` §2) a check instead of a promise. Faults: dropped, duplicated, invented and orphaned lines each fail by file and line ([`splits.log`](../evidence/2026-12-12-splits/splits.log)) |
| `python3 tools/check-generator-stages.py` | the generator template's two ladders, `test/run-tests.bat` and `test/run-tests.sh`: nine stages each, numbered 1..9 in order, and the same text stage for stage after lowercasing, removing Windows `^` escapes and dropping a trailing parenthetical (the `.sh` names the sanitizer it used, the `.bat` has none). A stage on one platform only, a stage renamed on one side, or a reordered ladder fails by file and line - the divergence that once left the top-origin control in the `.sh` alone, with the `.bat` printing that both controls were refused after running one ([`generator-stages.log`](../evidence/2026-12-12-generator-stages/generator-stages.log),
[`fault-injection.md`](../evidence/2026-12-12-generator-stages/fault-injection.md)) |
| `python3 tools/check-patterns.py` | builds `testkit/patterns/` with CMake and runs it: fifteen checks of the six plug-in patterns that `debugging-and-symptoms.md` §9 states, with no host and no OFX headers - a choice menu that cannot grow after `describe`, a failed render that writes no parameter and leaves the destination byte-identical, a per-user write target created first, a derived value reused for the same source pointer and rebuilt for a new one, a reader fuzzed with four truncations and sixty-four samples (half carrying the magic) and a trailing byte, and a drag clamped to the descriptor's range ([`patterns.log`](../evidence/2026-12-12-plugin-patterns/patterns.log), and a reverted behaviour for each of the six, plus the staging rule, in [`fault-injection.log`](../evidence/2026-12-12-plugin-patterns/fault-injection.log)) |
| `python3 tools/check-bundles.py [--templates DIR] [--no-load]` | the bundle layout has one owner, `cmake/OpenFXBundle.cmake`, and this refuses a template that writes it again: `templates/*/CMakeLists.txt` must include the module and call `ofx_bundle_layout(${PLUGIN_TARGET})`, and must not carry the arch if/else, the two module output properties, the `Contents/Resources/` mkdir, the per-platform install default, `install(TARGETS)` or `add_custom_target(install-bundle)` - six copies was six places for the arch name to differ, and one already shipped a Windows build in `Contents/Linux-x86-64/`. The same run installs every built bundle into a temporary folder with `tools/ofx-install.py` and load-checks it, so a bundle that stops loading fails here; `--templates` points it at a mutated copy, which is how the refusal was measured. `--depth-probe` copies every template to `x/y/<name>` - a depth no template here has - builds each copy there and installs and load-checks each bundle, which is the test that the module is found by the upward search and not by `../../`; ONNX is built there when `ONNXRUNTIME_ROOT` is set and named `NOT RUN` when it is not ([`bundle-depth.log`](../evidence/2026-12-11-bundle/bundle-depth.log)) ([`bundle-path.log`](../evidence/2026-12-11-bundle/bundle-path.log)) |
| `python3 tools/check-hosts.py [--table PATH] [--references DIR]` | the host-property table, `references/hosts-properties.tsv`, held to the fake host and to the prose: one row per (host, property) with its value, the date and where the evidence is. It refuses a duplicate, a date that is not YYYY-MM-DD, an evidence path that is not in the tree, a fake-host profile whose `api_version`, tiles, multi-resolution, temporal-access or background flag differs from its row (and a profile field with no row), a row for a profile that no longer exists, a document that never names its host, and a `[B]` row whose document does not carry the property's own token - the last is what stops the table claiming `AlwaysUsesVRAM` while the prose never says it. `--selftest` is seven checks on fixtures, one per drift plus the clean tree, and costs nothing ([`hosts-table.log`](../evidence/2026-12-11-hosts/hosts-table.log)) |
| `python3 tools/unpack-ort-nuget.py <package.nupkg> <root> <platform>` | the unpack half of `.github/actions/onnx-runtime/action.yml` as a file instead of a here-document inside the action's `run:` block: a block scalar strips its common indentation, so a terminator written in the block arrives indented and bash reads the rest of the script as here-document text - the action failed on every job of every workflow with `here-document at line 10 delimited by end-of-file (wanted PY)`. Writes headers from `*/native/include/`, `.dll` to `bin/`, `.so`/`.lib` to `lib/`; exits 1 on an unreadable archive or a package without a header, 2 on a wrong argument count |
| `powershell -File tools/fetch-ort.ps1 -Version 1.32.0 [-Destination <dir>] [-Cache <dir>] [-Force]` | the ONNX Runtime package the Windows runs use, fetched from NuGet and checked against a SHA-256 pinned in the script; an unpinned version exits 2 and a mismatch exits 1, with the file removed. Unpacks `include\` and `bin\` into the layout `ONNXRUNTIME_ROOT` expects, and finds the header directory wherever the package keeps it (1.20.1 `build\native\include`, 1.32.0 `buildTransitive\native\include`). The run that produced a working root is [`fetch-ort.log`](../evidence/2026-11-30-windows/fetch-ort.log) |
| `python3 tools/_model_shape.py models/test_shape.txt` | the frame a model and its fixtures agree on: reads `channels height width`, and prints the IREE spelling (`1x3x48x64xf32`). The merge of a model's declared input with that file lives here, and `model_probe.py`, `check-model-canary.py` and `aot-compile-model.sh` all call it instead of carrying the shape as a constant The frame it prints and the failures on a lying file are in [`model-shape.log`](../evidence/2026-11-26-linux/model-shape.log) |
| `python3 tools/bench_ep.py model.onnx` | median/p90 per execution provider, through whichever providers the installed Python wheel has - the CPU ones, and since 2026-12-05 the CUDA one too, because `.venv` has `onnxruntime-gpu` 1.23.2 with `.validation/ort-gpu-1.20.1/bin` on `PATH` |
| `python3 tools/make-vram-model.py --out <dir> --mib 9000 [--json]` | a real ONNX model whose two 1x1 convolutions carry `--mib` of float32 weights (9,437,307,204 B at 9000) plus a 3x3 ramp that grows with the tile, Conv/GlobalAveragePool/Add only, weights in a second file: what `sweep-vram.sh` needs to reach a real OOM instead of `no OOM up to core 128`. Deterministic (same bytes and SHA-256 every run), generated rather than downloaded, and `--selftest` writes a tiny one, runs it on the CPU, then requires the load to fail with the weights file moved away |
| `tools/bench-ep-frame.bat <ort-root> <model.onnx> <W> <H> [--iterations N] [--warmup N] [--threads N]` | one frame's wall clock on the CPU and the CUDA execution providers, from the bundled package's own DLLs - the table in `runtime-comparison.md` §5, reproducible from the tree rather than from a scratch program. It compiles `bench-ep-frame.cpp` into `<ort-root>/bin` on purpose: the `onnxruntime.dll` and `onnxruntime_providers_cuda.dll` beside the .exe are what a bundle ships, and they win over anything on `PATH`. The model is the one `make-testmodels.py` writes (`conv_chain_3ch_64.onnx`) |
| `tools/bench-ep-frame.sh <ort-root> <model.onnx> <W> <H> [...]` | the same on POSIX, with `$ORIGIN` as the rpath instead of Windows' beside-the-exe lookup. The 111.7/112.4 ms in that table are Windows numbers; a Linux row would be a second measurement, not this one |
| `tools/bench-ep-frame.cpp` | the program behind both scripts: `ModelRunner::Run`'s per-frame path (an `OrtValue` over the caller's buffer, `Run`, `memcpy` back), the template's six CUDA provider keys, every sample printed, min/median/p90/max, the first frame separately because it carries context creation and kernel loading, two rounds in opposite order, and a CPU-versus-CUDA output comparison so a silent fallback shows up as zero difference rather than as a fast row |
| `tools/aot-compile-model.sh [model] [outdir]` | compiles the committed model ahead of time with IREE - ONNX to MLIR, an `llvm-cpu` artifact and a Vulkan/SPIR-V artifact - then runs the CPU one and compares it with the golden; the input spec and the fixture paths come from the model's directory (`test_shape.txt`), and an input whose length disagrees with that file is a failure with both numbers, not a runtime shape error. Names a missing tool instead of failing silently |
| `tools/opencl-spike.sh` | compiles `opencl-spike.cpp` and runs it against `OPENCL_LOADER_LIB` (optionally with `OCL_ICD_VENDORS`): opens the loader, picks the first platform and device, creates a context and a command queue, then runs a buffer kernel and a 2D RGBA-float image kernel and compares both results with the numbers that went in. Exit 1 when a path's numbers are wrong, 2 when the loader or the platform is missing - a machine with no OpenCL says so instead of reporting a clean run |
| `tools/opencl-spike.cpp` | the program behind that script: the OpenCL 1.2 ABI declared by hand and resolved with `dlopen`/`dlsym`, so it compiles where `CL/cl.h` is absent - which is what a render node looks like when the host owns the runtime |
| `tools/measure-halo.sh model.onnx` | tile overlap per model, writes `<model>.halo.json` |
| `tools/measure-halo.cpp` | the same measurement without a shell, walking the plug-in's own `RunWhole`/`RunTiled` so the number is the one the plug-in will need (Windows, MSVC or clang) |
| `tools/sweep-vram.sh model.onnx` | largest tile before ORT runs out of VRAM (needs a GPU, and a model big enough to exhaust one - `make-vram-model.py`). It classifies the whole first error line, because `bfc_arena.cc:359` puts its "Failed to allocate memory" after the node name and a 200-character cut reported a real OOM as "a reason that is not memory" until 2026-12-05 |
| `ai_pipeline_test --model model.onnx [--size WxH] [--iterations N] [--profile]` | the template's harness on a real model: the shipped fixture is 611 bytes, so this mode loads the one named, requires the CUDA provider (a CPU session is a failure, not a slow frame), checks the label against the runtime's profile trace, prints a median and an FNV-1a checksum of the output - two separate processes printing one checksum is repeatability across runs. The test target copies the root's `onnxruntime_providers_cuda.dll` beside the executable, because the provider is preloaded from that folder and not from `PATH` |
| `python3 tools/bench-frames.py [--frames N] [--warmup N] [--sizes WxH,...] [--opencl] [--out FILE] [--json FILE]` | the standardised frame benchmark: one protocol over every built gain bundle - 3 warm-up renders then 20 timed `render()` calls, min/median/p90/p99/max, frames per second, GB/s read+written and the plug-in's own device label - so the CPU, OpenCL and Vulkan rows are comparable, which the per-suite throughput blocks are not (they each picked a size and a sample). Writes a Markdown table and, with `--json`, the raw rows. The nine-axis coverage it does and does not fill is `runtime-comparison.md` §3; the 2026-11-30 run is [`frame-benchmark.log`](../evidence/2026-11-30-windows/frame-benchmark.log) |
| `python3 tools/make-fixtures.py [--check] [--degraded DIR]` | writes the ten visual-regression fixtures as planar RGB float32 plus `manifest.json` with a SHA-256 per file; `--check` re-derives every byte and the manifest and compares them with what is committed, so a fixture cannot drift from its generator; `--degraded DIR` writes the two lossy references the thresholds are measured on (an 8-bit round trip, and a 3x3 box applied twice) and nothing else |
| `python3 tools/check-fixtures.py [--harness B --bundle F] [--measure --out FILE] [--reference q8|blur3] [--json FILE] [--selftest]` | runs the fixture matrix: per fixture, the contract harness as its own reference with the floors from `tests/fixtures/thresholds.json` (`--psnr-min`/`--ssim-min`, so the harness enforces them), the report read back and compared with the exit status rather than trusted instead of it. `--measure` runs the two degradations and writes the thresholds - the tighter measured loss truncated to whole dB, plus the other measurement, a `witness` flag and the reason; `--reference q8` or `blur3` substitutes a degraded reference, which is how a floor is shown rejecting a real run; `--selftest` is nine cases of the comparison and the report parser |
| `testkit/measure-readback.cu` | the readback measurement behind `cuda-streams-and-memory.md` §4.2 and §4.4: the plug-in's real gain kernel (it includes `templates/minimal-cuda-ofx/src/Kernel.cu`) with the same frame copied back two ways - `cudaStreamSynchronize` then blocking `cudaMemcpy` (the serial form the harness took before 2026-12-01), and `cudaMemcpyAsync` on a second stream reading the previous frame beside the kernel, joined by events - both timed with CUDA events, both on pinned host buffers, interleaved frame by frame in one loop so a busy minute hits both, 20 warm-up frames discarded, p50/p95/mean printed, and the two host buffers compared at the end (exit 1 if they differ). `nvcc -DOFXPLUGIN_WITH_CUDA=1 -arch=sm_86 -O2 -std=c++17 testkit/measure-readback.cu -o measure-readback.exe`, then `--size WxH --frames N --warmup N`. About 270 lines, and the run behind the table is [`async-analysis-copy.log`](../evidence/2026-12-01-windows/async-analysis-copy.log) |
| `testkit/bench_main.cpp` | the driver behind that runner, built by `testkit/build-contract-test.bat <out> <include> bench_main.cpp [cuda]` (the third argument selects the main source, the optional fourth compiles the fake host with CUDA): loads the bundle, describes it, creates an instance, times the render loop, and reads the `device` label back through the property suite before destroying the instance - after `destroyInstance` the value is gone, and unloading the module before the host made the image destructors call into an unmapped DLL. `--cuda` hands the plug-in device pointers and `--cuda-stream` a stream (`cuda-streams-and-memory.md` §2), which is what makes one protocol time `CPU_ONLY`, `CUDA_ONLY` and `CPU_CUDA_HYBRID` on the same frame; `--digest` prints an FNV-1a hash of the destination frame, so two runs can be compared to each other rather than to an expectation - the equality check behind [`hybrid-execution.log`](../evidence/2026-12-01-windows/hybrid-execution.log) |
| `tools/host_cuda_probe.cpp` | which CUDA loader wins inside a host process, reproduced without the host: the module list and the file a name resolves to (Windows) |
| `tools/ep_register_probe.cpp` | whether the 1.22 registration API works outside a plug-in: registration, device list, append, run, unregister, with `--stop N` to bisect |

Every comparison the harness trusts is shown failing before it is credited with
passing. Three of them have their own test: `testkit/selftest-compare.sh` corrupts
a reference, `tools/check-glibc.sh --selftest` lowers the bound until the check
must refuse, `tools/probe-env.py --self-test` removes a capability until the
suite that needs it stops reading ready, and `tools/check-runtime.py --self-test`
feeds a CUDA 13 provider to a CUDA 12 host gate and requires the refusal; the last
two run on both routes too, because neither needs a toolchain. The glibc one runs in `./run-tests.sh` on **both routes** - the
control that feeds the gate a bound it must refuse is [`glibc-gate-control.log`](../evidence/2026-11-26-linux/glibc-gate-control.log), and the run it was added to is the one this paragraph describes.
POSIX one and the Windows one, because it feeds a **canned** `readelf` and so
needs neither binutils nor an ELF binary - and as a step in the `docs` workflow,
where it fails a pull request before the template builds start. What it proves is
the comparison and the argument handling, in nine cases: a bundle within the
bound passes, while a bound one step too low, a requirement above the bound, an
object `readelf` cannot read, an empty tree, an unparsable bound and a missing
path each produce the exit code and the line they should - and a bound above the
highest or a file mentioning only `GLIBCXX_3.4.29` passes instead of failing on a
version that is not glibc.

What it does not prove is that a real `readelf` reports a real `.ofx` the way the
canned one does - that still needs a Linux build and
`tools/check-glibc.sh --max 2.17 <bundle>`.

The restructure gate runs in the same job: `tools/coverage-check.py` derives its
baseline from commit `4290e68` - which is why that job checks out with
`fetch-depth: 0` - and fails when a distinctive word of the pre-move corpus no
longer occurs anywhere in the tree, so what it proves is that moving the
documents into `references/` lost no vocabulary, not that every sentence survived
word for word.

`./run-tests.sh` exits 0 with `RUN_VALGRIND=0` in about two minutes on the
authoring machine; with memcheck enabled (the default when valgrind is on
`PATH`) it takes close to five. `CPU_ONLY=1` forces the CUDA template's CPU path
when no toolkit is installed. In that mode - and on a machine without `nvcc`,
which lands in the same mode - the summary prints `NOT RUN: GPU kernels` next to
a `NOT VERIFIED` block instead of a line claiming kernels ran, so a CPU-only run
cannot be read as one that exercised the device. The OpenCL template gets the
same treatment with a red run instead of a note: no device on the machine means
the suite exited **77**, so the summary prints `NOT A PASS:
templates/minimal-opencl-ofx` and a CI run stops there (`ALLOW_SKIPPED_TEMPLATES=1`
accepts the hole explicitly). `windows.yml` does not call this script; it runs
`run-tests.bat` and turns its exit 77 into a `::notice` naming the missing device,
which is the same statement in the form a hosted Windows runner can carry.

**Where the inference template's ONNX Runtime tree comes from.** `ONNXRUNTIME_ROOT`
must contain `include/onnxruntime_cxx_api.h` and `lib/libonnxruntime.so`. The pip
wheel is not enough - it ships the shared library without a single header, which
is how a run ends in "build is not configured" two steps later. The NuGet package
carries both halves; this is the recipe that produced the 1.32.0 tree behind the
2026-11-26 rows, and `.github/actions/onnx-runtime` does the same in CI:

```bash
curl -fsSL -o /tmp/ort.nupkg \
  https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/1.32.0/microsoft.ml.onnxruntime.1.32.0.nupkg
python3 - <<'PY'
import os, shutil, zipfile
root = ".validation/ort-1.32.0"
os.makedirs(f"{root}/include", exist_ok=True)
os.makedirs(f"{root}/lib", exist_ok=True)
with zipfile.ZipFile("/tmp/ort.nupkg") as z:
    for n in z.namelist():
        if n.startswith("build/native/include/") and n.endswith(".h"):
            with z.open(n) as s, open(f"{root}/include/{os.path.basename(n)}", "wb") as d:
                shutil.copyfileobj(s, d)
        elif n == "runtimes/linux-x64/native/libonnxruntime.so":
            with z.open(n) as s, open(f"{root}/lib/libonnxruntime.so", "wb") as d:
                shutil.copyfileobj(s, d)
PY
export ONNXRUNTIME_ROOT="$PWD/.validation/ort-1.32.0"
```

`tools/check-runtime.py "$ONNXRUNTIME_ROOT"` reads the result back: the API
version the header declares, whether the entry points this repository calls are
there, and what the provider libraries export.

**On Windows the same recipe is one package and three directories.**
`Microsoft.ML.OnnxRuntime.Gpu.Windows` carries the headers, the core library, the
CUDA provider and the TensorRT provider in a single `.nupkg`, and the template
wants `include\onnxruntime_cxx_api.h`, `bin\onnxruntime.dll` and
`lib\onnxruntime.lib`. Verified on 2026-11-26 by unpacking the package this
checkout already had and building the template against the result:

```bash
curl -fsSL -o ort-gpu-win.nupkg \
  https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime.gpu.windows/1.32.0/microsoft.ml.onnxruntime.gpu.windows.1.32.0.nupkg
python3 - <<'PY'
import os, shutil, zipfile
root = ".validation/ort-gpu-1.32.0"
for sub in ("include", "lib", "bin"):
    os.makedirs(f"{root}/{sub}", exist_ok=True)
with zipfile.ZipFile("ort-gpu-win.nupkg") as package:
    for name in package.namelist():
        base = os.path.basename(name)
        if "/native/include/" in name and name.endswith(".h"):
            target = f"{root}/include/{base}"
        elif name.startswith("runtimes/win-x64/native/") and name.endswith(".dll"):
            target = f"{root}/bin/{base}"
        elif name.startswith("runtimes/win-x64/native/") and name.endswith(".lib"):
            target = f"{root}/lib/{base}"
        else:
            continue
        with package.open(name) as source, open(target, "wb") as destination:
            shutil.copyfileobj(source, destination)
PY
export ONNXRUNTIME_ROOT="$PWD/.validation/ort-gpu-1.32.0"
```

Three details are where a hand-written extraction goes wrong first: the GPU
package keeps its headers under `buildTransitive/native/include` where the core
package uses `build/native/include` (matching on `/native/include/` covers both);
the DLLs and the import libraries go to different directories, and the template
links neither - it loads `bin\onnxruntime.dll` from beside the `.ofx`; and the
download is 246 MB, so cache the unpacked tree, not the package.

What that run produced from the 1.20.1 package in this checkout - the 1.32.0 tree
behind the 2026-11-26 rows has the same `include`/`lib`/`bin` layout - is nine
headers, four DLLs and four import libraries. `tools/check-runtime.py` reads
`ORT_API_VERSION 20` out of it and reports the CUDA provider exporting one symbol
and importing cuBLASLt 12, cuBLAS 12, cuFFT 11, cudart 12 and cuDNN 9; with
`ONNXRUNTIME_ROOT` pointing at it, `templates\onnx-inference-ofx\build.bat`
produced `build\bundle\OnnxInference.ofx.bundle\Contents\Win64\OnnxInference.ofx`
([log](../evidence/2026-11-26-windows/ort-nuget-recipe.log)).

**The CUDA DLLs are not in that package.** The provider imports them and they come
from the CUDA Toolkit or the `nvidia-*` wheels, which is what
`-DOFXPLUGIN_CUDA_RUNTIME_DIRS` is for; the bundle in that log reports 16 files at
1540 MB. Shipping them is a licence question before it is a download step:
[`packaging-and-install.md`](packaging-and-install.md).

**The version this repository pins is a single default.**
`.github/actions/onnx-runtime/action.yml` carries it, the three workflows that
need the runtime (`linux.yml`, `windows.yml`, `package.yml`) call that action
without a version argument, and no workflow
names one of its own - so a
bump is that one field plus whatever in the documents states which version a
measurement was taken with, because those sentences are claims about an evidence
log rather than pins.

Measured on the machines this repository has been exercised on: a Linux x86-64
box with no GPU and no host, and a Windows 11 box with an RTX 3060. The 2026-11-22
Windows rows are **[B]** (that run was on another machine); the 2026-11-24 rows
were run in this checkout, including the inference template's first Windows build
at all ([`onnx-inference-suite.log`](../evidence/2026-11-24-windows/onnx-inference-suite.log)),
and the 2026-11-25 rows are the same suite on the CUDA execution provider with
ONNX Runtime 1.20.1 and then 1.32.0
([`onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log),
[`onnx-inference-cuda-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log)).

| Suite | Result |
|---|---|
| CUDA kernels | 3,240 grid launches (vec4 = 1,152, scalar = 2,304), 0 failures |
| CUDA CPU loop | 1,464 components compared, 0 failures |
| CUDA concurrency | 6 threads, 0 failures, TSan-clean |
| CUDA bundle | 2 `T` exports (+5 weak `W`); valgrind `0 errors from 0 contexts` |
| CUDA architectures, user choice | fresh `-DCMAKE_CUDA_ARCHITECTURES=90` → `-- CUDA architectures: 90`; exactly one `--generate-code=arch=compute_90,code=[compute_90,sm_90]` token; a reconfigure without the flag keeps `90` |
| CUDA architectures, default list | fresh configure → `75;80;86;89;90;100;120`; a reconfigure keeps the list (nvcc's default `52` recorded once as the marker) |
| CUDA architectures, pre-marker tree | a tree configured by the pre-marker file (cached `52`, no marker) prints that `52` is nvcc's default and applies `75;80;86;89;90;100;120`; the next configure keeps them. CMake 3.31.6 and 4.4.5 |
| CUDA architectures, pre-marker tree with `-D 90` | the same tree configured with `-DCMAKE_CUDA_ARCHITECTURES=90` (`UNINITIALIZED` in the cache) stays on `90`, with no default-list notice |
| Reference build | one command from a tree with no headers/build dir; 2 dynamic symbols total, `dlopen` + `OfxGetPlugin` → 1 plug-in |
| Inference golden | C++ vs Python max absolute difference = 0 over the frame |
| Inference tiling | tile 5/13/17/256 and odd 1×1, 7×5, 64×3, 3×48 all `0` |
| Inference control | `halo = 0` deviates by `0.263276` (expected) |
| Inference bundle | 2 `T` exports (+6 weak `W`), `NEEDED libonnxruntime` = 1, `RUNPATH $ORIGIN` = 1 |
| Inference suite, Windows (ORT 1.20.1) | first Windows build of the template: host contract **160 + 82 checks, 0 failed**, golden difference `0`, tile 5/13/17/256 and the odd sizes `0`, 2 exports, `onnxruntime-ofx.dll` beside the `.ofx` ([`onnx-inference-suite.log`](../evidence/2026-11-24-windows/onnx-inference-suite.log)) |
| Inference suite, Windows, CUDA provider (ORT 1.20.1) | provider and its CUDA imports bundled beside the `.ofx` (16 files, 2686 MB), label `CUDA (device 0, 1 thread, bundled CUDA)`, same contract **0 failed**; the exact golden is off by between `1e-8` and `1e-7` - rounding order of the device - so the run only passes through the `1e-5` retry ([`onnx-inference-cuda.log`](../evidence/2026-11-25-windows/onnx-inference-cuda.log)) |
| Inference suite, Windows, CUDA provider (ORT 1.32.0, CUDA 13) | the same suite on the current runtime: provider shipped as an EP plugin, 16 files and 1540 MB beside the `.ofx`, same label, same `0 failed`, same `1e-5` retry, and no change to the template's source ([`onnx-inference-cuda-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cuda-1.32.log)) |
| One-hole headline, Windows (ORT 1.20.1, `CPU_ONLY=1`) | `ONNXRUNTIME_ROOT` set but no CUDA path: the summary reads `all suites that ran passed, but the GPU step did not run:` with `NOT RUN: GPU kernels (CPU_ONLY)` under it - one hole, named, not rounded up. The inference template still ran on the GPU package's provider: label `… tf32 off, all nodes on CUDA`, **160 + 160 + 82 checks, 0 failed**, and the build against the older headers is what caught the C++-only option wrapper that 1.20.1 does not have ([`onnx-1.20.1-cpu-only.log`](../evidence/2026-11-25-windows/onnx-1.20.1-cpu-only.log)) |
| Inference fallback probe, Windows (ORT 1.32.0, CUDA 13) | a throwaway session with `session.disable_cpu_ep_fallback=1` loads the graph, so the label reads `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, all nodes on CUDA)` in both host profiles; the control - same model, same runtime, no provider appended - fails with the key and builds without it, so the key is doing the work ([`onnx-fallback-probe.log`](../evidence/2026-11-25-windows/onnx-fallback-probe.log)) |
| Host profiles, the five templates with a `.bat` runner | the contract runs once per host shape (`--host-profile nuke`, `resolve` and `natron`, §5): **124 × 3** for `ReferenceGain`, **172 × 3** for `MinimalCudaGain` (168 before the device-handover stage of 2026-12-01 added two label checks per profile), plus that runner's 128-check hybrid run and 104-check `gpux` run, **154 × 3 + 156 + 88** for `OnnxInference` (the 156 is the shipped-model pass and the 88 the tiled one), 0 failed in every pass, identical counts in all three shapes. The tiled pass skips two concurrency blocks (`--concurrency-threads 0`) and prints them as `skip 1`/`skip 2` since 2026-11-30, so they are not in the 88. `MinimalOpenclGain` has the same **118 × 3** on its CPU path, on Linux and since 2026-11-26 on Windows too, and its device-enabled checks are counted in the OpenCL rows below, not here |
| Full gate after the 2026-12-05 fixes, Windows (2026-12-05) | `OFX_SOURCE_DIR=… ONNXRUNTIME_ROOT=… ./run-tests.sh` exits 0 with `all suites that ran passed, but the Vulkan template was not built`: docs drift, reference build + artifact (dumpbin), the fake host, the CPU-only compile, the OpenCL device suite, the GPU kernels, the negative controls, the ONNX halo check and the self-tests all ran, and `NOT RUN: minimal-vulkan-ofx` because there is no Vulkan SDK ([`gate.log`](../evidence/2026-12-05-review/gate.log)) |
| Imported project route, Windows (2026-11-27) | `tests/resolve/poc.py --import-project .validation/drp/row19-final.drp --gui` on Resolve Studio 21.2.0.5 with the provider-only ONNX bundle rebuilt after be06bc4: `ImportProject` → `True`, `LoadProject('row19-final')` → the project, the timeline's one item carrying one OFX effect, one frame `Complete` in 808 ms at 1920×1080, `mae 94.872843` / `max_pixel 255` against the source, and `$ONNX_PROVIDER_LOG` = `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena kSameAsRequested, all nodes on CUDA) \| …/Contents/Resources/model.onnx`. The host log for that session carries no `onnxinference` line at all, against dozens of `Create context … failed` when the same route ran on the pre-guard bundle. `timelineFrameWidth`/`Height` answer `''`, so the render keeps the project's format. `-nogui` did not reach a scriptable host in four attempts that hour; `--gui` did in 23 s (**[V]**, [`row19-imported-project.log`](../evidence/2026-11-27-windows/row19-imported-project.log)). The same route was re-run at 20:51 on the current bundle to answer what `mae 94.873` leaves open: `--project <path>` still ends in the host's refusal (absolute path included), the round trip renders, and the frame is **bit-identical** to `test_conv.onnx` computed outside the host on the CPU (`mae 0.000000`, `max_pixel 0`, all 6,220,800 RGB bytes), alpha bit-identical to the source, `$ONNX_PROVIDER_LOG` = `all nodes on CUDA \| …/Contents/Resources/model.onnx` (**[V]**, [`row19-project-roundtrip.log`](../evidence/2026-11-27-windows/row19-project-roundtrip.log)) |
| OpenFX SDK commit in the build report, Windows (2026-11-27) | every template reads the fetched checkout's HEAD after `FetchContent` and prints it: `-- OpenFX SDK: ab779510b265 from 'Z:/…/.ofx-ref'`, and writes `<build>/openfx-sdk-commit.txt` = `ab779510b265 <dir>`; with `-DOFXPLUGIN_REQUIRE_SDK_COMMIT=ON` against a header copy that has no `.git`, the configure stops with `OFXPLUGIN_REQUIRE_SDK_COMMIT=ON but '…\.validation\ofx-nogit' has no .git to read a commit from` and exit 1. Every template in the tree at that date re-configured after the change (`minimal-ofx` also built, exit 0); the CUDA one only with `-DOFXPLUGIN_ENABLE_CUDA=OFF`, because MSVC 1950 is newer than the toolkit accepts - the pre-existing guard, not this change. |
| Harness label assertion, Windows (2026-11-27) | the CPU-node step used to assert two phrases with `findstr` in `test.bat` and `grep` in `run-tests.sh`; `--label-contains NAME=TEXT` (repeatable, needs `--label-param`, and NAME must be that parameter) moves the assertion into `testkit/contract_main.cpp`, so both runners ask the harness and a failure prints the label it read. Positive run: `ok 32 - label parameter 'provider' contains "nodes left on CPU"`, `ok 33 - … contains "fallback: "`, **100 checks, 0 failed**. Negative control: asking the same label for `all nodes on CUDA` gives `FAIL label parameter 'provider' contains "all nodes on CUDA": the label reads "CUDA (device 0, 1 thread, …nodes left on CPU) - fallback: …"` and `contract_test: 32 checks, 1 failed`. Three argument errors are named rather than ignored: `--label-contains` without `--label-param`, a different NAME than the parameter read, and a value with no `=` (`wants NAME=TEXT`), each exit 2. |
| Device-suite failure path, Windows (2026-11-27) | the Vulkan runner's `[6/6]` gained its label pass, and the insertion pushed the `goto :error` **below** it, so a device suite exiting 1 fell through into the label run: with `build/self-test/vulkan_suite.exe` replaced by a copy of `fc.exe` (exit 1 when called with no arguments) the runner printed `all Windows checks passed`, exit **0**, and ran the label pass once. With the branch restored: `FAILED (see the step above)`, exit 1, label pass never reached; the real suite back in place, `ok 77 - label parameter 'device' contains "Vulkan"` and green again. A scan of the other runners found no second instance - the OpenCL suite tests its status with explicit `if not ... if not ...` - and the `.sh` twin already handled the failure in its `*)` arm (**[V]**, this row's runs) |
| Allowlist corpus check, Windows (2026-11-27) | the scan now asks whether its own allowlist is still true, and the first run answered no: `OFX::throwSuiteStatusException(kOfxStatErrMissingHostFeature);` occurs five times in the templates and **zero** times in `.ofx-ref/` - the SDK documents the status code in `ofxCore.h` and never spells that exception line - so the entry allowed nothing and was removed. Green after that: 51 matches, six allowlisted, 0 problems. `OFX_PROVENANCE_CORPUS=".ofx-ref;<second>"` puts two checkouts in one scan (measured: `compared against 2 checkout(s) (.ofx-ref, .validation/corpus-b)`), and naming a directory that is not there reports it and exits 1 (**[V]**, this row's commands) |
| License and provenance gate, Windows (2026-11-27) | `tools/check-provenance.py` fills the gap between `LICENSE` and the tree: 34 tracked files carried no `SPDX-License-Identifier` (every `build.bat`/`build.sh`, every `run-tests.bat`, all of `tools/*.py`, `tests/resolve/*.py`, `testkit/*.bat|py`, `cmake/spv-header.cmake`, `shaders/gain.comp`), so they got one and the tool now fails a new file without it; the same run compares every line of 45+ characters against `.ofx-ref/` and reports 51 matches, six distinct, all six documented API idioms - `throwSuiteStatusException` (36 of them), `addSupportedContext` (10), `setRenderWindow` (4) and one `getBounds()` line - and 0 problems, which is the first measured form of the "no code was copied" claim that `THIRD_PARTY_NOTICES.md` and `reference-projects.md` made in prose. Wired into `run-tests.sh` beside `check-docs`, with `--self-test`; a machine without `.ofx-ref/` prints `NOT VERIFIED` and still exits 0. |
| CPU-node label, Windows (2026-11-27) | the contract suite now feeds `templates/onnx-inference-ofx/models/cpu_node.onnx` - `Hardmax`, which the CUDA EP of onnxruntime 1.20.1 does not implement - through the harness with `--label-param provider` and no golden, so the label's second half is asserted and not merely documented: `CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena kSameAsRequested, nodes left on CPU) - fallback: This session contains graph nodes that are assigned to …`, **100 checks, 0 failed** - the two label phrases are asserted by the harness itself since 2026-11-27 (`--label-contains`, see the row below) - inside a suite run that also passed 148 x 3 host profiles, 150 and 84. With a CPU runtime root the same block prints `NOT VERIFIED` with the reason and the suite still exits 0. The fixture was chosen by measurement: `RandomNormalLike` and `MeanVarianceNormalization` fail session creation on this runtime and prove nothing about the label. Wiring in `test.bat` and `run-tests.sh` ([`onnx-cpu-node-label.log`](../evidence/2026-11-27-windows/onnx-cpu-node-label.log)). |
| Vulkan 300-frame memory comparison, Windows (2026-11-27) | `build/self-test/vulkan_suite.exe --frames 300` (the suite grew the flag for this; default stays 20) on the RTX 3060 with Vulkan 1.4.357 measures one host-visible buffer against device-local plus staging over 300 frames of 1920×1080 RGBA32F, twice: **102.5 ms/frame host-visible** (dispatch 13.4, copies 89.0) against **117.2 ms/frame device-local** (dispatch 27.9-28.1, copies 89.0-89.4), CPU loop 3.0, `vulkan_suite: 26 checks, 0 failed` both runs. A third 300-frame run, after the
forced-CPU path stopped creating a device it did not use, measured 106.7
host-visible and 117.6 device-local with dispatch 15.5 / 26.4 and the same 89-91
ms of copies - so the two numbers above are one observation each, and
`vulkan-compute.md` §3 quotes the range over the three. The arrangement added for
throughput
 throughput is ~14% slower at this size, because staging puts the frame over PCIe twice; the copies are ~89 ms either way, i.e. 66.4 MB per frame through mapped memory at ~0.75 GB/s both directions. Quoted in `vulkan-compute.md` §3 and `cmake-and-linking.md`; `--frames 0` and an unknown flag exit 3, not 2, so a bad argument cannot read as `NOT VERIFIED` ([`vulkan-300-frames.log`](../evidence/2026-11-27-windows/vulkan-300-frames.log)). |
| Vulkan runner parity (2026-11-27) | `test/run-tests.sh` now runs the same steps as the `.bat` and decides the device step the same way - 0 pass, 2 no device -> `NOT VERIFIED`, anything else fails - with the function exercised against stub exits 0/2/7, a missing binary, a non-executable file, a directory and `OFXPLUGIN_VULKAN=OFF` ([`vulkan-device-step-guard.log`](../evidence/2026-11-27-windows/vulkan-device-step-guard.log)); the shell runner itself is unrun on Linux here (**[V]** for the guard, **[U]** for a Linux run) |
| Vulkan device suite, Windows (2026-11-27) | `templates/minimal-vulkan-ofx/test/run-tests.bat` runs a last step that is not OFX at all: `build/self-test/vulkan_suite.exe` puts the same frames through the same `Engine` the plug-in uses and through the CPU loop it falls back to - workgroup edges at 1/61/256/257 px, gains 0.0/0.5/1.0/3.75, 1080p, 4K, buffer reuse after 4K, five applies on one buffer, the same frame through host-visible and device-local memory (bit-identical), and the two refusals - and compares every channel with alpha included: **26 checks, 0 failed**. The runner has six steps since the path-policy test was added: `build/self-test/vulkan_mode_test.exe` (29 checks, the six gates, no device needed) runs before the artifact check, the contract step renders once with `OFXPLUGIN_VULKAN_MODE=cpu` and asserts the `Device` label says so, once with `gpux`, a word the parser rejects, and asserts the label carries the sentence `OFXPLUGIN_VULKAN_MODE='gpux' is not auto, cpu or gpu` - the parser's half is the policy test's, the label's half had no check before that run - and once the device suite has answered 0 the runner renders again and asserts the other side of that parameter - the adapter and its Vulkan version, `contains "Vulkan"` - which is 94 more checks and the reason the template's count is 899 ([`vulkan-mode-policy.log`](../evidence/2026-11-27-windows/vulkan-mode-policy.log)). It also prints throughput, which is the part that says a GPU is the wrong tool for a pointwise multiply: host-visible 95-99 ms/frame at 1080p, device-local 109-119 ms, CPU loop 3.0-4.2 ms on the RTX 3060, of which the CPU copies are 89-92 ms on 132.7 MB each way. The same run shows the SDK discovery: with only `VULKAN_SDK` set, `build.bat` found the headers and glslc, built with no warnings, and the contract suite was 118 x 4 + 90 checks, 0 failed - three host profiles, the run that refuses both capability writes and the install run, before the forced-CPU run existed (**[V]**, [`vulkan-suite.log`](../evidence/2026-11-27-windows/vulkan-suite.log)) |
| The gpux sentence without a device, Windows (2026-11-28) | the same `--label-contains` assertion the device run makes, against the two builds that have no device to name: `-DOFXPLUGIN_VULKAN=OFF`, whose label reads `CPU - built with -DOFXPLUGIN_VULKAN=OFF; OFXPLUGIN_VULKAN_MODE='gpux' is not auto, cpu or gpu`, and the device build on a loader with every ICD hidden (`VK_DRIVER_FILES` at a path that does not exist), whose label reads `CPU - no Vulkan device answered: vkCreateInstance failed: VK_ERROR_INCOMPATIBLE_DRIVER; OFXPLUGIN_VULKAN_MODE='gpux' is not auto, cpu or gpu`. Both runners finish `all Windows checks passed`, the device step reports NOT VERIFIED, and the CPU-only one only reaches that step now that its label assertion follows the build instead of asking every build for `device=Vulkan` ([`vulkan-typo-cpu-label.log`](../evidence/2026-11-28-windows/vulkan-typo-cpu-label.log)) |
| CUDA typo on the Device label, Windows (2026-11-28) | `templates/minimal-cuda-ofx/test/run-tests.bat` with `OFXPLUGIN_GPU_MODE=gpux` in a contract process of its own, asserting the read-only `device` parameter: it reads `CPU_ONLY - the host did not set kOfxImageEffectPropCudaEnabled, so the pixels are host pointers; OFXPLUGIN_GPU_MODE='gpux' is not auto|cpu|cuda|hybrid`, **98 checks, 0 failed**, after the three 162-check profiles, and the run ends `all Windows checks passed`. Before this, the template had no label parameter at all - the word reached `OFX::Log::print` only, which a host does not keep - and the first version of the label wrote the plain CPU reason without the sentence, which this check reported with the label quoted back ([`cuda-typo-label.log`](../evidence/2026-11-28-windows/cuda-typo-label.log)) |
| CUDA Device label, both branches, Windows (2026-11-28) | the label moved from `Plugin.cpp` into `src/ExecutionMode.h`, so the plug-in and `execution_mode_test` call one `PathLabel()`; the test grew four cases and prints what it reads: `CUDA_ONLY - CUDA_ONLY requested`, `CUDA_ONLY - no independent CPU work to overlap`, `CPU_ONLY - the host did not set kOfxImageEffectPropCudaEnabled, so the pixels are host pointers`, and the CUDA_ONLY one with the `gpux` sentence appended. **38 cases**, 0 failed; the contract counts were 162 × 3 + 98 = 584 in that pass, grown to 168 × 3 + 104 = 608 by the entry guard of 2026-11-30 and to 172 × 3 + 128 + 104 = 748 by the hybrid run of 2026-12-01 (`cuda-streams-and-memory.md` §4, [`hybrid-execution.log`](../evidence/2026-12-01-windows/hybrid-execution.log)). **The property write is proven since 2026-12-01**: `FakeHost::setCuda(true)` publishes device pointers with `kOfxImageEffectPropCudaEnabled=1`, each of the CUDA runner's three profiles passes `--cuda --cuda-stream`, and the label the plug-in writes reads `CUDA_ONLY - no independent CPU work to overlap`, with the inverted assertion (`device=CPU_ONLY`) failing in the same harness ([`cuda-host-handover.log`](../evidence/2026-12-01-windows/cuda-host-handover.log), [`cuda-label-branches.log`](../evidence/2026-11-28-windows/cuda-label-branches.log)). Remaining hole: a host *application* - the pointer comes from `testkit/fake_host.cpp`, not from Resolve or Nuke |
| CPU_ONLY=1 compile gate, Windows (2026-11-28) | `./run-tests.sh` now configures and builds `minimal-cuda-ofx` with `CPU_ONLY=1` into `build-cpu-only` (`OFXPLUGIN_BUILD_DIR`, so the CUDA build beside it keeps its cache), runs the artifact check without `--cuda` and the contract suite on the fallback path: the GPU step prints `GPU harness skipped (CPU_ONLY=1)` and `all Windows checks passed`, 162 × 3 + 98. The step was shown failing on the break it exists for - the 2026-11-28 source restored, `error C3861: "DeviceMemoryFreeBytes"`, exit 1 - and passing after the restore. **No device involved**: no device path compiled, no cubin demanded, no kernel run, CUDA label branch unproven ([`cpu-only-compile-gate.log`](../evidence/2026-11-28-windows/cpu-only-compile-gate.log), `cuda-streams-and-memory.md` §4) |
| Graph cache, Windows (2026-11-30, deleted 2026-12-01) | `ModelRunner` could keep ORT's optimised graph beside the model (`.ort`) and load that instead of optimising again, behind `SessionRequest::cacheGraph` and `OFX_ONNX_GRAPH_CACHE=1`, off by default. `ai_pipeline_test` measured all three paths in one process - `plain` (no cache, measured last so the `.onnx` is as warm as the `.ort`), `cold` (writes the file) and `warm` (loads it) - and checked the mechanism: the file exists, the next creation reports `hit`, the cached graph reproduces the frame bit for bit, and the cache stays off when not asked for. The measurement is the finding: `warm` was never faster than `plain` at 4 KiB, 303 KiB or 3.4 MB, and the code went with the switch on 2026-12-01 rather than staying as a path nobody should take - with the four holes the temporal fix of §6 would have had to close named in `onnx-and-tensorrt.md` rule 9 ([`graph-cache.log`](../evidence/2026-11-30-windows/graph-cache.log)). The checks this row counted are gone with it; a model whose optimisation dominates is unmeasured |
| Skip counter, Windows (2026-11-30) | `testkit/contract_main.cpp` printed a check that did not run as `ok N - ... skipped`, so a total of 3,238 claimed properties the run never exercised - 20 of them, by its own count. A `skip()` now prints `skip N - ...` on its own numbered line with a counter of its own, and the summary reads `contract_test: N checks, M skipped, 0 failed`; the two conversions are the ROI-context second half (the plug-in declares no context region) and the concurrency block (`--concurrency-threads 0`), while the declaration line in `runMultiInstance`'s sibling stays an `ok` because it asserts what the plug-in promised, not what the harness measured. Re-measured on Windows: the inference template's tiled pass prints `contract_test: 88 checks, 2 skipped, 0 failed` where it printed 90, and the sixteen negative controls print 769 assertions and 18 skips in place of 723. The counts in `runtime-comparison.md` §1 and §2 are this pass ([`run-tests-full.log`](../evidence/2026-11-30-windows/run-tests-full.log), [`suite-timings.log`](../evidence/2026-11-30-windows/suite-timings.log)). **Unproven:** nothing here shows a host's log reading the new line - the .bat and .sh runners match `contract_test:` and `0 failed`, both still present |
| Entry-point guard, Windows (2026-11-30) | `OfxGetPlugin` in the vendored Support library indexes `OFX::ofxPlugs[nth]` after a `Log::error`, so an index the binary does not have answered with a non-null pointer. Each template's CMakeLists now leaves that translation unit out of the `Support/Library` glob and generates `${CMAKE_CURRENT_BINARY_DIR}/ofx-entry/ofxsImageEffect-guarded.cpp` with `if (nth < 0 || nth >= static_cast<int>(OFX::plugIDs.size())) return nullptr;` after `init()`, and stops the configure when the body it expects has moved (`cmake-and-linking.md` §3.6). `testkit/contract_main.cpp` asserts `OfxGetPlugin(count)` and `OfxGetPlugin(-1)` are NULL in every run: with `-DOFXPLUGIN_ENTRY_GUARD=OFF` the harness stops at `FAIL OfxGetPlugin(count) is NULL - one past the last plug-in: the module answered with a pointer`, and with the default the five Windows runners print **124, 168, 124, 124 and 154** checks per profile, 0 failed, install runs **96, 104, 100, 96 and 90** ([`entry-guard.log`](../evidence/2026-11-30-windows/entry-guard.log)). The `.so` side is unrun here (**[U]**), and the counts in the table above are the 2026-11-28 runs, two checks lower per profile |
| Destination canary, Windows (2026-11-30) | `testkit/fake_host.cpp` puts a run of 0x7f-free 0xa5 bytes either side of the destination pixels, inside the same allocation, one row wide so the fault it guards against stays inside the buffer; the first 64 bytes of each run are compared after every render - `render()`, `renderThumbnail()`, the OpenCL readback, `renderConcurrently()` per record, `destination()` and `destinationBuffer()` - and a breach prints the side and the byte and aborts. The sixteenth negative control writes exactly one row past the render window: everything inside the buffer is unchanged, so only the guard sees it, and it reports `destination canary broken after a render: byte 0 of 64 after the last row is 0x00, not 0xa5`. The plug-ins that stay inside the buffer keep their counts (118 × 4 + 90 for `minimal-ofx`), so a misfiring guard would show as an abort rather than a number ([`destination-canary.log`](../evidence/2026-11-30-windows/destination-canary.log)). **What it cannot see:** a write *inside* the allocation - the inset margins exist so that one stays put - and what a host's own allocator does with a write past the end. It also cannot run where a suite is not run: the canary lives in the fake host, not in the plug-in |
| `--keep-going`, Windows (2026-11-30) | `./run-tests.sh` records each stage's status with the flag, runs the rest anyway, and exits non-zero with the names at the end; the default stays fail-fast. Shown on a tree with two planted `#error` lines: the default run stops after the first template (no `== test: minimal-cuda-ofx` section in its log, exit 1), the keep-going run reaches every stage and ends `keep-going: 2 stage(s) failed: FAILED minimal-ofx (exit 1), FAILED minimal-vulkan-ofx (exit 1)` with exit 1, and a healthy tree with the flag exits 0 with the same 45 `contract_test` count lines as a run without it ([`keep-going.log`](../evidence/2026-11-30-windows/keep-going.log)). **What it does not do:** it does not explain which failure caused which - a later stage that fails because an earlier build is missing is listed as its own failure |
| Evidence citations, check-docs rule (2026-11-30) | `tools/check-docs.py` now refuses any file under `evidence/` that no tracked text names (item 16 of its docstring): a directory reference does not count, and `llms.txt` is skipped because it is generated from the documents. It reported 22 files on the tree as it stood - the row that asked for this said 20, and the folder had grown - and the cleanup cited 21 of them where they still back a sentence (T1/T5 build logs, the sanitizer transcripts, the MSVC pin, the windows.yml rehearsals, the review pass) and deleted one, a research note that backs no claim. `--selftest` carries the fault: its broken tree holds an unreferenced log, the clean one cites it ([`evidence-citations.log`](../evidence/2026-11-30-windows/evidence-citations.log)). **Unproven:** that a cited log still supports its sentence - the rule is about reachability, not about the content |
| Counts of the tree itself, check-docs rule (2026-11-30) | `tools/check-docs.py` now compares the numbers that describe this checkout with the checkout (item 17 of its docstring): `N documents, 0 problems`, `N scripts`, `N workflows`, `N controls` and the negative-control table's `N stubs + 1 N-way`, plus a testkit file's line count within 30% when a row names it. A dated line is skipped, because a dated row records what a run printed then. The first run found six: `field-evidence.md` said 15 controls against the runner's 16, the testkit table said `~1,100` and `~500` lines for files of 2,391 and 2,007, the negative-controls row said `ten-way` where the runner builds eleven, and `verification-status.md` said 30 documents where the tree holds 33. All six are corrected, and `--selftest` carries the fault with a fixture claiming two workflows where three exist ([`tree-counts.log`](../evidence/2026-11-30-windows/tree-counts.log)). **What it cannot reach:** counts whose authority is outside the tree - the OFX suite's function counts, reference-project line counts, numbers only a run on hardware or in Resolve produces - and a tool's own output, which a document quotes without the gate running the tool (the tools of §13, whose self-tests are what the gate does not drive) |
| §1 of `runtime-comparison.md` against its pass, check-docs rule (2026-11-30) | `tools/check-docs.py` parses the `suite-timings.log` the section cites and compares three things with it: each stage row's clock, each row's assertions against the count that stage printed (the log prints the stage total, the table its parts - `504 + 104` for the 608 the CUDA stage printed), and the total row against the log's row sum and stopwatch. The negative-control row is checked against the suite's own log instead, which is why [`negative-controls.log`](../evidence/2026-11-30-windows/negative-controls.log) exists: the suite prints its assertion total over fifteen `contract_test` lines out of sixteen controls, and no log in the tree said so. Any other clock in the section must be one a pass under `evidence/` recorded, or the difference between two of them, which is what makes the paragraph quoting the 2026-11-27 pass checkable. The first run found the negative-control row saying 737 across sixteen runs at 13.6 s, where the cited log has 723 from fifteen at 15.2 s ([`runtime-section.log`](../evidence/2026-11-30-windows/runtime-section.log)). **What it cannot reach:** a table whose cited log was recorded for a different pass than the one the prose around it describes, and any clock inside a suite (the rows are whole stages) |
| Paths in backticks, check-docs rule (2026-11-30) | `tools/check-docs.py` now resolves every workspace path a document writes in backticks - `references/`, `templates/`, `tools/`, `testkit/`, `tests/`, `models/`, `.github/` - from the repository root or from the document's directory, with `file:line` citations and directory names allowed. The link check covered markdown links only, so a routing table made of code spans could name anything: the first run found three live cases, a generator named `make-test-model.py` against the real `make-testmodels.py` in three documents, a model path missing its `templates/onnx-inference-ofx/` prefix in two, and a PowerShell entry point that exists only as a sketch ([`doc-paths.log`](../evidence/2026-11-30-feedback/doc-paths.log)). Two external reviews opened with this symptom ([`skill-feedback-lama.txt`](../evidence/2026-11-30-feedback/skill-feedback-lama.txt) §4) **What it cannot reach:** a path that exists but names the wrong file, and text under `evidence/`, which is quoted material from other projects |
| Workflow deadlines, every job of that day's four workflows (2026-11-30) | every job in the then four workflow files carries `timeout-minutes` - docs 15, canary 30, the three linux jobs 60/60/60 and `static-analysis` 90, the windows job 120 - and `tools/check-workflows.py` refuses a job without one, or with a non-positive value: `this job has no timeout-minutes, so a hang runs to GitHub's 360-minute default and ends as 'cancelled' instead of as a named failure`. Two `--selftest` fixtures carry the faults (`notimeout.yml`, `baddeadline.yml`), so the rule is shown rejecting something. The counts are that day's tree: four workflow files, the fifth (`package.yml`, 2026-12-02) arrived afterwards with its own `timeout-minutes: 120`. **Unproven:** that 120 minutes is the right number for the windows job - no runner has executed it yet, so the deadlines are a ceiling chosen above the local run, not a measurement ([`workflow-deadlines.log`](../evidence/2026-11-30-windows/workflow-deadlines.log)) |
| Every `windows.yml` step replayed, Windows (2026-11-28) | each step of `.github/workflows/windows.yml` run as written, with the runner's conditions where they differ: the job's `CPU_ONLY=1`, no CUDA on `PATH` for the steps before the toolkit, a clean build directory for the inference step, the Vulkan template forced `OFF`. The reference step exits 0, the CUDA CPU-path step **failed at the compiler** (`error C3861: "DeviceMemoryFreeBytes"`, the gate facts compiled outside the CUDA guard) and passes after the fix with **584 checks**; with no toolkit on `PATH` that build still passes and an empty `CPU_ONLY` stops by name (exit 1); the nvcc step compiles and `check-ofx-artifact.bat --cuda --strict` reads **7 cubin(s)**, exit 0; the inference step from a clean tree ends `all checks passed` and the provider-major step skips by name; OpenCL, Vulkan and the negative controls exit 0. Not covered: `setup-python` 3.12, the two actions, and the OpenCL step's no-device branch ([`windows-job-local.log`](../evidence/2026-11-28-windows/windows-job-local.log)) the CUDA step's own rehearsal a day earlier, including the sub-package preflight that stops a half-installed toolkit, is [`cuda-preflight-local.log`](../evidence/2026-11-27-windows/cuda-preflight-local.log) and [`windows-nvcc-step-local.log`](../evidence/2026-11-27-windows/windows-nvcc-step-local.log) |
| OpenCL handovers timed, Windows (2026-11-28) | `opencl_suite <bundle> --frames N` renders the same 1080p frame through both handovers of `ofxGPURender.h`; **16 paired runs** (10 x 300 frames, 6 x 120) on the RTX 3060 through its OpenCL 3.0. Buffers `cl_mem` **12.17-14.12 ms/frame** (median 12.50), images `image2d_t` **13.25-15.75** (median 13.61) at 300 frames - images slower in every paired run, +8.9% and +8.0% at 120. The span is the whole `FakeHost::render()` round trip (enqueue, `clFinish`, 33.2 MB readback), so it is a transport number, not a kernel one, and the suite's **38 checks** are unchanged by the timed section ([`opencl-handover-timing.log`](../evidence/2026-11-28-windows/opencl-handover-timing.log)) |
| CPU/device parity, Windows (2026-12-06) | one table (`tests/resolve/parity.py`) declares the bound per backend, under the tolerance policy of §6 - `host-byte` 1 code value / mae 0.05 for the Resolve matrix's two 8-bit PNGs, `cuda-float`/`opencl-float`/`vulkan-float` 1e-6 and `onnx-float` 1e-5 in 0..1 float units - and `tools/check-parity.py` applies it per channel, so a failure names R, G, B or A. The OpenCL suite grew `--parity-out`: from its `[8/9]` 1080p warm-up render it writes `opencl-cpu.frame` (the CPU maths) and `opencl-device.frame`, and the runner's new `[7/8]` compares them with `--tolerance opencl-float`: **parity: pass**, max `0.000e+00` in each channel over **2,073,600 samples**, beside `opencl_suite: 82 checks, 0 failed` (80 before: the two frame writes). The Vulkan suite has the same switch and its runner the same step (`vulkan-float`): `vulkan_suite: 28 checks, 0 failed`, then **parity: pass**, max `0.000e+00` over 2,073,600 pixels (NB: the suite prints a pixel count, the tool a per-channel sample count). The control is a real 1080p frame, not a synthetic one: one R sample at the CPU value +1e-6 passes and +2e-6 fails with `FAIL channel R: max 2e-06 > 1e-06`, exit 1 ([`negative-control.log`](../evidence/2026-12-06-parity/negative-control.log), [`opencl-runner.log`](../evidence/2026-12-06-parity/opencl-runner.log), [`vulkan-runner.log`](../evidence/2026-12-06-parity/vulkan-runner.log), [`opencl-parity.json`](../evidence/2026-12-06-parity/opencl-parity.json), [`vulkan-parity.json`](../evidence/2026-12-06-parity/vulkan-parity.json)). Both ran here with `VULKAN_SDK` at `.validation/vulkan-sdk`. The Resolve matrix compares **every** case against `reference-cpu`, not only `cuda-gpu`, each also against the source times that case's own `expect_gain`, with every channel in the JSON and the page - and it was re-run on 2026-12-07 with all three cases (`reference-cpu`, `cuda-gpu`, `opencl-own-device`, 209.3 s, exit 0): each device case is compared with `reference-cpu` under `host-byte` at `mae 0.0` and `max 0` in R, G, B and A over 8,294,400 bytes and against the source times two, with all nine renders of each declaring CUDA or `opencl=0 queue=null` ([`matrix-run.log`](../evidence/2026-12-07-matrix/matrix-run.log), [`matrix.json`](../evidence/2026-12-07-matrix/matrix.json)); and `onnx-float` is applied too: `test/test.bat`'s `[5/7]` renders the same fixture from the bundle under test and from a copy of it with `onnxruntime_providers_cuda.dll` removed, and `tools/check-parity.py` reports max **5.960e-08** in B and 0 in R, G and A over 3,072 samples, inside the declared 1e-05 - the CPU run's label reads `CPU (1 thread) - fallback: ...` and the device run's `CUDA (device 0, ...tf32 off...)`, which is what makes the two frames two providers rather than one session twice. A root that ships no provider prints `NOT RUN` by name, so the CPU-only route keeps its green tick without claiming the bound ran; the POSIX runner's `[4/7]` carries the same step but was not run on this machine ([`windows-gpu.log`](../evidence/2026-12-06-onnx-parity/windows-gpu.log), [`windows-cpu.log`](../evidence/2026-12-06-onnx-parity/windows-cpu.log)). A tree reused from another root is the case the copy has to prune: switching the same `build/` from the provider root to the CPU one removed the 16 files and two NVIDIA notices (18, by name in the configure log), the bundle reports the CPU label and passes its golden with `[5/7]` NOT RUN, and switching it back copied them in again and the comparison passes ([`windows-switch-cpu.log`](../evidence/2026-12-06-onnx-parity/windows-switch-cpu.log), [`windows-switch-gpu.log`](../evidence/2026-12-06-onnx-parity/windows-switch-gpu.log)). A fresh tree prints no prune line at all, because it holds nothing to remove, so its four steps and the `NOT RUN` by name are unchanged ([`windows-fresh-cpu.log`](../evidence/2026-12-06-onnx-parity/windows-fresh-cpu.log)). The host-free halves ran: `parity self-test: 23 cases, 0 failed`, a channel swap fails the matrix's bound with R and B named, and the matrix's single-code/two-code cases pass ([`selftest.log`](../evidence/2026-12-06-parity/selftest.log)) |
| Shipped model, Windows (2026-11-27) | `templates/onnx-inference-ofx/test/test.bat` step 4 (and `run-tests.sh` step 3) covers the branch a packaged install uses and no earlier run reached: the built bundle is copied into `%TEMP%`, `models\test_conv.onnx` is written to `Contents/Resources/model.onnx`, `ONNX_MODEL_PATH` is cleared, and the same 64x48 frame is compared against the same golden with `--non-identity`. Green: `ok 27 - isIdentity is false (the plug-in has work to do)`, `render matches the golden within 0.000010` (the CUDA reference's 1e-05), `all checks passed`. The control is the run without the copy: the same command against the built bundle whose `Resources` is empty answers `kOfxStatOK` to `isIdentity` and fails with `contract_test: 27 checks, 1 failed`, while the same bundle under `--identity` passes - so the check fails for the reason it was added, not for a descriptor or pixel difference (**[V]**, [`onnx-shipped-model.log`](../evidence/2026-11-27-windows/onnx-shipped-model.log)) |
| Host render with the CUDA bundle beside the .ofx, Windows (2026-11-27) | `.validation/build-gpu-selfcontained` configured with `OFXPLUGIN_BUNDLE_ONNX_RUNTIME=ON`, `OFXPLUGIN_BUNDLE_CUDA_PROVIDER=ON` and `OFXPLUGIN_CUDA_RUNTIME_DIRS` pointing at the GPU runtime root builds a 17-entry `Contents/Win64` ("CUDA provider bundle: 16 file(s), 2686 MB"), and its `onnxruntime-ofx.dll` hashes equal to the GPU package's `onnxruntime.dll` (`1fabf449…`). With every CUDA toolkit directory removed from `PATH` (`toolkit dirs left on PATH: 0`) and `ONNX_MODEL_PATH` unset, Resolve 21.2.0.5 still renders the round-tripped project and the label reads `CUDA (device 0, 1 thread, host CUDA stack, tf32 off, arena kSameAsRequested, all nodes on CUDA)` - a device session, not a fallback, and `mae 94.873` against the source, the same figure as the provider-only round trip. The control is what the label does *not* say: the provider-only bundle (four files, no cuDNN/cuBLAS/cudart) on the same stripped `PATH` also reads all nodes on CUDA, and `bundled CUDA`, because Resolve keeps its own CUDA 12 / cuDNN 9 stack beside `Resolve.exe` - so neither word names the folder the provider bound to (**[V]**, [`row19-host-cuda-bundle.log`](../evidence/2026-11-27-windows/row19-host-cuda-bundle.log)) |
| Dry run, Windows (2026-11-27) | `./run-tests.sh --dry-run` prints the plan and stops before the first build: which template runs in which mode, and which hole the summary will name. It exists because the skip conditions were otherwise reachable only by installing or uninstalling a toolchain - the branch a machine does not have is never the one that gets checked by hand. Both branches were taken on this machine in one second each: without `VULKAN_SDK`/`ONNXRUNTIME_ROOT` the plan says `NOT RUN: onnx-inference-ofx` and `NOT RUN: minimal-vulkan-ofx`, with both set it lists `contract x3` and the six Vulkan steps, and `--nope` exits 2 with a message ([`run-tests-dry-run.log`](../evidence/2026-11-27-windows/run-tests-dry-run.log)). The three decisions live in `plan_onnx`/`plan_vulkan`/`plan_gpu`, which the run itself calls, so the plan cannot drift from the run |
| Full run, Windows (2026-11-27) | `./run-tests.sh` on Windows 11 with the GPU ONNX Runtime root: the documentation gate first (`33 documents, 0 problems`, its self-test reporting the 7 planted faults and accepting the clean tree), `check-shell: 26 script(s) parse`, then the five `.bat` runners - `ReferenceGain` (four contract passes plus the installed copy), `MinimalCudaGain` (three profiles, the GPU harness compiling `gpu-kernel-test.cu` and launching both kernels on the device, 7 cubins in the artifact), `OpenCLGain` (the 29-check path policy with no device, three profiles, the forced-CPU pass that asserts the Device label, and `opencl_suite` on `NVIDIA CUDA` / `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`, the device frame bit-exact), `OnnxInference` (three profiles, the shipped-model step, the tiled pass), `VulkanGain` (six steps: the 29-check path policy, four contract passes, the forced-CPU pass, the install pass, the 26-check device suite and the device-label pass it enables) - then the fifteen negative controls ("every fault detected, the pattern still passes, harness is not a rubber stamp") and the tool self-tests. Exit 0, and no `NOT VERIFIED` block: nothing this route covers was skipped. Skipped with the reason in the log: valgrind, the sanitizers and the glibc bound are POSIX-only. This row used to end by naming a hole: `minimal-vulkan-ofx` was absent from the Windows route and the summary did not say so. `run-tests.sh` now hands it to its own `.bat` runner when `VULKAN_SDK` (or `VULKAN_INCLUDE_DIR`) is set, and prints `NOT RUN: minimal-vulkan-ofx` otherwise, with the same treatment in the POSIX branch; the run above is the first one that covered all five templates (**[V]**, [`run-tests-full.log`](../evidence/2026-11-27-windows/run-tests-full.log)) |
| CUDA-major gate, Windows (2026-11-27) | `build.bat` with the 1.32.0 provider against a host that ships cuBLAS 12 stops the build with the pairing message and exit 1, and the same build with 1.20.1 passes it; the number it compares against is read from the host's own `cublas64_12.dll` (`check-runtime.py --detect-host-major`), not from the driver and not typed in ([`cuda-major-gate.log`](../evidence/2026-11-27-windows/cuda-major-gate.log)) |
| Strict host, Windows (2026-11-27) | `templates/minimal-ofx/test/run-tests.bat` runs the contract a fourth time with `--reject-property kOfxImageEffectPropCPURenderSupported` and `--reject-property kOfxImageEffectPropNoSpatialAwareness`: **118 checks, 0 failed**, `all Windows checks passed`, exit 0; the same harness against the reference template with both `try`/`catch` blocks removed stops at **15 checks, 1 failed**, `FAIL kOfxActionDescribe: kOfxStatErrMissingHostFeature` - the describe failure Resolve 21.2.0.5 produces, so the guard is what the pass measures **[V]** |
| OpenCL path decision, Windows (2026-11-27) | `templates/minimal-opencl-ofx` grew the treatment the Vulkan template has: `src/PathDecision.h` holds the gates between the host's queue and the CPU loop as pure functions, `test/opencl_path_test.cpp` executes them with no device, no loader and no SDK (**29 checks, 0 failed**), `OFXPLUGIN_OPENCL_MODE=cpu` forces the loop and drops the two OpenCL claims in `describe()`, and the runner's forced-CPU contract run renders one frame and asserts the read-only `Device` parameter reads `CPU - OFXPLUGIN_OPENCL_MODE=cpu was set` (`ok 76`, 94 checks). The template's total is 515. What it does not prove: that the dispatch agrees with the CPU loop - that is still `opencl_suite`'s question, and it needs the device (**[V]**, [`opencl-path-policy.log`](../evidence/2026-11-27-windows/opencl-path-policy.log)) |
| OpenCL owned by the plug-in, Windows (2026-12-05) | `templates/minimal-opencl-ofx` opens its own context and queue when the host hands none: the suspended decision is one function (`src/PathDecision.h`) whose gates are the override, the host's queue, the plug-in's own device and the CPU loop, with `OFXPLUGIN_OPENCL_MODE=opencl` on a machine without a device **refused** rather than demoted. `src/ClDevice.cpp` picks a GPU device, then a CPU one, then any, makes one context and one in-order queue, and the render copies both images in, runs the same kernel through `ClRuntime.cpp`, and reads back; a buffer it cannot describe (a negative pitch, a pitch that is not a multiple of 4, no rows, no host pixel buffer) demotes to the CPU loop with the reason in the `Device` label. Built kernels are cached as binaries under `%TEMP%\ofxplugin-opencl-cache` (keyed by FNV-1a of the source and the device name, magic `OCLCACH1`, source compile on any miss). On platform `NVIDIA CUDA`, device `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`: `opencl_suite` **39 checks, 0 failed** - case `[3/9]` renders with `opencl=0` and no `pOpenCLCmdQ`, answers `kOfxStatOK`, the frame is the source times two bit for bit and the host's `cl_mem` is untouched - `opencl_path_test` **31 checks, 0 failed** with no device at all, the contract harness **124 x 3** and **100** forced-CPU. The first run wrote two binaries (2025 and 2969 bytes); a second run rendered the same checks with the exact frame and left both files' bytes and clock unchanged, so it loaded them. What it does not prove: no host has yet handed this plug-in a queue, and the own path's two copies are unmeasured against a host queue ([`opencl-own-device.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.log), [`opencl-own-device.json`](../evidence/2026-12-05-windows/opencl-own-device/opencl-own-device.json), [`opencl-program-cache.log`](../evidence/2026-12-05-windows/opencl-own-device/opencl-program-cache.log), [`opencl-backend.md`](opencl-backend.md)) |
| OpenCL window and pitch handover, Windows (2026-12-05) | Row 126: `renderWithOwnDevice` read the whole destination allocation back, so a render window smaller than the frame replaced every pixel outside it with uninitialised device memory, and `ownDeviceBufferUsable` accepted source and destination pitches and origins that differ, while the buffer kernel takes one pitch and one origin for both. The read back is now one window row at a time (`Device::readBufferRange`, `(offsetY + row) * dstPitch + offsetX * 16`), and a differing pitch or origin demotes to the CPU loop with the reason in the label. `opencl_suite` grew `[5b/9]` (own device, a window, the outside preserved) and `[5c/9]` (the source inset by 2, so a different pitch and origin, the CPU demotion and the correct frame): **54 checks, 0 failed**, where the same suite on the old code reported **54 checks, 4 failed** (29, 35, 36, 37) - [`suite-before.log`](../evidence/2026-12-05-review/opencl/suite-before.log) and [`after.log`](../evidence/2026-12-05-review/opencl/after.log). Exit codes: no device is **77** in both runners, a missing toolchain or a requested-but-missing valgrind is 1, and the root script and both CI workflows map only 77 to a named hole; the Windows step compares the code exactly, because `if errorlevel 2` is also true for 3. Before this row, the .bat exited 2 both when no vcvars was found and when the suite had no device, and `windows.yml` read either as green. |
| CUDA CPU-only configure, Windows (2026-12-06) | `templates/minimal-cuda-ofx/test/run-cpu-only.bat` asks for `OFXPLUGIN_ENABLE_CUDA=ON` while hiding the compiler: it configures its own `build-cpu-only-gate` directory with `CMAKE_CUDA_COMPILER=NOTFOUND`, clears `CUDA_PATH`/`CUDA_HOME`, and requires the warning plus `OFX plugin : MinimalCudaGain (CUDA OFF)`. The build graph carries no `Kernel.cu`, `cuda_runtime.h`, `cuda_fp16.h` or `OFXPLUGIN_WITH_CUDA`; the artifact imports no `cudart`/`nvcuda`/`cuda*.dll` and has no `LaunchGain`; `contract_test` renders one CPU frame: **120 checks, 0 skipped, 0 failed**, Device label `CPU_ONLY`. The step runs in `windows.yml` before the toolkit is installed. **What it does not prove:** a POSIX CPU-only configure or a GPU kernel run. **[V]**, [`contract.log`](../evidence/2026-12-06-cpu-only-gate/contract.log), [`configure.log`](../evidence/2026-12-06-cpu-only-gate/configure.log) |
| Temporal frame contract, contract harness (2026-12-06) | `FakeHost::getFramesNeeded` initializes `OfxImageClipPropFrameRange_Source` to the current frame and records what the plug-in returns; `contract_main --sequence gain --concurrency-threads 0` asserts a temporal-off descriptor and exactly the current frame at 0, 1, 2 and 0.5: **108 checks, 2 skipped, 0 failed** on the reference bundle (Nuke and Resolve host profiles), and the sequence negative control reports **78 checks, 2 skipped, 0 failed**. This is the contract fixture, not a Resolve host sequence. **[V]**, [`sequence-nuke.log`](../evidence/2026-12-06-temporal-frames/sequence-nuke.log), [`sequence-resolve.log`](../evidence/2026-12-06-temporal-frames/sequence-resolve.log), [`negative-controls.log`](../evidence/2026-12-06-temporal-frames/negative-controls.log) |
| OpenCL generated-kernel parity, Windows (2026-12-06) | `GainMaths.h` is the one operation definition; `GainKernelGenerator.cpp` lowers it into both OpenCL kernel strings, and the CPU loop and suite expected frame use it too. `opencl_suite` **80 checks, 0 failed** on `NVIDIA CUDA` / `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`: `[4b/9]` checks the generated RGB multiply and carried alpha, then compares the generated-kernel frame with the CPU maths (`max delta 0`). This is a prototype in this template, not widened to another shape or template; the 77-check `[7c/9]` row remains separate. **[V]**, [`opencl-suite.log`](../evidence/2026-12-06-opencl-maths/opencl-suite.log) |
| OpenCL padded-row host shape, Windows (2026-12-06) | `templates/minimal-opencl-ofx/test/run-tests.bat` on the RTX 3060 (`NVIDIA CUDA` / `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`): `opencl_suite` **60 checks, 0 failed**. The new `[7b/9]` profile renders padded `rowBytes` through the host's `cl_mem` - checks 54-56, max delta **0** against the host's pitched read-back - then combines padded rows with a negative pitch and a common nonzero bounds origin and requires a refusal with no device write (checks 57-58). The earlier 2026-12-05 54-check run stays its own dated record; this run is not a correction to it. Memcheck is skipped on Windows and the log says so. **[V]**, [`opencl-suite.log`](../evidence/2026-12-06-opencl-host-shape/opencl-suite.log) |
| OpenCL failed build and enqueue, Windows (2026-12-06) | `templates/minimal-opencl-ofx/test/run-tests.bat` on the RTX 3060 (`NVIDIA CUDA` / `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`): `opencl_suite` **77 checks, 0 failed**. The new `[7c/9]` profile renders a baseline, injects a `clBuildProgram` failure and then a `clEnqueueNDRangeKernel` failure, and requires each render to return an error, name the injected call in the `Device` label, preserve the baseline pixels (max delta **0**) and publish no black frame; the same instance renders normally after the fault is cleared. The earlier 2026-12-06 60-check `[7b/9]` row and the 2026-12-05 54-check row stay their own dated records. **[V]**, [`opencl-suite.log`](../evidence/2026-12-06-opencl-failure/opencl-suite.log) |
| Host-stream contract, contract harness (2026-12-06) | `cuda-streams-and-memory.md` §2: the half of the stream contract the pixels cannot show, because a render that waits produces the same frame only later. `FakeHost::armStreamSyncProbe()` queues 8 GiB of device writes on the host's stream before the next render, and `FakeHost::render` samples `cudaStreamQuery` right after the plug-in returns and before the harness drains the stream, so work already complete means the plug-in waited. It is the second render on the instance, not the first: the first launch's context and module initialisation measured **428 ms**, against which even 4 GiB read as luck. The real bundle answers `ok host stream: the render returned without waiting on it`, and the failing twin - this template compiled with `OFXPLUGIN_SYNC_HOST_STREAM=ON`, whose `render` calls `WaitForHostStream()` - is refused by the same check: `FAIL host stream: the render returned without waiting on it: ... after 32 queued write(s), query status 0 after 32.9 ms`; `test/run-tests.bat`'s `[4/5]` builds and runs it, because a probe nothing fails is not a pass. A hybrid run is a `skip` by name: its analysis copy is ordered after the host's queued work through an event, so it waits there by design. Observed: three host profiles at **190 checks, 0 skipped, 0 failed**, the hybrid run at **150 checks, 2 skipped, 0 failed**, the contract's no-CUDA pass (the host advertises no device, so the label reads `CPU_ONLY`) at **118 checks**, and `all Windows checks passed`; the negative-control battery is unchanged and still reports every fault detected ([`negative-controls.log`](../evidence/2026-12-06-host-stream/negative-controls.log)); the GPU harness stays at **28 cases, 1,400,200 components, 4,983 launches, 0 failed**, and the launcher-level `[2b/6]` control in `test/gpu-kernel-test.cu` remains the same contract one layer down. Not claimed: a host render, a second GPU, or a measured pipeline gain from the immediate return. **[V]**, [`run.log`](../evidence/2026-12-06-host-stream/run.log), [`twin.log`](../evidence/2026-12-06-host-stream/twin.log) |
| Per-render diagnostics, contract harness (2026-12-06) | `performance-model.md` §7: `templates/minimal-cuda-ofx/src/Plugin.cpp` writes one line per render into `$MCOFX_RENDER_LOG` - path, window, `passes`, `srcCopied`, `dstCopied`, `uploaded`, `tiles`, `overlap`, `allocs` - and `testkit/contract_main.cpp` sets the path before the module loads, truncates it once per cycle and compares the last record with the frame it asked for, skipping by name a plug-in that declares none; `--selftest-render-log` is the truth table (**14 checks, ten a corrupted field**). Observed: **190 checks, 0 skipped, 0 failed** per host profile, **150 checks, 2 skipped** in the hybrid run. Not wired into `tests/resolve`, and no host render produces a record. **[V]**, [`run.log`](../evidence/2026-12-06-host-stream/run.log), [`selftest.log`](../evidence/2026-12-06-cuda-diagnostics/selftest.log) |
| Pinned and analysis buffers reused, contract harness (2026-12-06) | `cuda-streams-and-memory.md` §4: `AnalysisAllocationCount()` counts the analysis pinned buffer, side stream and ordering event, the render record carries `allocs`, and the harness renders twice with `analyse=1` and asserts `allocs > 0` then `allocs == 0` with an identical frame - a count, not a clock; `testkit/bench_main.cpp` prints the two-frame peak working set, **248.5 MiB at 1080p** and **629.5 MiB at 4K** against **64.0 / 256.0 MiB** of device memory. **[V]**, [`bench-1080p.log`](../evidence/2026-12-06-cuda-diagnostics/bench-1080p.log), [`bench-4k.log`](../evidence/2026-12-06-cuda-diagnostics/bench-4k.log) |
| OpenCL suite, Windows, NVIDIA device (2026-11-26) | `templates/minimal-opencl-ofx/test/run-tests.bat` on Windows with MSVC 14.50 and the driver's own loader: platform `NVIDIA CUDA`, device `NVIDIA GeForce RTX 3060 (OpenCL 3.0 CUDA)`, so this is a GPU device where every earlier device run was PoCL on the CPU. Contract harness on the CPU path **118 × 3, 0 failed**; the device suite **38 checks, 0 failed** - buffers and Images handover both, the window render, and the negative row pitch refused. The plug-in reaches OpenCL through `LoadLibraryA("OpenCL.dll")` + `GetProcAddress`, so `dumpbin /dependents` shows the CRT and `KERNEL32.dll` and nothing of the vendor's, and the build needs no SDK. Memcheck is skipped on Windows and the log says so. Device throughput stays **[U]** ([`opencl-suite.log`](../evidence/2026-11-26-windows/opencl-suite.log)) |
| Inference suite, Windows, CPU (ORT 1.32.0) | the arithmetic did not move with the runtime: the golden rendered by 1.20.1 matches **exactly**, no retry, and the CUDA attempt fails by design with the reason in the label - which is what isolates a provider change from a runtime change ([`onnx-inference-cpu-1.32.log`](../evidence/2026-11-25-windows/onnx-inference-cpu-1.32.log)) |
| Windows artifact | 2 exports (`dumpbin /exports`), 7 cubins `sm_75`…`sm_120` (`cuobjdump -lelf`), no CUDA runtime import **[B]** |
| Windows contract | whole host protocol, 0 failures, through `LoadLibraryExW` **[B]** |
| GPU kernels, hardware | **28 cases, 1,400,200 components and 4,983 launches, 0 failed** on RTX 3060 sm_86, and the harness prints that line itself since 2026-11-30 (`gpu_kernel_test: 28 cases, 1400200 components, 4983 launches, 0 failed`) - a count these documents quote is a line in a log, not a memory (**[V]**, [`gpu-kernel-counts.log`](../evidence/2026-11-30-windows/gpu-kernel-counts.log); re-measured with the 16F gain case of 2026-12-05, which adds 1,008 components and two launches, [`after.log`](../evidence/2026-12-05-review/cuda/after.log)); 200 queued launches, 8 host threads and the zero-copy case are in the same run. The six stages themselves were re-run in this checkout on 2026-11-27, stage by stage, with the device line, the throughput block, 162 x 3 contract checks and 34 mode cases in **[V]**, [`cuda-suite.log`](../evidence/2026-11-27-windows/cuda-suite.log) |
| Pipeline test on the device, Windows (2026-11-30) | `ai_pipeline_test.exe` had never printed a CUDA label because it loads `onnxruntime-ofx.dll` from beside the module, and from a build directory that file is the CPU runtime. Run from the bundle's own `Contents\Win64`, which is where the plug-in loads from too, it does: `provider: CUDA (device 0, 1 thread, bundled CUDA, tf32 off, arena kSameAsRequested, all nodes on CUDA)`, exit 0, and the same five pack/tile checks pass. `test/test.bat` now does that whenever the bundle ships `onnxruntime_providers_cuda.dll` and asserts the provider line; a CPU bundle prints `pipeline on CUDA : NOT RUN - this bundle ships no CUDA provider` and the run ends green. `OFXPLUGIN_BUILD_DIR` points the runner at a second build, the same variable the CUDA template's runner uses. Against the 2026-11-27 provider bundle the step passes and the run then stops in step 3, because that bundle predates the `isIdentity` answer (**[V]**, [`onnx-pipeline-cuda.log`](../evidence/2026-11-30-windows/onnx-pipeline-cuda.log)). **Not proven:** the step has not run in CI, where no bundle ships a provider |
| GPU memory, 2026-11-24 | `compute-sanitizer --tool memcheck` over `gpu-kernel-test.exe`: **0 errors**, 28/28 still bit-exact under the tool — device memory checked, not just the results **[V]** ([`t6-sanitizer.log`](../evidence/2026-11-24-windows/t6-sanitizer.log)) |
| CUDA suite, rebuild after the stream field (2026-11-27) | the same runner from a clean configure on the stream-logging build: 7 cubins, six GPU harness stages on the RTX 3060, `contract_test: 162 checks, 0 failed` three times, `execution_mode_test: 34 cases, 0 failed`, `all Windows checks passed`; throughput this time vec4 `0.218` / `0.885` / `3.504` ms at 1080p / 4K / 8K (303.9 / 299.9 / 303.0 GB/s), i.e. the run that agrees with the field test while the day's other transcript was measured on a busy card ([`cuda-suite-rebuild.log`](../evidence/2026-11-27-windows/cuda-suite-rebuild.log)) |
| GPU throughput, 2026-11-27 | vec4 0.314 / 1.037 / 3.416 ms at 1080p / 4K / 8K (211 / 256 / 311 GB/s), CPU loop 12.5x / 14.3x / 20.7x the kernel, pageable copy 8.1-7.9 GB/s - measured in this checkout on CUDA 13.5, same conclusions as the field test and slower numbers (**[V]**, [`cuda-suite.log`](../evidence/2026-11-27-windows/cuda-suite.log)) |
| GPU throughput, 2026-11-24 | 1080p/4K/8K, vec4 **0.209 / 0.850 / 3.479 ms** (317/312/305 GB/s), scalar within 5% — both forms bandwidth-bound, so the vec4 form's 4× instruction reduction buys no throughput. CPU loop 3.456/13.480/55.287 ms; pageable H2D+D2H copy 6.705/27.332/107.396 ms, i.e. **32× the 1080p kernel** **[V]** (table and method in `../README.md` §"What has actually been verified") |
| Artifact + fake host (reference) | 118 checks per host profile, and a fourth 118-check pass with both capability writes refused (4 × 118 + 90 in the Windows suite run), 0 failed, two load/unload cycles, two live instances with separate values |
| Artifact + fake host (CUDA) | 162 checks per host profile (3 × 162), 0 failed **on a `CPU_ONLY=1` build**: two load/unload cycles, four instances and three concurrent renders, all through the host protocol and the CPU path. The CUDA launcher and kernels are absent from that build, so this row says nothing about the GPU path, which the Windows rows above cover |
| Artifact + fake host (inference) | 168 checks per host profile on the Linux route (3 × 168) and 148 on Windows (3 × 148, plus a 150-check shipped-model pass), 0 failed, render matches the Python golden through the OFX API, source RoI checked against the declared halo and shown to carry pixels bit for bit, four instances × three concurrent renders; a second run with `tileSize=16` adds 90 checks on Linux and 84 on Windows for the same comparison on the tiled path, with a 0.02 bound instead of bit-equality |
| ONNX Runtime pin, document and action (2026-11-26) | the pin rule inside `tools/check-docs.py` (it was its own script until 2026-11-26) reads the pin from the composite action (1.32.0) and finds one release path in the documentation that names a version - it agrees; the other mentions are measurements and are counted, not failed. The control moves the action default to 1.33.0 and exits 1 naming `onnx-and-tensorrt.md:268`; a second control puts a version-shaped default in another input above `version`, which an unscoped first-match read would have taken as the pin, and the pin still reads 1.32.0. Four shape controls fail with the part that is missing named - no `inputs:` block, no `version` entry, `version` without a default, a default of `latest` - and a moved action file fails on the read, so the check cannot pass by finding nothing ([`ort-pin.log`](../evidence/2026-11-26-linux/ort-pin.log)) the folded check's four controls - a document naming another version, a plain mention, a version-shaped default and the real tree - are in [`pin-in-check-docs.log`](../evidence/2026-11-26-linux/pin-in-check-docs.log) |
| 16F kernel, arithmetic and addressing (2026-11-26) | the shipped `GainKernelRGBA16FHalf4` compiled through `test/shim` and run on the CPU: 162 shapes - the frames the hardware run measured (1920x1080, 1919x1081 with and without a 64-byte pad, 63x1, 1x1), a negative pitch, and widths 1-33 around the block boundary - **0 halves wrong**, nothing written outside the window, no tolerance involved. `IsHalf2Addressable` decides the 4-byte rows this needs instead of the 16 the float4 path needs. `LaunchGainRGBA16F` now calls it and the descriptor advertises RGBA16F, and the contract harness renders that depth through the plug-in's CPU path (§ the depth row below). Device throughput: **not measured**, and the launcher was never compiled here - no nvcc ([`half-kernel.log`](../evidence/2026-11-26-linux/half-kernel.log), [`cuda-depths.log`](../evidence/2026-11-26-linux/cuda-depths.log)) |
| OpenCL through PoCL, buffer and image kernels (2026-11-26) | `tools/opencl-spike.sh` against PoCL 5.0 (`OPENCL_LOADER_LIB` and `OCL_ICD_VENDORS` into `.validation/cl`): platform `Portable Computing Language`, device `cpu-haswell-AMD Ryzen 7 3800X` (OpenCL 3.0), **images supported**. Buffer kernel: 1024 floats scaled by 3, **0 wrong**; image kernel: a 32x24 RGBA float image written with `write_imagef` and read back, **3072 components, 0 wrong**. Controls: an empty `OCL_ICD_VENDORS` fails at `clGetPlatformIDs` with -1001, a bogus loader path exits 2. The first attempt failed on `pocl_types.h` - Ubuntu ships PoCL's kernel headers in `libpocl2-common`, which the hand-unpacked tree did not have ([`opencl-spike.log`](../evidence/2026-11-26-linux/opencl-spike.log)) |
| Depth-exact launcher check in the build (2026-11-26) | `build.sh` used to count one name (`nm … | grep -c LaunchGainRGBA32F`) and print "CUDA launcher: present" for any hit, so a module that had lost the 16F or the 8-bit launcher still passed. It now probes each of the three names with a word-boundary match and requires all three of a build that used a toolkit, naming what it found: complete build -> **all 3 present**, `found: LaunchGainRGBA32F LaunchGainRGBA16F LaunchGainRGBA8`, exit 0; 8-bit launcher renamed to `LaunchGainRGBA8Alt` in a `/tmp` copy -> **INCOMPLETE - 2 of 3**, `missing: LaunchGainRGBA8`, exit 1 (and the old count prints `2 symbol(s)` on the same module, i.e. it passed a broken build); all three renamed while a toolkit was used -> **none found, although a toolkit was used** and exit 1; `CPU_ONLY=1` -> **none found (CPU-only build)**, exit 0. The renamed symbol is also the word-boundary control. Launchers are still never run: **[U]** ([`cuda-launcher-check.log`](../evidence/2026-11-26-linux/cuda-launcher-check.log)) |
| 16F and 8-bit rendering, contract harness (2026-11-26) | `CPU_ONLY=1 templates/minimal-cuda-ofx/test/run-tests.sh` with `--depth half --depth byte`: the same instance renders RGBA32F, RGBA16F and RGBA8 frames, and each depth is compared against source × gain quantised to that depth - **bit for bit**, over 4096-step fractions in half and the full 0..255 code-value ramp in byte. **162 checks per host profile (3 × 162), 0 failed**, memcheck `0 errors from 0 contexts`. `render()` accepts exactly the three depths with a kernel and a CPU loop; `eUShort` is still refused. What this does **not** cover: the two new launchers (`LaunchGainRGBA16F`, `LaunchGainRGBA8`) were never compiled - this cell has no nvcc - so the depth dispatch, the CPU path and the declaration are **[V]** and the device launch is **[I]** ([`cuda-depths.log`](../evidence/2026-11-26-linux/cuda-depths.log)) |
| OpenCL Images handover (2026-11-26) | `templates/minimal-opencl-ofx` with the fake host presenting the other half of `ofxGPURender.h`: an `image2d_t` in `kOfxImageEffectPropOpenCLImage`, no `cl_mem` in `kOfxImagePropData`, no row pitch. The plug-in chooses the image kernel from the property alone, writes through the image (the host's seeded destination changes), and the frame is the source times two bit for bit; an 11,3..45,41 window changes only the window, and switching back to the Buffers handover renders again with the program already built. **38 checks in the suite (10 on the images path, three alpha checks, plus the teardown), 0 failed, and 0 errors under memcheck**, alongside 118 × 3 contract checks on the CPU path ([`opencl-images.log`](../evidence/2026-11-26-linux/opencl-images.log)). A device without image support is a NOT RUN branch that no machine here has exercised |
| 16F and 8-bit kernels, arithmetic and addressing (2026-11-26) | the shipped `GainKernelRGBA16FHalf4` and `GainKernelRGBA8` compiled through `test/shim` and driven on the CPU: **162 half shapes, 0 halves wrong** and **164 byte cases, 0 bytes wrong** - the measured frames, widths 1-33 around the block boundary, odd pitches, a negative pitch, nothing written into the row padding. At 8 bits gain 1.0 is the identity over the full 0..255 ramp and gain 8.0 saturates (200/128/1/255 -> 255/255/8/255). A reference that used `lround` instead of round-to-nearest-even failed the negative-pitch case by 35 bytes of 340, which is the tie rule showing up. No device ran either kernel: throughput is **not measured** ([`byte-and-half-kernels.log`](../evidence/2026-11-26-linux/byte-and-half-kernels.log)) |
| OpenCL render through a host-owned context and queue (2026-11-26) | `templates/minimal-opencl-ofx`, driven by the shared fake host with a real context, command queue and `cl_mem` buffers from PoCL 5.0 (`cpu-haswell-AMD Ryzen 7 3800X`, OpenCL 3.0). The contract harness runs the CPU path with `kOfxImageEffectPropOpenCLEnabled=0`: **118 × 3**, 0 failed. With OpenCL enabled the plug-in's kernel writes through the buffer it was handed - the destination starts as a `0x7f` seed and no readback happens before `clFinish` - the device frame is the source times two bit for bit, a 24×24 window changes only the window (inside ×3, outside still ×2 from the previous full-frame render), and a negative row pitch is refused rather than walked backwards: **22 checks, 0 failed**. The first kernel version failed the window check by rendering the buffer origin instead of the window ([`opencl-template.log`](../evidence/2026-11-26-linux/opencl-template.log)). Device throughput is **[U]**: PoCL is a CPU device, and no GPU ran this |
| Colour gain and alpha, decision (2026-11-26) | a gain scales R, G and B and copies A in the three templates without an alpha parameter (the reference, OpenCL and inference ones); an alpha scale has a parameter of its own (`gainAlpha`, default 1.0, in the CUDA template). Before: the reference template and both OpenCL kernels multiplied all four channels - the harness said so out loud (`FAIL alpha is unchanged`, 33 checks, 1 failed on `--set gain=2.0`), and the OpenCL suite's own expected frame scaled alpha too, so its 35 checks agreed with the bug. After: reference **108 checks, 0 failed** in the `--set` run and **118 × 3** in the suite; OpenCL **38 checks, 0 failed** with three explicit alpha checks (Buffers, Images, image window) and a reference frame that keeps alpha; CUDA **162 × 3** with `alpha is unchanged` at checks 37 and 118. The OpenCL image kernel needed `gain.xyz` - `pixel.xyz *= gain` with a `float4` gain is `float3 *= float4`, which PoCL rejected ("1 error generated.", image render failed, 8 checks failed), so the missing alpha check was hiding a compile error as well as a maths error. Device behaviour stays **[U]** ([`alpha-gain.log`](../evidence/2026-11-26-linux/alpha-gain.log)) |
| Ahead-of-time compile, ONNX to SPIR-V and CPU (2026-11-26) | `tools/aot-compile-model.sh` with IREE 2026.4: the committed model imports to 1808 bytes of MLIR, compiles to a **13.8 KB** `llvm-cpu` artifact and a **15.1 KB** Vulkan artifact carrying SPIR-V, and the CPU artifact reproduces the golden at max difference **5.96e-08**. The Vulkan artifact is compiled, not run - no Vulkan device here ([`aot-spike.log`](../evidence/2026-11-26-linux/aot-spike.log)) |
| OpenVINO against the CPU provider (2026-11-26) | the comparison as it was run on that date (the script that produced it was cut the same day; the log is the record) on the committed model at 1920x1080, AMD Ryzen 7 3800X with 2 CPUs visible: ONNX Runtime 1.32.0 **15.80 ms** median at 2 threads and **21.90 ms** at 1, OpenVINO 2026.4.1 **30.77 ms** and **25.11 ms** - OpenVINO 1.95x and 1.15x slower, the opposite of the published 1.77-3.51x claim, with a 380-465 ms compile on top. Details and the limits in `performance-model.md` §6 ([`openvino-bench.log`](../evidence/2026-11-26-linux/openvino-bench.log)) |
| Model canary, shipped model on the installed runtime (2026-11-26) | `tools/check-model-canary.py` on this machine's ONNX Runtime 1.32.0: model opset 17 / IR 8, output compared with the committed golden, **max difference 0** at tolerance 0; the control - the same golden shifted by 0.5 - exits 1 and names the difference. The frame comes from `test_shape.txt` and the model's declared input shape, not from a constant: a shape file claiming four channels fails with `the model fixes dimension 1 at 3 ... says 4`, one claiming width 65 fails on the input size, both exit 2 The tool is what `canary.yml` runs weekly against an unpinned install ([`model-canary.log`](../evidence/2026-11-26-linux/model-canary.log)) |
| OFX 1.5.1 capability properties, the three templates that run covered (2026-11-26) | the reference, CUDA and inference templates declare `kOfxImageEffectPropCPURenderSupported` and `kOfxImageEffectPropNoSpatialAwareness` as `"true"` in their descriptor, and the contract asserts both strings plus a render the host flags with the two 1.5.1 hints (`kOfxImageEffectPropThumbnailRender`, `kOfxImageEffectPropNoSpatialAwareness` on `inArgs`), which has to produce the same frame as a full render: **118 / 144 / 168 checks** per profile and **90** on the tiled pass, 0 failed. The negative-control stubs carry the same two declarations, so a control still fails for its own fault and not for a missing property; `minimal-opencl-ofx` and `minimal-vulkan-ofx`, added afterwards, make the same two `propSetString(..., "true")` calls - five hits from `grep -n CPURenderSupported templates/*/src/Plugin.cpp` (**[V]**) - but no 1.5.1 run is recorded against them ([`v151-properties.log`](../evidence/2026-11-26-linux/v151-properties.log)) |
| glibc bound, real bundles (2026-11-26) | the `./run-tests.sh` stage, `tools/check-glibc.sh` per bundle at its own bound: `ReferenceGain` and `MinimalCudaGain` `GLIBC_2.14` against 2.17, `OnnxInference` `GLIBC_2.32` (bundled ONNX Runtime 2.28) against 2.32 — a bundle above its bound fails the run ([`check-glibc.log`](../evidence/2026-11-26-linux/check-glibc.log)) |
| Linux gate, 2026-11-26 | `CPU_ONLY=1 ./run-tests.sh` from a fast-forwarded tree: exit 0, documentation 30 documents 0 problems, 110 + 136 + (160 × 3 + 82) checks 0 failed, negative controls and comparator green, and the one hole named as `NOT RUN: GPU kernels (CPU_ONLY)`. ASan+UBSan ran the CUDA host suite separately, 136 × 3 clean ([`run-tests.log`](../evidence/2026-11-26-linux/run-tests.log), [`asan-ubsan-cuda.log`](../evidence/2026-11-26-linux/asan-ubsan-cuda.log)) |
| The `CPU_ONLY (no nvcc)` branch (2026-11-26) | `./run-tests.sh` without `CPU_ONLY` on a container with no toolkit: the build stage prints `== build: minimal-cuda-ofx (CPU_ONLY (no nvcc)) ==`, the headline reads `all suites that ran passed, but the GPU step did not run`, and the `NOT VERIFIED` block names that reason and how to close it - the branch existed since the summary was written and had never been the one taken ([`run-tests-no-nvcc.log`](../evidence/2026-11-26-linux/run-tests-no-nvcc.log)) |
| Artifact check, all three bundles (2026-11-26) | the gate's own stage, `scripts/check-artifact.sh` over each built `.ofx`: two strong exports and the loader's dependents per bundle, with the weak C++ helpers named rather than counted (5 for the CUDA plug-in, 6 for the inference one), and the device-code flag passed only when the run compiled CUDA ([`artifact-stage.log`](../evidence/2026-11-26-linux/artifact-stage.log)) |
| Runtime inspection, real provider library (2026-11-26) | `tools/check-runtime.py` over the libraries of the `onnxruntime-gpu` 1.32.0 wheel: `libonnxruntime_providers_cuda.so` reports 4 exports, classifies as a plugin EP, names `CreateEpFactories` and `ReleaseEpFactory`, imports cuBLASLt 13, cuBLAS 13 and CUDA runtime 13, and does not import the core library by name; the TensorRT provider is classified as a built-in provider. Mach-O is still not parsed, so a macOS bundle's provider reads as unreadable ([`check-runtime-gpu-provider.log`](../evidence/2026-11-26-linux/check-runtime-gpu-provider.log)) |
| Sanitizers, the reference, CUDA and inference templates (2026-11-26) | TSan under `setarch -R` and ASan+UBSan, each template in its own run: 110 × 3 for `ReferenceGain`, 136 × 3 for `MinimalCudaGain`, 160 × 3 + 82 for `OnnxInference`, 0 failed and no sanitizer report in any of the six runs. The harnesses are instrumented, the plug-in images are ordinary builds - which is what `run-tests.sh` does when `SANITIZE` is set, and the reason the coverage is the host contract rather than the kernel. `SANITIZE` is wired into four runners today - these three plus `minimal-vulkan-ofx`, whose sanitizer run is not recorded (`grep -rl SANITIZE templates/*/test`); `minimal-opencl-ofx`'s runner has no such switch (**[V]**) ([`sanitizers/`](../evidence/2026-11-26-linux/sanitizers)) the six transcripts are [`asan-minimal-ofx.log`](../evidence/2026-11-26-linux/sanitizers/asan-minimal-ofx.log), [`asan-minimal-cuda-ofx.log`](../evidence/2026-11-26-linux/sanitizers/asan-minimal-cuda-ofx.log), [`asan-onnx-inference-ofx.log`](../evidence/2026-11-26-linux/sanitizers/asan-onnx-inference-ofx.log), [`tsan-minimal-ofx.log`](../evidence/2026-11-26-linux/sanitizers/tsan-minimal-ofx.log), [`tsan-minimal-cuda-ofx.log`](../evidence/2026-11-26-linux/sanitizers/tsan-minimal-cuda-ofx.log) and [`tsan-onnx-inference-ofx.log`](../evidence/2026-11-26-linux/sanitizers/tsan-onnx-inference-ofx.log) the first CUDA run, before the fuzzing pass that split it per template, is [`tsan-cuda.log`](../evidence/2026-11-26-linux/tsan-cuda.log) |
| TSan in CI (2026-12-03) | `linux.yml`'s `thread-sanitizer` job: `setarch -R`, `SANITIZE=thread`, `TSAN_OPTIONS=suppressions=<repo>/testkit/tsan.supp:print_suppressions=1` | reference **124 × 4 + 96**, the CUDA host suite (3240 grid launches, 162 + 164 shapes, `execution_mode_test: 38 cases, 0 failed`), the inference pipeline **104 × 3 + 154 × 3 + 122** checks, `all checks passed` in every stage; each header prints `sanitizer: thread`, the job prints `TSAN_OPTIONS=…`, and every run that loads the prebuilt runtime prints `ThreadSanitizer: Matched 1 suppressions` (`1 mutex:libc.so.6`) - the suppression is in effect and named, not silent. The TSan job does not build the CUDA bundle, so its two bundle stages say `skipped: no build/ tree yet`; the `suites` job covers them ([`tsan.log`](../evidence/2026-12-03-thread-sanitizer/tsan.log)) |
| Negative controls | `kOfxStatReplyDefault` describe and a wrong parameter type both rejected, with the assertion named |
| Analysis, the reference, CUDA and inference templates (2026-11-26) | `REQUIRE_ANALYSIS=1 <template>/test/run-analysis.sh` with shellcheck 0.11.0 and **cppcheck 2.13.0** (`--enable=warning,style,performance,portability --inconclusive`): `minimal-ofx` was clean on the first run, `minimal-cuda-ofx` was already clean, and `onnx-inference-ofx` needed eight findings looked at - five `invalidPointerCast` on the OFX byte-buffer-to-float contract (suppressed inline, next to the reason), one raw case-fold loop turned into `std::transform`, and two `text = text.substr(...) + "..."` self-assignments turned into `replace`. All three end `static analysis: clean`, exit 0; `test/run-analysis.sh` exists in all five templates today and only these three have a recorded run (`ls templates/*/test/run-analysis.sh`, **[V]**) ([`analysis-all-templates.log`](../evidence/2026-11-26-linux/analysis-all-templates.log)) |
| Analysis, all five templates in CI (2026-12-03) | `linux.yml`'s `static-analysis` job with **cppcheck 2.19.0** and shellcheck 0.11.0 over every template - the loop had been `set -e`, so it stopped after the first failing template; now it checks all five and fails at the end. All five print `static analysis: clean`, exit 0. Six findings were real and fixed (an unused `std::vector<float> in`, a raw null-input loop as `std::find_if`, both raw mask extremes as `std::accumulate`, a shared-runner holder read by `Check`), and the two `knownConditionTrueFalse` on the "unset reads as auto" assertions stay as assertions with a documented inline suppression - the default is a constant by construction ([`cppcheck.log`](../evidence/2026-12-03-static-analysis/cppcheck.log)) |
| memcheck, all four suites in CI (2026-12-03) | the same job's next step, valgrind **3.26.0**: the reference's three `[5/5]` passes at 124 checks each and three `ERROR SUMMARY: 0 errors from 0 contexts`, the CUDA `[5/5]` (one summary, `CPU_ONLY=1`), the inference `[6/6]` whole frame at 122 and tiled at 88 checks with two summaries, and the OpenCL `[7/7]` contract harness at 100 checks with one summary. The OpenCL device half prints `NOT RUN: minimal-opencl-ofx - the OpenCL suite needs a device` because the runner has no `libOpenCL.so.1` - named, not a pass ([`cppcheck.log`](../evidence/2026-12-03-static-analysis/cppcheck.log)) |
| The CPU benchmark matrix against its ratio baseline (2026-12-03) | the `bench` job of `linux.yml`: `templates/minimal-ofx/build.sh`, then `tools/bench-frames.py --templates minimal-ofx --sizes 1920x1080,3840x2160,96x54 --baseline tests/bench/cpu-baseline.json`. On the runner: 2.015 ms at 1080p, 9.676 ms at 4K, 0.022 ms at 96x54, `3 row(s) compared, 0 over tolerance`, job green. Run `47188093323`, job `144545614697`, on `d8610dc` ([`bench-ci.log`](../evidence/2026-12-03-bench-matrix/bench-ci.log)). The runner's 4K ratio sits 1.27x above the committed one, inside the written 2.0 tolerance - and that gap is the honest limit of the check |
| Visual-regression fixture matrix, ten fixtures in CI (2026-12-04) | the `bench` job of `linux.yml`: `testkit/build-contract-test.sh` against the include directory the template's own `CMakeCache.txt` recorded, then `tools/check-fixtures.py --harness build/contract_test --bundle <the built ReferenceGain.ofx>`. On the runner: `gradient` through `odd` each at `psnr inf dB, ssim 1.000000`, `check-fixtures: 10 fixture(s) within their recorded floors`, and `fixtures.log`/`fixtures.json` uploaded with the benchmark log. The same push's `suites` job runs the tool's self-test inside `run-tests.sh` - `fixture thresholds self-test`, `self-test: 9 case(s), 0 failed`. Run `47363196788`, bench job `145145931148`, suites job `145145930679`, on `b0328ad` ([`ci-bench.log`](../evidence/2026-12-04-fixtures/ci-bench.log), [`ci-suites.log`](../evidence/2026-12-04-fixtures/ci-suites.log)) |
| Release manifest, the four Linux bundles in CI (2026-12-03) | the `suites` job's manifest stage: `tools/bundle-manifest.py create` then `verify` per bundle - `1`, `1`, `1` and `3` file(s), every size and SHA-256 matching, and the tool self-test at `9 case(s), 0 failed` including a planted file it has to reject. Run `47182637974`, job `144525839064`, on `e04cdc8` ([`manifest-ci.log`](../evidence/2026-12-03-bundle-manifest/manifest-ci.log)) |
| ASan + UBSan in CI (2026-12-03) | `linux.yml`'s `address-undefined` job, `SANITIZE=address,undefined RUN_VALGRIND=0` over the reference, CUDA and inference templates: every stage header names the build (`[1/5] host suite (g++, sanitizer: address,undefined)`, `[2/5] compiling the shared contract harness (sanitizer: address,undefined)`, `[1/6]` inference), the memcheck stage prints `skipped: a -fsanitize build does not run under memcheck`, and the job's own `grep -q 'sanitizer: address,undefined'` per template is the assertion that the sanitizer was in the build. Counts: reference 124 ×4 + 96, inference 104 ×3 + 154 ×3 + 122 + 88, 0 failed, no sanitizer report, run green ([`asan.log`](../evidence/2026-12-03-address-undefined/asan.log)) |
| cppcheck, before it could run (2026-11-26) | cppcheck had never actually run here: the Ubuntu package reads `std.cfg` from a compiled-in path, so it needed a runner's root rather than a reason - the same run that produced these results also showed it working ([`valgrind-cppcheck.log`](../evidence/2026-11-26-linux/valgrind-cppcheck.log)) |
| memcheck, all four suites (2026-11-26) | `RUN_VALGRIND=1` on the reference suite (stage `[4/4]`, once per host profile), `CPU_ONLY=1 RUN_VALGRIND=1` on the CUDA host suite and on the inference contract harness, with valgrind **3.22.0**: stage `[5/5] valgrind memcheck`, `ERROR SUMMARY: 0 errors from 0 contexts`, exit 0 in both. The reference suite's three memcheck passes (nuke, resolve, natron) each reach `contract_test: 118 checks, 0 failed` and `0 errors from 0 contexts`, exit 0, in about 1.35 s per profile - four seconds for the three - on this machine. The OpenCL suite runs memcheck twice per invocation too - the contract harness on the CPU path (no device needed) and the suite itself, which is the pass that exercises a driver and the teardown that releases the two programs: `0 errors from 0 contexts`, `definitely lost 0 bytes`, exit 0, about 14 s for the suite on this machine. Its first memcheck run found three leaks in the **test**, not the plug-in (the suite never sent `kOfxActionDestroyInstance` or `kOfxActionUnload`), which is why stage `[8/8]` now does both. The inference suite runs memcheck twice: the whole-frame contract run and the tiled render (`tileSize=16`, 90 checks, tolerance 0.02, twelve seconds), each with `0 errors from 0 contexts` and exit 0. It needs `libc6-dbg`, which `apt install valgrind` does **not** pull — without it memcheck aborts before its first check on the `memcmp` redirection. 3.27.1, the version on the pool head, crashes in `m_debuginfo/image.c` on this glibc, which is why the CI job asserts behaviour (`memcheck /bin/true`) and not a version ([`valgrind-cppcheck.log`](../evidence/2026-11-26-linux/valgrind-cppcheck.log)) |

### nvcc without a GPU

Device code does not need hardware to compile: `nvcc`, `ptxas` and `nvlink` are
CPU programs, and only loading the cubin and running it needs a GPU. That makes
the architecture selection checkable on any Linux box and in CI, which is how
the arch handling in [`cmake-and-linking.md`](cmake-and-linking.md) §5 was measured.

```bash
cd templates/minimal-cuda-ofx
./build.sh --bootstrap-cuda      # no root, no GPU; ~100 MB under ~/.cache
TK="${OFX_CUDA_TOOLKIT_DIR:-$HOME/.cache/ofx-cuda-toolkit}/home"

cmake -S . -B /tmp/arch-check -G Ninja \
  -DOFXPLUGIN_ENABLE_CUDA=ON \
  -DCMAKE_CUDA_COMPILER="$TK/bin/nvcc" -DCUDAToolkit_ROOT="$TK" \
  -DCMAKE_CUDA_ARCHITECTURES=90   # drop this line to get the curated list
# add -DOFX_SOURCE_DIR=/path/to/openfx to skip the OpenFX network fetch
# -- CUDA architectures: 90 (from CMAKE_CUDA_ARCHITECTURES)
grep -o -- '--generate-code[^ ]*' /tmp/arch-check/build.ninja | tr -d '"'
# --generate-code=arch=compute_90,code=[compute_90,sm_90]
cmake --build /tmp/arch-check   # nvcc + link, still no GPU
```

`--bootstrap-cuda` reads NVIDIA's `Packages.gz` index and unpacks five `.deb`
files with `ar` and `tar`; the packages, versions and what each contributes are
listed in [`../README.md`](reference-projects.md#artifacts-the-build-pulls-in). It needs
`curl`, `tar`, `gzip`, `awk` and `ar` — no `apt`, no root, and nothing is
installed outside `$OFX_CUDA_TOOLKIT_DIR`. Verified here with CUDA 12.9.41 on a
machine with no GPU: configure, a full `Kernel.cu` compile for `sm_90` and the
link all succeed.

What such a check proves is the **selection**, not execution: the
`-- CUDA architectures:` line, the `--generate-code` tokens in the generated
build files, and that nvcc accepts those targets and emits the object. It says
nothing about a driver loading the cubin or the kernel computing correctly —
that is what `test/gpu-kernel-test.cu` is for, and it needs hardware (§13).

Not run here, and therefore not claimed: no GPU execution in this environment
(the CUDA template is built CPU-only for the runs above), no host render (no
Resolve/Nuke/Natron anywhere in these tests), no timing measured here, and no
multi-resolution/tile-protocol test (the fake host does not speak it — §5.4).
The Windows build, the Windows contract run, the hardware kernel cases and the
throughput numbers come from a 2026-11-22 field test on another machine and are
marked **[B]**, archived in
[`field-evidence.md`](field-evidence.md);
`test/gpu-kernel-test.cu` is the harness that produced them and ships so they can
be repeated on any GPU:

```bash
nvcc -arch=sm_86 -O2 -std=c++17 test/gpu-kernel-test.cu -o build/gpu-kernel-test.exe
build/gpu-kernel-test.exe        # 28 cases, hardware only
```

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
