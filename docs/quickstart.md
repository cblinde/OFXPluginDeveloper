# Quick start: your first plug-in, from clone to passing test

This is the shortest reliable path to a working CPU-only OpenFX plug-in with
this repository. It uses `templates/minimal-ofx/`, which needs no GPU, no model
and no host application to build and test. Read
[`../README.md`](../README.md) for what the repository is, and
[`troubleshooting.md`](troubleshooting.md) when a step fails.

**What this path proves:** the bundle compiled, its artifact has the two
required exported symbols, and the shared fake-host contract test passed. It
does **not** prove that a real host renders the effect; that step is
[Install and verify in a host](#5-install-and-verify-in-a-host), and it needs
DaVinci Resolve, Nuke, SCRATCH or Natron.

## 1. Prerequisites

You need:

- **A C++17 compiler and CMake 3.21 or newer.** On Windows: Visual Studio 2022
  with the "Desktop development with C++" workload, and Git for Windows. On
  Linux: GCC or Clang with `cmake`, `make`, and `python3` (the helper scripts
  use the Python standard library only).
- **Python 3.6 or newer** for `tools/probe-env.py` and the documentation gate.
- **Git** to clone the repository and to fetch the OpenFX headers automatically.
- **No GPU and no CUDA toolkit** for this CPU-only example. CUDA is optional and
  only needed by `templates/minimal-cuda-ofx/`, `templates/minimal-vulkan-ofx/`
  (a Vulkan SDK) or the ONNX CUDA provider.

For a GPU effect, CMake is the same; CUDA adds an NVIDIA driver, the CUDA
Toolkit with `nvcc`, and a device. Compare with the requirement table in the
[README](../README.md#requirements) and run `python tools/ofx.py doctor`.

## 2. Get the repository

```bash
git clone https://github.com/cblinde/OFXPluginDeveloper.git
cd OFXPluginDeveloper
```

Then ask this machine what it can do before choosing a template:

```bash
python tools/probe-env.py
```

The probe prints the platform, compilers, CUDA toolkits, GPU, Resolve and ONNX
Runtime, then the capabilities and the templates that fit. `--json` gives the
same report as machine-readable data. `--need compile.cpu` exits 1 when the
CPU toolchain is incomplete.

On Windows, use `python` (the Git Bash `python3` name may resolve to the
Microsoft Store stub). In PowerShell or cmd, use `python tools\probe-env.py`.

## 3. Build and test the first plug-in

The reference template is a CPU gain filter. Build it, then run its tests:

**Linux and macOS (also Git Bash on Windows):**

```bash
cd templates/minimal-ofx
./build.sh
./test/run-tests.sh
```

**Windows PowerShell or cmd:**

```bat
cd templates\minimal-ofx
build.bat Release
test\run-tests.bat Release
```

On Windows the leading `.\` is needed when `NoDefaultCurrentDirectoryInExePath`
is set: `.\build.bat Release` and `.\test\run-tests.bat Release`.

Expected end of the build: a bundle path under `build/bundle/`, the `.ofx`
path, **two exported dynamic symbols**, and `[4/4] artifact verified` (or the
Windows equivalent from `testkit\check-ofx-artifact.bat`). Expected end of the
test: the contract harness prints its profile runs and a summary with
`0 failed`; on Windows the runner prints the same checks through
`LoadLibraryExW`.

If you want one command for every template this machine can build and test,
run `./run-tests.sh` from the repository root. It expects `nm`, `readelf` and
`g++` on POSIX; on Windows it calls the `.bat` runners instead. It also skips
templates whose prerequisites are missing and says so by name.

What each stage proves:

| Stage | Proves | Does not prove |
| --- | --- | --- |
| `build.sh` / `build.bat` | CMake configured; the `.ofx` exists; the export list has exactly two symbols; the loader can read the plug-in struct | that a host renders it |
| `test/run-tests.sh` / `test\run-tests.bat` | the OFX life cycle works through the shared fake host on the host profiles it runs | that a commercial host behaves the same |
| installing into a host | a host loads the bundle | that the host renders every parameter and frame correctly |

## 4. Make your own plug-in from the template

Prefer the generator over a hand copy. It substitutes your identity into the
parent's committed files and refuses to leave the parent's name behind:

```bash
python tools/ofx.py init my-effect
```

That writes `plugins/my-effect/` from `templates/minimal-ofx/` and works on
Windows and Linux. The equivalent explicit command is:

```bash
python tools/new-template.py --spec tools/template-specs/saturate-ofx.json --out plugins/my-effect
```

Then edit `src/Plugin.cpp` (the plug-in identifier, label, description and the
pixel loop) and `CMakeLists.txt` (the target and bundle name). Choose another
parent when the effect needs a different layer:

| Your effect | Parent template |
| --- | --- |
| CPU pixel maths, or your first plug-in | `templates/minimal-ofx/` |
| CUDA with a CPU fallback | `templates/minimal-cuda-ofx/` |
| OpenCL through the host queue, or its own device | `templates/minimal-opencl-ofx/` |
| Vulkan compute the plug-in owns | `templates/minimal-vulkan-ofx/` |
| One ONNX inference per frame | `templates/onnx-inference-ofx/` |
| A frame with no source clip (generator) | `templates/minimal-generator-ofx/` |
| A whole-pixel pan or coordinate shift (transform) | `templates/minimal-transform-ofx/` |
| A constant-colour blend over the source (compositing) | `templates/minimal-composite-ofx/` |
| A pointwise crosshair overlay (overlay) | `templates/minimal-overlay-ofx/` |

The full selection table with cost and limits is in
[`../references/build-workflow.md`](../references/build-workflow.md) §1 and the
[README](../README.md#what-each-template-is-for).

## 5. Install and verify in a host

Copy the bundle with the install target, or copy it by hand into a host
plug-in directory:

```bash
./build.sh Release install
```

The default destination is `/usr/OFX/Plugins` on Linux,
`%COMMONPROGRAMFILES%/OFX/Plugins` on Windows and `/Library/OFX/Plugins` on
macOS. Set `OFX_INSTALL_DIR` to another directory when you do not have write
permission. On Windows, `build.bat Release install` runs the same target.

Then run the host check:

- Resolve: [`../references/host-resolve.md`](../references/host-resolve.md) and
  `tests/resolve/poc.py` (see `../references/resolve-automation.md` §14).
- Natron, Nuke or SCRATCH:
  [`../references/host-nuke-scratch-natron.md`](../references/host-nuke-scratch-natron.md).
- What actually ran in a host: [`../references/verification-matrix.tsv`](../references/verification-matrix.tsv).

If a host does not list the plug-in after a crash, clear the host's plug-in
cache as described in
[`../references/host-resolve.md`](../references/host-resolve.md).

## 6. Common failures and where to go next

| Symptom | First action |
| --- | --- |
| `probe-env.py` says `missing: cmake` or `missing: a C++ compiler` | install CMake and a compiler, then rerun the probe |
| `build.bat` says `no vcvars64.bat was found` | run it from a "x64 Native Tools Command Prompt for VS 2022", or install the C++ workload |
| `build.sh` cannot fetch OpenFX | clone `OFX_Release_1.5.1` yourself and set `OFX_SOURCE_DIR` to its root |
| The bundle builds but no host lists it | check the bundle layout and plug-in cache: [troubleshooting](troubleshooting.md) |
| A test fails after you edited the kernel | read [`../references/debugging-and-symptoms.md`](../references/debugging-and-symptoms.md) |

Next reading, in order:

1. [`examples.md`](examples.md) - one runnable example per template and what
   each teaches.
2. [`../references/build-workflow.md`](../references/build-workflow.md) - the
   phase-by-phase build order.
3. [`../references/testing-layers.md`](../references/testing-layers.md) - what
   each test layer proves.
4. [`../references/strategic-roadmap.md`](../references/strategic-roadmap.md) -
   where the project is going next.

## 7. What this guide has been checked against

The commands in §2 and §3 were run on a clean local clone on Windows 11 on
2026-12-29: `python tools/probe-env.py`, then `build.bat Release` and
`test\run-tests.bat Release` in `templates/minimal-ofx`. The commands are the
same ones `test-runs-and-tools.md` records for the full gate; the exact output
of this pass is in
[`../evidence/2026-12-29-usability/quickstart.log`](../evidence/2026-12-29-usability/quickstart.log).
A Linux or macOS run and a fresh host install were not performed for this
guide.
