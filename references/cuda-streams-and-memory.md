# CUDA streams, zero-copy and GPU memory ownership

The stream contract in full, why cudaDeviceSynchronize is the wrong call in both modes, what zero-copy actually means, and who owns GPU objects.

<!-- ARCHITECTURE_AND_CUDA_PIPELINE.md lines 183-311 -->
<!-- BEST_PRACTICES_AND_PERFORMANCE.md lines 402-422 -->
## 1. Zero copy: what it actually means

"Zero copy" here means **the plugin never copies pixels it could read in place**:

```
Resolve's GPU frame buffer
        |  (host passes the pointer in kOfxImagePropData)
        v
   your kernel  ------------->  the same buffer family, output image
        ^                              ^
        |                              |
   reads src directly            writes dst directly
```

What the plugin *may* copy:

- Parameters, lookup tables, small coefficient arrays — unavoidable and cheap.
- A tile into shared memory inside the kernel — free, on-chip, not a "copy" in
  this sense.

What the plugin must **not** do:

- `cudaMemcpyAsync(dst, src, ..., DeviceToDevice)` into a private staging buffer
  "to be safe". That doubles bandwidth and adds latency without adding safety.
- `cudaMemcpy` host↔device around the kernel. If you see this in a GPU render
  path, either the host is not in CUDA mode (so use the CPU path) or the design
  is wrong.

**Why the pointers are directly usable.** The OFX host creates its GPU buffers in
a CUDA context. If the host uses the CUDA *runtime* API (the usual case), that is
the per-device **primary context**, and your plugin's runtime calls bind to the
same primary context automatically. Two independent libraries that both use the
runtime API therefore share allocations with no explicit context sharing.
If the host instead uses the *driver* API and pushes its own `CUcontext`,
your runtime calls also attach to the current context — which is why you must not
switch devices carelessly (see below).

**Multi-GPU is where this breaks.** A workstation can have Resolve rendering on
GPU 1 while your thread's current device is 0. Then `kOfxImagePropData` belongs
to device 1 and a launch on device 0 raises `cudaErrorInvalidDevicePointer` (or
reads garbage). Bind to the pointer's owner:

```cpp
int device = 0;
cudaGetDevice(&device);
cudaPointerAttributes attrs{};
if (cudaPointerGetAttributes(&attrs, src) == cudaSuccess && attrs.device >= 0) {
    device = attrs.device;
}
// RAII: restore the previous device on scope exit, always.
```

This is exactly what `LaunchGainRGBA32F()` in the template does, and the
`DeviceGuard` restores the thread's device so the host's next call is not
surprised.

---

## 2. Streams: the contract, in full

The specification is short and unambiguous (`ofxGPURender.h`,
`kOfxImageEffectPropCudaStream`):

> If set: this property contains a pointer to the stream of CUDA render
> (`cudaStream_t`). In order to use it, `reinterpret_cast<cudaStream_t>(pointer)`
> is needed. The plug-in SHOULD ensure that its render action enqueues any
> asynchronous CUDA operations onto the supplied queue. The plug-in SHOULD NOT
> wait for final asynchronous operations to complete before returning from the
> render action, and SHOULD NOT call `cudaDeviceSynchronize()` at any time.
>
> If not set: the plug-in SHOULD ensure that any asynchronous operations it
> enqueues have completed before returning from the render action.

Quoted verbatim from `ofxGPURender.h` lines 608–617 **[V]**. Read that as two
modes:

| Host supplied a stream | Plugin behaviour |
| --- | --- |
| **Yes** | Enqueue on it. Return immediately. Do not sync. Do not call `cudaDeviceSynchronize()` at any time — the quote above is a SHOULD NOT, and the host's stream is what makes waiting unnecessary. |
| **No** | Enqueue on the default stream (or your own) and **synchronise that stream before returning**. |

### Why `cudaDeviceSynchronize()` is the wrong call in both modes

