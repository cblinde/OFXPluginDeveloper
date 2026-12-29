# Examples: one runnable plug-in per layer

The templates are the examples. Each one is a complete, buildable OpenFX
plug-in that isolates one layer of the problem, and each has its own tests.
Start with the CPU filter, then move to the template that matches the layer
your effect needs. The labels below follow the repository's provenance
vocabulary: **[V]** verified in this repository, **[I]** inferred but not
demonstrated, **[B]** external evidence, **[U]** not verified. For a
command-first index with evidence links, see [`gallery.md`](gallery.md).

| Example | Template | Layer it teaches | Build needs | What runs here |
| --- | --- | --- | --- | --- |
| 1. Reference gain (CPU filter) | `templates/minimal-ofx/` | OFX life cycle, bundle, export list | CMake + C++ compiler | build, artifact, fake-host contract **[V]** |
| 2. Solid gradient (generator) | `templates/minimal-generator-ofx/` | generator context, no source clip, row order | CMake + C++ compiler | build, contract, binary16 and mask runs **[V]** |
| 3. CUDA gain with CPU fallback | `templates/minimal-cuda-ofx/` | stream contract, pitch, device guard, fallback | CUDA Toolkit + device for the GPU path | device-free suite and GPU harness on one RTX 3060 **[V]** |
| 4. OpenCL gain | `templates/minimal-opencl-ofx/` | host-provided OpenCL queue and its own device path | OpenCL device | device-free suite; device suite needs an OpenCL device **[V]** on the test machine, host queue **[U]** |
| 5. Vulkan gain | `templates/minimal-vulkan-ofx/` | a device and pipelines the plug-in owns | Vulkan SDK and shader compiler | path policy and contract without a device; device suite needs Vulkan **[V]** where the SDK ran |
| 6. ONNX inference | `templates/onnx-inference-ofx/` | model session, packing, tiling, provider label | ONNX Runtime tree (`ONNXRUNTIME_ROOT`) | CPU provider **[V]**; CUDA provider on Windows with a bundled runtime **[V]** |
| 7. Pan transform | `templates/minimal-transform-ofx/` | whole-pixel offset, edge clamp, golden shift and identity | CMake + C++ compiler | build and ladder on Windows **[V]**; Linux CI coverage added, not yet run |
| 8. Colour composite | `templates/minimal-composite-ofx/` | constant-colour blend, opacity, preserved alpha, blend/full/identity goldens | CMake + C++ compiler | build and ladder on Windows **[V]**; Linux CI coverage added, not yet run |
| 9. Crosshair overlay | `templates/minimal-overlay-ofx/` | pointwise crosshair overlay, enabled/thickness/intensity, preserved alpha, goldens | CMake + C++ compiler | build and ladder on Windows **[V]**; Linux CI coverage added, not yet run |

## 1. Reference gain - CPU filter

- **What it does:** multiplies RGBA by a constant gain.
- **What you learn:** the smallest host-loadable plug-in, two exported symbols,
  `describe` and `describeInContext`, a single render pass, and how the shared
  contract harness drives load, render, destroy and unload.
- **Prerequisites:** CMake 3.21+, a C++17 compiler, Python for the docs gate.
- **Build:** `cd templates/minimal-ofx && ./build.sh` (POSIX) or
  `.\build.bat Release` (Windows).
- **Test:** `./test/run-tests.sh` or `.\test\run-tests.bat Release`.
- **Expected output:** the bundle path, the `.ofx` path, two exported symbols,
  and a contract summary ending with `0 failed`.
- **Limits:** one pass, no tiling, no colour management, no fallback needed.
- **Verification status:** compiled and tested here; rendered in Resolve
  Studio 21.2 and NatronRenderer **[V]** (rows in
  [`../references/verification-matrix.tsv`](../references/verification-matrix.tsv)).

## 2. Solid gradient - generator

- **What it does:** fills the frame with a vertical gradient and has no source
  clip.
- **What you learn:** the generator context, optional source clip, region of
  definition from the project size, top-down row mapping, and a golden that
  fails on a flipped frame.
- **Prerequisites:** same as example 1.
- **Build and test:** `cd templates/minimal-generator-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins on Windows).
- **Expected output:** the nine-stage ladder, the binary16 comparison and four
  mask runs, ending with the check counts.
- **Limits:** the gradient is deliberately simple; replace the pixel loop.
- **Verification status:** built and tested here, including the mask runs
  **[V]**.

## 3. CUDA gain with CPU fallback

- **What it does:** the same gain effect through a CUDA kernel when the host
  supplies device buffers, and through the CPU loop otherwise.
- **What you learn:** the stream contract (never synchronise the host stream),
  device pointer rules, pitch arithmetic, `DeviceGuard`, and the CPU/device
  parity harness.
- **Prerequisites:** CUDA Toolkit and a device for the GPU half; the CPU path
  builds with `CPU_ONLY=1`.
- **Build and test:** `cd templates/minimal-cuda-ofx && ./build.sh` then
  `./test/run-tests.sh`; on Windows `.\build.bat Release` then
  `.\test\run-tests.bat Release`. Add `CPU_ONLY=1` to test without a GPU.
- **Expected output:** the device-free suite, the artifact check with CUDA
  launchers, and, with a device, the GPU kernel harness.
- **Limits:** the host must supply a CUDA stream for the queued path; the
  plug-in does not wait on it.
- **Verification status:** kernel equivalence and the RTX 3060 GPU harness are
  **[V]**; a Resolve CUDA render is in the host matrix **[V]**.

## 4. OpenCL gain

- **What it does:** RGBA gain through the host's OpenCL queue when the host
  supplies one, with a CPU fallback.
- **What you learn:** `cl_mem` and `image2d_t` handovers, queue ordering, the
  no-device path, and loading the OpenCL library at run time instead of linking
  it.
- **Prerequisites:** an OpenCL device (an ICD such as PoCL works on a CPU).
- **Build and test:** `cd templates/minimal-opencl-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins).
- **Expected output:** contract passes plus the OpenCL suite summary; exit 77
  with `NOT A PASS` when there is no device.
