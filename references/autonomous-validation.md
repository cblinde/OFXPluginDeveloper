# Autonomous validation strategy: what each layer proves

This document is the boundary table for the autonomous pipeline. It separates
the things that are easy to conflate: source checks, compilation, binary
validation, contract testing, GPU testing, host loading, host rendering, visual
validation, performance validation and production acceptance. A later layer
never upgrades a missing earlier layer, and a result label records the highest
layer that actually ran.

**Labels:** **[V]** verified in this repository; **[I]** inferred from the tree;
**[B]** external evidence; **[U]** not verified.

The detailed test layers with commands live in
[`testing-layers.md`](testing-layers.md); host evidence is in
[`verification-matrix.tsv`](verification-matrix.tsv); the engineering report
rules are enforced by `tools/factory.py` and the test harness in `testkit/`.

## 1. The layers, from cheapest to strongest

| Layer | What it proves | Does not prove | Existing command or tool | Evidence anchor |
| --- | --- | --- | --- | --- |
| Source validation | the spec is complete, links and docs are consistent, style and provenance checks hold | anything about generated binaries | `tools/check-docs.py`, `tools/factory.py` gates G1-G2 | `evidence/2026-12-29-usability/` logs and factory self-test |
| Compilation | the chosen toolchain can configure and compile the target | that the binary loads or renders | `build.sh`, `build.bat`, CMake | `test-runs-and-tools.md` |
| Binary validation | the produced `.ofx` has the expected exports, architecture, device code and dependencies | that a host accepts or runs it | `scripts/check-artifact.sh`, `testkit/check-ofx-artifact.bat`, `tools/check-runtime.py` | `testing-layers.md` §3 |
| Contract testing | the OFX life cycle and host protocol work against the shared fake host and its host profiles | commercial host behaviour | `testkit/` contract harness, template test runners | `testing-layers.md` §5 |
| GPU testing | kernels and device paths produce correct results on a real device, with streams and parity checks | host frame behaviour or another GPU | CUDA harness, OpenCL/Vulkan suites, `tools/check-parity.py` | `test-runs-and-tools.md` §1 |
| Host loading | a specific host version loads the bundle and lists the plug-in | that it renders the effect or outputs a correct frame | `testkit/verify-bundle.bat`, `tools/check-install.py`, `tests/resolve/` probes | `verification-matrix.tsv` |
| Host rendering | the host applies the effect and renders frames | that the pixels are semantically right without comparison | `tests/resolve/matrix.py`, Resolve scripts, `NatronRenderer` runs | `verification-matrix.tsv` |
| Visual validation | rendered output matches expected numeric properties and deterministic thresholds | semantic intent beyond the metrics, performance, other environments | `tests/fixtures/`, `tools/check-fixtures.py`, `tools/make-fixtures.py`, golden tests | `testing-layers.md` §6 |
| Performance validation | frame cost, cold start and scaling are measured reproducibly | correctness or compatibility | `tools/bench-frames.py`, `testkit/bench_main.cpp`, `tools/bench_ep.py` | `runtime-comparison.md` |
| Production acceptance | a named plug-in version is accepted in a named host/OS/GPU setup against written criteria | any other version, host, OS or GPU | host evidence row plus acceptance checklist | `checklists.md`, `verification-matrix.tsv` |

## 2. Result vocabulary

Every check row in a report uses one of these values, and the report keeps the
command, machine, timestamp and evidence path beside it:

| Value | Meaning | Rule |
| --- | --- | --- |
| `pass` | the check ran and met its criterion | must name the criterion and evidence |
| `fail` | the check ran and did not meet its criterion | must preserve the full log and failing check |
| `skip` | the check was intentionally not applicable, with a stated reason | never counted as a pass |
| `not-run` | the check did not run because a prerequisite or layer was absent | blocks any higher claim that depends on it |

Labels in prose stay `[V]`, `[I]`, `[B]` or `[U]`. `[V]` requires the exact
layer that ran; "built" is not "rendered", "loaded" is not "verified".

## 3. Deterministic metrics and test material

Numerical validation is mandatory where frames are compared:

- **Exact comparison** for bit-exact expectations where the contract allows it.
- **MAE and RMSE** with absolute floors per fixture; per-channel values name
  R, G, B or A.
- **PSNR and SSIM** where the existing fixture thresholds define them; a floor
  is committed in `tests/fixtures/thresholds.json` and re-measured by
  `tools/check-fixtures.py --measure` (per `testing-layers.md` §6).
- **Alpha and premultiplication** checked against the host convention in
  [`colour-and-alpha.md`](colour-and-alpha.md).
- **Spatial alignment and boundary** checks so a shifted or clipped frame fails
  (`tools/check-fixtures.py --compare --metrics-thresholds
  tests/fixtures/extended-thresholds.json --profile <name>` with `--max-shift`,
  boundary and temporal delta; the tool refuses to compare without thresholds or
  a profile; limits in `tests/fixtures/extended-thresholds.json`, evidence in
  [`checks.log`](../evidence/2026-12-29-parallel/checks.log))
  even when average error looks small.
- **Temporal consistency** for effects that read other frames, per
  [`temporal-effects.md`](temporal-effects.md).

Test material must cover odd and non-square resolutions (already includes
1919×1081 in host guidance), 4K and 8K where hardware permits, multiple bit
depths, alpha and premultiplication, gradients, high-frequency texture, padded
buffers, partial render windows and HDR values where supported. Existing
fixtures and generators are in `tests/fixtures/` and `tools/make-fixtures.py`;
new material is admitted with a committed expected value and a check that can
fail.

Visual inspection by a person or a model may supplement numeric checks for
visible seams, mirroring, missing regions, colour shifts or flicker. It never
replaces a deterministic check and never turns `not-run` into `pass`.

## 4. Host result rules

- A result is tied to host name, host version, operating system, plug-in
  version, GPU configuration, render path, tested pixel formats and parameter
  behaviour.
- A new row in `references/verification-matrix.tsv` is required for a new host
  result; prose elsewhere links that matrix instead of keeping its own count.
- Resolve Studio is the priority host, then Natron, Nuke and SCRATCH. No host is
  assumed equivalent to another: capabilities are probed, not inferred from the
  OFX API version.
- The plug-in must not receive a host-verification label because the host
  started successfully; that is at most host loading, and only with the host
  log showing the plug-in listed or loaded.
- Reproduction commands accompany each row so another machine can retry.

## 5. Performance validation rules

Measure cold start separately from steady state and record GPU, driver, plug-in
version and resolution. Cover initialization, model load, first-frame latency,
steady-state frame time, memory transfer cost and scaling where hardware
permits (see [`performance-model.md`](performance-model.md) and
[`runtime-comparison.md`](runtime-comparison.md)). A number without a command,
machine and log is `[U]`, not a claim. Do not compare numbers measured on
different devices as if they were one measurement.

## 6. Production acceptance checklist

Before a plug-in is called production-ready for a named environment:

1. The specification and acceptance criteria are recorded and did not change to
   fit the result.
2. Source, compilation and binary validation passed with logs.
3. Contract tests passed; device tests passed on the named GPU or are stated as
   not run.
4. Host loading and host rendering ran on the named host version and OS.
5. Deterministic visual checks passed with thresholds and evidence.
6. Performance numbers exist or the report states they are unmeasured.
7. Cleanup left user projects, plug-ins and preferences unchanged.
8. The final report names what was tested and what remains unverified.

A production acceptance result is scoped to that host, OS, GPU and plug-in
version. Other environments need their own run and their own matrix row.