It is not about performance. `cudaDeviceSynchronize()` blocks until *every*
stream on the device is idle — including the host's own queued work for other
instances, the UI, and its colour pipeline. Inside a render call it can deadlock
(some hosts submit work from another thread that needs a lock the render thread
holds) and it destroys the frame pipelining the host built. The stream you were
handed is the host's ordering primitive; respect it and nobody has to block.

### Why the sync in the no-stream case is mandatory

Without a stream, the host has no handle to order against. It will assume that
when `render()` returns, the pixels are valid — sometimes immediately, e.g. when
it maps the buffer for a preview or a write. An unsynchronised kernel then races
the host's read, producing tearing, stale frames, or a crash in the GPU driver.
This is why "always async, never sync" is wrong advice: it is only correct in
mode 1.

### Default stream pitfalls

- The legacy default stream (stream 0) synchronises implicitly with other
  blocking streams. Fine for a plugin, but it serialises: do not launch the same
  kernel on stream 0 *and* on the host's stream.
- Compiling with `--default-stream per-thread` changes what `nullptr` means.
  Keep the default (`legacy`) unless the whole stack agrees.
- `cudaStreamSynchronize(nullptr)` synchronises the default stream only — the
  correct call for mode 2. `cudaDeviceSynchronize()` is not.

### Ordering you get for free, and ordering you must not assume

With a host stream, your kernel is ordered after everything the host enqueued on
that stream before the render call, and the host's later reads are ordered after
your kernel. You may **not** assume anything about work on *other* streams.

### 2026-12-06: how "returned without waiting" is checked

A host cannot see a `cudaStreamSynchronize` in the pixels: a render that waits
produces the same frame as one that does not, only later. The contract harness
therefore hands the plug-in work it could not have finished by returning:
`FakeHost::armStreamSyncProbe()` queues 8 GiB of device writes on the host's
stream before the next render, and `FakeHost::render` samples
`cudaStreamQuery` right after the plug-in returns and before the harness drains
the stream. Work complete at that point means the plug-in waited.

Three details decide whether that reading is the contract or a coincidence:

- **It is the second render on the instance.** The first launch initialises the
  context and loads the module - measured here at **428 ms** - against which the
  queued work completes on its own.
- **The probe is armed once per cycle, and one render carries it.** The harness's
  own readback drains the stream after every render, so a probe re-armed per
  render would compare against work the previous drain already finished.
- **A hybrid run is not probed.** The analysis copy is ordered after the host's
  queued work through an event, so the plug-in waits for that work by design; the
  run reports a `skip` by name rather than reading its own design as a fault.

The failing twin is this same template compiled with
`-DOFXPLUGIN_SYNC_HOST_STREAM=ON`, whose `render` calls `WaitForHostStream()`:
`test/run-tests.bat`'s `[4/5]` builds it into `build-sync-twin` and requires the
probe to fail it. Recorded runs: **190 checks, 0 skipped, 0 failed** per host
profile, hybrid **150 checks, 2 skipped**, the twin caught after 32 queued writes
([`run.log`](../evidence/2026-12-06-host-stream/run.log),
[`twin.log`](../evidence/2026-12-06-host-stream/twin.log)).
`test/gpu-kernel-test.cu`'s `[2b/6]` checks the same contract one layer down, at
the launcher.

### NVTX, so the profiler can see you

Wrap the launch in an NVTX range so the render shows up as a named band in Nsight
Systems instead of an anonymous kernel:

```cpp
#include <nvtx3/nvToolsExt.h>
nvtxRangePushA("MyEffect::render");
// ... launch ...
nvtxRangePop();
```

---

## 3. Streams, and what changes when the host gives you one

- The stream property is `pointer X 1` in the `inArgs` of **Render**,
  **BeginSequenceRender** and **EndSequenceRender** **[S]**. Treat it as opaque:
  store as `void*`, cast at launch, never create, never destroy.
