# External feedback, 2026-12-13: what was checked here, and what happened

Two reviews arrived together. Both are kept verbatim beside this file:

- [`skill-feedback-2026-12-13.txt`](skill-feedback-2026-12-13.txt) - PenGPT, an
  ONNX-backed handwriting generator on Windows, CPU only. Its third round; the
  first two were consolidated on 2026-12-10 in
  [`../2026-12-10-feedback/consolidation.log`](../2026-12-10-feedback/consolidation.log).
- [`SKILL_FEEDBACK.md`](SKILL_FEEDBACK.md) - OFX Motion Blur, a temporal CUDA
  effect with a real Resolve Studio run behind it, plus its 13 December handover
  from an external review.

Both copies are verbatim except for two proposed file names that the review put
in backticks: they are written as `references/` plus the name, because
`tools/check-docs.py` refuses a backticked path that does not exist yet, and the
backlog rows below are what will create them.

Every claim below about **this** tree was checked here before it was written.
"Already covered" names the file and line that already said it, because a review
describes another project and not this repository.

---

## 1. Confirmed, and fixed in this pass

| # | The claim | What the tree actually had | What changed |
|---|---|---|---|
| 2 | The contract cannot grade a spatially aware plug-in except through `--reject-property` | no `--spatial-aware` anywhere (`--reject-property` was the only path); the check expected `"true"`, which is the per-pixel answer | `--spatial-aware` added: expects the property unset or `"false"`, and skips the thumbnail comparison *by name* because that hint asks a spatial effect to leave its neighbourhood out. Documented in `references/roi-tiling-and-render-hints.md` section 2 |
| 3 | `build.bat Relase` builds unoptimised and exits 0 | five of the six `build.bat` files already refused an unknown name (`echo error: unknown configuration`); `templates/minimal-cuda-ofx/build.bat` took `%~1` as the build type and handed it to `CMAKE_BUILD_TYPE`, which Ninja accepts while adding no optimisation flags | `minimal-cuda-ofx` now carries the same four-line block the other five had, so the shape is identical in all six and no file gained a second copy. The review's "reports success without a bundle" is not true of this tree: the install step still produces one, so only the optimisation half was wrong |
| 4 | `ofx_bundle_install_rule` installs into `Contents/` when called on its own | `cmake/OpenFXBundle.cmake:64` exports `_ofx_arch_dir` by `PARENT_SCOPE` only, and the install rule reads it at `:75`. Called alone it is empty and both configure and build report success | a `FATAL_ERROR` names the missing `ofx_bundle_layout` call |
| 5 | "What thread safety costs" was not written down for an instance that holds an engine | `references/ofx-lifecycle-and-threads.md` section 2 had the three declared levels and the measurement, and no member-by-member list | seven questions added there, ending with "unload clears everything that belonged to the model" |
| 6 | The cache-key test should be miss / hit / hit / miss, not a timing | `references/performance-model.md` section 2.8 had the four properties of a key and "count builds, do not time the render", and no shape for the check | the four-render proof added, including the rounding case (a control stored in milli-units, a 0.0004 wobble, the same product) |
| 7 | A preset file needs a round-trip check | no rule anywhere, and no template carries one | `references/generators.md` section 9 states the five rules and the visibility case; the missing template feature is backlog row 150 |
| 8 | Harness traps cost a build each | two of the four were already true of this tree | `references/testing-layers.md` section 19 records all four and says which two this harness already does |

## 2. Already covered by this tree, so no change

- **`eRenderInstanceSafe` as a contract, not a permission slip.**
  `references/ofx-lifecycle-and-threads.md` section 2 and
  `references/testing-layers.md` section 8, added on 2026-12-10
  (`../2026-12-10-feedback/consolidation.log`).
- **A parameter is set by value, never by pointer.** `testkit/fake_host.cpp:1095`
  says so in the reader itself, and `paramSetValueFn` reads scalars from the
  varargs list.
- **A write must reach `changedParam` through the host.** `FakeHost::setParam`
  already sends `kOfxActionInstanceChanged` (`testkit/fake_host.cpp:3181`), so the
  review's "the harness needs `notifyInstanceChanged`" is already true here.
