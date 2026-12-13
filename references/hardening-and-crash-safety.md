# Hardening and crash safety: the rules that keep a host process alive

A plug-in is native code in the host's process. One bad read, one write past a
row, one `free` of something the host owns is not a wrong frame: it is a host
crash, and the host then blacklists the plug-in and skips it on the next start
(`debugging-and-symptoms.md` §1). OpenFX's own `SECURITY.md` puts the duty on
both sides: plug-ins and hosts must validate the pointers, the image data and the
property values they get across the suite **[B]**.

This page collects the rules that decide whether the process survives, and the
check in this repository that measures each one. It is a page of rules, not a
tour: the subject documents it names stay the owners of their detail.

A plug-in that writes its own `OfxPlugin` table is the case to read first - the
rules below assume the OFX Support library's entry point, and say where that
stops being true.

---

## 1. Nothing crosses the C entry point as an exception

An exception that leaves `extern "C"` is undefined behaviour, and in practice it
is an immediate host crash with no stack the user can send. Every action goes
through `OFX::Plugin`'s dispatcher, which catches, in this order:
`OFX::Exception::Suite` (a status the plug-in chose), `HostInadequate`,
`PropertyUnknownToHost`, `std::bad_alloc` (answered `kOfxStatErrMemory`),
`std::exception` and `...` (**[V]**, `.ofx-ref/Support/Library/ofxsImageEffect.cpp:2833-2887`, and the same list again
for `describe` at `:2937-2980`). The templates therefore throw and never `return` a
wrong status (`SKILL.md` ground rule 10).

**How it was checked here.** The strict-host pass is the one that exercises the
catch path rather than the happy path: Resolve 21.2.0.5 answers a write of
`kOfxImageEffectPropCPURenderSupported` with `kOfxStatErrUnknown`, Support raises
`PropertyUnknownToHost`, and a plug-in without a guard around the write fails
describe with `kOfxStatErrMissingHostFeature` - measured both ways, with the
guard (118 checks, 0 failed) and with it removed (15 checks, 1 failed) **[V]**
(`test-runs-and-tools.md` §1, "Strict host, Windows").

**What that does not cover.** A plug-in that writes its own `OfxPlugin` table, or
a `.ofx` that exports its own entry points, has no such net. It must add one, and
the net must catch `...` last and translate to a named `kOfxStat*`, because a
`catch (...)` that returns `kOfxStatOK` is worse than a crash: the host
composites a wrong frame and no log says why (`debugging-and-symptoms.md` §7).

---

## 2. Never free, reset or wait on anything the host owns

The host keeps using its stream, its command queue, its context and its image
buffers after `render()` returns. A plug-in that frees one of them crashes the
host later, in host code, where nothing points at the plug-in (`SKILL.md` ground
rule 5).

- **The host's stream**: enqueue on it and return. `cudaDeviceSynchronize()` is a
  SHOULD NOT in the spec and blocks every stream on the device; a stream sync is
  only for the case where the host gave no stream at all (`SKILL.md` ground rule
  4, `cuda-streams-and-memory.md` §2).
- **The host's OpenCL queue and `cl_mem`**: only ever submit to the queue, never
  `clFinish` it to make your own code easier.
- **Host image handles**: `fetchImage`/`clipGetImage` return owned handles. Wrap
  them in `std::unique_ptr` on the line they are created, so a `throw` in between
  cannot leak the host's image (`SKILL.md` ground rule 9).
- **The destructor**: the host may destroy an instance while tearing down its GPU
  stack. Keep `~Plugin()` free of CUDA, OpenCL and runtime calls; release in
  `endSequenceRender()` or `purgeCaches()` (`ofx-lifecycle-and-threads.md` §2).

