# Checklists: pre-flight review and sign-off

The questions to answer before shipping, each settled by a header line or a spec sentence, plus the mechanical gates.

<!-- PREFLIGHT_REVIEW_CHECKLIST.md lines 1-151 -->
<!-- SKILL.md lines 667-723 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 496-509 -->
<!-- PREFLIGHT_REVIEW_CHECKLIST.md lines 1-21 -->
## 1. Pre-flight review checklist

A list of questions to answer about **your** plug-in before it ships. Every item
names the sentence that settles it — a header doc block, a line of the OFX
reference, or a documented CUDA rule. None of them rests on "the popular repo
does it this way", because that is how most of these bugs get copied forward.

Three ground rules:

1. **An item is answered from your source, not from memory.** Each one has a
   mechanical check; if the check needs a judgement call, the item says so.
2. **"The host didn't crash" is not an answer.** A host can ignore a wrong
   property type for years and then validate it in a point release.
3. **If an item does not apply to your plug-in, write down why.** "N/A" with no
   reason is how a checklist turns into decoration.
4. **A read-only review of the change comes before the host run.** Every round
   of feedback on this skill so far found its defects in corners no suite
   entered - a stride that is not a whole number of pixels, a sequence start
   with one neighbour, a NaN vector, a staged view that failed to allocate - and
   each was cheaper to read than to lose a host to. When the suites are green and
   before the plug-in goes into Resolve, Natron or Nuke, have someone read the
   diff against §3, or read it yourself as if it were someone else's.

