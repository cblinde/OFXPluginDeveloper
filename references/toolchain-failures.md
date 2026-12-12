# Toolchain failures, and what causes them

## 1. Toolchain notes that cause real failures


### OpenCL without a vendor SDK

The OpenCL path an OFX plug-in needs is smaller than the CUDA one: the host
creates the context and the command queue and hands the queue over in
`kOfxImageEffectPropOpenCLCommandQueue`, so a plug-in does not create a context
of its own. Images arrive either as a `cl_mem` in `kOfxImagePropData` (OpenCL
Buffers) or in `kOfxImageEffectPropOpenCLImage` (OpenCL Images). A plug-in
therefore does not link a vendor SDK - and `templates/minimal-opencl-ofx` does
not link `libOpenCL` either: `src/ClRuntime.cpp` resolves the handful of entry
points it needs with `dlopen`, so the module imports nothing but the C++ runtime.
Two dynamic symbols, no `NEEDED libOpenCL`, no RPATH, and a suite that renders
through a real queue ([`opencl-template.log`](../evidence/2026-11-26-linux/opencl-template.log)).

**The header contradicts itself about which property is which**, and the
contradiction is not a typo you can read through:

| Place | Says |
| --- | --- |
| `ofxGPURender.h:716-718` | "using OpenCL Images, the cl_mem ... `kOfxImageEffectPropOpenCLImage`"; "both `kOfxImageEffectPropOpenCLSupported` (Buffers) and `kOfxImageEffectPropOpenCLRenderSupported` (Images)" |
| `ofxGPURender.h:792-796` | "`kOfxImageEffectPropOpenCLSupported` (Images) and/or `kOfxImageEffectPropOpenCLRenderSupported` (Buffers)"; buffers keep `kOfxImagePropData` |
| `ofxsImageEffect.cpp:669-683` | `setSupportsOpenCLBuffersRender()` writes `kOfxImageEffectPropOpenCLRenderSupported`; `setSupportsOpenCLImagesRender()` writes `kOfxImageEffectPropOpenCLSupported` |

The Support library's two setters are the tie-breaker a plug-in can act on, and
they agree with the second paragraph. What is unambiguous either way is the data
property: buffers come through `kOfxImagePropData`, images through
`kOfxImageEffectPropOpenCLImage`. `templates/minimal-opencl-ofx` implements both
and advertises both, and at render time decides by the presence of
`kOfxImageEffectPropOpenCLImage` - the header's own rule for a plug-in that
supports both handovers. Buffers mode addresses a `cl_mem` through `rowBytes`;
Images mode addresses an `image2d_t` by coordinates and never sees a pitch, which
is why the rowBytes validation lives inside the Buffers branch. Its suite renders
the same frame through both handovers and gets the same pixels
([`opencl-images.log`](../evidence/2026-11-26-linux/opencl-images.log)).

**Which path runs, and how a run says so.** The first version left the whole
decision to the host: the render read `isEnabledOpenCLRender` and either took the
queue or fell through to the CPU loop, with the rule written in a comment. That is
the right rule and it was untestable - a machine with a device never ran the loop,
a machine without one never ran the kernel, and nothing asserted that the decision
reaches a user at all. The rule now lives in `src/PathDecision.h` as two pure
functions: `DecidePath()` asks whether the override forces the CPU, then whether
the host enabled OpenCL, and answers with the path *and* the sentence the plug-in
writes into a read-only `Device` parameter; `CheckHandover()` answers whether the
handover is usable (queue, bounds origin, both images carrying
`kOfxImageEffectPropOpenCLImage` or both carrying a `cl_mem`, and - in the Buffers
branch only - a row pitch that is a positive multiple of 4). A fault is an
**error**, not a demotion: the image is a `cl_mem`, so there is no CPU pixels to
fall back to, and the CPU loop would multiply the handle's bytes as floats.

`OFXPLUGIN_OPENCL_MODE` makes both halves of that reachable on a machine that has
a device. `cpu` is gate 0 - it also drops the two OpenCL claims in `describe()`,
because a host cannot hand a plug-in a `cl_mem` it never asked for, and a host that
does it anyway gets `kOfxStatErrUnsupported` with the reason in the label rather
than a frame of garbage. `opencl` (or `gpu`) asks for the device and is demoted
with a reason when the host did not enable OpenCL; anything else reads as auto and
the label names the unrecognised word, so a typo is visible instead of silently
doing nothing. Measured on the RTX 3060: the runner's forced-CPU contract run
renders one frame and asserts
`label parameter 'device' = "CPU - OFXPLUGIN_OPENCL_MODE=cpu was set"` (94 checks,
[`opencl-path-policy.log`](../evidence/2026-11-27-windows/opencl-path-policy.log)),
and `test/opencl_path_test` executes the gates with no device, no loader and no
SDK - 29 checks, the same shape as the other templates' policy tests
(**[V]**, [`opencl-path-policy.log`](../evidence/2026-11-27-windows/opencl-path-policy.log)).
The pitch check moved behind the handover branch while this was written: it used
to run before the Images branch was chosen, which refused a legal `image2d_t`
render over a field the render never reads.

