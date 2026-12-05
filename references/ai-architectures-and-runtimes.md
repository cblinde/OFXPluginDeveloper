# AI architectures, language runtimes and when CUDA pays

What shipped plug-ins do, the four architectures, per-language embedding hazards, and the decision procedure for CUDA.

<!-- AI_MODEL_INTEGRATION.md lines 25-159 -->
<!-- AI_MODEL_INTEGRATION.md lines 329-400 -->
<!-- AI_MODEL_INTEGRATION.md lines 854-869 -->
<!-- PATTERN_INDEX.md lines 145-187 -->
<!-- AI_MODEL_INTEGRATION.md lines 1-24 -->
## AI model integration for OpenFX plug-ins

How to put a neural network inside an OFX plug-in without turning the host into
a crash reporter. Every claim is graded, every architectural recommendation is
traceable to a project that shipped it, and the parts that could not be verified
here say so.

**Evidence grades**, used throughout:

| Grade | Meaning |
|---|---|
| **A** | Read from primary source: a header, a specification page, or measured by the test suite in this repository. |
| **B** | Read from a project's own documentation or source, not independently executed here. |
| **C** | Reported second-hand (README claim, forum post, issue thread). Treat as a lead. |

No CUDA execution provider has ever been created here, so nothing below is a
model performance measurement. Where a number appears it is a size, an exact CPU
result from `templates/onnx-inference-ofx/test`, a **B**-graded figure from a
project that shipped it, or explicitly labelled as unmeasured. The CUDA *kernel*
throughput measured on 2026-11-24 is a different thing entirely — see
[`../README.md`](../README.md) §"What has actually been verified".

---

## 1. What shipped plug-ins actually do

Ten repositories were read for this document: eight OFX plug-ins, one Nuke NDK
node and one set of libtorch examples. They converge on the object model and
disagree on everything else, which is itself the finding.