Run [the probe](#probe-the-machine-then-choose-a-template) first: it takes
seconds, and it is what stops a run from starting with a template the machine
cannot build. Then [§2](#2-mechanical-gates) — automated, about a minute — and
work through [§3](#3-the-questions) once per release.

---

## Probe the machine, then choose a template

```bash
python3 tools/probe-env.py            # what this machine has, and what that unblocks
python3 tools/probe-env.py --json     # the same as a contract a skill can route on
python3 tools/probe-env.py --connect  # also ask a running Resolve whether it is Studio
python3 tools/probe-env.py --need compile.cuda,run.cuda   # exit 1 unless both hold
```

Nothing in this repository is built by guessing at the host: a CUDA template needs
an `nvcc`, a device suite needs a GPU, the inference template needs an ONNX
Runtime tree, and the Resolve suite needs a **Studio** seat with external
scripting. The probe answers those from the machine and names, per suite, whether
it can run.

What it reports, with the command that produced each fact in `sources`:

| Fact | How it is established |
|---|---|
| platform | `platform` module; on Windows the build number decides 10 vs 11, because `release()` answers "10" for both |
| compilers | `cmake --version`, `ninja --version`, `gcc`/`clang --version`, and MSVC through `vswhere -requires …VC.Tools.x86.x64` |
| CUDA toolkits | every `CUDA_HOME`/`CUDA_PATH` and every default toolkit directory that actually contains `bin/nvcc`, each version parsed from `nvcc --version` |
| device | `nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap`; the `compute_cap` field is dropped and retried when the driver is too old for it |
| Resolve | `RESOLVE_EXE`, `PATH`, then the default install location on **each** drive: on the machine this was measured on the registry had no Blackmagic key and `PATH` had no entry |
| Resolve SDK | `RESOLVE_SCRIPT_API`, else the documented `%PROGRAMDATA%` (or `/opt/resolve/Developer/Scripting`) location |
| Studio / scripting | only with `--connect`: `scriptapp`, then `GetProductName`, `GetVersionString`, `IsStudio`; a product name without `Studio` is unknown, not free |
| OFX | the platform's scan directories, with a bundle count per directory |
| ONNX Runtime | `ONNXRUNTIME_ROOT`, then `include/onnxruntime_cxx_api.h`, `ORT_API_VERSION` and the libraries beside it |

Two rules make the report usable instead of decorative:

1. **A capability that could not be probed is `null`, never `false` and never
   `true`.** The Resolve suite then reads `unknown`, which is different from
   `blocked`: a machine that has not shown whether Resolve is Studio has not
   shown that it is not.
2. **A missing capability blocks the suite that needs it, by name.**
   `templates/minimal-cuda-ofx/test/gpu-kernel-test.cu` without `compile.cuda`
   says `blocked: compile.cuda`, and `--need compile.cuda` exits 1 for a script
   that would rather stop than skip.

The decision table itself is tested: `python3 tools/probe-env.py --self-test`
feeds canned `nvcc`, `nvidia-smi` and capability inputs through the parsers and
through `evaluate()`, and fails when a missing capability stops blocking or an
unprobed one starts reading as ready. `./run-tests.sh` runs it on both routes.

---

## 2. Mechanical gates

All of these run without a GPU and without a host. They live in the template's
`test/` directory and are committed, so a reviewer can reproduce every claim.

| Gate | Command | What a pass means |
|---|---|---|
| Host suite | `./test/run-tests.sh` | Kernel bodies match a reference byte for byte, the alignment predicate decides the documented cases, the CPU loop is unchanged after hoisting, and concurrent runs do not interfere. |
| Memory safety | `SANITIZE=address,undefined ./test/run-tests.sh` | No out-of-bounds access, no use-after-free, no uninitialised read, no signed-overflow or misaligned-access undefined behaviour **in the code the harness exercises**. |
| Data races | `SANITIZE=thread ./test/run-tests.sh` | The `[3/6]` concurrent-launch stage runs clean: the kernels touch only their arguments and their own indices. Build the plug-in with `-fsanitize=thread` too, or this says nothing about the plug-in image. On a kernel with high-entropy ASLR (Ubuntu 24.04 randomises `mmap` with 32 bits) TSan aborts before the first check with `FATAL: ThreadSanitizer: unexpected memory mapping`; run it under `setarch -R`, which is what `.github/workflows/linux.yml` does and says why. |
| Thread-safety claim | `contract_test … --concurrency-param <numeric>` | Two live instances keep separate values and the declared level holds: `InstanceSafe` renders different instances in parallel, `FullySafe` also one instance across threads, `Unsafe` is skipped **by name**. A pass without the flag proves only that serial renders work. |
| Leaks | `RUN_VALGRIND=1 ./test/run-tests.sh` | memcheck: `0 errors from 0 contexts`, all heap blocks freed. Every template has the stage; the reference suite runs it once per host profile and the inference suite once per render path (whole frame and tiled), so more passes than suits. |
| Static analysis | `./test/run-analysis.sh` | cppcheck and shellcheck report nothing unresolved over the template's sources, `test/` and its scripts; every template has the script and `REQUIRE_ANALYSIS=1` makes a missing tool fatal. |
| ABI | `nm -D --defined-only <bundle>/*.ofx \| grep ' T '` | Exactly two dynamic exports (see [D2](#d-hosts-and-packaging)). |

### Every cppcheck suppression, and why

`run-analysis.sh` runs cppcheck with `--inline-suppr`, so a suppression in the
code is a claim this repository makes: "this finding is the API, not a defect".
A suppression nobody wrote down is indistinguishable from a defect somebody hid,
which is why every one of them is listed here with the line it sits on and the
reason it is there. There is no blanket suppression anywhere: the `--suppress=`
flags in the scripts cover only headers absent from the machine
(`missingInclude`), never a check.

| Where | Suppression | Why that is the API and not a defect |
|---|---|---|
| `templates/onnx-inference-ofx/src/AiCore.cpp:16`, `:22` | `invalidPointerCast` | `RowOf` walks a row through OFX's `void*` plus `kOfxImagePropRowBytes`; the clip is float32 RGBA, which is the format `describe()` advertises, so the byte pointer addresses floats by contract. |
| `templates/onnx-inference-ofx/src/AiCore.cpp:42` | `constParameterPointer` | cppcheck's false positive: `UnpackRGB` writes RGB through `rgba` via `RowOf`, but the helper it calls takes the pointer as `const`, so the parameter reads as write-only-never. The alpha component is untouched on purpose (packing keeps the host's alpha). |
| `templates/onnx-inference-ofx/src/Plugin.cpp:158`, `:160` | `invalidPointerCast` | The alpha pass-through addresses one source and one destination row the same way: byte pointer, float32 clip. |
| `templates/onnx-inference-ofx/src/Plugin.cpp:590`, `:595`, `:624` | `invalidPointerCast` | The render path hands `RunWhole`/`RunTiled` the input plane and `UnpackRGB` the destination the same way - `kOfxImagePropData` is bytes, the clip format is float32, and the tiled branch is the same contract as the whole-frame branch. |
| `templates/onnx-inference-ofx/test/ai_pipeline_test.cpp:124` | `invalidPointerCast` | `RowPtr` reads the synthetic frame through a signed byte stride, reproducing what a host gives the plug-in; assuming a packed `float*` instead would test a different program. |
| `templates/onnx-inference-ofx/test/ai_pipeline_test.cpp:168` | `invalidPointerCast` | The bottom-up fixture (negative stride, first image row at the highest address) writes through the same kind of row pointer, so the harness walks the image the way the host laid it out. |
| `templates/onnx-inference-ofx/test/ai_pipeline_test.cpp:946`, `:948`, `:951` | `knownConditionTrueFalse` | The preset test changes the local values, calls `ReadPreset`, then asserts the restored values: cppcheck cannot follow values through the `std::function` callbacks and folds each comparison as unchanged. The assertions are the lines that must stay. |
| `templates/onnx-inference-ofx/test/ai_pipeline_test.cpp:1006` | `knownConditionTrueFalse`, `knownArgument` | The same folding on the golden-preset assertion: `ReadPreset` restores every engine control through `MakeInferencePresetControls`'s setters, and cppcheck stops at the `std::function` boundary. |
| `tools/opencl-spike.cpp:216`, `:227` | `returnDanglingLifetime` | Both helpers return an opaque handle (`cl_program`, `cl_kernel`) after taking the address of a local `cl_int`; cppcheck reads the `&source`/`&err` argument as a lifetime and thinks the return borrows it. `clCreateProgramWithSource` copies the source and the error code is an out-parameter, so nothing outlives the call. This file is not reached by `run-analysis.sh` (it analyses a template, not `tools/`), so the row is here because the table claims to hold every suppression in the tree. |
| `templates/minimal-cuda-ofx/test/kernel_equivalence.cpp:118`, `:121` | `invalidPointerCast` | `asFloat` in the harness: every fixture is byte-addressed with the plug-in's own row stride - 16-byte aligned, or deliberately offset by 4 - so the comparison is between the same two programs, and the offset cases never take the vector path. |
| `templates/minimal-cuda-ofx/test/kernel_equivalence.cpp:124`, `:127` | `invalidPointerCast` | `asHalf` does the same for the 16F fixtures: a 16F pixel is four halves behind the host's byte pointer, and the harness fills and reads those rows through the same pitch the plug-in would get. |
| `templates/minimal-cuda-ofx/src/Plugin.cpp:346`, `:354` | `invalidPointerCast` | The analysis pass reads the same clip the kernel writes: `base` is `kOfxImagePropData`, the switch has already established `eBitDepthFloat`, and `rowBytes` is the host's stride - so the byte pointer addresses floats by contract, exactly as in the inference template's rows above. cppcheck 2.19 reports these two; 2.13 did not, which is why they arrived with the CI job's tool version rather than with the code. |
| `templates/minimal-opencl-ofx/test/opencl_path_test.cpp:86` | `knownConditionTrueFalse` | `ParseModeOverride(nullptr, ...)` with no variable set *is* `Auto` - that is the claim the line makes - so cppcheck 2.19 folds the comparison and calls it always true. Deleting the comparison to silence it would delete the assertion. |
| `templates/minimal-vulkan-ofx/test/vulkan_mode_test.cpp:78` | `knownConditionTrueFalse` | The same default assertion in the Vulkan template: no `OFXPLUGIN_VULKAN_MODE` means `Mode::Auto`, and the folded comparison is the check, not a mistake. |

A suppression that stops being needed does not fail the run - cppcheck says
nothing about an inline suppression that matched nothing - so the list above is
also the review surface: when the code under one of these lines changes, the row
is what tells a reviewer whether the reason still holds.

Each gate also prints the reason it skipped if a tool is missing, so a green run
with no tool installed cannot be mistaken for a green run with it.

### What these gates cannot prove

Stated plainly, because a checklist that overclaims is worse than none:

| Claim | Status here | Why |
|---|---|---|
| Any kernel executed on a GPU | **On one machine, not this one** | The Linux machine that runs these gates has no device (`/dev/nvidia*` is absent) and executes the kernel *bodies* on the CPU. `test/gpu-kernel-test.cu` ran its 28 cases on the Windows RTX 3060 on 2026-11-22 (**[B]**) and again on 2026-11-24 (**[V]**); no second GPU was involved. |
| The plug-in renders correctly in a host | **Two hosts, one frame each** | No GUI host is installed here. `testkit/verify-bundle.bat` rendered a 256×256 frame through `NatronRenderer` on 2026-11-24 (**[V]**), and Resolve Studio 21.2.0.5 rendered a 1920×1080 frame through this template on 2026-11-25 with the gain doubled to the byte (**[V]**). Nuke and SCRATCH have run nothing, and action dispatch, clip preferences and the OpenGL/Metal/OpenCL paths are untested in every host ([`verification-matrix.tsv`](verification-matrix.tsv), [`verification-status.md`](verification-status.md) §3). |
| Stream ordering against the host's stream | **The stream arrives; the ordering is half-proven** | Resolve Studio 21.2.0.5 supplied a non-null `kOfxImageEffectPropCudaStream` on all eight renders of 2026-11-27, the plug-in enqueued on it and returned, and the frame was exact (**[V]**, `../evidence/2026-11-27-windows/resolve-cuda-stream.log`), so the enqueue-and-return branch runs in a real host — the structure to look at is [A3](#a-the-render-action-and-device-work). Unproven: ordering against a host that enqueues its own work on that stream before reading, and the no-stream branch in a host that passes none. |
| Speed | **Measured outside a host, on one GPU** | The gain kernel's throughput, the CPU loop it replaces and a frame copy are measured on one RTX 3060 (2026-11-24 **[V]**, 2026-11-22 **[B]**); nothing is measured inside a host, on a second GPU, or at another resolution or format. The PTX counts in `run-tests.sh` are an *instruction-selection* check, not a benchmark. |

### Sanitizer coverage, and what is genuinely inapplicable

| Check | Applies to | Reason it does or does not apply |
|---|---|---|
| ASan + UBSan | The host harness | It is the only code that runs here. Catches addressing and arithmetic errors in the same expressions the device executes. |
| TSan | Only `[3/6]`, the concurrent-launch stage | The rest of the harness is single-threaded, so TSan has nothing to observe there. The concurrent test exists *because* TSan needs real threads to say anything; a race in the kernels' index handling would show up as either a TSan report or a mismatch. |
| Valgrind memcheck | The host harness, in an unsanitised build | memcheck and a `-fsanitize` runtime both replace the allocator and thread runtime; the combination is rejected, so `run-tests.sh` runs them as separate stages and prints the reason when it skips. |
| Valgrind / ASan on the PTX step | **Never** | The PTX check reads compiler output with `awk`/`grep`. No generated code is executed, so there is nothing for a runtime checker to observe. |
| Valgrind / ASan on the bundle check | **Never** | `nm` and `readelf` are separate processes reading an ELF file. |
| clang-tidy | **Not run** | The Linux machine that runs the gates has no clang toolchain (GCC 13 only), and the Windows machine was never asked. cppcheck covers the same classes of finding here; nothing is expected to need a suppression, but that is unmeasured rather than clean. |

---

## 3. The questions

### A. The render action and device work

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| A1 | Does any render path call `cudaMalloc`/`cudaFree`, or copy host↔device, **per render**? | CUDA Programming Guide §5.3.2 *Stream-Ordered Memory Allocator*: "Application performance can be improved by avoiding potentially costly synchronization of `cudaMalloc` and `cudaFree`." The Best Practices Guide §6.3 adds that both "are expensive operations". | `grep -n "cudaMalloc\|cudaFree\|cudaMemcpy" src/` — every hit must be in setup/teardown, not inside the function the render action calls. |
| A2 | Do you ever wait on the device — `cudaDeviceSynchronize`, `cudaStreamSynchronize`, or an event `Synchronize()` — in the render path? | `ofxGPURender.h` doc block of `kOfxImageEffectPropCudaStream` (lines 608-610): "the plug-in SHOULD NOT wait for final asynchronous operations to complete before returning from the render action, and SHOULD NOT call `cudaDeviceSynchronize()` at any time." | `grep -rn "cudaDeviceSynchronize\|cudaStreamSynchronize\|cudaEventSynchronize" src/` must be empty, or every hit must be on a stream you created for your own staging work — and then explain why. |
| A3 | Is the launch on the stream the host passed in `kOfxImageEffectPropCudaStream`, and do you behave correctly when it is absent? | `ofxGPURender.h` lines 600-616: if the property is not set, "the plug-in SHOULD ensure that any asynchronous operations it enqueues have completed before returning from the render action." | Read your render function once per release and answer both halves: which stream, and what happens when the property is missing. |
| A4 | When `kOfxImageEffectPropCudaEnabled` is 0 or absent, do you treat `kOfxImagePropData` as CPU memory? | `ofxGPURender.h` lines 559-575: the host "MAY set this property" (Type - `int X 1`) only when both sides advertise CUDA; value 0 means "a CPU memory pointer". `ofxImageEffect.h` lines 1299-1305 list every shape `kOfxImagePropData` can take. | Follow the branch: what does render do when the flag reads 0? If the answer is "crash" or "silently assume CUDA", fix it. |
| A5 | Does `describe()` advertise only what `render()` actually honours, for each bit depth and each GPU API? | `ofxGPURender.h` lines 547-553: the capability property is "Default - `"false"` for a plug-in", i.e. opt-in, and the descriptor is what the host reads. | Cross-check `addSupportedBitDepth` and every `...RenderSupported` line against the branches in `render()`. The template's own suite covers the CPU half of this; the GPU half is by inspection. |
| A6 | Can `render()` return `kOfxStatReplyDefault`? | `ofxImageEffect.h` lines 403-404: "The render action *must* be trapped by the plug-in, it cannot return `kOfxStatReplyDefault`. The pixels needs be pushed I'm afraid." | `grep -n "kOfxStatReplyDefault" src/` — any hit in a render path is a bug. |
| A7 | Does a render that can hold a frame for a second or more open one progress bar, update it on real work, close it on every exit, and stop on Cancel and `abort()` without an error dialog or a cached failure? | `ofxProgress.h`: `progressStart` has one active display per instance, `progressUpdate` returns `kOfxStatReplyNo` for Cancel, and `progressEnd` forbids a later update; `ofxImageEffect.h`: `abort()` returns 1 to stop. The full contract is [`progress-and-abort.md`](progress-and-abort.md). | Read the render path for `progressStart`/`progressEnd` and an RAII guard, `progressUpdate` per work unit ending at 1.0, `abort()` at the same boundaries, and a clean `kOfxStatFailed` with no message or cache. Run `contract_test --progress LABEL` against the fake host. |
| A8 | Does any render path write a parameter, including a read-only string label? | OFX allows parameter writes only in `createInstance`, `beginInstanceChanged`, `instanceChanged`, `syncPrivateData` and interact actions; Resolve/Fusion smart caching stalled when labels were written in `render()` (`ofx-lifecycle-and-threads.md` §2, `host-resolve.md` §2.12). | `grep -n "setValue\|setValueAtTime\|setValueFromString\|paramSetValue" src/` - every hit in a render path must move to an allowed callback, or the label must go and an opt-in debug log take its place. |

### B. Images and addressing

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| B1 | Is every pixel address computed from `kOfxImagePropRowBytes`, never from `width * components * sizeof(float)`? | `ofxImageEffect.h` lines 1347-1348: "This property indicates the number of bytes in a row of pixels. This will be at least `sizeof(PIXEL) * (bounds.x2-bounds.x1)`." | `grep -n "rowBytes\|getRowBytes" src/` — and then look for any `y * w * 4`-shaped expression next to it. |
| B2 | Do you handle a **negative** row bytes? | `ofxImageEffect.h` line 1350, in full: "Note that (for CPU images only, not CUDA/Metal/OpenCL Buffers, nor OpenGL textures accessed via the OpenGL Render Suite) row bytes can be negative, which allows hosts with a native top down row order to pass image into OFX without having to repack pixels." | CPU images: yes, by construction - signed 64-bit (`long long`) arithmetic in the launcher and a signed modulo in `IsVec4Addressable`, so a negative multiple of 16 still takes the vector path. CUDA/Metal/OpenCL buffers: the spec excludes them, so a negative stride there is a host defect rather than an input to support; the two device-side cases in `gpu-kernel-test.cu` prove the launcher's arithmetic, not a host configuration. |
| B3 | If you touch OpenCL **Images**, do you avoid row-bytes arithmetic? | `ofxImageEffect.h` line 1351: "Row bytes is not supported for OpenCL Images." | If your OpenCL path is Buffers-only, say so in `describe()` and skip this; otherwise the access pattern has to come from the image, not a stride. |
| B4 | Does your `(x, y) → address` mapping take the origin from `kOfxImagePropBounds` instead of assuming `(0, 0)`? | `ofxImageEffect.h` lines 1315-1321: "X values are x1 <= X < x2, Y values are y1 <= Y < y2"; for partial images the bounds are contained by the region of definition. | Render at a non-zero window origin. The harness does this for the kernels (`ox`, `oy` in the fixtures) but cannot do it for your host integration. |
| B5 | Is the loop bound the render **window** while the addressing uses the **bounds**? | Same lines 1315-1321, plus the render action's `kOfxImageEffectPropRenderWindow` argument. | Two different rects, two different jobs: window says which pixels to write, bounds say where the image starts. Mixing them writes outside the destination. |
| B6 | Does the kernel write only inside the window? | Nothing in the spec will catch this for you: the destination buffer is big enough, so an overrun corrupts a neighbouring region silently. | The template's `[2/4]` test fills the destination with a sentinel and asserts the sentinel survives outside the window. Do the same in yours. |
| B7 | If the output can have alpha below 1 for Resolve or Fusion, is it premultiplied and declared? | A Fusion Merge foreground is premultiplied; straight RGB under a small alpha still contributes full colour (`colour-and-alpha.md` §1). | Write premultiplied RGBA, call `clipPreferences.setOutputPremultiplication(OFX::eImagePreMultiplied)` in `getClipPreferences()`, multiply RGB by the final alpha at the end of both renderers, and assert premultiplied values (`RGB <= alpha`) in semi-transparent tests. |

### C. Capability negotiation (the type traps)

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| C1 | Are the six capability properties (`...CudaRenderSupported`, `...MetalRenderSupported`, `...OpenCLRenderSupported`, `...OpenGLRenderSupported`) read with **`propGetString`**? | `ofxGPURender.h` doc blocks: lines 548, 628 and 686 each say "Type - string X 1"; the OpenGL property is "Type - `C string X 1`". | Reading one of these with `propGetInt` is undefined behaviour that often "works" until a host validates the type. This is the single most common wrong-type bug in the GPU path. |
| C2 | Are the per-render flags (`...CudaEnabled`, `...MetalEnabled`, `...OpenCLEnabled`) read with **`propGetInt`**? | `ofxGPURender.h` line 565 ("Type - `int X 1`", CUDA) and line 645 (Metal, same). | Six strings, three ints. A single helper that guesses the type from the name is the bug. |
| C3 | Does your OpenGL capability handle the third value, `"needed"`? | `ofxGPURender.h` doc block of `kOfxImageEffectPropOpenGLRenderSupported`: "Type - `C string X 1`", valid values `"false"`, `"true"`, `"needed"`. | `"false"`/`"true"` are the easy two. `"needed"` means the host *requires* OpenGL for this render — treat it as "must", not "may". |
| C4 | Do you treat an unreadable or missing capability property as "false"? | `ofxGPURender.h` lines 547-553: "Default - `"false"` for a plug-in". | A property that cannot be fetched is not permission. Fail toward the CPU path. |

### D. Hosts and packaging

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| D1 | Do you advertise Metal (or OpenCL) only when the **host** advertises it — not when the platform could support it? | `ofxGPURender.h` lines 628-634: the property lives on "plug-in descriptor (read/write), host descriptor (read only)", and the host's value is what you must agree with. | Answer with a sentence: "we set Metal true if and only if `<host property> == "true"`". A platform macro (`#ifdef __APPLE__`) is not an answer: the crash that motivated this item comes from a host that never tested the path. |
| D2 | Does the binary export exactly the two entry points the loader calls? | `ofxCore.h` line 558 (`OfxGetPlugin`) and line 566 (`OfxGetNumberOfPlugins`). `OfxSetHost` is declared at `:577` but the **Support library does not implement it**; the host hands itself over through `OfxPlugin::setHost` (`ofxCore.h:136`), which Support fills in at `ofxsImageEffect.cpp:3026`. | `nm -D --defined-only` must show exactly two dynamic symbols, both `T`, or three when the plug-in also defines `OfxSetHost` - that export is optional, not forbidden, and a gate that rejects it rejects a more compliant binary (`cmake-and-linking.md` §3.6). The templates here accept two, or three when the third is `OfxSetHost`, which is what `exports.map` and every `build.sh` check; none of them defines the optional third itself, which is this repository's policy. `-fvisibility=hidden` alone leaks five weak `std::` helpers (measured: 7 symbols), so pin the export list with a version script — `templates/minimal-ofx/exports.map`, proved by its `build.sh`. |
| D3 | Is the plug-in API string and version exactly what the host expects? | `ofxImageEffect.h` line 26: `kOfxImageEffectPluginApi` is `"OfxImageEffectPluginAPI"`. | The factory passes the string and a version; a typo yields a plug-in the host enumerates and then refuses to instantiate. |
| D4 | Does every error path fail loudly? | `ofxImageEffect.h` line 1610: on `kOfxStatErrMemory` the "plugin should abort whatever it was doing". | A swallowed error means the host composites a black or stale frame and calls it a render. Throw the suite status exception instead. |
| D5 | Do you match the pixel depth you were given instead of converting silently? | `ofxImageEffect.h` lines 896-901: the valid depths are Byte, Short, Half and Float, and "for a clip, this is the value set by the clip preferences action, not the raw 'actual' value". | If `render()` only handles Float, then the descriptor must only advertise Float. Anything else is a conversion you did not write. |

---

### E. Inference (only if the plug-in runs a model)

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| E1 | Is `intra_op_num_threads` set explicitly? | ONNX Runtime threading docs: the default is `0`, which means "one thread per physical core" **per session**, with affinity; an explicit value disables the affinity. Hosts call `render()` on several threads, so the default multiplies. | `grep -n "SetIntraOpNumThreads" src/` — it must be there with a deliberate number, and the comment must say which assumption it encodes. |
| E2 | If you use a GPU execution provider, is the launch on `kOfxImageEffectPropCudaStream`, with EP synchronisation disabled? | `ofxGPURender.h:608-610` ("SHOULD NOT wait … SHOULD NOT call `cudaDeviceSynchronize()` at any time") plus ORT's `user_compute_stream` / `disable_synchronize_execution_providers` options. | `grep -rn "user_compute_stream\|disable_synchronize" src/`. Either both are present, or the plug-in does not advertise a GPU path. |
| E3 | Do you advertise CUDA only when every op in the model runs on the GPU provider? | `ofxGPURender.h:547-553`: the capability is opt-in ("Default - `"false"` for a plug-in") and the host's descriptor is read-only. | Check the provider's supported-op list for the exact ops in your graph; a single CPU fallback op makes the "GPU" path slower than the CPU one, and the host cannot see that. |
| E4 | Is the tile halo at least the model's receptive-field radius? | Measured in `templates/onnx-inference-ofx`: `halo=0` differs from whole-frame inference by 0.263 on a single 3×3 convolution; `halo=1` is bit-identical. | Run `./test/run-tests.sh` in that template with your model and your tile size; the negative control tells you whether your halo is doing anything. |
| E5 | Are channel order, value range and colour space documented next to the model? | The model's training contract, not OFX: see `onnx-and-tensorrt.md` §2. The LTX plug-in converts through OCIO before inference for exactly this reason. | Put the three facts in the parameter hint or a README beside the weights. A wrong range is a silent grade error, not a crash. |

---

### F. Stages that produce labels, masks or mattes

| # | Question | Settled by | How to confirm |
|---|---|---|---|
| F1 | Does a check assert the **partition** the stage produces - which label each pixel got, which pixels are inside the mask - and not only that the picture looks right? | Two merge defects shipped past the existing checks: a one-step relabel that ignored a two-hop chain, and statistics that stayed at their pre-pass values. Both survived 71 contract checks and five scenario bars, because a colour bar grades the picture and a mislabelled merge still looks like a picture (`testing-layers.md` §11). | Feed an image whose correct labels you can write down by hand, then compare the labels: one check per class, plus one pixel on a boundary between two classes. A stage that produces only a picture needs no such check. |

---

## 4. The five failures this checklist exists to prevent

Each of these has been observed in a real open-source OFX plug-in, and each one
is cheap to check and expensive to debug in a host.

| Failure | Why it survives review | Checklist item |
|---|---|---|
| Per-render `cudaMalloc` + copy, then a sync before `cudaFree` | The plug-in still produces correct pixels; only the pipeline timing suffers, and nothing in the host reports it. | A1, A2 |
| `((y * width) + x) * 4` instead of row-bytes arithmetic | Works on every packed image, shears on the first padded or bottom-up one — often only in a specific host. | B1, B2 |
| Capability property read with `propGetInt` | The first host accepts it; the next one validates types and the plug-in vanishes. | C1, C2 |
| Metal advertised from `#ifdef __APPLE__` | Crashes in the hosts that never implemented the path; fine in the one the author used. | D1 |
| Synchronising the host's stream | Correct output, no error, but every downstream node waits for this one. | A2, A3 |

## 5. Reviewer's sign-off

Copy this into the pull request. "N/A" needs the reason next to it.

```text
[ ] ./test/run-tests.sh                          pass / fail
[ ] SANITIZE=address,undefined ./test/run-tests.sh   pass / fail
[ ] SANITIZE=thread ./test/run-tests.sh           pass / fail / no concurrent path
[ ] contract_test --concurrency-param <name>     pass / fail / declared Unsafe
[ ] RUN_VALGRIND=1 ./test/run-tests.sh            pass / fail
[ ] ./test/run-analysis.sh                        pass / fail
[ ] A1-A7 render path                             answered in this PR
[ ] B1-B6 image addressing                        answered in this PR
[ ] C1-C4 capability negotiation                  answered in this PR
[ ] D1-D5 hosts and packaging                     answered in this PR
[ ] Not verified: <device execution / host render / timing> - stated in the PR
```

## 6. Checklists

**Before the first build**

- [ ] Identifier is reverse-DNS and unique.
- [ ] Bundle folder name == binary stem == `<Name>.ofx`.
- [ ] Source and output clips defined with explicit supported components.
- [ ] `addSupportedBitDepth` matches what `render()` accepts.
- [ ] CUDA flags guarded by `#ifdef OFXPLUGIN_WITH_CUDA`.
- [ ] `Kernel.cuh` compiles without CUDA headers.
- [ ] CPU fallback implemented and reachable, or
      `kOfxImageEffectPropCPURenderSupported` set `"false"` on purpose.
- [ ] The template was emitted by `python3 tools/new-template.py --spec <file>`
      and `--verify` passed: the CPU-only artifact's dynamic imports name no
      CUDA, OpenCL or Vulkan library, which is the artifact-level half of the
      CPU-only rule.
- [ ] Spatial/thumbnail/colour-management declarations from Phase 0 are written
      down ([`colour-and-alpha.md`](colour-and-alpha.md),
      [`roi-tiling-and-render-hints.md`](roi-tiling-and-render-hints.md)).
- [ ] Global accesses go through the host pitch, and the hot path uses one vector
      load/store per pixel where the pointers allow it (`./test/run-tests.sh`
      asserts this in PTX).

**Before calling it done**

- [ ] Compiles clean on the intended toolchain(s); warnings read, not ignored.
- [ ] Linux: `nm -D --defined-only | grep ' T '` shows only the two entry points;
      weak `W` helpers are gone too if the version script is used
      (`templates/minimal-ofx/exports.map`).
- [ ] Linux: `readelf --version-info <Name>.ofx` - and the same for every `.so`
      the bundle ships - names no `GLIBC_` version above the target's. The floor
      is 2.17 (CentOS 7, the vfx-2021/2022 baseline the SDK is built against); a
      newer container links `memcpy@GLIBC_2.14` without noticing and then fails
      at load time on an older host with `GLIBC_2.28 not found`, before any OFX
      code runs ([`cmake-and-linking.md`](cmake-and-linking.md) §5).
      `tools/check-glibc.sh --max 2.17 <bundle>` is that check as a command: it
      reads the version table of the `.ofx` and of every `.so` the bundle ships,
      prints the highest `GLIBC_` version per object, and exits non-zero when one
      of them is above the bound. An object it cannot read is an error as well,
      because a member nobody inspected is not a pass. `--selftest` drives the
      same comparison with a canned `readelf` and fails on a bound that is one
      step too low, so the checker itself can be seen failing. It has now run on
      real artefacts: on 2026-11-26 the three bundles built in this repository's
      Linux container were checked against 2.17 — `ReferenceGain` and
      `MinimalCudaGain` sit at `GLIBC_2.14`, while `OnnxInference` needs
      `GLIBC_2.32` and the ONNX Runtime it bundles needs `GLIBC_2.28`, so that
      template cannot load on a glibc-2.17 host at all
      ([`check-glibc.log`](../evidence/2026-11-26-linux/check-glibc.log)).
      `./run-tests.sh` now runs it over every bundle it built, with a bound per
      template (2.17, 2.17 and 2.32 — [`cmake-and-linking.md`](cmake-and-linking.md)
      §5), so a bundle that needs a newer glibc fails the run instead of waiting
      for a reviewer; one container still says nothing about an older host it
      was not run on.
- [ ] Windows: `dumpbin /exports <Name>.ofx` shows the same two names and nothing
      else; `cuobjdump -lelf` lists the cubins when CUDA is on. Both are checked
      by `testkit/check-ofx-artifact.bat` with `--strict`, which finds
      `dumpbin`/`cuobjdump` through `vswhere` and the CUDA roots and fails when
      it cannot.
- [ ] `dlopen`/`LoadLibraryEx` succeeds and the plugin enumerates (id, version,
      mainEntry).
- [ ] `testkit\verify-bundle.bat <build> --plugin-id <id>` — the bundle layout,
      the official OpenFX host (`HostSupport` + `cacheDemo`: load, describe,
      contexts) and a headless `NatronRenderer` render of one 256×256 frame whose
      pixels are checked in linear space. `--tier1-only` is the CI form without
      Natron. This is a host *process*, not a GUI session: see
      [`verification-status.md`](verification-status.md) for what it still leaves
      unproven.
- [ ] Rendered in at least one real host, in both GPU and CPU modes.
- [ ] Identity path verified (no render when params are neutral).
- [ ] Non-square PAR and odd resolutions tested.
- [ ] `isEnabledCudaRender` false path tested (force OpenCL/CPU).
- [ ] No `cudaDeviceSynchronize` anywhere: `grep -rn cudaDeviceSynchronize src/`. The
      supported form is a stream sync (`cudaStreamSynchronize` on the stream you
      used, or nothing when the host supplied one); a device sync is a SHOULD NOT
      with no case in this template.
- [ ] Every error path logs and throws.
- [ ] A slow render (one that can hold a frame for a second or more) opens one
      progress bar, updates it on real work ending at 1.0, closes it on every
      exit, stops on Cancel and `abort()` with no message or cached failure, and
      has a fake-host check ([`progress-and-abort.md`](progress-and-abort.md)).
- [ ] `./test/run-tests.sh` passes: predicate, kernel equivalence, CPU loop,
      concurrency, PTX counts, bundle hygiene.
- [ ] Windows: `test\run-tests.bat` — the artifact check, `test/gpu-kernel-test.cu`
      on the target GPU (28 cases, the only check that executes real SASS) and
      the contract harness through `LoadLibraryExW`; the Linux equivalents come
      from `./test/run-tests.sh`, and neither replaces a host render.
- [ ] Clean under `SANITIZE=address,undefined`, `SANITIZE=thread` and
      `RUN_VALGRIND=1`; `./test/run-analysis.sh` reports nothing.
- [ ] Signed, or the absence written down. macOS: `codesign` the bundle with the
      hardened runtime, notarise it and `xcrun stapler staple` the ticket - an
      unsigned, quarantined `.ofx.bundle` is refused on first load, and
      `openfx-misc` tells users to run `xattr -dr com.apple.quarantine`. Windows:
      `signtool sign /fd sha256 /tr <timestamp-url> /td sha256`, and every DLL
      the bundle ships, because a host that enforces signed plug-ins checks what
      it loads **(I)**. The OFX spec says nothing about either; the operating
      system does ([`packaging-standards.md`](packaging-standards.md) §1).
      Nothing in this repository is signed or notarised - no certificate exists
      here - so this box stays open until it is done on the release machine.
- [ ] Every `kOfx*` property is read with its declared type, and every pre-ship
      question in this file has an answer.
- [ ] Verification status written down honestly ([`verification-status.md`](verification-status.md)).

---

## 7. Checklist for a new GPU effect

1. Maths in one place, or a test that proves two copies agree.
2. One launch per render; no per-frame allocation; no sync when a stream exists.
3. Pitch in bytes, `int64_t`, signed, window origin applied by hand.
4. `float4` (or `uint4`) accesses where the format allows; `__launch_bounds__` set.
5. Both `CXX_VISIBILITY_PRESET` and `CUDA_VISIBILITY_PRESET` hidden; 2 exports.
6. Artifact verified by `nm`/`readelf`/`cuobjdump`, not by trust.
7. Tested at 1919×1081, 1×1, identity, and against the CPU path.
8. Read back with `compute-sanitizer` on a small frame.
9. `.ofx` installed with the host closed; plugin cache cleared after a crash.

## 8. Checklist for a new ONNX Runtime version

A runtime bump touches code you cannot see from the changelog: an entry point
that is declared but not in the header you downloaded, a provider that is built
as a plugin in one package and as a built-in in the next, a cuDNN that splits
into ten files. In that order, and every step is cheap:

1. **Extract beside the old version**, never on top of it
   (`.validation/ort-gpu-1.32.0`, not `ort-gpu`). The old root is the control
   group, and a sibling name is what the stale-cache check in the template's
   `CMakeLists.txt` is written for - `ort` and `ort-gpu` are the pair that once
   kept a previous runtime's header path and reported success.
2. **`python3 tools/check-runtime.py <root>`** - read the API version, the entry
   points this repository uses that the header is missing, and whether the CUDA
   provider exports `CreateEpFactories`. `--require-api N
   --require-plugin-provider` turns those into a gate with an exit code, and
   `--require-cuda-major N` adds the one fact a host reports as `Error 1114`: the
   CUDA major the provider's imports name (Resolve 21.2 ships 12, so a 1.32.0
   provider is refused and a 1.20.1 provider is not).
3. **Build the CPU configuration first** (`build.sh` / `build.bat` without
   `CPU_ONLY`), then the CUDA one. A header change fails at compile time, which
   is a message; it fails at run time as a wrong number, which is an
   investigation.
4. **Run the suite against the GPU root** and read the `provider` label: it must
   say `CUDA (device 0, …, bundled CUDA, tf32 off, …)`. Any `CPU (…)` on a root
   that ships a provider is a failed run for both suites since 2026-11-25.
5. **Compare arithmetic, not just exit codes**: the TF32 pair in
   `onnx-and-tensorrt.md` §5 is `4.5e-4` with the default and `5.4e-7`
   with `use_tf32=0`. A new version that moves the second figure by orders is a
   precision change, not noise.
6. **Record it**: a row in §7's matrix, a log under `evidence/<date>-<platform>/`,
   and keep the previous row. The rows are what tell the next reader which code
   path still has a runtime to serve.
7. **Do not delete the old root's documentation.** A path retired yesterday is
   the explanation for code that still guards it.