Four more things that cost a run here:

- **`rowBytes` is not negative for an OpenCL buffer.** `ofxImageEffect.h`'s note
  on `kOfxImagePropRowBytes` allows a negative pitch "for CPU images only, not
  CUDA/Metal/OpenCL Buffers" (and not at all for OpenCL Images). A plug-in that
  walks such a buffer backwards reads the padding; the template refuses the
  render with `kOfxStatErrUnsupported` and its suite asserts the refusal.
- **`-ldl` on a glibc 2.34 host pins the module to 2.34.** `dlopen`/`dlsym`/
  `dlerror` moved into `libc` in 2.34 and the linker records the new version, so
  the OpenCL bundle asked for `GLIBC_2.34` while the other two bundles built here
  ask for `GLIBC_2.14` - and the gate's 2.17 floor failed it. The 2.2.5
  compatibility symbols are still in `libc`; `ClRuntime.cpp` names them with
  `__asm__(".symver dlopen,dlopen@GLIBC_2.2.5")` (and the same for `dlsym` and
  `dlerror`), and the bundle is back at a 2.14 maximum. Copy that block into any
  plug-in that links the dynamic loader - `dladdr` moved in the same release, and
  the inference template needed exactly that for its `ModuleDirectory()`
  (`__asm__(".symver dladdr,dladdr@GLIBC_2.2.5")`, 2026-12-03). Where the old
  version is not wanted at all, `dl_iterate_phdr` has been `GLIBC_2.2.5` since it
  existed and answers the same "which loaded object holds this address" question;
  the provider path in `ModelRunner.cpp` uses it for that reason.
- **The queue is the host's, and so is the readback.** The plug-in enqueues and
  returns; `ofxGPURender.h` says not to finish the queue. Nothing is observable
  until the host reads the buffer, which is why the harness owns the context, the
  queue and the readback - and why "the plug-in used the device" is a check
  (a seeded destination buffer) rather than an assumption.
- **A CPU device is enough to test the code path, not the performance.** PoCL 5.0
  gives an OpenCL 3.0 device on the CPU, so a kernel can be built, enqueued and
  read back here; anything about throughput needs a GPU and is not measured. The
  template's suite is 118 contract checks × 3 host profiles on the CPU path plus
  its own device checks - 22 on the PoCL CPU device this bullet records, 38 on an
  NVIDIA device ([test-runs-and-tools.md](test-runs-and-tools.md) §1) - 0 failed **[V]** for the
  path, **[U]** for every GPU number.

The one packaging trap that cost a run: Ubuntu puts PoCL's kernel headers
(`pocl_types.h`, `_kernel.h`, `opencl-c.h`) in `libpocl2-common`, not in
`libpocl2t64`. A tree unpacked by hand from `libpocl2t64` alone has the bitcode
and the compiler, and `clBuildProgram` still fails with
`.../share/pocl/include/pocl_types.h' file not found`. `apt install
pocl-opencl-icd` pulls the common package through `Depends:`; a `dpkg -x`
install has to name it.


### Vulkan without the SDK's import library

A Vulkan path in a plug-in looks like the OpenCL one above from the host's side
- it gets CPU images and nothing else - and unlike OpenCL there is no queue to
borrow: the plug-in creates the instance, the device and the queue itself
(`templates/minimal-vulkan-ofx`, which is the working version of this section).

What that costs at build time, and what it does not:

- **Headers are needed, the import library is not.** `vulkan_core.h` defines the
  structs and the `PFN_` types; every entry point is then resolved with
  `LoadLibraryW(L"vulkan-1.dll")` and `vkGetInstanceProcAddr`. A bundle built this
  way has no `vulkan-1.lib` in it and no Vulkan DLL beside it, so a machine without
  a driver fails inside `render()` with a reason the plug-in reports, not at
  `LoadLibrary` with error 126 (**[V]**, the template's artifact lists only
  `KERNEL32`, `MSVCP140`, `VCRUNTIME140*` and the CRT).
- **A shader compiler is a build dependency, not a run-time one.** `glslc` or
  `glslang` turns `shaders/gain.comp` into SPIR-V, and `cmake/spv-header.cmake`
  turns that into a header the module embeds - so there is no `.spv` in the bundle
  and no path to resolve at run time.
