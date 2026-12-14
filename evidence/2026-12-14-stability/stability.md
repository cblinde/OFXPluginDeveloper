# The three-run goal: three full gates in a row, from a fresh checkout

Date: 2026-12-14. Backlog row 153 asked for three clean `bash run-tests.sh` runs,
to the end, from a copy. The runs of 2026-12-12 did not reach it
([`../2026-12-12-stability/stability.md`](../2026-12-12-stability/stability.md)),
and this folder is the pass that did.

## Method

A fresh checkout of the commit, not the working tree:
`git worktree add --detach .validation/stability-wt HEAD`, so the folder holds
tracked files only - no `build/`, no earlier cache - and still carries `.git`,
which `tools/new-template.py` needs (it reads the parent template's committed
bytes and stops in a copy that is not a repository).

Environment, unchanged for all three runs:

| Variable | Value |
| --- | --- |
| `OFX_SOURCE_DIR` | the tree's `.ofx-ref` OpenFX checkout |
| `VULKAN_SDK` | `.validation/vulkan-sdk`, the stand-in SDK |
| `ONNXRUNTIME_ROOT` | `.validation/ort-cpu-1.32.0`, the CPU-only root taken from the hash-checked ONNX Runtime 1.32.0 package |

Then `bash run-tests.sh --keep-going` three times, one after another, in that one
folder. The `build/` folders are **not** removed between runs: the second run is
the one that matters, because it configures folders the first one left.

## Result

| Run | Started (UTC) | Exit | `not ok` lines | Log |
| --- | --- | --- | --- | --- |
| 1 | 16:08:22 | 0 | 0 | [`run-1.log`](run-1.log) |
| 2 | 16:18:25 | 0 | 0 | [`run-2.log`](run-2.log) |
| 3 | 16:26:29 | 0 | 0 | [`run-3.log`](run-3.log) |

The three start and exit times, written by the loop itself, are in
[`runs.log`](runs.log). Each log ends `all suites passed, every template that was
built`, with the holes the machine has named below it rather than rounded up: the
inference template's CUDA halves `NOT RUN`, and the Vulkan validation layer
`NOT VERIFIED`.

## What the attempt before this one found

The first try, on commit `0575825`, reached two clean runs and lost the third:
`tools/check-bundles.py --depth-probe` died with

```
NotADirectoryError: [WinError 267] Der Verzeichnisname ist ungültig
```

raised out of its thread pool for the working directory it handed the launcher -
the temp copy was gone before `cmd` started in it. The traceback ended the whole
gate, so a stage whose job is to report a copy that does not build reported
nothing. `10a1d34` makes that a named failure line, and the three runs above are
of the tree with that fix. This is the defect the row existed to find, and it
took the third run to find it: the first two saw nothing.

## What this does not prove

- One machine, one compiler, one Windows 11 install. Nothing here ran on Linux:
  the POSIX branch of `run-tests.sh`, the sanitizer jobs and the glibc stage are
  unproven on this tree (backlog row 154).
- `RUN_VALGRIND`, `SANITIZE` and the glibc bound are POSIX-only and were not run.
- The Vulkan validation layer stays `NOT VERIFIED` in these runs: no
  `VK_LAYER_PATH` with `VkLayer_khronos_validation.json`. The SDK was installed
  later the same day and the layer then ran clean
  ([`../2026-12-14-windows/vulkan-validation-layer-installed-sdk.log`](../2026-12-14-windows/vulkan-validation-layer-installed-sdk.log)).
- The inference template's CUDA halves stay `NOT RUN`: the bundle ships no
  provider, because cuDNN 9 and the NVIDIA licence texts are not on this machine.
- Three runs say the same answer three times. They do not say the machine is the
  only one that gives it.
