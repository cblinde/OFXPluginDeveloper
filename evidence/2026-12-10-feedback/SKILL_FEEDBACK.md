# SKILL_FEEDBACK — building `PenGPT.ofx` (OpenFX generator, ONNX Runtime, Windows)

Self-contained report for whoever maintains the **OFXPluginDeveloper** skill. It records
the environment, what the skill got right, every gap that cost real time here, and
copy-paste-ready replacement material. Nothing in this file depends on the rest of the
repository, so it can be read on its own.

## Contents

| Section | What it holds |
|---|---|
| 1 Environment | OS, host, SDK compiler, runtime, model |
| 2 What the skill got right | five notes that saved real time |
| 3 Gaps G1-G7 | the seven misses, each with evidence and replacement text |
| 4 Proposed new sections | the eight sections the skill should gain, in skill order |
| 5 Verification matrix | what was run here, with results (counts are the day of the run) |
| 6 Changelog paragraph | one paragraph for the skill's changelog |
| 7 Second pass (sketch model) | the shared text tower, per-layer bisection, two sampling streams |
| 8 Third pass (user data, 2026-12-08) | **superseded 2026-12-10**: the feature was removed; the lessons stay |

Section 8 is history. Section 8.10 (the GPU reversal) is current, and its numbers are the
ones to reuse. Every count in this file was refreshed on 2026-12-10 from `build.bat`.

A feature that has left the tree stays in this file for what it taught. Only its stale
numbers are refreshed and its section is marked superseded; nothing is deleted, because the
next plug-in will meet the same problems.

---

## 1. Environment this was written against

> First pass, 2026-12-06. Still current.

| | |
|---|---|
| OS | Windows 11 x64 |
| Host | DaVinci Resolve Studio 21.2 (`E:\Program Files\Blackmagic Design\DaVinci Resolve`) |
| OFX SDK | 1.4, `C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\OpenFX` |
| Compiler | MSVC 19.50 (VS BuildTools 18, toolset 14.50), CMake 4.4.4, Ninja |
| Shell used to drive it | Git Bash (POSIX) calling `build.bat` through `cmd //c` |
| Runtime | ONNX Runtime 1.20.2 GPU wheel, loaded as `onnxruntime-ofx.dll` — **now the CPU provider only, §8.10** |
| GPU | RTX 3060 12 GB, CUDA 12 + cuDNN 9 (the copies Resolve ships) — **only used for the measurements in §8.10; the plug-in no longer has a GPU path** |
| Model | PenGPT 6M handwriting, packed `.npz` weights, converted to ONNX here |

---

## 2. What the skill got right (and why it mattered)

> First pass, 2026-12-06. Current.

1. **Private ONNX Runtime loading.** "Never import `onnxruntime.lib`; the host ships its
   own copy" is the single most important note. Resolve 21 ships `onnxruntime.dll`
   1.13 next to `Resolve.exe`; a normal link would have bound the plug-in to 1.13 and
   crashed on the 1.20 C API. `ORT_API_MANUAL_INIT` + `Ort::InitApi` + a renamed DLL
   worked exactly as described.
2. **Provider order and CPU fallback.** "CUDA in a `try`, CPU as the fallback, report
   which one is live" produced a plug-in that still works on machines without CUDA and
   tells the user why.
3. **Resolve's rejection of OFX 1.5.1 properties.** The warning about
   `kOfxImageEffectPropCPURenderSupported` returning status 4 and the effect never
   rendering was accurate; avoiding all 1.5.1-only properties kept the effect visible.
4. **Blacklist / plug-in cache handling.** The advice to clear Resolve's plug-in cache
   after replacing a build is correct and is now scripted (`tools/clear-ofx-cache.bat`).
5. **`OFX_PLUGIN_PATH` for development.** Setting it per-process in a launcher instead
   of touching the registry is the right pattern; it is what `tools/run-resolve-pengpt.bat`
   does.