- **`find_package(Vulkan)` finds only a LunarG install.** The template takes
  `-DVULKAN_INCLUDE_DIR` and `-DVULKAN_SHADER_COMPILER` for exactly the case this
  machine is in (headers from Vulkan-Headers, `glslang` from its release zip), the
  same pair `Gyom03/rife-ofx` passes by hand for its NCNN backend (**[B]**).
- **Never destroy the device from a static destructor.** On Windows the host
  unloads the `.ofx` under the loader lock, and a destructor that calls into
  `vulkan-1.dll` there deadlocks: measured 2026-11-27, the contract suite hung at
  its unload stage until the engine became a process-lifetime object
  (`test-runs-and-tools.md` §1).
- **One host-visible buffer is the smallest correct arrangement**, and on a
  pointwise pass it is also the faster one: the frame is written and read through
  mapped memory, which on a discrete GPU is system RAM over PCIe, and a
  device-local buffer with a staging copy puts the same frame over PCIe twice.
  Measured on one RTX 3060 at 1920×1080 over 300 frames (three runs): **102.5
  to 106.7 ms/frame host-visible against 117.2 to 117.6 ms/frame device-local**,
  with the CPU copies 89-91 ms
  in both and the difference entirely in the two extra `vkCmdCopyBuffer` trips
  (**[V]**, [`../evidence/2026-11-27-windows/vulkan-300-frames.log`](../evidence/2026-11-27-windows/vulkan-300-frames.log),
  table and reasoning in [`vulkan-compute.md`](vulkan-compute.md) §3). Staging
  pays for itself when the frame stays resident across passes and the per-pixel
  work is large - not here, and not by assumption.

### `nvcc` flags

| Flag | Why |
| --- | --- |
| `-lineinfo` | Line mapping for Nsight Compute with minimal optimisation loss. Ship release builds with it. |
| `-G` | Full device debug. Disables most optimisation — debug builds only. |
| `--use_fast_math` | Off by default. Enables it changes results (denormals, `sin`/`cos` precision). A grading plugin should not silently change numerics. |
| `-Xptxas -v` | Register/spill report; check it when occupancy is bad. |
| `-arch=sm_XY` / CMake `CUDA_ARCHITECTURES` | Target list, see `packaging-standards.md` §1. |

### PTX and first-launch cost

A binary that carries only PTX for the newest architecture JIT-compiles on first
use, which shows up as a multi-second stall when the user first applies the
effect. Ship SASS for the architectures you care about (`75;80;86;89;90;100;120`)
and PTX for the newest only.

### Static vs dynamic `cudart`

| | `cudart` (shared) | `cudart_static` |
| --- | --- | --- |
| Depends on runtime DLL/SO at load | Yes on Linux and older toolkits | No |
| CUDA context | Shared with the host | Per-plugin instance of the runtime |
| Failure mode | Missing/incompatible `libcudart` → plugin fails to load | Two runtimes in one process; undefined behaviour if they both manage the same allocations |
| Recommendation | Default | Only for closed deployment targets, and never alongside another dynamic-cudart plugin |

On **Windows with CUDA 13** the packaged runtime is a hybrid: a built template's
import table lists no `cudart64_*.dll` and uses `cudart_hybrid64.dll`, while the
device code is present and the module loads (**[B]**, `packaging-standards.md` §1). "Depends at
load" is therefore a Linux/older-toolkit statement, not a universal one; check the
import list of the binary you ship.

The mismatch that bites: the host ships its own CUDA runtime version (Resolve
bundles one), your plugin links another, and the two disagree about the ABI of
`cudaPointerAttributes` or the primary context refcount. The visible symptom is
"plugin does not load" or a crash in `cuInit`. Keep the plugin's `cudart`
requirement at or below the version the host ships, and prefer the runtime
interface that has been stable for years.

### Windows specifics

- The `.ofx` is a DLL: `PREFIX ""`, `SUFFIX ".ofx"`.
- MSVC runtime must match across the CUDA host compiler and the C++ TUs
  (`/MD` Release, `/MDd` Debug). Mixing allocators across that boundary corrupts
  the heap, usually much later than the actual bug.
- Delay-loading (`/DELAYLOAD:cudart64_*.dll` + `delayimp.lib`) lets the plugin
  load on machines without CUDA and fail only when the GPU path is used — with a
  clean error instead of a load failure the host reports as "plugin broken".
- Do not install to `C:\Program Files\...` from the build; use
  `build.bat Release install` and let the user run it elevated.

### MSVC and agent-shell traps that cost build cycles

Four traps from an outside project's build of an ONNX-backed generator **[B]**.
None has a workaround worth having: each is a line of code to change, and the
compiler's text names something other than the line.