**How it was checked here.** The stream half has a check that fails when the
plug-in waits: `FakeHost::armStreamSyncProbe()` queues 8 GiB of device writes on
the host's stream, and after the render the harness asks `cudaStreamQuery` before
draining the stream, so work already finished means the plug-in waited. The real
bundle passes; the twin built with `OFXPLUGIN_SYNC_HOST_STREAM=ON` is refused by
the same check, and `test/run-tests.bat` `[4/5]` builds and runs that twin, so
the probe is not a pass nobody can fail - three host profiles at 190 checks each,
0 failed **[V]** (`cuda-streams-and-memory.md` §2). The queue half is measured too:
`opencl_suite` `[3/9]` renders through the host's `cl_mem` and asserts the
buffer's contents are untouched afterwards, 39 checks, 0 failed **[V]**
(`test-runs-and-tools.md` §1, "OpenCL owned by the plug-in").

**What that does not cover.** No host here has ever handed this tree a queue or a
stream of its own choosing and then reused it; both probes are the fake host's.
A real host's ordering is not measured.

---

## 3. A stride, a depth or a bound you cannot honour is refused, not trusted

Trusting a shape is how a row walk leaves the buffer. The rules, in the order a
render meets them:

1. **The bound is per view and per depth.** `abs(rowBytes) >= width *
   bytesPerPixel`, with 8 bytes per pixel for half and 16 for float: a half image
   checked against 16 is refused as if it were broken (`SKILL.md` ground rule 3,
   `pixel-formats-and-pitch.md`).
2. **The stride must be a whole number of pixels.** An implementation divides by
   the bytes per pixel once (`pitch / 16`), and `16w + 8` then becomes
   `y*w + y/2` - a fractional row step that walks off the buffer.
3. **The base pointer is `getPixelAddress(bounds.x1, bounds.y1)`.** It is the
   row at `y1`, which is the *bottom* row whatever the sign of the stride;
   `getPixelData()` ignores both the sign and a bounds origin that is not zero,
   so a windowed or bottom-up frame is walked off its buffer (`SKILL.md` ground
   rule 3, `pixel-formats-and-pitch.md` §1).
4. **A result that cannot be written is a status.** Writing half a frame into a
   host buffer is worse than refusing it.

**How it was checked here.** Every ladder runs the contract with
`--src-bounds-inset 2 --dst-bounds-inset 2`, so the published region of
definition is smaller than the window and the plug-in must refuse rather than
write outside it (`templates/minimal-ofx/src/Plugin.cpp:131`, `:293`, which throw
`kOfxStatErrUnsupported`); the whole suite passed on 2026-12-13 with those flags
on every template **[V]**. The pitch rules have their own runs: all four pointer
layouts at once with `--negative-pitch` and `--image-origin top`/`bottom` **[V]**
(`pixel-formats-and-pitch.md` §1), the 4-byte half path through
`IsHalf2Addressable` over 162 shapes, 0 halves wrong **[V]**, and the OpenCL
device path demotes to the CPU loop with the reason in its `Device` label when
the pitch is negative or not a multiple of 4 **[V]**.

**What that does not cover.** A device path with a negative stride is a host
defect the spec excludes, not an input this tree supports; it is refused, not
handled (`SKILL.md` ground rule 3).

---

## 4. A clip that may be absent is not an error

An optional clip can be absent, can have bounds that differ from the source, and
can have a depth other than the one declared. On Resolve a `fetchClip` of an
optional clip can throw in the filter context; the throw kills the instance and
the effect never appears **[B]**. So: wrap the fetch, keep the clip null, and
test the pointer and `isConnected()` at render. The mask clip of the generator
template is the worked example (`generators.md` §2).

**How it was checked here.** Four mask runs in
`templates/minimal-generator-ofx/test/run-tests.bat`, each with its own count:
`--mask alpha` in bounds (100 checks), the mask's bounds inset inside the frame
(104), `--mask rgba` reading alpha rather than the marker in channel 0 (102), and
an unsupported `--mask rgb` refused with `kOfxStatErrUnsupported` and the
destination byte-identical to the unmasked render (76) - all 0 failed **[V]**
(`generators.md` §7). No host has loaded a plug-in with an optional clip, so the
Resolve behaviour stays **[B]**.

