# Runtime comparison: what the exhaustive suite costs, and the same frame in four runtimes

Two questions get confused when a test suite grows. *Does it all still pass* is
answered by `./run-tests.sh` and recorded in [`testing-layers.md`](testing-layers.md)
§13. *What that costs, and how the four GPU paths compare on identical work* is a
different measurement, and it had no home: the check counts were in §13, the
per-frame numbers were wherever the argument that needed them lived, and nothing
put them side by side. This document does, on one machine on 2026-12-02, and every
number in §1 - the counts and the wall clock - comes from the same pass
(**[V]**, [`../evidence/2026-12-02-windows/suite-timings.log`](../evidence/2026-12-02-windows/suite-timings.log)).
Where a number is another section's, the row says so and repeats it only to make
the comparison possible.

## 1. The whole suite, timed

Warm build directories - every template had been built already, so the wall clock
below is the checks, not the compiler.

| Suite | Wall clock | Assertions | Verdict |
|---|---|---|---|
| docs: `check-docs.py` + its `--selftest`, `check-workflows.py`, `check-shell.sh` | 1.4 s | 36 documents and the scripts of that pass (four workflows at the time; `package.yml` came after this pass) | 0 problems |
| provenance: `check-provenance.py --self-test`, then the scan | 10.0 s | every source file with an SPDX line, every line of 45+ characters compared against the SDK, each allowlisted idiom re-checked against it | 0 problems |
| `minimal-ofx`: build, artifact, contract ×5, install/load | 18.5 s | 592 | `all Windows checks passed` |
| `minimal-cuda-ofx`: build, artifact, GPU harness, contract ×3 with `--cuda --cuda-stream`, the hybrid run, the `gpux` run, mode gates | 50.8 s | 516 + 128 + 104 | `all Windows checks passed` |
| `minimal-opencl-ofx`: build, path policy, artifact, contract ×3 + the forced-CPU pass, `opencl_suite` | 27.6 s | 372 + 100 + 29 + 38 | `OK: the OpenCL template passed on this machine` |
| `minimal-vulkan-ofx`: build, path policy, artifact, contract ×7 + device label, `vulkan_suite` | 51.1 s | 496 + 300 + 96 + 29 + 28 | `all Windows checks passed` |
| `onnx-inference-ofx`: `build.bat`, then `test/test.bat` | 20.6 s | 706 | `all checks passed` |
| negative controls: `testkit/run-negative-controls.bat` | 12.9 s | 35 controls, 18 of them must fail; 1,728 checks from the 35 `contract_test` runs ([`negative-controls.log`](../evidence/2026-12-28-backlog/negative-controls.log); the earlier 2026-12-06 run had 24 controls, 13 failures and 1,148 checks; the clock is this pass's) | every fault detected, the pattern still passes |
| **total** | **203.8 s** (one stopwatch; the rows add up to 192.9 s) | **3,534 assertions + 2 skipped, and 900 + 20 across the eighteen-control run** | - |

**Two numbers, and which one is which.** The eight rows are eight stages of one
pass, each stopped on its own: they add up to **192.9 s**. One stopwatch around
the same pass, from the first stage to the last, reads **203.8 s** - the 10.9 s
between them is the eight interpreter starts and the log writes between the
stages, so the sum of the rows is the work and the stopwatch is the sitting. Both
are recorded in
[`../evidence/2026-12-02-windows/suite-timings.log`](../evidence/2026-12-02-windows/suite-timings.log),
and the counts printed in the same pass are the counts this table shows, the
CUDA row included: 172 × 3 + 128 + 104 = 748, which is the suite that grew its
entry guard, its `gpux` contract run, the device handover that added two label
checks to each profile run and, on 2026-12-01, the hybrid run with the analysis
pass on (128 checks, and the only run in the repository where auto selects
`CPU_CUDA_HYBRID`). The earlier readings live in
[`../evidence/2026-11-28-windows/suite-timings.log`](../evidence/2026-11-28-windows/suite-timings.log)
and
[`../evidence/2026-11-27-windows/suite-timings.log`](../evidence/2026-11-27-windows/suite-timings.log)
and are not rows of this table: the 2026-11-28 pass read 124.2 s on its
stopwatch with the CUDA suite at **584** checks, and adding its seconds to these
counts would mix two trees. That pass's output, row by row, is
[`review-full-cycle.log`](../evidence/2026-11-28-windows/review-full-cycle.log).

**`run-tests-full.log` is now one end-to-end capture.** The 2026-11-30 file was
re-recorded from the five `.bat` runners after the skip counter landed - every
`contract_test` and `skip` line they printed - and the pass before it is kept as
[`run-tests-full-2026-11-30-before-the-skip-counter.log`](../evidence/2026-11-30-windows/run-tests-full-2026-11-30-before-the-skip-counter.log)
(497 lines, section headers, host profiles, summary block, exit status), whose
totals are the 3,238 this section no longer quotes. On 2026-12-01 the whole gate
ran in one sitting with the environment the runners need (`OFX_SOURCE_DIR`,
`ONNXRUNTIME_ROOT`, `VULKAN_INCLUDE_DIR`, `VULKAN_SHADER_COMPILER`): exit 0,
every stage green, and its per-template sums are the rows of this section - 592, 748, 539, 949, 706, 3,534, which is what the re-recorded
excerpt had been assembled to say. The capture keeps the counted lines in the
order the pass printed them, and it names the stages it does not count (the
CPU-only compile check, the CUDA kernel suite, the execution-mode gates and the
self-tests) so a reader can tell which line came from which stage. **[V]**, [`run-tests-full.log`](../evidence/2026-12-02-windows/run-tests-full.log).

The first attempt at that pass was red, and not for a count: the ROI-context
skip message had lost the word "skipped" when the skip counter landed, while
both negative-control runners still grep for `second half skipped - the plug-in
declares no context region`. So one control reported `passed without naming ...`,
which is the runner doing its job - the harness no longer said what it was
asked to say. Restoring the message in `testkit/contract_main.cpp`, and nothing
else, turned the pass green. The rows move with the machine as much as with the
code - this pass is slower on 30 more CUDA checks and on a compiler cache that
is not warm the same way twice - so the table quotes the stopwatch number as
elapsed wall clock for the whole set and not as a target (**V**).

A cold checkout is a different number, and the difference is the compiler: this
table was taken after the run that built the five templates that existed then, which is the larger
cost and depends on the toolchain rather than on the tests. What the table is
good for is the shape: the five template suites are 169 s of the 203.8, the two
documentation gates 11 s, the negative controls 12.9 s - and no single suite needs
long enough that a contributor would skip it.

## 2. How the counters add up

**3,534** is 592 + (516 + 128 + 104) + (372 + 100 + 29 + 38) + (496 + 300 + 96 + 29 + 28) + 706, every
one printed by the suite that ran it as `contract_test: N checks, M skipped, 0
failed` or `opencl_suite:` / `vulkan_suite:` / `vulkan_mode_test: N checks, 0
failed`. The inference row is 154 x 3 + 156 + 88: three host profiles, the step
that renders the model the bundle ships, and the tiled pass. A check is one
assertion: one struct field, one action answer, one pixel comparison, one label.
**Two skips are not in the 3,534.** `contract_main.cpp` prints one as `skip N -
...` on its own numbered line with a counter of its own (2026-11-30), because a
property the run did not exercise must not look like one it asserted: two such
lines in this pass, both in the inference template's tiled run, where
`--concurrency-threads 0` means no concurrent render was attempted at all. One
skip-shaped line is still inside the total and named here rather than left to be
found: `ok N - declared kOfxImageEffectRenderUnsafe: no concurrent render is
promised, test skipped by name`, which asserts what the plug-in promised rather
than measuring anything. The row that asked for the separation named the ROI and
concurrency sites and left that one as an assertion, so the count keeps it.

**769 across the fifteen `contract_test` runs of the sixteen controls** was the
negative-control suite before 2026-12-04, when the temporal pair took it to
eighteen; it is not a count of passes: nine of the controls drive
a deliberately broken plug-in and assert that the harness prints a `FAIL` or a
canary line and exits non-zero, and the other seven drive the pattern the checks
exist to accept. The 769 are the assertions those fifteen runs reach, one
`contract_test` line each; the sixteenth control, the destination canary, exits
before its own summary and is counted by its `caught (exit -1073740791)` line
instead ([`negative-controls.log`](../evidence/2026-11-30-windows/negative-controls.log)). It exists
because a suite that has never been seen failing is a suite nobody has tested
([`testing-layers.md`](testing-layers.md) §5.3, "Proof that it can fail"), and
the canary control joined it on 2026-11-30 with the destination guard
([`destination-canary.log`](../evidence/2026-11-30-windows/destination-canary.log)).
The count moves a little between runs because the suite draws its concurrency
count per run; it was 223 before the overlay and mirror controls were added, 723
in the fifteen-control pass of 2026-11-28 and 769 in the one of 2026-11-30, where
eighteen skips are printed on their own lines instead of being counted as
assertions. It is not a number to compare with 3,392: the canary added on
2026-11-30 prints no summary line, so it changed the number of controls and not
the assertion count. Since 2026-12-04 the set is eighteen, and that run - a gain
read at the frame's time and the same stub with `-DTIME_BLIND` - prints 900
checks from seventeen `contract_test` runs with 20 skipped, the time-blind build
caught on
`the two frames are bit-identical, so the time was not read`
([`negative-controls.log`](../evidence/2026-12-04-temporal/negative-controls.log)).

## 3. The same 1080p gain pass, through each runtime

1920×1080 RGBA32F, one pointwise multiplication, 33.2 MB per buffer. Each row says
what is inside its number, because that is the whole argument.

| Path | ms/frame | Holds on the device | What the number contains | Run |
|---|---|---|---|---|
| CUDA `vec4`, `cudaMalloc` buffers | **0.20 - 0.31** (211-329 GB/s) | 64.0 MiB at 1080p, 256.0 at 4K (`cuMemGetInfo`) | kernel only; the frame is already on the device | three runs today: 0.202, 0.210, 0.314 ([`../evidence/2026-11-27-windows/cuda-suite.log`](../evidence/2026-11-27-windows/cuda-suite.log), `suite-timings.log`) |
| CUDA scalar, same buffers | 0.20 - 0.31 | the same 64.0 MiB | same | same runs |
| CUDA pageable H2D+D2H copy of that frame | 6.5 - 8.1 (8-10 GB/s) | the same 64.0 MiB | the transfer the kernel row leaves out | same runs |
| CPU loop, in the CUDA harness | 3.26 - 3.92 (12.5-19.3× slower than vec4) | none - no device allocation | the loop `render()` falls back to | same runs |
| Vulkan, host-visible coherent buffer | 95.4 / 102.5-106.7 | 31.6 MiB at 1080p, 126.6 at 4K (`VK_EXT_memory_budget`) | `memcpy` in, dispatch, `memcpy` out - dispatch 5.7-15.5, copies 88.3-91.2 | 20-frame suite runs and three 300-frame runs in [`vulkan-compute.md`](vulkan-compute.md) §3 |
| Vulkan, device-local + staging | 115.1 / 117.2-117.6 | 63.3 MiB at 1080p, 253.1 at 4K (the same query) | the same frame over PCIe twice; dispatch 26-28, copies 88.7-91.2 | the same runs |
| CPU loop, in the Vulkan suite | 3.25 | none - no device allocation | the same fallback, measured by another harness | `suite-timings.log` |
| OpenCL, host queue | not printed | 63.3 MiB in two `cl_mem` (`clGetMemObjectInfo`) | `opencl_suite` has no clock; it asserts pixels and refusals | [`test-runs-and-tools.md`](test-runs-and-tools.md) §1 |

### What each path holds on the device

Measured 2026-12-02, same frame size, from the API that owns the allocation, three
runs per row ([`../evidence/2026-12-02-windows/vram-footprint.log`](../evidence/2026-12-02-windows/vram-footprint.log)):

| Path | 1080p | 4K | Query | What the number is |
|---|---|---|---|---|
| CPU loop | none | none | - | no device allocation is made |
| CUDA, device pointers (`CUDA_ONLY`) | 64.0 MiB | 256.0 MiB | `cuMemGetInfo`, free-memory delta | the two `cudaMalloc` frames. The primary context is retained and made current before the baseline, so the context's own memory is in the baseline and not in the figure; the delta is taken again before `destroyInstance`, while the buffers are still allocated |
| Vulkan, host-visible coherent buffer | 31.6 MiB | 126.6 MiB | `VK_EXT_memory_budget`, `heapUsage` delta | the one mapped buffer |
| Vulkan, device-local + staging | 63.3 MiB | 253.1 MiB | the same query | the storage buffer and the host-visible staging buffer |
| OpenCL, the host's queue | 63.3 MiB | not measured | `clGetMemObjectInfo(CL_MEM_SIZE)` per object | the two `cl_mem`s the host hands over; the plug-in creates none of its own ([`test-runs-and-tools.md`](test-runs-and-tools.md) §1) |

`heapUsage` is device-wide, so the Vulkan and OpenCL figures are the delta the
harness took around its own allocation - the process's share, not the machine's -
and the OpenCL row sums what the driver reports per object rather than
width×height×16, which is why its 63.3 MiB has the driver's rounding in it. The
1080p numbers land where the arithmetic says they must: 31.6 MiB is one 33.2 MB
buffer, 63.3 is two, and 64.0 is the CUDA pair. That is what makes them a
measurement rather than a restatement of the frame size.

None of this is a saving or a speedup. The Vulkan row that holds twice as much is
the one that was 20 ms/frame slower in the table above, and the CUDA path holds
the frame it was handed, not memory it won.

### The standardised frame benchmark

The rows above come from three harnesses that each picked their own size and their
own sample, so none of them answers "what does a frame cost at 8K". Since
2026-11-30 `tools/bench-frames.py` puts every path through one protocol: the same
fake host (`testkit/fake_host.cpp`), the same source frame, 3 warm-up renders and
20 timed `render()` calls per row, and the plug-in's own device label printed
beside the number so a silent fallback cannot pass for a device run. Median
milliseconds, one process per row, RTX 3060 and the CPU of the same machine:

| Path | 96x54 | 256x256 | 1080p | 4K | 8K | GB/s at 1080p |
|---|---|---|---|---|---|---|
| CPU loop (the reference plug-in) | 0.023 | 0.475 | **4.07** | **15.3** | **59.5** | 16.3 |
| OpenCL, the host's queue | 0.124 | 0.625 | 12.3 | 47.9 | 209.7 | 5.4 |
| Vulkan, staged to device memory | 0.376 | 3.59 | 108.3 | 468.3 | 1755.4 | 0.6 |
| CUDA, device pointers on the host's stream | not in this table | not in this table | **4.85 / 5.06 / 5.26** | **14.22 / 14.78** | not in this table | - |

- **The CPU row is linear**: 4.07 -> 15.3 -> 59.5 ms for 4x and 16x the pixels, 16-18
  GB/s at every size. A row that stops scaling is measuring something else than the
  loop.
- **The CUDA row is a second sitting, and it says the same thing as the others.** The
  protocol run above predates `--cuda` in `testkit/bench_main.cpp` (2026-12-01); the
  row here comes from the three-mode interleave behind §4.2 of
  `cuda-streams-and-memory.md`, same bundle, same 3 + 20 frames, and its CPU
  counterpart was measured in the same sitting: 3.96 / 4.19 / 4.91 ms against
  4.85 / 5.06 / 5.26. So at 1080p the device path is 0.9-1.3 ms *slower* than the
  CPU loop on this harness, and at 4K it is 0.3-1.5 ms slower (14.22 / 14.78
  against 13.94 / 13.24) - the copy in and the copy out are the frame, which is
  §4's argument arriving with numbers. The row is left blank at 96x54, 256x256 and 8K
  because nothing was measured there in that sitting, rather than filled from a
  neighbouring run.
- **Every GPU path loses at every size here**, and the reason is the same one §4
  gives: the frame starts and ends in host memory. OpenCL pays both copies through
  the host's queue (5.4 GB/s), Vulkan stages them (0.6 GB/s), and at 8K the Vulkan
  row is 1.76 s against 59.5 ms.
- **Small frames are where the overhead shows**: at 96x54 the CPU loop is 0.023 ms
  and Vulkan 0.376 ms, 16x the work for the same 5,184 pixels. A thumbnail pass that
  looks free on a GPU is not free; it is a dispatch and two copies per 4 KB.
- **Latency is reported as percentiles, not a mean**: at 1080p the CPU row is p50
  4.07, p90 4.52, p99 4.89 ms, so a stall lands in p99 instead of being averaged
  away. Every row in
  [`frame-benchmark.log`](../evidence/2026-11-30-windows/frame-benchmark.log) carries
  min/median/p90/p99/max.

What that run could not answer, and what would answer it:

| Benchmark | Where it stands |
|---|---|
| CPU vs CUDA | measured since 2026-12-01 through the plug-in, `--cuda --cuda-stream`: 4.85-5.26 ms against the CPU loop's 3.96-4.91 at 1080p, and 14.22-14.78 against 13.94-13.24 at 4K, each pair from one sitting ([`hybrid-execution.log`](../evidence/2026-12-01-windows/hybrid-execution.log)). The CUDA path is slower because the frame starts and ends in host memory; the kernel harness measures the same question one layer down - 0.20-0.31 ms against 3.26-3.92 - where the transfers are not in the number |
| CPU vs OpenCL | measured: 4.07 against 12.3 ms at 1080p, 16.3 against 5.4 GB/s |
| CUDA vs Vulkan | not as a pair; the Vulkan side is measured, the CUDA side is the row above |
| 1080p / 4K / 8K | measured for all three paths that render |
| GPU memory | measured per path since 2026-12-02 from the API that owns the allocation - `cuMemGetInfo`, `VK_EXT_memory_budget`, `clGetMemObjectInfo` - in the table above. The standardised benchmark reports it for a CUDA row run with `--cuda` (`64 (driver)`); its Vulkan and OpenCL rows still print `n/a`, because neither plug-in tells the host what it holds: no OFX property carries a device footprint, and the device label is a string. `nvidia-smi` stays unusable here - `[N/A]` per process on WDDM, and the machine-wide counter does not move for one frame |
| Latency per frame | measured: min/median/p90/p99/max |
| Throughput | measured: frames per second and GB/s read+written |
| Host stream vs own stream | not measured as a *timing*: the contract stage and the benchmark driver both supply `kOfxImageEffectPropCudaStream` since 2026-12-01 and assert the render on it, but no run compares the two forms against each other |
| Small images / thumbnails | measured: 256x256 and 96x54 per path |

## 4. Reading that table without fooling yourself

- **The CUDA row is not a transfer-free version of the Vulkan row, it is a
  different question.** 330 GB/s is device-memory bandwidth; PCIe cannot carry
  it. The harness allocates with `cudaMalloc` and times the launch, so the row
  measures the kernel, while the Vulkan rows measure a frame that starts and ends
  in host memory. Putting them in one table is useful only because it shows where
  the time goes, not because 0.21 divides into 102.5.
- **The comparable pair is ~7-8 ms against ~95 ms.** Add CUDA's own transfer to
  its kernel (0.2 + 8.1 at the slow end) and a full CUDA round trip is single-digit
  milliseconds; the Vulkan host-visible path spends 88 ms in CPU `memcpy` through
  a mapped buffer, ~0.37 GB/s per direction, against ~4-5 GB/s per direction for
  `cudaMemcpy`. Both are "zero copies on paper"; one of them moves the frame at a
  tenth of the speed.
- **On a pointwise pass, the device-local arrangement loses** - 115-117 ms against
  95-102 ms - because staging pays the PCIe round trip twice. On the CUDA side the
  same fact appears as the 6.5-8.1 ms copy row: a kernel that reads host-mapped
  memory over PCIe cannot reach the 330 GB/s the device-memory row shows.
- **The CPU fallback beats both GPU paths at this size**, 3.2-3.9 ms against
  95-117 ms for Vulkan. That is the honest result for a one-operation pass with a
  frame-sized round trip, and it is why the Vulkan template's own section says
  device-local earns its place only when the frame stays resident across passes
  ([`vulkan-compute.md`](vulkan-compute.md) §3).
- **The spread is the machine, not the kernel.** Three runs of the same binary on
  the same card gave 0.202, 0.210 and 0.314 ms for `vec4`; each row above names
  the run it came from rather than pretending to one number. Any comparison finer
  than "the shader is a rounding error next to the transfer" does not survive that
  spread.
- **OpenCL is in the comparison since 2026-11-30, and it is the slowest of the
  portable paths**: 12.3 ms against 4.07 ms for the CPU loop at 1080p, 5.4 GB/s
  against 16.3. That number is the host's queue including both copies, measured by
  `tools/bench-frames.py` through the same host as every other row (§3,
  [`frame-benchmark.log`](../evidence/2026-11-30-windows/frame-benchmark.log)). The
  OpenCL suite itself still asserts pixels and refusals and prints no clock; the
  throughput claim is the benchmark's, not the suite's.

## 5. Inference runtimes: compared where they were measured

The AI path is a different comparison - an inference session's latency depends on
the model, the shape and the provider's plan - so its accuracy rows stay in the
documents that measured them rather than being folded into the table above. The
one thing that belonged here and was missing is the frame time, and the four rows
below are that measurement:

- **CUDA EP against the CPU session, for arithmetic:** `use_tf32=1` differs from
  the CPU session by 4.472e-04 and `use_tf32=0` by 5.364e-07 on a 1080p 64-channel
  convolution, which is why the template states the option rather than inheriting
  it ([`onnx-and-tensorrt.md`](onnx-and-tensorrt.md) §5).
- **OpenVINO against the CPU provider**, medians with confidence intervals:
  [`performance-model.md`](performance-model.md) owns that table.
- **DirectML against the CPU provider** on a 1080p convolution, one machine:
  [`../evidence/2026-11-26-windows/directml-vs-cpu.log`](../evidence/2026-11-26-windows/directml-vs-cpu.log).
### The CUDA-EP frame time, measured instead of named

The wheel in `.venv` has no CUDA provider (its list is `AzureExecutionProvider`,
`CPUExecutionProvider`), so `tools/bench_ep.py` can time the CPU and nothing
else. This measurement links the bundled package's `onnxruntime.lib` and lets the
loader find the `onnxruntime.dll` and `onnxruntime_providers_cuda.dll` beside the
program - ONNX Runtime 1.32.0, the version the action pins and the template
bundles. A frame is `ModelRunner::Run`'s per-frame path and nothing else: wrap the
caller's host buffer as an `OrtValue`, `Run`, `memcpy` the output back, with the
template's six provider keys (`use_tf32=0` among them). Ten warm frames per
round, two rounds per run in opposite order, every sample in the log (**[V]**,
[`../evidence/2026-11-27-windows/onnx-ep-frame-timings.log`](../evidence/2026-11-27-windows/onnx-ep-frame-timings.log)):

| Frame (3-channel input, chain of three 64-channel 3×3 convs) | CPU EP, median of 2 rounds | CUDA EP, median of 2 rounds | CUDA, first frame |
|---|---|---|---|
| the suite's own model, 3×48×64 (9,216 values) | 0.05 ms | 0.12 / 0.10 ms | 137 ms |
| 640×480 (921,600 values) | 460 / 463 ms | 16.6 / 16.5 ms | 200 ms |
| 1920×1080, 1 thread (6.2 M values) | 2,990 / 3,025 ms | 111.7 / 112.4 ms | 410 ms |
| 1920×1080, 8 threads | 992 / 988 ms | 114.4 / 113.9 ms | 377 ms |

**At 1080p and 640×480 the GPU wins by 27x and 27.7x, and at the suite's own
shape it loses.** 112 ms against 2,990 ms is what a host that leaves the template
at its default `1 thread` waits for; at the suite's 9,216 values the CUDA frame
takes 0.10-0.12 ms against the CPU's 0.05,
because the frame is smaller than the launch and the synchronisation that brings
the answer back. That is the same shape of result as the Vulkan section's 95 ms
host round trip, and it is why a GPU path is a claim about a frame size, not about
a provider.

**Threads close the gap to 8.7x and no further.** The same 1080p graph on the CPU
with eight intra-op threads takes 988-992 ms, so the CPU row is a function of the
thread count while the GPU row is not (114.4 against 111.7, inside the
round-to-round spread). The honest statement is therefore two-sided: 27x at the
template's one thread, 8.7x against a CPU that uses eight cores.

**The table is reproducible from the tree.** The numbers above were taken with a
program that lived in `.validation/` and a model that existed only on this
machine, which made the table impossible to re-derive without both. The program is
now `tools/bench-ep-frame.cpp` with `tools/bench-ep-frame.bat`/`.sh` around it, and
the 1080p graph is generated by `tools/make-testmodels.py` - so the row above comes
back from two commands on a clean checkout. Re-run on the same machine and the same
runtime: **CUDA 111.6 / 114.0 ms** median against the table's 111.7 / 112.4, and
**CPU 3,036 / 3,058 ms** against 2,990 / 3,025, ten iterations per provider, two
rounds, one intra-op thread (**[V]**,
[`../evidence/2026-11-27-windows/bench-ep-frame-repro.log`](../evidence/2026-11-27-windows/bench-ep-frame-repro.log)).
A different graph would have moved the GPU row by more than the two percent between
those pairs, which is what makes this a reproduction and not a coincidence.

**The first frame is not the frame.** 410 ms at 1080p against 112 warm, 137 ms at
9,216 values against 0.10 - kernel loading, once per process, on top of a session
that itself cost 225-260 ms to create here. A host that times its first render
measures that, not the steady state, which is what the two-round layout in the
log exists to keep apart. `onnx-and-tensorrt.md` §5 quotes 451 ms for a first
inference at the same shape - a median of five runs, TF32 on and the large
workspace permitted; this is one frame with the template's keys, so the two
agree in magnitude without being the same measurement.

**Still not measured:** a 1.20.1 CUDA-12 row - the same bench built against that
package crashed inside its CUDA session creation, so that pairing has no frame
time here rather than a guessed one. The gaps this measurement shares with the
rest of the document are the bullets in §6 rather than a second list here: a
second GPU, a pinned host buffer, a multi-pass graph that keeps the frame on the
device. The inference suite itself still asserts outputs, provider labels and
fallbacks, not throughput.

## 6. What none of this proves

- **One GPU, one driver, one toolkit.** RTX 3060, CUDA 13.5 UMD, toolkit 13.0.48,
  desktop Windows. A workstation card with more PCIe lanes moves the copy column,
  and a tiled host removes the round trip entirely - neither was measured
  ([`vulkan-compute.md`](vulkan-compute.md) §10 lists the same gap from its side).
- **Pageable copies only.** Neither path used pinned memory for the timing loop;
  a pinned host buffer is the one change most likely to move the Vulkan copy
  column, and it was not tried.
- **A resident frame, one shape of it.** `vulkan-compute.md` §3 measures *k*
  passes on one upload at 1080p and 4K, where device-local takes the lead from
  k=4; a multi-pass graph whose passes do different work, and a tiled host that
  removes the round trip, are still unmeasured.
- **Wall clock here is a warm checkout.** It says what a contributor waits for
  after the first build, not what CI waits for on a cold runner.
- **A frame time on two graphs.** The §5 table is a convolution pair at three
  sizes; a detector, a decoder or a graph with control flow has no row, and its
  transfer-to-compute ratio is a different number.

An aggregated view over existing measured sources is produced by
`python3 tools/performance-report.py --source <file> ... --out <report.md> --json <report.json>`;
the current nine-source report (2026-12-29) is
[`performance-report.md`](../evidence/2026-12-29-row170/performance-report.md)
with [`performance-report.json`](../evidence/2026-12-29-row170/performance-report.json)
beside it: 44 records, 26 scaling rows, and no missing-1920x1080 scaling gaps.
It fills the three ONNX scaling gaps of the earlier five-source report
([`performance-report.md`](../evidence/2026-12-29-continue/performance-report.md),
[`performance-report.json`](../evidence/2026-12-29-continue/performance-report.json))
with new runs at 1080p, 4K and 8K on the RTX 3060; commands, runtime versions and
the small generated scaling model are in
[`environment.txt`](../evidence/2026-12-29-row170/environment.txt), and the
self-tests and checks are in
[`checks.log`](../evidence/2026-12-29-row170/checks.log).

What the new run measures:

- **OFX frames** - [`bench-frames.log`](../evidence/2026-12-29-row170/bench-frames.log),
  [`bench-frames.md`](../evidence/2026-12-29-row170/bench-frames.md) and
  [`bench-frames.json`](../evidence/2026-12-29-row170/bench-frames.json) time
  ReferenceGain CPU, MinimalCudaGain CUDA_ONLY (`--cuda --cuda-stream`) and
  OpenCLGain at 1920x1080, 3840x2160 and 7680x4320. The CUDA stream rows report
  separate stages after the steady loop: at 1080p Sync 0.186 ms / Transfer
  2.960 ms, at 4K 0.781 / 11.733 ms, at 8K 3.165 / 48.257 ms. Sync is the host
  wait in `cudaEventSynchronize` for the plug-in kernel; Transfer is the
  destination D2H copy GPU time from CUDA events after it, so they are not added
  to the steady render time. CPU and OpenCL rows have no separate stage values.
- **ONNX convolution** - [`onnx-test_conv-1080p.log`](../evidence/2026-12-29-row170/onnx-test_conv-1080p.log),
  [`onnx-test_conv-4k.log`](../evidence/2026-12-29-row170/onnx-test_conv-4k.log)
  and [`onnx-test_conv-8k.log`](../evidence/2026-12-29-row170/onnx-test_conv-8k.log)
  run `test_conv.onnx` on CPU and CUDA at one thread for 1080p, 4K and 8K.
- **ONNX generated model** - [`onnx-model-1080p.log`](../evidence/2026-12-29-row170/onnx-model-1080p.log),
  [`onnx-model-1080p.json`](../evidence/2026-12-29-row170/onnx-model-1080p.json),
  [`onnx-model-4k.log`](../evidence/2026-12-29-row170/onnx-model-4k.log),
  [`onnx-model-4k.json`](../evidence/2026-12-29-row170/onnx-model-4k.json),
  [`onnx-model-8k.log`](../evidence/2026-12-29-row170/onnx-model-8k.log) and
  [`onnx-model-8k.json`](../evidence/2026-12-29-row170/onnx-model-8k.json) run a
  16 MiB generated `model.onnx` at 1080p, 4K and 8K. This is a separate scaling
  model; the 9000 MiB VRAM model in `evidence/2026-12-05-windows/onnx-vram/`
  remains its own 256x256 VRAM evidence and is not scalable to 4K/8K.

For ONNX CUDA rows, transfer and synchronisation are a standalone pinned-host
CUDA frame-copy probe at the frame size, not a split of ORT `Run()` internals;
the report records that in the source notes. CPU, OpenCL and Vulkan rows keep
explicit `not measured` gaps for those stages. Vulkan rows come from the existing
2026-11-30 evidence because the Vulkan SDK path on this machine is missing. A
missing value stays `n/a` and is never inferred from another source.

## Provenance labels

- **[V]** verified in this repository: the command ran here, and the log is the
  one linked beside it.
- **[I]** inferred from a header or a document, not demonstrated by a run.
- **[B]** external evidence: measured somewhere else.

Definitions: [`cmake-and-linking.md`](cmake-and-linking.md).