- **`OfxGetPlugin` bounds guard.** In every template, measured in
  `../2026-11-30-feedback/` ("OfxGetPlugin(count) is NULL", "OfxGetPlugin(-1) is
  NULL").
- **`extern "C"` on the launcher definition.** `references/ofx-lifecycle-and-threads.md:244`
  names both `Kernel.cuh` and `Kernel.cu`.
- **A default `CUDA_ARCHS` that cannot run on a newer card.** `README.md:327` records
  the real default, `75;80;86;89;90` plus `100;120` on CUDA 12.8 or newer, PTX
  included. The `86` the review objects to is the single-card command in
  `tests/resolve/matrix.py:27`, which is a test rig, not the default.
- **A bottom-up image.** `SKILL.md` ground rule 3, `references/checklists.md` B2
  and `references/pixel-formats-and-pitch.md` state the data pointer, the per-view
  bound and the signed arithmetic.
- **Advertise a GPU render only when the device answered.** The templates branch on
  the host's per-render int (`args.isEnabledCudaRender`), which is what
  `SKILL.md` rule 1 and `references/host-detection-and-acceptance.md` require; the
  device probe itself is `tools/probe-env.py`.

## 3. Checked, and refused: the claim does not match this tree

- **"A harness that requires `kOfxStatOK` from `kOfxActionDescribe` refuses a
  conforming plug-in."** I made the contract accept `kOfxStatReplyDefault`, and
  `./run-tests.sh` refused it: the negative control `bad_status.ofx` is built to
  answer ReplyDefault, and the control's expectation is the harness failing it.
  With the relaxed check the control passed instead of the fault, the cycle ran
  on to `FAIL descriptor lists the requested context: "", ""`, and the run exited
  1. Describe is where parameters and clips are declared, so "I did nothing" is a
  broken plug-in here, not a conforming one. Reverted; the contract now carries a
  comment naming the control that measures it.

- **"`_putenv_s` in the harness does not reach the module."**
  `testkit/contract_main.cpp:1741` sets the render-record path *before*
  `LoadLibraryExW`, and the suite reads the record back, so on this platform and
  toolchain the module does see it. The same comment already warns that a
  variable set *after* the load can be invisible; that is the real rule, and
  `references/testing-layers.md` section 16 states it.
- **"`build.bat Relase` reports success without a bundle."** The bundle is still
  installed. The defect is the unoptimised module, which is what the fix names.
- **"The default is `CUDA_ARCHS=86`."** Not the template default (`README.md:327`);
  it is one command in `tests/resolve/`.

## 4. Confirmed but not done here, with an owner

| Row | Subject | Owner the row names |
|---|---|---|
| 150 | No template carries a preset file, so `generators.md` section 9 is a rule nobody runs | `templates/onnx-inference-ofx/` |
| 151 | A partition, mask or merge stage can pass a colour-bar suite | `references/testing-layers.md` section 11 |
| 152 | Review the plug-in before the host test | `references/checklists.md` section 1 |

Row 148 is closed in this pass: the document is
`references/temporal-effects.md`, routed from SKILL.md section 2.

Row 149 is closed in this pass: the rules are in
`references/hardening-and-crash-safety.md`, linked from the debugging page.

Two more items have a home and no row, because a sentence is enough and the
sentence is not yet written: `cudaMemcpy2DAsync` refuses a negative stride (walk
the rows instead) belongs in `references/cuda-streams-and-memory.md`; a launcher
status must never *be* `cudaGetLastError()` belongs with it.

## 5. What ran, and what did not

Run on 2026-12-13, this machine, with the edits in place:

| Check | Command | Result |
|---|---|---|
| The edited contract, full reference ladder | `templates/minimal-ofx/test/run-tests.bat` | build, artifact check, install, and **four contract passes at 124 / 124 / 124 / 96 checks, 0 failed**, `all Windows checks passed`, exit 0 **[V]** |
| `--spatial-aware` refuses the wrong declaration | the rebuilt `contract_test.exe` against the reference bundle, which declares `"true"` | exit 1 at `FAIL descriptor declares NoSpatialAwareness: "true"` (25 checks, 1 failed), so the flag changes the expectation; the same bundle without the flag is 88 checks, 0 failed **[V]** |
| The default path is unchanged | the same binary, the same bundle, no flag | **88 checks, 0 failed**, exit 0 **[V]** |
| The CONFIG whitelist | `build.bat Relase` then `build.bat` | the typo exits **2** with `error: CONFIG="Relase" is not Release, RelWithDebInfo, Debug or MinSizeRel`; the plain build exits 0 and its artifact check passes **[V]** |

The whole suite, after the describe revert:

| Check | Command | Result |
|---|---|---|
| Everything, once | `./run-tests.sh` | exit **0**: docs, provenance, shell, workflows; the template specs; five template ladders (`minimal-ofx`, `minimal-generator-ofx`, `minimal-cuda-ofx` on the device and again with `CPU_ONLY=1`, `minimal-opencl-ofx`, `minimal-vulkan-ofx`); `all Windows checks passed` on every one; **negative controls: every fault detected, the pattern still passes**; `check-bundles.py --depth-probe` over every built bundle; the tool self-tests **[V]** |
| The six `build.bat` files | `templates/minimal-ofx/test/run-tests.bat` calls `build.bat Release`; `templates/minimal-cuda-ofx/build.bat` and the inference template by hand | the small-cuda file had no whitelist and now refuses `Relase` with **exit 2** and `error: unknown configuration "Relase"`; the other five refused it before this pass; every ladder still builds with `Release` **[V]** |
| The bundle install guard | a two-line CMake project in the temp folder that calls `ofx_bundle_install_rule` alone | configure fails with `ofx_bundle_install_rule(gain): call ofx_bundle_layout(gain) first - without the arch directory the module installs into Contents/, not Contents/<arch>`, exit 1 **[V]** |

The first `./run-tests.sh` of this pass exited **1**, at the `bad_status` negative
control, and that is what refused the describe change in section 3.

Not run: `templates/onnx-inference-ofx` beyond its `build.bat` (no
`ONNXRUNTIME_ROOT` on this machine, so the suite prints `NOT VERIFIED` for it); a
spatial plug-in that would pass `--spatial-aware` (this tree has none, so only the
refusing half of the flag is measured); a host render; any second GPU; valgrind,
the sanitizers and the glibc bound, which are POSIX-only.