- It is only set when *both* sides advertise
  `kOfxImageEffectPropCudaStreamSupported = "true"` **[S]**. The template
  advertises it and does not depend on it.
- With a host stream: enqueue and return. The host orders its own work against
  that stream, and the spec forbids waiting — *"the plug-in SHOULD NOT wait for
  final asynchronous operations to complete… SHOULD NOT call
  cudaDeviceSynchronize() at any time"* **[S]**.
- Without a stream: your work must be complete before `render` returns **[S]**.
  That is the one case where a synchronise is mandatory rather than forbidden.
  The template implements exactly this branch **[S]**.
- Do not create your own stream per frame. If you need private ordering, create
  it once per instance and let the host stream be the join point, or just use
  the host's.

---

## 4. Execution modes: CPU_ONLY, CUDA_ONLY, CPU_CUDA_HYBRID

Not every question here is answered by a kernel. A render can run on the CPU, on
the GPU, or with the two engines busy at once - and only one of those three is
safe to pick by hardware detection alone. This repository answers it with four
gates, one function, and a test that runs without a GPU.

| Piece | Where it lives | Status |
|---|---|---|
| The four gates, override parser, decision reasons | `templates/minimal-cuda-ofx/src/ExecutionMode.h` | **[V]** - no CUDA headers, compiled into the plug-in and into the test |
| The gate truth table and the Device label, 38 cases | `templates/minimal-cuda-ofx/test/execution_mode_test.cpp`, run by both template runners | **[V]** 38 cases, 0 failed - four of them the label, which print what they read | - log: [`cuda-label-branches.log`](../evidence/2026-11-28-windows/cuda-label-branches.log), and [`execution-modes.log`](../evidence/2026-11-27-windows/execution-modes.log) for the gates before the label cases |
| Device memory query | `DeviceMemoryFreeBytes()` in `Kernel.cu`, `cudaMemGetInfo` under the hood | **[V]** compiled and linked; the value is read at render time |
| The decision at render time | `Plugin.cpp`, `processImagesCuda()`, logged once per render with its reason **and** written into the read-only `device` parameter | **[V]** for the string: `PathLabel()` in `ExecutionMode.h` gives the mode and reason, asserted for both branches; the **property write during a CUDA render is unproven** - see 4.0 |
| Override | `OFXPLUGIN_GPU_MODE=auto|cpu|cuda|hybrid`; an unknown word is reported, not silently ignored | **[V]** - the parser in the 34-case test, and the word itself on the `device` label, asserted by a contract run in both template runners (2026-11-28, [`../evidence/2026-11-28-windows/cuda-typo-label.log`](../evidence/2026-11-28-windows/cuda-typo-label.log)) |
| Overlapping CPU work with the kernel | no template has independent CPU work to overlap | **not implemented**; see below |

### 4.0 Which side of the label has been seen

The label a host reads is one string, but it is written from two places and only
one of them has ever been observed:

| What | Proven | How |
|---|---|---|
| `CPU_ONLY - ...` reaches the `device` parameter | **yes** | a contract run whose fake host hands host pointers - the only host on this machine that renders - asserts the parameter; the typo sentence on it is in [`cuda-typo-label.log`](../evidence/2026-11-28-windows/cuda-typo-label.log) |
| `CUDA_ONLY - ...` as a string, both reasons, with and without the typo sentence | **yes** | `execution_mode_test`, four cases, through the same `PathLabel()` the plug-in calls; it prints each label, and they read `CUDA_ONLY - CUDA_ONLY requested`, `CUDA_ONLY - no independent CPU work to overlap`, and the same two with `; OFXPLUGIN_GPU_MODE='gpux' is not auto|cpu|cuda|hybrid` appended ([`cuda-label-branches.log`](../evidence/2026-11-28-windows/cuda-label-branches.log)) |
| `CUDA_ONLY - ...` reaching the `device` parameter during a **render on the GPU** | **yes**, on the harness (2026-12-01) | `FakeHost::setCuda(true)` gives each image a `cudaMalloc` mirror of its host block, publishes the device pointer as `kOfxImagePropData`, sets `kOfxImageEffectPropCudaEnabled=1` in the render's `inArgs`, and copies the frame back after the render; `setCudaStream(true)` adds `kOfxImageEffectPropCudaStream`. The CUDA runner's three profile runs pass `--cuda --cuda-stream` and assert `device=CUDA_ONLY`, 172 checks per profile, 0 failed ([`cuda-host-handover.log`](../evidence/2026-12-01-windows/cuda-host-handover.log)). A run with the assertion inverted (`device=CPU_ONLY`) fails, so the check reads the label rather than passing on any string |