| Project | Task | Runtime | Language | How the model is fed |
|---|---|---|---|---|
| [`CorridorKey-Runtime`](https://github.com/alexandremendoncaalvaro/CorridorKey-Runtime) | keying / matting | ONNX Runtime + TensorRT RTX EP (Windows), ORT CUDA EP (Linux, experimental), MLX (macOS), TorchScript (one model) | C++20 | thin IPC client + separate runtime server process, shared memory, sessions pooled by a broker (**B**) |
| [`corridorkey_ofx`](https://github.com/gitcapoom/corridorkey_ofx) | keying / matting | PyTorch (`torch.compile`, Triton) | C++ OFX + Python backend | named pipe for control, shared-memory float32 RGBA frames, 16-byte header (**B**) |
| [`Flame_LTXAlphaGen_OFX`](https://github.com/allklier/Flame_LTXAlphaGen_OFX) (forks: `flamelogik`, `tbdpost`) | matting (video diffusion) | PyTorch 2.x, CUDA / MPS | C++ OFX + Python worker | **staged job + disk cache**: the host looks up mattes and never waits on the model; temporal chunks (**B**) |
| [`MoGe-nuke`](https://github.com/sumitchatterjee13/MoGe-nuke) | depth / normals | PyTorch + Triton daemon | raw OFX C API + Python daemon | localhost TCP, synchronous per frame (**B**) |
| [`DaVinci-Resolve-DLSS5`](https://github.com/SAOG0721/DaVinci-Resolve-DLSS5) | neural denoise | NVIDIA NGX (DLSS-NR) | C++ | in-process, D3D12 textures, in-tree C++ (**B**) |
| [`Hush-OpenNR`](https://github.com/amateurmenace/Hush-OpenNR) | denoise | none (classical NLM) | C++ | the useful counter-example: no network at all (**B**) |
| [`rvmofx`](https://github.com/smunaut/rvmofx) | background removal (RVM) | TorchScript via libtorch, in-process | C++ | models ship in `Contents/Resources/`; proved in Resolve 18.1, but only with the **non-cxx11** libtorch build (**B**) |
| [`mattclifford1/OFX-plugins`](https://github.com/mattclifford1/OFX-plugins) | libtorch examples (CPU/CUDA) | libtorch, in-process | C++ | the smallest libtorch starting point — and the README records that Resolve cannot load libtorch's CUDA dependencies (**B**) |
| [`houdini-ofx-plugins`](https://github.com/zhangxiao6776/houdini-ofx-plugins) | depth and 7 creative effects | ORT C++ in-process (session caching) + Python subprocess + `Auto` fallback; CoreML on Apple Silicon | C++ / Python | a real two-backend design with C++/Python cross-verification tests (**B**) |
| [`Nuke-ONNX`](https://github.com/aaronsmithtv/Nuke-ONNX) | ONNX inference for Nuke | ORT in-process, up to 10 inputs | C++ | **NDK, not OFX**; useful only as a contrast in scope (**B**) |

What to take from them:

- **The split is decided by the runtime, not by OFX.** Of the eight OFX plug-ins,
  four run the model out of process, and every one of those needs Python/PyTorch
  (`CorridorKey-Runtime`, `corridorkey_ofx`, LTX, `MoGe-nuke`). The four that keep
  it in the binary all use a C/C++ runtime: NGX (`DaVinci-Resolve-DLSS5`),
  libtorch twice (`rvmofx`, the `mattclifford1` examples) and ONNX Runtime
  (`houdini-ofx-plugins`). The rule is **Python → sidecar, C runtime →
  in-process** (**B**).
- **libtorch is the awkward middle.** It works in-process — `rvmofx` ships
  TorchScript models in `Contents/Resources/` and ran in Resolve 18.1 — but it
  demands the non-cxx11 ABI build, and the `mattclifford1` README records that
  Resolve cannot load libtorch's CUDA dependencies at all (**B**). If you need
  CUDA torch, that is an argument for the sidecar, not for more `rpath` flags.
- **In-process is viable when the runtime is C.** `DaVinci-Resolve-DLSS5` uses a
  vendor runtime (NGX) rather than a Python stack, and `houdini-ofx-plugins` runs
  ONNX Runtime with a session cache (**B**).
- **Nobody tiles by accident.** `CorridorKey-Runtime` exposes a model-resolution
  ladder chosen from the input's larger dimension (≤1000→512, ≤2000→1024,
  ≤3000→1536, >3000→2048) plus an explicit "Enable Tiling" toggle with a tile
  overlap control (**B**). `Flame_LTXAlphaGen_OFX` crops an ROI around the input
  alpha with ≥64 px margin and rounds the sides to multiples of 32 (**B**).
- **Temporal models need a different unit of work.** The LTX plug-in processes
  145/73/33-frame chunks (`8n+1`), overlapping 24/16/12 frames, and merges with a
  dissolve or an optical-flow warp (**B**). A per-frame `render()` contract does
  not fit a model with a time axis; the plug-in has to invent the chunking and
  the blending.
- **Colour space is part of the interface.** The same project converts model
  input to display-referred Rec.1886 through OCIO and leaves the host's pixels
  untouched (**B**). A model trained on sRGB output applied to scene-linear
  values is a silently wrong grade, not a crash.
- **A network is not always the answer.** `Hush-OpenNR` is a competitive,
  MIT-licensed, GPU OFX denoiser built from measured noise analysis and
  non-local means (**B**). If the operation is local and analytic, a kernel is
  cheaper to ship, faster to start, and has no weights to version.

Two negatives worth recording, because they are commonly assumed to exist: no
open-source OFX **upscaler** and no open-source OFX **learned optical flow** were
found; the AI upscalers in the wild are TouchDesigner, C# or ComfyUI nodes, and
`NNFlowVector` is commercial. `Nuke-ONNX` exists but is a Nuke NDK op, not OFX,
and its `use_gpu` knob is disabled (**B**).

### What their own documentation says to avoid

1. **A synchronous daemon blocks the host.** `MoGe-nuke` does per-frame TCP and
   the LTX plug-in explicitly does not ("Flame never waits on the model"); the
   fix is a job with progress, cancel and a cache, not a faster socket.
2. **Do not rely on `PATH` for a runtime.** The `mattclifford1` examples require
   libtorch on `PATH`; users report that as "the plug-in disappeared". Bundle it
   beside the `.ofx` with `$ORIGIN` instead.
3. **libtorch + CUDA in-process is a known dead end in Resolve.** Same README.
4. **ONNX Runtime's CoreML EP fragments the graph.** `houdini-ofx-plugins`
   reports partition fragmentation and uses native CoreML on Apple Silicon
   instead. One execution provider is not a portability strategy.
5. **Licences travel with code.** `rvmofx` is GPL-3.0 and CorridorKey's weights
   are non-commercial; read those repositories for patterns, do not paste from
   them into a distributed plug-in.
6. **Forks drift.** The LTX plug-in exists in at least three repositories; pin a
   commit and identify upstream before learning from one.

---

## 2. The four architectures, and when each is right

| Shape | Latency | Crash isolation | Packaging | Best when |
|---|---|---|---|---|
| **In-process C/C++ runtime** (ONNX Runtime, TensorRT, libtorch, OpenVINO, NGX) | lowest: no IPC, device pointers can be shared | none: a bad model takes the host down | one `.ofx` + one runtime `.so` (~34 MB for ORT CPU, see §5) | the model is ONNX/plan/TensorRT and the runtime ships as C |
| **Sidecar process** (separate binary, shared memory or socket) | one IPC hop per frame; predictable | full: worker dies, host survives | two binaries, a protocol, and a supervisor | Python/PyTorch stack, heavy deps, or a model you do not trust |
| **Embedded language runtime** (CPython, .NET, V8, Julia) | depends on the language's call overhead and thread rules | none | you ship a runtime inside a plugin | almost never; see §3 |
| **Host-native API** (CoreML, Metal/MPS, NGX) | lowest on its platform | none | platform-specific | you are already platform-specific and the host supports it |

The decision rule that survives contact with the projects above:

1. If the model is ONNX and the ops are supported by a C runtime you can ship,
   **go in-process**. You keep zero-copy on device pointers, which is the only
   way the GPU path pays for itself (§4).
2. If the model needs PyTorch code, custom ops, or a Python-only preprocessing
   stack, **go sidecar** and design the frame transport first (shared memory,
   fixed header, explicit width/height/format).
3. If you think you need to embed CPython *inside* the `.ofx`, read §3 first.
   Every project that started there either moved the interpreter to a worker or
   wrapped it in a supervisor.

### Three runtimes that stay out, and why

**Three runtimes that are not a fifth row.** ExecuTorch, LiteRT and GGUF are what
comes up whenever "ONNX Runtime is heavy" comes up, and none of them changes the
table above. Each of them is real, well funded and frequently in the news, and
each one gets proposed as a template here, so the answer belongs in one place
instead of being re-derived every few months. All three are **[B]**: the facts
come from their own documentation, not from a run in this repository.

ExecuTorch is PyTorch's ahead-of-time format: a `.pte` file, a runtime measured
in kilobytes, a dozen backends (**[B]**, PyTorch's own ExecuTorch
[documentation](https://docs.pytorch.org/executorch/stable/runtime-overview.html)).
It is not a candidate here for the reason libtorch is not - the models this
repository ships arrive as ONNX, and the ones that do not arrive as PyTorch, which
the sidecar row already covers. The files are produced by `to_executorch()`, one
per target that needs hardware specialisation, and the backends are picked for
phones, wearables and microcontrollers - XNNPACK for Arm and x86 CPU, Core ML for
iOS, Vulkan for Android GPUs, Qualcomm for its NPUs
([getting started](https://docs.pytorch.org/executorch/main/getting-started.html)).
The trade against ONNX Runtime is a second export pipeline and a per-device
artifact in exchange for a smaller binary on hardware this repository does not
target; for an image effect the runtime is not the bottleneck, the conversion step
is pure cost.

LiteRT is TensorFlow Lite's successor and mobile-first (**[B]**, Google's LiteRT
[documentation](https://ai.google.dev/edge/litert/overview)); a desktop host
handing over a 1080p float frame gets nothing from its delegate model that an
in-process runtime does not already do. The "mobile-first" half of that label is
the part that no longer holds in 2026: ML Drift covers OpenCL, OpenGL, Metal and
WebGPU across Android, iOS, macOS, Windows, Linux and the web
([GPU announcement](https://developers.googleblog.com/litert-the-universal-framework-for-on-device-ai)),
so the honest objection is not "mobile only". It is that adopting it means a
conversion step from PyTorch/TensorFlow into a second format (`.tflite` in, the
CompiledModel API out) and a second runtime next to the one that already loads
this repository's models on three hosts, for a graph that ONNX expresses today;
its optimisation work is aimed at generative models and NPUs, which is not this
workload.

GGUF is the container the local inference tools converged on, and llama.cpp
runs it on CPU, Metal, CUDA and Vulkan (**[B]**, the
[llama.cpp repository](https://github.com/ggerganov/llama.cpp)) - excellent at
generating tokens, irrelevant to a filter whose whole job is one pass over a
frame. The file is not a runtime at all: tensors plus a standard metadata block,
optimised for fast loading of quantised weights and used by GGML and llama.cpp
([format](https://github.com/ggerganov/ggml/blob/master/docs/gguf.md),
[Hugging Face's description](https://huggingface.co/docs/hub/en/gguf)). The
executor behind it is an LLM inference engine, and the quantisation it exists for
is exactly what the golden comparisons in
[`onnx-and-tensorrt.md`](onnx-and-tensorrt.md) rule out.

The point of writing it down is that the decision is about the *shape of the
work*, not about the runtime's quality: a per-frame 1080p filter is one forward
pass with a frame-shaped tensor, and each of these three is optimised for
something else.

### A Vulkan execution provider for ONNX Runtime: possible, not adopted

ONNX Runtime ships no Vulkan EP, and for a while the only official
GPU-without-CUDA route from ONNX was the WebGPU plugin EP - now measured on
this host, in the subsection after this one. There is also a third-party one,
and it is worth knowing what it is rather than dismissing it: [`onnx-vulkan-rs`](https://github.com/automataIA/onnx-vulkan-rs) implements
the **Plugin EP API** (ORT >= 1.23; the project pins and tests **1.29.0**) as a
Rust `cdylib` (`onnxruntime_ep_vulkan`), budgets its kernels as WGSL compiled to
SPIR-V at run time through naga, and ships a standalone engine with its own
`.onnx` parser as well (**[B]**, the repository README and the crate page for
`onnx-vulkan` 0.0.1, both read 2026-11-27).

What it claims, and what that is worth here:

- **All or nothing at load time.** `Session::load` refuses any graph it cannot
  run end to end, naming every unsupported node; there is no per-node CPU
  fallback (**[B]**). That contract is the opposite of this repository's
  templates, which fall back and *say so* in the provider label - and it is the
  more honest of the two when a silently half-CPU graph would turn a coverage
  gap into a performance mystery.
- **Linux, NVIDIA/AMD.** The repository states Linux and NVIDIA/AMD GPUs;
  AMD validation is listed as parked for want of hardware, fp16 as parked, and
  no Windows build is claimed anywhere (**[B]**). This repository's host work is
  Windows-first (`host-resolve.md`), so today it is not a drop-in there.
- **Toolchain.** Rust >= 1.85, clang for bindgen, a Vulkan 1.2+ loader at run
  time, and WGSL-to-SPIR-V at first use (**[B]**). That is a second compiler in
  the build of a C++ `.ofx` and a runtime shader compiler in the bundle - the
  one thing the Vulkan template deliberately avoids by embedding SPIR-V
  (`vulkan-compute.md` §6).
- **Maturity.** One published crate version (0.0.1, ~29 downloads), one
  organisation, 45 commits, Apache-2.0/MIT (**[B]**, crates.io). The engine is
  real and tested against twelve models, but it is a single-maintainer project
  four months old.

What would turn it from a candidate into a measurement, in order: a Windows
`onnxruntime_ep_vulkan.dll` built and loaded by an ORT >= 1.23 runtime next to a
plugin-only bundle (the provider-only recipe already exists for CUDA,
`packaging-and-install.md` §2), one model from this repository's matrix run at
1080p tiles against the CPU EP with the same golden comparison
(`onnx-and-tensorrt.md` §4), and a host render through `tests/resolve/poc.py`.
Until those exist, the shipped path stays the CUDA EP with the CPU fallback, and
this stays a row in the backlog rather than a promise. What it does change is the
shape of the claim: "no Vulkan path to a model on this machine" was true of
official providers, not of the ecosystem.

### The WebGPU plugin EP, measured on this host

The row said no machine here could run it. What it needed was not a second
vendor's GPU but a runtime above the plugin's floor and the DLLs a wheel already
ships: `onnxruntime-ep-webgpu` 0.6.0 on PyPI
(`onnxruntime_ep_webgpu-0.6.0-py3-none-win_amd64.whl`, 18 122 790 bytes,
sha256 `00853e24...`) carries `onnxruntime_providers_webgpu.dll`, its own
`dxcompiler.dll` and the preview D3D12 Agility SDK under `D3D12/`
(**[V]**, [`../evidence/2026-12-05-windows/webgpu-ep/machine.txt`](../evidence/2026-12-05-windows/webgpu-ep/machine.txt)).
Registered into the 1.32.0 tree the repository already carries
(`RegisterExecutionProviderLibrary`), it lists five devices - the CPU and four
WebGPU NVIDIA adapters - and the repository's `test_conv.onnx` ran at 64x64
through its **Vulkan** backend on the RTX 3060 with 12 288 output values
(**[V]**, `verification-status.md` section 9).

The three facts that decide whether it runs anywhere:

| Fact | What the run showed | Why it matters |
| --- | --- | --- |
| The version floor is the runtime's, not the plugin's | the repository's `.venv` (1.23.2) refuses it: `ORT runtime version "1.23.2" is below the minimum required version "1.24.4"`; the 1.32.0 tree accepts it | PyPI's newest `onnxruntime` is 1.23.2 and `ort-nightly` publishes no Windows wheel, so a Python host needs a runtime from outside PyPI; a native host needs only the 1.22 registration API |
| Dawn's D3D12 path needs a compiler newer than the package's | with `dawnBackendType=D3D12`, `CreateSession` fails with `DXC compile failed with error: E_INVALIDARG` after `Info: [AgilitySDK] active: SDK version = 721`; the compiler the package ships, driven by the DXC v1.8.2502 release's `dxc.exe`, compiles `cs_6_6`/`cs_6_8` and rejects `cs_6_9`/`cs_6_10` | the preview SDK the Windows package bundles advertises a profile its own shader compiler cannot emit; the failure is in the pipeline compile, before any node runs |
| The Vulkan backend needs the system loader loaded first | without it: `Couldn't load Vulkan: DynamicLib.Open: vulkan-1.dll Windows Error: 87`, then `No supported adapters`; with `LoadLibraryW` of `C:\\Windows\\System32\\vulkan-1.dll` before registration: 14 steps and a run | Windows is not a D3D12-only WebGPU host: Dawn's Vulkan backend runs on the NVIDIA driver's ICD, which is the path this machine can measure today |

What it does not prove: the run is a throwaway probe, not a host render, and no
plug-in ships the provider yet; all four WebGPU devices are the NVIDIA adapter,
so another vendor's device and the vendor-specific paths the row names are still
unmeasured; the parity is one 64x64 frame with no golden against the CPU path,
so correctness is "ran", not "matches"; and nothing here is timed, so the WebGPU
EP is an available path, not a faster one.

### Compiling the model ahead of time: measured, not adopted

The alternative to shipping a runtime is compiling the graph before it ships: one
artifact per target, no provider fallback to hide behind. `tools/aot-compile-model.sh`
runs that whole chain on the committed model; the load half runs where a Vulkan
device exists, and one does on Windows
(`../evidence/2026-11-26-linux/aot-spike.log` for the compile half, IREE 2026.4;
`../evidence/2026-12-05-windows/aot-iree/aot-runtime.log` for the load half, IREE
3.14.0 wheels):

| Step | Result |
| --- | --- |
| `iree-import-onnx` (ONNX → MLIR/StableHLO) | 1808 bytes of MLIR on Linux, 1827 on Windows, under a second |
| `iree-compile` for `llvm-cpu`, `--iree-llvmcpu-target-cpu=generic` | **13.8 KB** `.vmfb` on Linux, 13358 bytes on Windows, under a second |
| `iree-compile` for `vulkan` | **15.1 KB** `.vmfb` (15931 bytes on Windows), one module carrying SPIR-V |
| `iree-run-module` on the committed input, compared with the golden | max difference **5.96e-08** on `local-task`, i.e. float32 rounding rather than a different computation |
| the Vulkan artifact on a device | max difference **5.96e-08** on the RTX 3060 (driver 621.40), which IREE's Vulkan driver enumerated with no Vulkan SDK installed - the load half ran; a plug-in's C++ API did not |

What that buys and costs, measured or known: the graph is expressible outside
ONNX (the import succeeded), the CPU artifact reproduces the reference to seven
digits, the Vulkan artifact reproduces it on a real NVIDIA device through the
official wheel's runtime, and the whole compile is a second of CI per target.
Against that: a per-target artifact, a compiler in the build, no provider to fall
back to when a layer is unsupported, and - the part not reached yet - the IREE
runtime C API linked into the `.ofx`: the wheel ships a Python extension only, so
loading from C++ needs headers and an import library it does not carry. Until that
is done, the shipped path stays ONNX Runtime, and this stays a measured option
rather than a promise. One thing that does not help: Mesa's software Vulkan driver.
IREE's Vulkan HAL creates an instance against lavapipe 24.0.5 - the loader finds
one physical device - and then enumerates none (`--dump_devices=vulkan` prints an
empty list), so the artifact still needs a real device; the RTX 3060 enumerated
by the Windows wheel is one, which is how the Vulkan row above ran. Both were
measured, not assumed.

---

## 3. Language runtimes inside a plugin: what actually breaks

The OFX constraint comes first: hosts call actions on a main thread and on
render threads, and an instance must handle simultaneous main-thread and
render-thread actions; you declare your guarantee with
`kOfxImageEffectPluginRenderThreadSafety` (`Unsafe` / `InstanceSafe` /
`FullySafe`) — `ofxThreadSafety.html` and `ofxRendering.html` (**A**). Any runtime
with thread affinity must either own a thread and be marshalled to, or force you
to downgrade that guarantee.

| Language | The documented fact that decides it | What breaks in a host | Recommended shape |
|---|---|---|---|
| **Python** (CPython embedding) | `PyGILState_Ensure` "will likely crash the process" if used during interpreter finalisation, and the GIL-state APIs "are not compatible with sub-interpreters"; soft-deprecated in 3.15 in favour of `PyThreadState_Ensure` (**A**, Python C API docs + PEP 788) | a render thread that calls into Python during host shutdown; two interpreters in one process; `sys.path` that works in a terminal and not in Resolve | sidecar process, or one dedicated worker thread that owns the interpreter and receives jobs |
| **Rust** (`cdylib` + `extern "C"`) | since **1.81**, a panic in an `extern "C"` function **aborts** (RFC 2945); `#[no_mangle]` is `unsafe` because of symbol collisions (**A**, Rust Reference) | one `panic!` on a render thread kills the host with no message; two Rust plug-ins each carry their own std | plausible in-process choice: `catch_unwind` in every export, prefixed symbol names, `cdylib` |
| **C# / .NET** | NativeAOT exports only `[UnmanagedCallersOnly]` methods, blittable arguments only; an exception leaving one **fail-fasts** the process; `hostfxr` hosting supports framework-dependent deployments only (**A**, Microsoft docs + runtime issue) | a managed exception in a render callback terminates the host even with an outer `try` | NativeAOT in-process, exceptions converted to status codes at the boundary |
| **JavaScript** | V8 allows one thread per isolate and requires `v8::Locker` to switch; QuickJS: "Inside a given runtime, no multi-threading is supported" (**A**) | convenience APIs called from two render threads; V8 initialisation is process-global and cannot be safely repeated | QuickJS (+ one mutex) if you must; V8 only behind a single owning thread |
| **Julia** | the C API is "not fully thread-safe"; `jl_init()` once; API calls only from the thread that initialised Julia or Julia-started threads; `RTLD_GLOBAL` required (**A**, Julia embedding docs) | the first render on a host thread is undefined behaviour, and `RTLD_GLOBAL` exports a large symbol surface into the host | do not embed; use a process |
| **Swift / CoreML** | Swift's C++ interop header is "supported only by Clang"; CoreML needs the model compiled into an app resource and a host that is a normal macOS app (**A**) | Clang-only interop rules out MSVC toolchains; `.mlpackage` must ship in the bundle | macOS-only plug-in with an ObjC++ bridge and `@convention(c)` exports |

Licensing, which decides as often as engineering: CPython is PSF-2 (bundling
allowed), pybind11/nanobind BSD-3, V8 BSD-3, QuickJS MIT, .NET MIT on Linux but
the .NET Library License on Windows, Swift Apache-2 **with** Runtime Library
Exception, Julia MIT. A sidecar keeps all of this out of your `.ofx` entirely,
which is the strongest argument for the sidecar shape.

`nanobind` cannot embed at all ("Embedding … is unsupported", its porting guide);
`pybind11` can (`py::scoped_interpreter`, `PYBIND11_EMBEDDED_MODULE`) (**A**). If
you are embedding rather than binding, that decision is made for you.

---

## 4. When CUDA is necessary, helpful, or a waste of time

No GPU was available for this work, so this section contains **no measured
speedups** — only the decision procedure and the structural costs, each of which
is verifiable on your own hardware in about ten minutes.

**The order is fixed: CUDA first, CPU as the fallback.** A plug-in whose model
runs per frame is a plug-in whose speed the user feels, so the first path is the
CUDA execution provider and the CPU session is what keeps the frame coming when
the provider cannot load. What the costs below decide is *how much* that is
worth and what has to be true for it to pay — not whether to write the provider
path. A CPU default is a decision to justify (a tiny model, a proxy render, a
host with no device), not the neutral starting point.

### The three costs CUDA adds, independent of FLOPs

1. **A transfer, unless the host gives you device pointers.** CUDA render is
   voluntary per render: `kOfxImageEffectPropCudaEnabled` is `int × 1` and "the
   host MAY set this property" only when both sides advertise support
   (`ofxGPURender.h:559-575`) (**A**). If it is 0, the pixels are host memory and
   the CPU path is what you should run.
2. **A context switch per launch**, plus whatever your framework does at the end
   of a `Run()` — ORT synchronises the EP unless you disable it (§6).
3. **A device-side allocation, if you make one per frame.** `cudaMalloc`/`cudaFree`
   are "expensive operations" and the documented advice is to avoid "potentially
   costly synchronization of `cudaMalloc` and `cudaFree`" (CUDA Best Practices Guide
   §10.3, Programming Guide §6.3.2) (**A**).

### The decision procedure

1. **Is the host handing you device memory?** If no, stop: CUDA means a
   host→device copy per frame. That copy is proportional to frame bytes, and it
   is the same cost for a LUT and for a 200-layer network, so it cannot be
   amortised by a bigger model — only by already being on the device.
2. **What is the arithmetic intensity of the operation?** Elementwise work
   (gain, LUT, matrix, curves) reads and writes every pixel and does a handful of
   flops: it is bandwidth-bound, and the GPU's advantage over a vectorised CPU
   loop is a small constant, not an order of magnitude. Convolutions with many
   channels, attention, and iterative solvers are compute-bound and are where
   GPUs win by large factors.
3. **How big is the frame, and how many flops per frame?** Compute your model's
   FLOPs for the actual resolution (exporters report them; `onnx` can shape-count).
   If the per-frame work is comparable to the cost of moving the frame, CPU is
   the better engineering choice regardless of what the GPU could do.
4. **Measure both, on a frame, with a timer around the model only.** ONNX Runtime
   can profile (`SessionOptions::EnableProfiling`) and print per-node timings.
   Compare CPU vs GPU EP wall time for your real resolution, including the copy
   in and out. Anything else is folklore.

### Verdicts by workload

| Workload | Verdict |
|---|---|
| LUT / gain / colour matrix / curves | **CPU.** No model, no GPU. A kernel is a handful of flops per byte; the copy dominates. |
| Small CNN (a few layers, ≤ 64 channels) on 1080p | **CUDA first, then check the copy.** The provider is the first attempt; if moving the frame outweighs the maths on your resolution, the CPU session is the fallback — and you now have the number that says so. |
| Large CNN / transformer per frame | **CUDA**, and only with host device pointers + IO binding + no per-frame allocation. |
| Diffusion / video model | **GPU, and a sidecar**: the runtime is PyTorch, the VRAM is gigabytes, and blocking the host is unacceptable — this is what the LTX plug-in does (**B**). |
| Model with ops the GPU EP does not implement | **Neither wins**: expect silent CPU fallbacks and copies in both directions. Check the provider's supported-op list before shipping. |
| Resolve on macOS | **No CUDA at all.** Apple hosts expose Metal/OpenCL, not CUDA; the same project ships an MLX/Metal path instead (**B**). |
| Quick previews / proxies / thumbnails | **CUDA with a smaller model**, or the CPU session where session startup and the transfer dominate. Measure the pair once; do not assume the proxy case is the CPU case. |

The honest summary: **CUDA first, CPU as the fallback.** CUDA is *necessary*
when the model is compute-bound and the host already owns the pixels on the
device; it is *helpful* whenever the model runs per frame and the frame is large
(28× on a 4x model, 11× on a denoiser, measured elsewhere (**B**)); and it is
*not worth it* whenever you would have to copy the frame yourself, allocate per
render, or synchronise a stream the host gave you. Three of those four are
things a plug-in can arrange — that is the work, and it belongs on the first
path rather than on a second one.

---

## 5. What this document does not know

- **No GPU timings in this document.** The CPU figures above are exactness
  checks, not timings; the measured GPU figures are in `onnx-and-tensorrt.md`
  section 5. Any claim that a model "runs in real time" here would be
  invented.
- **One host has rendered a model, and only one.** Resolve Studio 21.2.0.5 loaded
  the inference template on its CPU path
  (`evidence/2026-11-24-windows/onnx-inference-suite.log`) and, from four-file
  provider-only bundles, on the CUDA path with `all nodes on CUDA` (2026-11-27,
  `verification-matrix.tsv` rows 15-17). Nuke and SCRATCH have rendered none, no
  host supplied a CUDA stream, and no second GPU has run it.
- **Provider support is a moving target.** Op coverage, CUDA/cuDNN pairing and
  concurrency guarantees differ per ORT release; the page to re-read before
  shipping is ORT's execution-provider matrix for your exact version.
- **The projects in §1 were read, not built.** Their claims are graded **B**;
  their architectures are the transferable part.
- **Embedding CPython inside a `.ofx` is described, not attempted.** The
  documented hazards (finalisation crash, sub-interpreter incompatibility) are
  the reason the recommendation is "worker process".

## 6. External AI / ONNX plug-ins: what exists, what to learn, what to avoid

All of these were read from their published documentation, not built here —
evidence grade **B**. Links go to the projects, not to mirrors.

| Repository | What it is | Runtime and shape | Licence | Learn | Avoid |
|---|---|---|---|---|---|
| [`CorridorKey-Runtime`](https://github.com/alexandremendoncaalvaro/CorridorKey-Runtime) | keying/matting for Resolve + Nuke | ORT TensorRT RTX EP (Windows), ORT CUDA EP (Linux, experimental), MLX (macOS), TorchScript for one model; **out-of-process runtime service** | check repo (model weights differ) | Session broker, resolution ladder, explicit tiling toggle, per-host branches that never regress each other | Assuming one EP covers all your users — its own spec lists four tracks |
| [`corridorkey_ofx`](https://github.com/gitcapoom/corridorkey_ofx) | same model, Resolve-only wrapper | PyTorch + `torch.compile`/Triton; Python backend, named pipe + `CreateFileMapping` shared memory | check repo | The minimal sidecar protocol: control on a pipe, pixels in shared memory | Windows-only IPC; a 4 GB-class dependency installed by an installer script |
| [`Flame_LTXAlphaGen_OFX`](https://github.com/allklier/Flame_LTXAlphaGen_OFX) (forks: `flamelogik`, `tbdpost`) | matting via LTX 2.5 | Python worker; **staged job + disk cache**, not per-frame | MPL-2.0 (fork) | "Flame never waits on the model": progress window, cancel, `MATTE MISSING` instead of a silent pass-through | Three diverging forks — pin a commit and identify upstream first |
| [`MoGe-nuke`](https://github.com/sumitchatterjee13/MoGe-nuke) | depth/normals in Nuke | Python daemon on localhost TCP, **synchronous per frame** | MIT | How to package a Triton-dependent model that cannot live in the host | The synchronous design: it is the reason the LTX plug-in moved to jobs |
| [`DaVinci-Resolve-DLSS5`](https://github.com/SAOG0721/DaVinci-Resolve-DLSS5) | neural denoise | NVIDIA NGX in-process, D3D12 textures | MIT (NGX binaries not included) | In-process vendor runtime done properly: format conversion, origin flip | Assuming NGX is redistributable — it is not |
| [`Hush-OpenNR`](https://github.com/amateurmenace/Hush-OpenNR) | denoise | none (classical NLM) | MIT | When not to use a network at all | — |
| [`rvmofx`](https://github.com/smunaut/rvmofx) | background removal (RVM) | **libtorch/TorchScript in-process**, models in `Contents/Resources/` | GPL-3.0 | Proof that in-process TorchScript *can* work in Resolve 18.1 | "use the non-cxx11 version" of libtorch; no install target (manual copy); GPL-3.0 is contagious for a distributed plug-in |
| [`mattclifford1/OFX-plugins`](https://github.com/mattclifford1/OFX-plugins) | libtorch examples (CPU/CUDA) | libtorch in-process | check repo | The cheapest possible libtorch starting point | Its own README records the dead end: "Resolve cannot load GPU library dependencies when running libtorch with CUDA"; libtorch must be on `PATH` |
| [`houdini-ofx-plugins`](https://github.com/zhangxiao6776/houdini-ofx-plugins) | 8 creative OFX plugs for Houdini Copernicus, incl. depth | **ORT C++ in-process with session caching**, Python subprocess backend, `Auto` fallback; CoreML on Apple Silicon | check repo | A real two-backend design; cross-verification tests between C++ and Python | ONNX Runtime's CoreML EP "partition fragmentation" — native CoreML wins on Apple |
| [`Nuke-ONNX`](https://github.com/aaronsmithtv/Nuke-ONNX) | ONNX inference for Nuke (**NDK, not OFX**) | ORT in-process, up to 10 inputs, output normalisation | MIT | What an ONNX node looks like when the host gives you a real SDK | Nothing transfers to OFX directly; it is a different API |

### What the ONNX projects' documentation says to avoid

1. **libtorch ABI mismatches are not optional detail.** `rvmofx` tells you to use
   the **non-cxx11** build "at least required for use with Davinci Resolve". If
   you ship libtorch, you are shipping a C++ ABI contract with the host.
2. **Do not rely on `PATH` for a runtime.** `mattclifford1/OFX-plugins` requires
   libtorch on `PATH`; that is the failure mode users report as "the plug-in
   disappeared". Bundle it next to the `.ofx` with `$ORIGIN` instead.
3. **libtorch + CUDA in-process is a known dead end in Resolve.** The same README
   states Resolve cannot load the GPU library dependencies. If you need CUDA
   torch, that is an argument for the sidecar shape, not for more rpath flags.
4. **ONNX Runtime's CoreML EP fragments the graph.** `houdini-ofx-plugins`
   reports partition fragmentation and uses native CoreML on Apple Silicon
   instead. One EP is not a portability strategy.
5. **A per-frame synchronous daemon blocks the host.** `MoGe-nuke` does it and
   the LTX plug-in explicitly does not ("Flame never waits on the model"); the
   fix is a job with progress and a cache, not a faster socket.
6. **Licences decide architecture.** `rvmofx` is GPL-3.0 and CorridorKey's weights
   are non-commercial; if you copy code from either into a distributed plug-in,
   the licence travels with it. Reading for patterns is fine; copying is not.
7. **Forks drift.** The LTX plug-in exists in at least three repositories. Pin a
   commit and name the upstream before you learn from one.

---
