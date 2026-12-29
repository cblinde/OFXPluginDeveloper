# Troubleshooting common failures

Read the short summary first; the full build or test log stays intact beside it.
Every entry names the command that shows more and the document that owns the
subject. For a first build, start from [`quickstart.md`](quickstart.md).

## Environment and setup

### `probe-env.py` reports a missing capability

| Field | Detail |
| --- | --- |
| What happened | `capabilities` shows `[--]` for a name such as `compile.cpu` or `compile.cuda` |
| Likely cause | CMake or a C++ compiler is not installed; for CUDA, no `nvcc` was found; for ONNX, `ONNXRUNTIME_ROOT` is unset |
| Diagnostic | `python tools/probe-env.py` prints the tools it searched and the suites that cannot run |
| Next action | install the named tool, or set the variable, then rerun the probe |
| Exact command | `python tools/probe-env.py --need compile.cpu` |
| Full detail | [`../references/build-workflow.md`](../references/build-workflow.md) and [`../references/versions.md`](../references/versions.md) |

`??` is not `--`: `??` means the probe could not answer, for example Resolve
Studio without `--connect` while the host is running. Do not read `??` as a
missing tool.

### The wrong Python is chosen on Windows

| Field | Detail |
| --- | --- |
| What happened | `python3` opens the Microsoft Store, or a script reports a missing module |
| Likely cause | Git Bash resolves `python3` to the Store stub, or a project `.venv/` differs from what is installed |
| Diagnostic | compare `python --version` and `.venv/Scripts/python.exe --version` |
| Next action | use `python`, or create the pinned environment under `.venv/` |
| Exact command | `python -m venv .venv` then `.venv/Scripts/python.exe -m pip install numpy==2.2.6 onnx==1.23.2 onnxruntime==1.23.2` |
| Full detail | [`../references/test-runs-and-tools.md`](../references/test-runs-and-tools.md) (the interpreter table) |

## Build failures

### `build.bat` cannot find `cl.exe` or `vcvars64.bat`

| Field | Detail |
| --- | --- |
| What happened | `error: Ninja needs cl.exe on PATH and no vcvars64.bat was found` |
| Likely cause | Visual Studio lacks the C++ workload, or the shell is not a Visual Studio developer prompt |
| Diagnostic | `python tools/probe-env.py` names the MSVC version and toolsets it found |
| Next action | install "Desktop development with C++", or run from "x64 Native Tools Command Prompt for VS 2022" |
| Exact command | `python tools/probe-env.py` then `.\build.bat Release` |
| Full detail | [`../references/toolchain-failures.md`](../references/toolchain-failures.md) and [`../references/cmake-and-linking.md`](../references/cmake-and-linking.md) |

### The CUDA compiler is missing or the MSVC toolset is too new

| Field | Detail |
| --- | --- |
| What happened | `nvcc` is not found, or CUDA reports an unsupported Microsoft Visual Studio version |
| Likely cause | no CUDA Toolkit on `PATH`, or the newest MSVC toolset is outside the `_MSC_VER` window in `crt/host_config.h` |
| Diagnostic | `python tools/probe-env.py` prints the accepted window and the toolset to pin |
| Next action | install a toolkit, or set `CUDA_PATH`; for a too-new toolset, set `CMAKE_GENERATOR` and let `build.bat` pick the accepted toolset, or build with `CPU_ONLY=1` first |
| Exact command | `CPU_ONLY=1 ./build.sh` (POSIX) or `set CPU_ONLY=1 && build.bat Release` |
| Full detail | [`../references/toolchain-failures.md`](../references/toolchain-failures.md) |

### OpenFX headers cannot be fetched