The third row was the honest hole until 2026-12-01, and two of its three parts are
now closed: the fake host allocates with `cudaMalloc`, hands the pointer and the
stream, reads the frame back, and the plug-in's own label is what the run asserts
(`test-runs-and-tools.md` §1 holds those runs). What is still open is what a harness cannot show. A
host *application* has still not been observed: Resolve's script server refused
every connection on 2026-11-28 (§`resolve-automation.md` 14.4) and Natron is not
installed here, so "the harness sees CUDA_ONLY" is a statement about this
repository's host, not about Resolve. The hybrid branch has no render either -
this effect has no independent CPU work, so auto never selects it (§4.2). And the
readback is a synchronous copy of the whole frame after the render; the
overlapped analysis copy is unmeasured.

Three defects surfaced while building that stage, all in the harness and all
fixed at the cause rather than by relaxing a check: the thumbnail render answered
`kOfxImageEffectPropCudaEnabled=0` while handing over device pointers (the plug-in
then walked a device address with its CPU loop - a segfault inside the thumbnail
stage); the published device pointer dropped the row `img->data` already points
at, which is non-zero only for a negative pitch or a Top origin, so the kernel
wrote one image above the one it was given (the destination canary read
`0x00, not 0xa5`); and the readback copied only the host thread's image, so
concurrent workers' frames were compared against pre-render bytes (`max deviation
1.875000 at pixel 0 channel 2`). The log keeps all three lines.

### 4.1 The gates

Each gate can only demote. A host that did not hand device pointers is not going
to be argued into a CUDA render by an override: the pixels are host memory, and
a kernel pointed at them is a crash or a silent corruption, not a bug to
optimise.

1. **Host and device.** `kOfxImageEffectPropCudaEnabled` for *this render* is the
   only authority on where the pixels live - the descriptor's
   `kOfxImageEffectPropCudaRenderSupported` is a capability, not a fact. No
   property, or no device answering `cudaMemGetInfo`, means `CPU_ONLY`.
2. **VRAM.** Two frames (source and destination) plus 256 MiB of headroom must be
   free. Below that the render is either a `kOfxStatGPUOutOfMemory` or a driver
   allocator that thrashes against the host's own allocations, and the CPU
   fallback is the better answer. Exactly the requirement is enough; the rule is
   strictly below.
3. **Transfer balance.** With the pixels already on the device there is no copy,
   and a copy estimate must not demote the render - that is the normal OFX GPU
   path, where the host hands device pointers and the plug-in never touches
   PCIe. The gate exists for an effect that has to upload: when the copy is
   estimated at more than 1.25x the kernel, `CPU_ONLY`.
4. **Independent CPU work.** `CPU_CUDA_HYBRID` needs work that can run while the
   kernel does, and a kernel worth overlapping (>= 1 ms). Without both, the
   answer is `CUDA_ONLY`.

The thresholds are policy, not measurement: 256 MiB and 1.25x are stated so a
reader can disagree with a number instead of with an adjective. The 1 ms floor
comes from the same place as §2's stream rules - below that, launch and
synchronisation overhead is the work.

**The override has a channel a host keeps.** The gates log their decision through
`OFX::Log::print`, and Resolve keeps none of what a plug-in prints (measured
2026-11-26), so the same decision is written into a read-only `device` string
parameter after every render: `CPU_ONLY - the host did not set
kOfxImageEffectPropCudaEnabled, so the pixels are host pointers`, with
`; OFXPLUGIN_GPU_MODE='gpux' is not auto|cpu|cuda|hybrid` appended when the word was
not understood. The plain CPU path - the one the Support library runs when the host
never enabled a CUDA render, which never reaches the gates - writes the gate-1
reason through the same helper, because a second copy of the text is how one author
of the label ends up without the sentence (that happened on the first attempt, and
the check described here caught it). A contract run with `OFXPLUGIN_GPU_MODE=gpux` in its own
process asserts the sentence with `--label-contains` (**[V]**, 2026-11-28,
[`../evidence/2026-11-28-windows/cuda-typo-label.log`](../evidence/2026-11-28-windows/cuda-typo-label.log)). Before it, the typo was proven at the parser and
nowhere else: `execution_mode_test` reads the return value, and no contract run had
ever asked the label.

**The facts are gathered only where a device path exists.** `RenderFacts()` lives
inside `#ifdef OFXPLUGIN_WITH_CUDA`, because `DeviceMemoryFreeBytes()` is declared
in that same block of `Kernel.cuh` and nothing else calls it. Every build the
runners made until 2026-11-28 was the CUDA one, so the `CPU_ONLY=1` build - the
fallback path `windows.yml` compiles before it installs a toolkit - went
uncompiled until that step's own commands were run here and the compiler named it
(`error C3861: "DeviceMemoryFreeBytes"`) (**[V]**, 2026-11-28,
[`../evidence/2026-11-28-windows/windows-job-local.log`](../evidence/2026-11-28-windows/windows-job-local.log)).
The guard is in place and the gap that hid it is closed: `./run-tests.sh` now runs
that configure as its own step on both routes - `CPU_ONLY=1` into
`build-cpu-only`, artifact check without `--cuda`, then the contract suite - and
the step has been shown failing on the break it was written for (exit 1,
`error C3861`) and passing when the guard is back (**[V]**,
[`../evidence/2026-11-28-windows/cpu-only-compile-gate.log`](../evidence/2026-11-28-windows/cpu-only-compile-gate.log)).
**What that gate does not prove:** it uses no device. It does not compile the
device path, demands no cubin, launches no kernel and cannot reach the `CUDA_ONLY`
side of the Device label (§4.0). It answers one question - does the fallback still
compile and pass its checks - because that is the question that broke.