---

## 3. Gaps, with the evidence from this build

> First pass, 2026-12-06. Current, except the CUDA advice in G3, which the note there marks
> superseded.

### G1 — No generator example, and RoD for a generator is undocumented

Every example in the skill is a filter or a transition: source clip in, image out. A
stroke generator has no source clip, so the two questions that block you are "what
clips may I declare?" and "where do I get the image size for `getRegionOfDefinition`?".

**Replacement text (proposed section "Generator plug-ins"):**

> A generator (category `kOfxImageEffectContextGenerator`) mandates exactly one clip:
> the output. Any *other* clip it declares must be optional
> (`ClipDescriptor::setOptional(true)`), and hosts are allowed not to connect it.
> `fetchClip()` in the OpenFX C++ support library **throws** when the clip is not
> declared — it does not return null — so a filter-shaped constructor crashes a
> generator. Declare the optional source clip in *both* contexts and let
> `isConnected()` decide at render time.
>
> There is no project size in `describeInContext`. Ask the host per render:
>
> ```cpp
> bool MyGen::getRegionOfDefinition(const RegionOfDefinitionArguments&, OfxRectD& rod) {
>     OfxPointD size = getProjectSize();               // pixels
>     double par = getProjectPixelAspectRatio();       // > 0
>     rod = {0.0, 0.0, size.x / par, size.y};
>     return rod.x2 > 0.0 && rod.y2 > 0.0;             // false ⇒ host uses the clip
> }
> ```
>
> Return `false` when the size is unknown: a generator has no clip to fall back to, and
> hosts handle the "unknown" answer better than a zero-sized RoD.

**Evidence:** `src/plugin_entry.cpp` (`describeInContext`, `getRegionOfDefinition`).
Without declaring `Source` in the generator context, `fetchClip()` threw
`OFX::Exception::HostInadequate` from the constructor and Resolve never listed the
effect.

### G2 — `.npz` (or `.pt`) weights → ONNX without PyTorch

The skill assumes an ONNX file exists. Model releases increasingly ship packed NumPy
archives; building the graph yourself with `onnx.helper` is very doable and needs no
Torch, but the failure modes are specific.

**Replacement text (proposed section "Building an ONNX graph from NumPy weights"):**

> Split the model where the *cache* is: one graph for the prompt (run once), one graph
> for one autoregressive step (run N times). Pass the KV cache as explicit
> `[H, T, hd]` inputs/outputs instead of building `If`/`Scan`; the driver then keeps
> two flat buffers per layer and swaps them per step.
>
> Three mistakes that cost hours:
>
> - **Attention value path.** `softmax(scores)` comes out as `[H, T, T]`; the value
>   matmul needs `[H, 1, T]`. Transpose before `MatMul`, or the model silently produces
>   plausible-looking garbage.
> - **Shape metadata.** Build every initializer from the actual array (`onnx.numpy_helper.from_array`)
>   and set the graph inputs' `dim_param`, not just names; ORT's shape inference will
>   otherwise fuse wrong and the error surfaces as a rank mismatch at run time.
> - **Metadata.** Put token tables, merge rules, writer names and the source hash in
>   `ModelProto.metadata_props`. The plug-in then needs exactly one file and cannot get
>   out of sync with a sidecar.
>
> Gate the conversion with a parity script *before* touching C++: drive the exported
> graphs from Python with the same greedy loop as the reference implementation and
> compare full decoded geometry (`atol=1e-6`), not just the first few tokens.

**Evidence:** `scripts/export_onnx.py`, `scripts/verify_parity.py`; the transposed-value
bug produced identical-looking token prefixes before parity caught it.

### G3 — "Bundle the runtime" is not enough: Resolve already loaded a different one

The skill says to rename and load privately. What it does not discuss is the *bundle
budget* and the CUDA provider's own dependency resolution:

- `onnxruntime_providers_cuda.dll` was **712 MiB** in the 1.20.2 wheel (not the ~40 MB
  the docs imply). Dropping it in turned a 30 MB bundle into 800 MB in that build (the
  shipping bundle is now 765 MB because it carries both models; the provider is still
  optional). Make it optional
  (`PENGPT_BUNDLE_CUDA`) and document that Resolve's own cuDNN 9 / cuBLAS 12 / cuFFT 11
  satisfy the provider's imports when they live beside `Resolve.exe`.
- The `LOAD_LIBRARY_SEARCH_*` flags **reject a relative path** with
  `ERROR_INVALID_PARAMETER` (87). Call `GetFullPathNameW` first:

```cpp
std::string full = dll_path;
wchar_t buf[4096];
DWORD n = GetFullPathNameW(toWide(dll_path).c_str(), 4096, buf, nullptr);
if (n > 0 && n < 4096) full = toUtf8(std::wstring(buf, n));
HMODULE lib = LoadLibraryExW(toWide(full).c_str(), nullptr,
                             LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR |
                             LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
```

- A missing provider must be a *reported fallback*, not an error. ORT's own message is
  multi-line and truncated (`provider_bridge_ort.cc:1539 … LoadLibrary failed with
  error 126`); clean it before showing it in a host parameter.

> **Superseded for small graphs (2026-12).** The optional provider was removed after
> measuring: 712 MiB of bundle to be 2–7x *slower* per page. §8.10 has the measurement and
> the rule to apply instead ("measure, then default to CPU"). The DLL-loading details below are still
> correct for anyone who does ship a provider.

**Evidence:** error 87 appeared only when the test passed `build/onnxruntime.dll`
(relative) instead of an absolute path; the same call succeeds with an absolute path.
`EngineConfig::cuda_dll_dir` + `preloadCudaLibraries()` exist because the provider does
not search `Resolve.exe`'s directory by itself when the runtime lives in a bundle.

### G4 — Parity harness: compare against the reference *implementation*, not the graphs

The skill's testing section stops at "render a frame and look at it". For a transformer
that is not enough: infinite valid outputs all look plausible. What actually caught bugs
here:

1. **ONNX vs NumPy token parity** (4 fixed prompts, greedy): catches graph errors.
2. **C++ engine vs reference geometry golden** (point count, per-pen-run count, total
   pen length): catches driver errors the Python parity cannot see. This is the one that
   found a real bug — the C++ sampler was re-splitting the *prefix* tokens into words, so
   every second chunk repeated a word (`The quick quick brown`). Points 564 vs 513, and
   the eye could not tell.

**Replacement text (proposed section "Verifying a model-backed plug-in"):**

> Three layers, each cheap:
>
> 1. *Graph parity*: exported graph vs reference implementation, greedy, decoded
>    geometry, `atol 1e-6`.
> 2. *Driver golden*: a text file with `strokes`, `points`, `length`, `bbox` for one
>    fixed prompt, produced by the reference implementation and compared by the C++
>    test binary. Exact counts for points/strokes; ~1 % on length (resampling).
> 3. *Raster self-test*: geometry → pixels, per bit depth, with synthetic strokes so the
>    expected coverage is known.
>
> Keep the golden in the repository and regenerate it with a script; never hand-edit it.

**Evidence:** `scripts/make_golden.py` → `tests/goldens/hand_page.txt` →
`tests/core_tests.cpp`; the golden prints `words=4 strokes=9 points=504 length=7.234952`.

### G5 — Windows/MSVC traps that cost build cycles

Worth a short "known traps" list in the skill's build section:

| Trap | Symptom | Fix |
|---|---|---|
| `far` is a Windows macro | `error C2513: 'float': no variable declared before '='` inside geometry code | rename the variable (`dist`) |
| `Ort::Value` has no default constructor | `error C2512` from `<xmemory>` when you `resize()` a `std::vector<Ort::Value>` | `emplace_back(nullptr)`, then assign by index, or `push_back` in order |
| `Ort::Session::Run` argument order | "no overloaded function could convert all the argument types" | it is `(options, in_names, in_values, in_count, out_names, out_values, out_count)` — values before count for outputs too |
| Git Bash's `find` on PATH | `cmd`'s `find /c` silently becomes GNU `find` and walks all of `C:` (a 5-minute hang) | avoid `find` in `.bat`; use `findstr` |
| `LoadLibraryExW` + relative path | Win32 error 87 | absolute path (see G3) |
| `dumpbin` unavailable in the agent shell | export checks silently skipped | run them inside the `.bat` that calls `vcvars64.bat` |

### G6 — Host-less verification of the artifact

The skill's manual checklist is fine, but three checks can be automated without Resolve
and catch most packaging mistakes:

1. `dumpbin /exports PenGPT.ofx` → exactly `OfxGetNumberOfPlugins` and `OfxGetPlugin`.
2. `dumpbin /dependents PenGPT.ofx` → must **not** contain `onnxruntime.dll`.
3. A tiny probe that `LoadLibraryExW`s the built `.ofx`, calls `OfxGetNumberOfPlugins`
   and `OfxGetPlugin(0)`, and asserts `pluginApi == kOfxImageEffectPluginApi`,
   identifier, version and a non-null `mainEntry`.

**Evidence:** `tests/ofx_probe.cpp`, 17 checks today, part of `build.bat`.

### G7 — Resolve-specific behaviours worth stating as rules

- Define the source clip as **optional in every context**, even generator: `fetchClip`
  throws otherwise (G1).
- Do not extend the image's written area beyond `args.renderWindow`; Resolve's tiled
  renderer will call you with sub-windows and the offsets are
  `(rw.x1 - bounds.x1) * bpp + (rw.y1 - bounds.y1) * rowBytes`.
- `rowBytes` may be **negative** (bottom-up). Test it; the raster self-test has a check
  that a negative pitch renders identically.
- Keep `setSupportsTiles(false)` for a generator that composes a whole page: tiled
  evaluation multiplies inference cost for no benefit, and multi-resolution would need
  re-layout per level.

---

## 4. Proposed new reference sections (in skill order)

> First pass, 2026-12-06. Still the recommendation.

1. **"Generator plug-ins"** — clips, RoD, optional input, no source image; G1 snippet.
2. **"Asset and user-data plug-ins"** — a plug-in that draws files the user supplies: the
   string-plus-status selection (§8.1), error reporting from a render (§8.3–8.4), write
   paths that are per-user (§8.5), and validating what it reads (§8.8).
3. **"Thread safety under `eRenderInstanceSafe`"** — what the flag promises the host, and
   which state therefore needs a lock (§8.2).
4. **"Building an ONNX graph from NumPy weights"** — G2, with the softmax-transpose,
   metadata and KV-cache notes.
5. **"Model assets in a bundle"** — path resolution (`moduleDirectory()` →
   `../../Resources`), the 712 MiB CUDA provider, optional bundling, licenses ledger.
6. **"Verifying a model-backed plug-in"** — the three-layer test pyramid (G4) plus the
   golden-file pattern with exact/approximate comparisons.
7. **"Host-less artifact checks"** — exports, dependents, `LoadLibraryExW` probe (G6).
8. **"Windows build traps"** — the table in G5.

---

## 5. Verification matrix (what was actually run here)

> Runs of 2026-12-06, counts refreshed 2026-12-10. The CUDA rows are history.

The CUDA rows in this table were run before the provider was removed (§8.10); they are kept
as the measurement that led to the removal, not as a description of the current build.