---

## 5. Not everything may happen in the constructor

`createInstance` runs before a host has promised a GPU context, and Resolve builds
an instance per render, without the UI parameters (`host-resolve.md`) **[B]**.
Two consequences:

- **Do not create or set parameter UI in the constructor.** A `DynamicInterface`
  or a parameter read that needs the UI throws there, the construction aborts,
  and the host reports "No parameter is exposed to user". The constructor fetches
  handles and nothing else.
- **Do not create a device context either.** `cudaSetDevice`/`cudaMalloc` in the
  constructor makes a context on a device the host may not be using. Defer to the
  first `render()` or to `beginSequenceRender()`
  (`ofx-lifecycle-and-threads.md` §2).

**How it was checked here.** The templates' constructors hold no device state and
their destructors hold none either, which is why the unload cycle in every
ladder is clean (`contract_test: unload cycle completed`, twice per process). The
harness creates two instances and renders them in parallel, which is what would
trip a constructor that took a device for itself **[V]**.

---

## 6. A capability you cannot meet is a status, never a half render

Two shapes where the honest answer is "no":

- **A window the plug-in cannot serve.** A render window outside the published
  bounds, or a depth and component count the plug-in does not write, ends in
  `kOfxStatErrUnsupported` or `kOfxStatFailed` - never in a partial write
  (`SKILL.md` ground rule 10).
- **A GPU render the machine cannot do.** `setSupportsCudaRender(true)` from a
  build flag means a device-less machine loads the plug-in and fails every frame,
  with nothing the user can act on. Probe once in `describe()` and leave the
  property off when the probe fails; at render, branch on the host's own
  `kOfxImageEffectPropCudaEnabled` int, not on what you advertised (`SKILL.md`
  ground rule 1, `host-detection-and-acceptance.md`).

**How it was checked here.** `--byte-dst-rejected` (the host offers an 8-bit
destination to a float plug-in) ends in a status in every ladder **[V]**; the
`CPU_ONLY=1` ladder builds the CUDA template without a device, inspects the
artifact and runs the contract, `all Windows checks passed` **[V]**; and
`tools/probe-env.py` answers which capability a machine has before a suite picks
a route, with `null` for one it could not probe - a missing capability blocks its
suite by name (`checklists.md`, "Probe the machine") **[V]**.

---

## 7. The list to tick before a build is called hardened

1. Every action can throw, and the entry point catches `...` last and answers a
   named status.
2. Nothing frees, resets or synchronises a stream, queue, context or image the
   plug-in did not allocate.
3. Every pitch is signed 64-bit, bounded per view and per depth, and a whole
   number of pixels.
4. The base pointer comes from `getPixelAddress(bounds.x1, bounds.y1)`, and the
   window's offset inside the bounds is applied before the row multiply.
5. Every optional clip is fetched through a guard, and `isConnected()` is tested
   at render.
6. The constructor creates no parameter UI and no device state; the destructor
   calls no device API.
7. A window, depth or component count the plug-in cannot serve ends in a status.
8. A GPU capability is advertised only after a probe, and each render asks the
   host where the pixels are.

Items 1 to 4 are measured in this tree, 5 and 8 are measured in part (the mask
runs and `probe-env.py`), and 6 rests on Resolve's measured behaviour **[B]** plus
the clean unload cycle. A reader who ticks all eight has the same claim this page
can make: the code was read, and the parts with a check were run.

---

## Provenance labels

**[V]** verified in this repository by the command or line named beside it;
**[I]** inferred from a header or from documented behaviour; **[B]** external
evidence, not measured here. The rules themselves come from this tree's ground
rules, from OFX's `SECURITY.md`, and from
[`SKILL_FEEDBACK.md`](../evidence/2026-12-13-feedback/SKILL_FEEDBACK.md), an
external review of a temporal CUDA effect whose table of eight rules this page
re-checks against the tree rather than repeating.