### 4.2 What hybrid means here, and what it does not

It never means splitting one frame between CPU and GPU. OFX hands a render
window to one process call, the Support library already bands the CPU path
across `nCPUs` (`performance-model.md` §2.4), and the GPU path is one grid for
the whole window (`performance-model.md` §2.2). Splitting a frame between the
engines adds a synchronisation point per tile and loses - PCIe and event waits
cost more than the divide saves at every size this repository has measured.

The overlap is between the kernel and *independent* work: a LUT or curve
precomputation, a histogram, tracking data, staging for the next frame. Three
conditions, all of them from the specification and all of them cheap to check:
the CUDA work goes on the stream the host supplied (§2 - a private stream that
the host cannot order against is a correctness bug, not an optimisation); the
CPU work touches no pixel the kernel is writing; and the result is joined before
`render()` returns in the no-stream case, or enqueued on the host's stream when
there is one.

One template has such work since 2026-12-01, and it is opt-in: `minimal-cuda-ofx`
grew an `analyse` parameter, and with it on the render computes the window's
per-channel minimum, maximum and mean on the CPU while the kernel runs. Before
that, the mode could not be reached at all - `RenderFacts()` hard-coded
`hasIndependentCpuTask = false` ("a gain has nothing else to compute") and never
filled `estimatedKernelMs`, so gate 4 above answered `CUDA_ONLY` for every
template in the repository, and `CPU_CUDA_HYBRID` existed as an enum value and a
policy test. Both facts are real now: the estimate comes from the frame size at a
measured pixel rate (`kKernelNsPerPixel`, 1.35 ns/px, from the readback table
below), and the CPU work comes from the parameter. Off (the default, and what the
three CUDA contract profiles assert) the answer is still `CUDA_ONLY`.