- **Limits:** a host that answers `opencl=0` does not hand over a queue; the
  plug-in paths are tested on a device, the host-provided queue path is **[U]**.
- **Verification status:** device suite **[V]** on the test machine; Resolve
  loaded the template with `opencl=0` **[V]**.

## 5. Vulkan gain

- **What it does:** RGBA gain through a Vulkan device, pipeline and shader the
  plug-in owns, with a CPU fallback.
- **What you learn:** instance, device, queue, pipeline, barriers, fence wait,
  both memory arrangements, and a path policy that runs without a device.
- **Prerequisites:** a Vulkan SDK with headers and a shader compiler for the
  device build; `OFXPLUGIN_VULKAN=OFF` builds the CPU path only.
- **Build and test:** `cd templates/minimal-vulkan-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins).
- **Expected output:** path-policy checks, contract passes, and the device
  suite when the SDK and a device are present.
- **Limits:** no host property supplies this queue; the plug-in owns the VRAM
  budget and the barriers.
- **Verification status:** device suite on lavapipe/validation layers in CI
  **[V]**; a commercial host device render **[U]**.

## 6. ONNX inference

- **What it does:** one model inference per frame with a bundled ONNX Runtime,
  CUDA execution provider first, CPU provider as the fallback.
- **What you learn:** session ownership, planar-to-NCHW packing, tiling with a
  halo, provider labels, and a golden tensor with a negative control.
- **Prerequisites:** an ONNX Runtime tree in `ONNXRUNTIME_ROOT` (for example
  under `.validation/ort-1.32.0`).
- **Build and test:** `cd templates/onnx-inference-ofx && ./build.sh` then
  `./test/run-tests.sh`, with `ONNXRUNTIME_ROOT` set (or the `.bat` twins).
- **Expected output:** contract profiles, shipped-model and tiled passes; the
  CPU provider on any machine with the runtime, the CUDA provider where its
  DLLs and driver are present.
- **Limits:** the model must keep the frame shape; an output that is not an
  image needs a new plug-in around `ModelRunner`.
- **Verification status:** CPU provider **[V]**, CUDA provider on Windows
  **[V]**, arithmetic inside a host frame **[U]**.

## 7. Pan transform

- **What it does:** shifts the source frame by integer `offsetX` and `offsetY`
  pixels and clamps reads at the frame edges.
- **What you learn:** a whole-pixel transform category, two integer parameters,
  source-coordinate clamping, and goldens for identity, a shift and an
  edge-clamped shift with a negative pitch.
- **Prerequisites:** same as example 1.
- **Build and test:** `cd templates/minimal-transform-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins on Windows).
- **Expected output:** the identity contract in three host profiles, the strict
  capability-refusal profile, goldens for `+9,-5` and `+80,-60`, the unshifted
  golden control failing as required, and an install/load pass.
- **Limits:** no temporal access and no pixel arithmetic; it moves the frame,
  not the colour.
- **Verification status:** built and tested on Windows **[V]**; Linux CI coverage
  is added and not yet run.

## 8. Colour composite

- **What it does:** blends source RGB with a constant colour by `opacity`
  (0 is identity, 1 is full colour) and leaves alpha unchanged.
- **What you learn:** a compositing category with one source clip, a constant
  colour parameter, preserved alpha, and goldens for identity, half blend and
  full overlay with a control that must fail.
- **Prerequisites:** same as example 1.
- **Build and test:** `cd templates/minimal-composite-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins on Windows).
- **Expected output:** the identity contract in three host profiles, the strict
  capability-refusal profile, blend and full-overlay goldens, the unblended
  golden control failing as required, and an install/load pass.
- **Limits:** one source clip; true multi-layer compositing needs a second input
  and testkit changes that this template does not claim.
- **Verification status:** built and tested on Windows **[V]**; Linux CI coverage
  is added and not yet run.

## 9. Crosshair overlay

- **What it does:** draws a white crosshair centred in the frame when `enabled`
  is true, with `thickness` and `intensity` parameters; disabled means identity,
  and alpha is unchanged.
- **What you learn:** an overlay category that is pointwise (no neighbouring
  pixels), a boolean parameter, preserved alpha, and goldens for disabled,
  thin crosshair and full crosshair with a control that must fail.
- **Prerequisites:** same as example 1.
- **Build and test:** `cd templates/minimal-overlay-ofx && ./build.sh` then
  `./test/run-tests.sh` (or the `.bat` twins on Windows).
- **Expected output:** the identity contract in three host profiles, the strict
  capability-refusal profile, crosshair and full-overlay goldens, the
  unchanged-source control failing as required, and an install/load pass.
- **Limits:** one source clip and a fixed crosshair shape; arbitrary masks or
  text overlays need a new plug-in.
- **Verification status:** built and tested on Windows **[V]**; Linux CI coverage
  is added and not yet run.

## What is an example and what is a test

An example teaches a working pattern; a test proves a claim. The templates are
both, which is why every row above names its test command. The per-template
full gate is `./run-tests.sh` at the repository root; the layers each test
covers are listed in
[`../references/testing-layers.md`](../references/testing-layers.md), and the
commands are in
[`../references/test-runs-and-tools.md`](../references/test-runs-and-tools.md).