| Trap | Symptom | Fix |
| --- | --- | --- |
| `far` is a Windows macro (`windef.h`) | `error C2513: 'float': no variable declared before '='` inside geometry code that reads `float far = ...` | rename the variable (`dist`); the macro expands to nothing, so the declaration collapses into a stray `=` |
| `Ort::Value` has no default constructor | `error C2512: 'Ort::Value': no appropriate default constructor available`, reported out of `<xmemory>` when a `std::vector<Ort::Value>` is `resize()`d | `emplace_back(nullptr)` and assign by index, or `push_back` in order; the vector is sized once, never grown |
| `Ort::Session::Run` argument order | "no overloaded function could convert all the argument types" | `(options, in_names, in_values, in_count, out_names, out_values, out_count)` - the output **values** come before the output count, which is the pair most often swapped |
| `LoadLibraryExW` with a relative path and `LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR` | Win32 error 87 (`ERROR_INVALID_PARAMETER`) from a call that succeeds with an absolute path | call `GetFullPathNameW` first and pass that buffer; the provider loader in `onnx-and-tensorrt.md` §1 is where it bites |

Two of them have a second half that is not about the compiler:

- error 87 is what a **relative** path gives, not what a wrong flag gives - the
  same flags work on an absolute one. A `LoadLibrary` that fails while the file is
  visibly beside the module is a path bug, not a missing DLL.
- `GetModuleHandleExW` + `GetModuleFileNameW` (and `dladdr` on Linux and macOS)
  are how a bundled file is found without a host property;
  `packaging-standards.md` §1 has the recipe, the lookup order and the UTF-16
  conversion.

**Three rules for the `.bat` scripts**, which follow from the traps above and from
the `find` and `dumpbin` rows in §5:

1. Name the artifact path in **one** variable at the top - target name, bundle
   stem and `Contents\<arch>` directory together - so renaming a plug-in is one
   line and the check cannot still look for the old file.
   `templates/minimal-ofx/build.bat` sets `PLUGIN_OFX` once and asserts `if not
   exist` against it before it calls the checker.
2. Call `%SystemRoot%\System32\findstr.exe` by full path and never `find`:
   Git-for-Windows' `usr\bin` shadows it, and `find /c "Ofx"` in a `.bat` walks
   all of `C:` and looks like a hang (§5 records it). `findstr` has no MSYS
   namesake; the full path costs nothing and survives a PATH policy.
3. `exit /b 1` when the artifact check fails, and pass `--strict` so a missing
   `dumpbin` is a failure rather than a printed skip (§5). A build that reports
   success without looking at the artifact is not a passing build.

### Linux specifics

- Shared objects must be PIC (`POSITION_INDEPENDENT_CODE ON`); CUDA objects too.
- `-fvisibility=hidden` plus explicit exports for the two mandated entry points
  (the Support library already marks them). Two plugins with default visibility
  will interpose each other's Support symbols **[I]**.
- The visibility flag has to reach the CUDA objects too. In CMake that is a
  **separate** target property, `CUDA_VISIBILITY_PRESET`: `CXX_VISIBILITY_PRESET`
  alone leaves every `extern "C"` launcher in `Kernel.cu` exported (measured on
  this template: 5 `T` symbols instead of 2) **[V]**.
- `libcudart.so.*` must be findable: either installed by the toolkit, or shipped
  next to the `.ofx` and found via `RPATH=$ORIGIN`. Shipping it is often the
  difference between "works on my machine" and "works on the colourist's".

### Vendor extension defines (`OFX_EXTENSIONS_*`)

The ASWF checkout this repository builds against contains no `OFX_EXTENSIONS_*`
macro at all (**[V]**: a recursive grep over `.ofx-ref` finds none). They arrive
with a vendor extension header - Natron's `ofxNatron.h` and Nuke's equivalent are
the common pair - and from that point the define is a build contract between two
things that compile separately: every translation unit that includes the
extension header, and the Support library the plug-in statically links.
`openfx-io` sets those defines in one place (`Makefile.master`) and warns that the
extension symbols exist only where they are set (**[B]**); the failure this side
of it is a plug-in whose `describe` is empty, or whose extension properties never
appear, with no error anywhere (**[I]**).

Two rules follow, and both are checkable in a build:

- Define the macro once, on the target (`target_compile_definitions`), never as a
  `#define` above an `#include` in one file, so every translation unit and the
  Support build see the same value.
- Assert the property you depend on - in `describe` or in a contract check -
  instead of assuming the header was compiled in: a missing define is silence,
  not a link error.

The Windows half of the same story is in `packaging-standards.md` §1: visibility
is an ELF mechanism, so under MSVC the export set comes from `OfxExport` and
`-fvisibility=hidden` is a no-op.

---