**What the hybrid costs, measured.** One frame, one bundle, three modes,
`testkit/bench_main.cpp --cuda --cuda-stream` with 3 warm-up renders discarded and
20 timed renders per run, the modes interleaved round by round so a busy minute
hits all three. Medians of the runs, milliseconds:

| Mode (`device` label) | 1920x1080, rounds 1 / 2 / 3 | 3840x2160, rounds 1 / 2 |
|---|---|---|
| `CPU_ONLY` | 3.96 / 4.19 / 4.91 | 13.94 / 13.24 |
| `CUDA_ONLY` | 4.85 / 5.06 / 5.26 | 14.22 / 14.78 |
| `CPU_CUDA_HYBRID` | 17.39 / 17.04 / 17.19 | 56.57 / 56.37 |
| the analysis pass, as the label prints it | 12.2 / 11.5 / 12.6 ms | 42.7 / 42.2 ms |
| frame digest, hybrid against CUDA_ONLY | `0x3adb55a4...`, identical | `0xb2535690...`, identical |

Read with the arithmetic, because that is the whole finding: the hybrid frame is
the `CUDA_ONLY` frame plus the analysis pass, additive to within 0.2 ms at 1080p
(5.06 + 12.1 = 17.2 against 17.19) and 0.6 ms at 4K (14.78 + 42.2 = 57.0 against
56.37). **The kernel does not measurably hide in the CPU pass through this
harness.** The enqueue order is the one an overlapping host needs - the copy on a
stream of its own before the kernel, the CPU pass after the copy and before any
kernel result is read (§4.2's readback table does show that mechanism working at
the copy level, 2.94 -> 2.71 ms at 1080p) - but a render driven through
`testkit/bench_main.cpp` pays the analysis in full. So the hybrid is worth
selecting when the analysis *is* the output the user asked for; it is never faster
than `CUDA_ONLY`, and anyone who turns it on for speed has misread the mode. What
this cannot settle: whether a host that pipelines frames would hide the kernel -
no such host is measured here. The full log, with every run's line, is
[`hybrid-execution.log`](../evidence/2026-12-01-windows/hybrid-execution.log).

The other half of the join has a run since 2026-12-01: with
`kOfxImageEffectPropCudaStream` supplied, the plug-in returns without waiting and
the harness finishes the stream before it reads a pixel; without it, the plug-in
waits on the default stream itself. Both are the same 104 checks, because the
stream decides who waits, not what is written.

**What overlaps here, and what it is worth.** The independent work that a host or
a plug-in actually has beside a CUDA render is the frame it has to read back: the
analysis pass needs the pixels on the host, and the serial form of that is "wait
for the kernel, then copy". `testkit/measure-readback.cu` measures the two forms
of it on this machine, with CUDA events, pinned host memory for both, and the two
strategies interleaved inside one loop so that a busy minute hits both:

| Strategy | 1920x1080, 3 runs (mean) | 3840x2160, 2 quiet runs (mean) |
|---|---|---|
| kernel, stream sync, blocking `cudaMemcpy` (the serial form) | 2.94 / 3.40 / 3.06 ms | 11.99 / 11.30 ms |
| kernel on stream s beside the previous frame's copy on stream t, joined by events | 2.71 / 3.06 / 2.72 ms | 11.04 / 10.35 ms |
| what the serial readback costs, per frame | 0.23 / 0.34 / 0.34 ms, 7.9 / 10.0 / 11.2 % of the period | 0.96 / 0.96 ms, 8.0 / 8.5 % |
| bytes identical between the two paths | yes, 8,294,400 components | yes, 33,177,600 components |