| Field | Detail |
| --- | --- |
| What happened | `build.sh` reports `cannot fetch the OpenFX headers` |
| Likely cause | no network access, or `OFX_SOURCE_DIR` points at a directory without `include/ofxImageEffect.h` |
| Diagnostic | check the directory for `include/ofxImageEffect.h` (Resolve's SDK has it inside `OpenFX-1.4`) |
| Next action | clone the pinned tag yourself and point `OFX_SOURCE_DIR` at it |
| Exact command | `git clone --depth 1 --branch OFX_Release_1.5.1 https://github.com/AcademySoftwareFoundation/openfx.git openfx` then `OFX_SOURCE_DIR=$PWD/openfx ./build.sh` |
| Full detail | [`../references/build-workflow.md`](../references/build-workflow.md) |

## Bundle and host failures

### The bundle builds but the host does not list the plug-in

| Field | Detail |
| --- | --- |
| What happened | the `.ofx` exists on disk and the host's plug-in list does not show it |
| Likely cause | wrong bundle directory, missing resources, an unmet runtime dependency, or a crashed plug-in still on the host blacklist |
| Diagnostic | run the artifact check and the install/load check to see what the module needs |
| Next action | fix the bundle stage; if the host blacklisted it, clear the cache and re-enable it in the host |
| Exact command | `python tools/check-install.py --bundle <path/ofx.bundle>` |
| Full detail | [`../references/packaging-and-install.md`](../references/packaging-and-install.md) and [`../references/host-resolve.md`](../references/host-resolve.md) |

### The render is black, mirrored, sheared or looks wrong

| Field | Detail |
| --- | --- |
| What happened | the host loads the plug-in, but the output frame is wrong |
| Likely cause | reading a device pointer on the CPU, ignoring the row stride, a flipped row order, or alpha/premultiplication handled differently from the host |
| Diagnostic | run the device-free suite and profile the contract; check a non-square, odd-sized frame (for example 1919×1081) and padded rows |
| Next action | follow the symptom table to the owning document; do not guess from a screenshot |
| Exact command | `./test/run-tests.sh` or `.\test\run-tests.bat Release` |
| Full detail | [`../references/debugging-and-symptoms.md`](../references/debugging-and-symptoms.md) |

### A crash leaves the host unable to reload the plug-in

| Field | Detail |
| --- | --- |
| What happened | after one crash, the host reports the plug-in as failed or hides it |
| Likely cause | the host blacklisted the module; a static destructor ran at unload; or a host-owned pointer was freed |
| Diagnostic | inspect the host log and the cached blacklist; review the teardown rules |
| Next action | clear the host cache per its document, fix the teardown rule before reloading |
| Exact command | see the host cache steps in [`../references/host-resolve.md`](../references/host-resolve.md) |
| Full detail | [`../references/hardening-and-crash-safety.md`](../references/hardening-and-crash-safety.md) |

## Test failures

### A test fails after an edit, or a suite was skipped

| Field | Detail |
| --- | --- |
| What happened | the summary says `FAILED`, or a `NOT VERIFIED`/`NOT RUN` block names a template or device step |
| Likely cause | a changed kernel or CPU loop diverged; or a prerequisite (ONNX Runtime, Vulkan SDK, OpenCL device, nvcc) is absent |
| Diagnostic | read the block above the summary; it names the missing capability or the failing check count |
| Next action | fix the code for a failed check; for a skipped step install the prerequisite or accept the named hole; never edit the test threshold to pass |
| Exact command | `./run-tests.sh --dry-run` shows the plan before anything builds |
| Full detail | [`../references/testing-layers.md`](../references/testing-layers.md) and [`../references/test-runs-and-tools.md`](../references/test-runs-and-tools.md) |

### Documentation or a script gate fails

| Field | Detail |
| --- | --- |
| What happened | `check-docs.py` prints `path:line: message` |
| Likely cause | a link, anchor, count, ledger row or provenance label drifted from the tree |
| Diagnostic | the message names the file, line and rule |
| Next action | fix the named document or registry; run the gate again |
| Exact command | `python tools/check-docs.py` then `python tools/check-docs.py --write-llms` if only `llms.txt` changed |
| Full detail | [`../references/maintaining-this-skill.md`](../references/maintaining-this-skill.md) |

## When the error is not listed here

Run the doctor and keep its JSON with the full log:

```bash
python tools/ofx.py doctor --json
```

The report names the capability that is missing, and the full log stays in the
terminal output or the file you redirected it to. A message that does not name
the failing step is a bug in the tool: report it with the command and the full
output.