| Check | Command | Result |
|---|---|---|
| Graph parity vs NumPy reference | `.venv/Scripts/python.exe scripts/verify_parity.py` | 4/4 cases matched, 623 step-graph calls, ONNX faster (0.53 s vs 0.77 s) |
| C++ engine vs reference golden | `build/pengpt_core_tests.exe …` | 24/24 checks: load, writers, generation, determinism, 9 strokes / 504 points / length within 0.1 % of the reference, three bit depths, reveal, cache, failure paths |
| Rasteriser self-test | `build/raster_selftest.exe` | 79 checks, 19 800 segments on 1080p in 69.7 ms |
| Artifact probe | `build/ofx_probe.exe …\PenGPT.ofx` | 17 checks: loads, two plug-ins, `OfxImageEffectPluginAPI`, 1.0 and a non-null entry point for each, under `com.cblinde.pengpt.handwriting` and `com.cblinde.pengpt.sketch` |
| Exports / imports | inside `build.bat` (`dumpbin`) | exactly two OFX exports; no `onnxruntime.dll` import; model + runtime present in bundle |
| CUDA session | `pengpt_core_tests.exe … cuda` with `PENGPT_CUDA_DIR` = Resolve's folder | `provider=CUDA (device 0)`, 24/24 checks, geometry identical to CPU (9 strokes / 504 points, 0.1 % length delta) |
| CPU fallback path | same test with the CUDA provider DLL absent | `CPU (fallback: … LoadLibrary failed with error 126 …)` — reported, not fatal |
| Render inside Resolve | — | **not run by the agent**; manual checklist in `docs/TESTING.md` |
| Sketch (54M) model | `pengpt_core_tests.exe --sketch …` | 11 checks: loads with its text encoder and tokenizer, 15 strokes / 1064 points / length within 0.05 % of the reference, deterministic, rasterises (~31 s per page on CPU) |
| Sketch graph parity | `.venv/Scripts/python.exe scripts/verify_parity.py --sketch` | 5/5 cases matched, 1618 step-graph calls, tokens identical to `Pen.raw` |
| Text tower parity | `.venv/Scripts/python.exe scripts/export_text_encoder.py --validate` | worst max abs delta 0.000000 across six prompts (bit-exact at float32) |
| Tokenizer parity | `.venv/Scripts/python.exe scripts/bpe_ref.py` | 12/12 corpus strings identical to the HuggingFace fast tokenizer |

---

## 6. One-paragraph summary for the skill's changelog

> First pass, 2026-12-06.

> Building a working OpenFX *generator* on ONNX Runtime on Windows adds four things the
> skill did not cover: (a) generator clips/RoD and `fetchClip`'s throwing behaviour,
> (b) constructing ONNX graphs from NumPy weights and the parity gate that must precede
> any C++, (c) the bundle-vs-host runtime problem in full, including the 712 MiB CUDA
> provider and `LOAD_LIBRARY_SEARCH_*` needing an absolute path, and (d) a three-layer
> verification pyramid whose middle layer — a golden geometry file produced by the
> reference implementation and compared by the C++ test — catches bugs that both the eye
> and the Python parity harness miss.

---

## 7. Second pass: a model whose text conditioning is a shared text tower

> Second pass, before 2026-12-08. Current.

Shipping the 54M sketch model added a case the skill did not have — a second model in
the same plug-in whose prompt is not bytes but an embedding produced by a large text
tower — and three lessons that cost most of the debugging time:

1. **Build the tower's graph from the archive, not from PyTorch.** `onnx.helper` plus
   numpy is enough for a 27-layer encoder: quantised weights stay int8 as
   `DequantizeLinear(axis=1)` initialisers (540 MB instead of 1.5 GB), LayerNorm maps to
   the fused `LayerNormalization` op, and the 256 000-entry id remap is a `Gather`.
   Validate with `--validate` against the upstream implementation before writing a line
   of C++.