A third 4K run was slower on *both* strategies at once (27.3 against 11.9 ms), so
it is the machine and not the strategy - which is why the table quotes paired runs
and not one number. The overlap is worth what the copy costs and nothing more; a
workload where the transfer dominates is the second shape of §4.4 and is not
measured here. The full log, including the 132 MB frames and the identity check,
is [`async-analysis-copy.log`](../evidence/2026-12-01-windows/async-analysis-copy.log).

**The copy is ordered against the host's stream since 2026-12-05.** The analysis
copy is enqueued on the plug-in's own `cudaStreamNonBlocking` stream, which is
not ordered against the host's stream; a host that queued the source's producer
there (Resolve does for upstream nodes) could still be writing the rows the copy
reads, and the label would then report statistics for a frame that was not
finished. `BeginAnalysisFetch` now records a `cudaEventDisableTiming` event on
the render stream the host supplied - or on the legacy default stream when it
supplied none - and makes the side stream wait on that event before the copy.
The kernel is enqueued after the record, so the overlap in the table above
survives, and the destination frame was never at risk: the kernel runs on the
host's stream. The template's suite ran green with it on 2026-12-05, including the
hybrid run that takes this path
([`suite.log`](../evidence/2026-12-05-review/cuda/suite.log)).

**Exercised inside Resolve with an upstream node, 2026-12-05.** Two stacked
instances of `minimal-cuda-ofx` were applied to one 4K clip, both built with
`GAIN_DEFAULT=0.5`, so the upstream instance produces the source the downstream
instance's analysis copy reads. The host supplied the same CUDA stream on all
twenty-five renders, the two analysis windows included
(`CUDA 3840x2160 stream=00000150DDB61950`), so this is the overlapped ordering
on hardware, not the no-stream branch. The downstream analysis statistics are
`mean 0.244674 0.256290 0.246023` against a final frame of
`mean 0.122384 0.128212 0.123085`: twice the final frame to within 0.0003 in
every channel (under 0.08 of an 8-bit byte). The final frame is the source times
0.25 (`final/source 0.250109 0.250132 0.250149`), and the report names two
effects on the item, so the upstream render ran, the downstream render ran, and
the copy read a frame the upstream render had finished. Evidence:
[`report.json`](../evidence/2026-12-05-cuda-upstream/report.json),
[`path.log`](../evidence/2026-12-05-cuda-upstream/path.log) and
[`analysis.log`](../evidence/2026-12-05-cuda-upstream/analysis.log). Without a
host stream the copy waits on the default stream instead, so this run cannot be
read as the overlapped path.

`testkit/fake_host.cpp` reads back the way the measurement's async half does since
2026-12-01: with a stream, the copies are enqueued on that stream with
`cudaMemcpyAsync` and joined by one reused event before a pixel is read, so they
sit in the stream's own sequence where they can be overlapped; without a stream
there is nothing to enqueue against and the blocking path is unchanged, which is
also what a plug-in that waits on the default stream itself needs. The counters do
not move: 172 checks per host profile, 516 + 104 = 620 for the stage. The stage
grew a fourth run with the analysis pass on - the check that fails if auto stops
selecting the hybrid - so its row is 172 × 3 + 128 + 104 = 748 (2026-12-01).

What is still not shown: a render in which `CPU_CUDA_HYBRID` is the mode the
plug-in runs (no template has independent CPU work of its own, so auto stays
`CUDA_ONLY`), a host *application* that pipelines frames, and every cell of the
§4.4 matrix except RGBA32F with a gain kernel.

### 4.3 When each mode is the right one

| Mode | Choose it when | In this repository |
|---|---|---|
| `CPU_ONLY` | no CUDA device or no host GPU path; not enough free VRAM; a copy that costs more than the kernel; a user who asked for the deterministic software path | every template without a GPU; any host with `kOfxImageEffectPropCudaEnabled` off |
| `CUDA_ONLY` | pixels are device-resident (zero copy), the pipeline is GPU-bound, and there is no non-pixel work to overlap | `minimal-cuda-ofx` on a host with the GPU path on |
| `CPU_CUDA_HYBRID` | the above, plus analysis or preparation work that is genuinely independent and a kernel of 1 ms or more | `minimal-cuda-ofx` with `analyse` on, selected by auto - measured in §4.2 |

### 4.4 Benchmark protocol for the three modes

The rules exist because three numbers produced differently are three numbers that
cannot be compared. `tools/bench_ep.py` already implements the percentile and
warmup parts for the inference providers; the same rules apply to a mode
comparison:

- **Matrix.** 1920x1080 and 3840x2160, at RGBA8, RGBA16F and RGBA32F, over three
  workload shapes: compute-bound (gain), transfer-bound (a frame that must be
  uploaded and read back), and GPU-plus-independent-CPU work.

  Two cells of that matrix are measured since 2026-12-01, both RGBA32F at both
  sizes and both by the CUDA template: the transfer-bound shape by
  `testkit/measure-readback.cu` (the gain kernel plus a frame readback, serial
  against overlapped - 0.34 ms of a 3.06 ms frame at 1080p, 0.96 ms of 11.3 ms at
  4K, §4.2 and
  [`async-analysis-copy.log`](../evidence/2026-12-01-windows/async-analysis-copy.log)),
  and the GPU-plus-independent-CPU-work shape by the three-mode table in §4.2
  ([`hybrid-execution.log`](../evidence/2026-12-01-windows/hybrid-execution.log)).
  The other four cells are not - RGBA8 and RGBA16F are not in either - and neither
  number is the whole protocol: one kernel, one depth, two sizes.
- **Warm-up and isolation.** Discard cold-start runs - context creation, module
  load, JIT, model warm-up - and report cold and warm separately. Fix the clock,
  close the host, and never compare a run taken while a Resolve render was in
  flight with one taken on an idle machine.
- **Metrics.** Wall-clock per frame (ms and FPS), p50/p95/p99 latency over at
  least 100 frames, Host->Device and Device->Host time from `cudaEvent_t` pairs
  around the copies, kernel time from an event pair around the launch, CPU thread
  utilisation, and peak VRAM sampled with `cudaMemGetInfo` between frames.
- **Parity, before timing.** Every mode must produce the same frame within 1 LSB
  of the reference for the integer depths, and within the tolerance the reference
  carries for float. A faster mode that changes the picture is not a mode; that
  is what the contract suite's golden compares exist for.

What has been measured here is one kernel on one device: the throughput figures
in `performance-model.md` and the OpenCL/CUDA rows in `test-runs-and-tools.md` §1.
No CPU-vs-GPU-vs-hybrid table exists for the same frame, and none is claimed.

### 4.5 References

- OFX GPU render properties and the host-stream contract: `ofxGPURender.h` in an
  openfx checkout (`kOfxImageEffectPropCudaStream`, lines 608-617), quoted in §2.
- CUDA Programming Guide, *Asynchronous Execution*:
  <https://docs.nvidia.com/cuda/cuda-programming-guide/02-basics/asynchronous-execution.html>
  - streams, events, and what may overlap.
- CUDA Runtime API, *Memory Management* (`cudaMemGetInfo`, `cudaMallocHost`,
  `cudaFreeHost`):
  <https://docs.nvidia.com/cuda/cuda-runtime-api/cuda_runtime_api/group__CUDART__MEMORY.html>
- CUDA C++ Best Practices Guide, *Asynchronous and Overlapping Transfers with
  Computation* (pinned memory and `cudaMemcpyAsync`):
  <https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/index.html>

## Provenance labels

Tags in this document mean exactly what they meant in the document it came from:

- **[S]** verified by reading the OFX source
- **[V]** verified in this repository - the command ran here