2. **Bisect the graph, do not guess.** A wrong elementwise gate (GELU written as
   `0.5*(1+tanh(...))`, missing the leading `x`) produced a graph that loads, runs, and
   returns a normalised vector — just the wrong one (cos 0.83). Dumping `dbg_emb`,
   `dbg_l0`, `dbg_ln1`, `dbg_q`, `dbg_attn`, `dbg_n2`, `dbg_mlp` and comparing each with
   a numpy re-implementation of the same layer located it in one pass; the script is now
   `scripts/debug_text_encoder.py`. Lesson: for a transformer graph, compare *per-layer
   intermediates*, never only the final output.
3. **A second sampling stream is a refactor, not a branch.** Classifier-free guidance
   doubles the KV cache and halves the bug surface if the step loop is written over
   `S` streams from the start. The C++ engine now keeps `[buffer][stream][layer]`
   caches; the single-stream handwriting path runs through exactly the same code with
   `S = 1`, and its golden (9 strokes / 504 points) is unchanged — which is the
   regression test that proves the refactor did not touch it.

Also worth recording: for the sketch model the **CPU provider is faster than CUDA**
(31 s vs 50 s per page) because each token is a tiny graph and the 54M model's KV cache
is copied per stream; "CUDA is available" is not the same as "CUDA is quicker" for a
small autoregressive loop. And a tokenizer must be diffed against the reference on a
corpus (`scripts/bpe_ref.py`, 12/12 strings) before it is trusted: the missing `<eos>`
after the post-processor is invisible in ids[0..n] but changes the conditioning vector.

---

## 8. Third pass: user-supplied data, and removing the GPU again

> **Third pass, 2026-12-08. Superseded 2026-12-10.** The whole user-supplied path was
> removed at the user's request: the **Your Handwriting** group, the `strokes_norm` reader
> and library, the `strokes_norm_gen` converter and its instructions, `docs/HANDWRITING.md`
> with its pictures, and the asset tests with their fixtures. The lessons below still hold,
> which is why the section stays: a choice menu cannot grow options after `describe`,
> `eRenderInstanceSafe` is a thread-safety contract, a failing render must write no
> parameter and no pixels, `POST_BUILD` refreshes a bundle copy only when its target
> relinks, and `robocopy /E` keeps files a later build stopped shipping. Read 8.1 to 8.9 and
> 8.11 as the record of a feature that no longer exists; 8.10 (the GPU reversal) is current.

The plug-in grew a second ink source — a `strokes_norm` asset traced from the user's own
handwriting instead of a page from the model — and that path produced the most OFX-specific
lessons of the build. It also reversed G3: the CUDA provider is gone, not optional.

### 8.1 A choice parameter cannot grow options after `describe`

Resolve builds a choice menu from the descriptor and never asks again, so "list the files in
this folder" cannot be a choice parameter. The pattern that works:

> Keep a `StringParam` for the selection and write the folder listing into the (disabled)
> `StringParam` Status field, refreshed by a push button. The user types or pastes the name;
> an empty value means "the first file found". Say in the hints that the list is in Status,
> because a user who expects a dropdown will not look there.

**Evidence:** `reportAssets()` in `src/plugin_entry.cpp`; scenario J asserted the listing
after **Refresh**. Both were removed on 2026-12-10. A dynamic menu would need the descriptor to change after
`describeInContext`, which no host honours.

### 8.2 `eRenderInstanceSafe` is a thread-safety contract, not a permission slip

Advertising `eRenderInstanceSafe` tells the host that `instanceChanged` may run **while a
frame renders**. Everything shared between those two threads then needs a lock:

- a `std::shared_ptr<const StrokeSet>` published by the render path and read by a Save button
  is undefined behaviour without a mutex, and a double-free when the two pointers differ;
- a file library whose `refresh()` clears vectors the render thread is iterating is the same
  class of bug, even if the vectors "almost never" change.

The ONNX `Engine` was already safe because every entry point takes one mutex; the plug-in's
own caches were not. Lesson: one owner and one lock per piece of cross-thread state, and a
comment in the header saying which thread writes it.

### 8.3 A failing render must write nothing at all

Two separate rules, both easy to break:

1. **No parameters.** A `setValue` from `render`/`beginSequenceRender` marks the instance
   dirty, and a host that reacts by re-requesting the frame loops forever. Keep writes to
   creation, `instanceChanged`, push buttons and overlay drags.
2. **No pixels.** The host buffer arrives uninitialised. If the plug-in cannot draw (missing
   asset, unparsable file) it must fail the frame, not paint paper over whatever was in
   memory — otherwise the blank frame ships and the mistake is never noticed.

Test it without a host: fill the destination with a sentinel no legitimate render can
produce, run the render that must fail, and assert every sample is still the sentinel. The
harness needs a `fill` argument for that (`tests/testkit/ofx_host.cpp`); with the default 0 a
blank render is indistinguishable from an untouched buffer.

### 8.4 Error reporting from a render: V1 message, and capture it in the tests

`sendMessage(eMessageError, id, text)` uses `kOfxMessageSuite` V1 and works everywhere. The
*persistent* variants need a V2 suite that the bundled support library never fetches, so
calling them throws `kOfxStatErrUnsupported` out of whichever callback used them. A
user-visible reason therefore travels as a V1 message plus a log line — and the message must
quote the thing that is wrong (`no stroke asset named "x"`, `… ends inside stroke 0`), not
just say "failed".

Test harnesses should record the V1 text (`Host::lastMessage()` here) and clear it before
each render, or a silent failure after a speaking one satisfies an assertion with the old
message.

### 8.5 Anything the plug-in writes must be per-user and created first

The default write target for "save this page as an asset" was the first folder in the search
list, which on an installed bundle is under `C:\Program Files\Common Files\OFX\…` — read-only,
so the documented "press Save with an empty path" failed with `cannot write …`. Two rules:

- resolve a default write target to `%USERPROFILE%\Documents\…`, never the install directory,
  and `std::filesystem::create_directories` it before the first write (the converter did, the
  save path did not);
- when one file has a binary twin (`.bin` + `.json`), derive the second path instead of
  reusing the variable: passing the `.bin` path to the JSON writer replaced the binary with its
  own description, and the reader then said "bad magic".

### 8.6 Packaging: `POST_BUILD` fires on relink, not on content change

A bundle copy of a non-source file (a converter `.exe`, an instructions `.txt`) is only
refreshed when the target it hangs off relinks. A docs-only edit left a stale
`Your-Handwriting.txt` inside the bundle, and nothing noticed because the plug-in never reads
it. Use a target that always runs:

```cmake
add_custom_target(pengpt_stage_converter ALL
    COMMAND ${CMAKE_COMMAND} -E copy_if_different $<TARGET_FILE:strokes_norm_gen> ${BUNDLE_ARCH}/strokes_norm_gen.exe
    COMMAND ${CMAKE_COMMAND} -E copy_if_different ${PENGPT_ROOT}/tools/strokes_norm_gen/YOUR_HANDWRITING.txt ${BUNDLE_RES}/Your-Handwriting.txt
    COMMENT "Staging strokes_norm_gen and its instructions in the bundle")
add_dependencies(pengpt_stage_converter strokes_norm_gen)
```

`copy_if_different` makes an unchanged build a couple of stat calls. Assert the shipped files
in the build script as well (models *and* the converter and its instructions): a file missing
from the bundle is invisible until a user goes looking for it.

### 8.7 Installer: mirror the binary folder, merge the data folder

`robocopy /E` only adds and overwrites, so a file a later build stopped shipping — a 712 MiB
CUDA provider here — stays installed forever. `/MIR` for `Contents\Win64` (binaries are
exactly what the build produced) and `/E` for `Contents\Resources` (the user's own converted
assets live there).

### 8.8 Reading files the user supplies

The reader is reachable with anything: a truncated copy, a hand-edited file, a `.bin` from
another tool. Two cheap gates:

- validate everything — magic, version, count limits, per-coordinate limits, no trailing
  bytes — and return `false` with the reason, never a half-loaded set;
- fuzz it in the console suite: four truncations of a valid file plus a few dozen random
  samples, half of them carrying the magic, all of which must be refused. That is twenty
  lines, and it is the difference between "the reader is careful" and "the reader has been
  tested".

### 8.9 Cache derived data by library pointer identity

When a library already caches a `shared_ptr<const NormSet>` and returns the same pointer until
the file changes, a derived conversion (normalised strokes → `StrokeSet`) can be cached beside
it and reused when the two pointers are equal. Holding the source pointer guarantees the
address cannot be reused by a different file, so pointer identity is a safe key. A by-path
read stays uncached on purpose, so editing the file outside the plug-in shows up next frame.

### 8.10 The GPU reversal: measure first, and keep the numbers

The skill's advice was to ship the CUDA provider as an option. Measured here on one machine
(Intel i7-8700K, RTX 3060, same harness and prompts), the CPU was **faster on both models**:

| | Handwriting page (6M) | Sketch page (54M) |
|---|---|---|
| CPU, the provider that ships | 0.4 s | 31 s |
| CUDA (RTX 3060) | 3.0 s | 45 s |

| Artifact | Size |
|---|---|
| `onnxruntime_providers_cuda.dll` | 712 MiB |
| bundle without / with it | 765 MiB / 1.5 GiB |

A page is ~100 tiny steps with host-side sampling, so per-step launch and copy costs dominate
and the GPU never amortises them; on the sketch model the KV cache is copied per stream,
which adds to the loss. The rule for the skill: default a small autoregressive graph to the
CPU provider, offer a GPU path only as a separate download if a measurement beats the CPU
baseline on that machine, and write down the machine, the prompts and the numbers
(`docs/ARCHITECTURE.md`, "Execution: CPU only"). The provider is out of this plug-in for
good now, so this section is no longer a description of it - the measurement is the part
worth carrying into the skill, and the reversal is the lesson: a provider that sounds free
is not free until it has been timed.

### 8.11 Overlay drags must clamp to the declared range

The draggable box clamped its parameters to `-1..2` while the fields advertise `-1..1`, so a
drag past the frame edge stored a value the parameter's own range forbids — and a host that
clamps on read makes the overlay jump back on the next draw. Clamp overlay writes to exactly
the descriptor's limits, and test a drag past the edge: scenario G drags the left edge to
-2000 px and expects exactly `-1.0`.

### 8.12 Verification of this pass

| Check | Result |
|---|---|
| `build.bat` (configure, build, bundle, all suites, both nodes) | exit 0, **687 PASS / 0 failures** (refreshed 2026-12-10) |
| Bundle size and contents | 765 MiB; `Contents\Win64` holds two binaries (module, runtime) |
| Asset error paths (missing name, truncated `.bin`) | frame fails, message from the reader, destination buffer keeps every sentinel sample |
| Asset reader fuzz | 4 truncations + 64 random samples, all refused |
| Save page as asset round trip | 52 strokes written, drawn back by absolute path (14 926 ink px) |
| Asset mode with no model | no `loaded` line in the log; the frame comes from the asset |
| Resolve behaviour | **not observed**; no frame was rendered inside the host |

Changelog paragraph for this pass:

> A plug-in that draws the user's own data instead of the model's output needs four things
> the skill did not cover: a string-plus-status selection, because choice menus cannot grow
> options after `describe`; either a lock or no shared state across the
> `eRenderInstanceSafe` boundary; a failing render that reports through the V1 message suite
> and leaves the host's buffer untouched; and per-user write paths that are created before
> use. Two packaging traps come with them — `POST_BUILD` only refreshes bundle copies when the
> target relinks, and `robocopy /E` keeps files a later build stopped shipping. And G3's CUDA
> advice is superseded for small autoregressive graphs: measure, then ship the CPU provider
> by default.
