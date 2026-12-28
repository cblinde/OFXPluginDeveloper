# tests/resolve - one frame through DaVinci Resolve

The milestone from [`references/resolve-automation.md`](../../references/resolve-automation.md)
§9: install the bundle, launch Resolve (the UI start is the default on
Windows; see [Start mode on Windows](#start-mode-on-windows)), connect
through the scripting API, build a project, render one frame, decode it, check the
pixels, quit, write a JSON report.

**Status: the host path ran, on 2026-11-25.** DaVinci Resolve Studio 21.2.0.5 on
Windows 11 with an RTX 3060: validate, install, launch, connect, build the project
through the API, render one 1920×1080 PNG, check it, quit - eight steps, exit
code 0. The log is
[`evidence/2026-11-25-windows/resolve-poc.log`](../../evidence/2026-11-25-windows/resolve-poc.log).
The `.drp` the design assumed turned out not to be necessary: the scripting API
can import a still, cut a timeline and attach an OFX effect itself. A second run
on the same day proved the **pixel path** as well: with the bundle built at a gain
of 2.0 the frame is the source times two to the byte
([`resolve-poc-gain.log`](../../evidence/2026-11-25-windows/resolve-poc-gain.log)).

The reusable form of all of it - where the host and the SDK live, the three
environment variables, launch and connect, every API call with its measured
caveat, and a table of the traps - is
[`references/resolve-automation.md`](../../references/resolve-automation.md) §14.

## Start mode on Windows

The UI start is the default on Windows: `resolve_api.launch()` passes no
`-nogui` there, and `poc.py` gets the same default. Pass `--nogui` to `poc.py`
(or `nogui=True` to `launch`) only when the UI start does not answer; on POSIX
`resolve_api.launch()` still defaults to `-nogui`. On 2026-12-27 (Resolve Studio
21.2.2.9) two `-nogui` launches failed in the script-server handshake and ran
to the 200 s timeout (`Failed to connect to script server, retrying`, then
`RemoteApp::Connect ... ioctlsocket(block) err 1`, `HostApp destroy`, `Script
Server Terminated: done: 1, err: 0`), while the UI start connected in under a
minute and rendered a frame twice in a row; the 2026-12-07 matrix run recorded
the same failure (`Failed to connect to script server`) and switched its cases
to `"gui": true`. The reason is in the host log (`davinci_resolve.log` under
`%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\`); `connect()` now
defaults `host_log` to that file, includes its last lines in a timeout, and
raises `TimeoutError` at once when `Failed to connect to script server` appears
instead of waiting out the deadline **[B]**
([`SKILL_FEEDBACK.md`](../../evidence/2026-12-28-feedback/SKILL_FEEDBACK.md)).

## One frame with `render_one.py`

`render_one.py` is the small reusable render path: install a bundle, start and
connect (UI start by default), create a project, build a timeline from one
still or video clip, find the effect, export one PNG at the requested timeline
frame, check its size, then tear down. `finish()` in `resolve_api.py` closes and
deletes the project before it quits the host, and removes the installed bundle,
so a run leaves neither a cached project folder nor a copied bundle behind.

```bash
python tests/resolve/render_one.py --bundle build/bundle/Name.ofx.bundle \\
    --source build/resolve/source.png --effect "Reference Gain" \\
    --out build/resolve/frames --frame 7
python tests/resolve/test_render_one.py        # no host: paths, order, teardown
python tests/resolve/test_resolve_api.py        # launch/connect/finish defaults
```

`--out` is the render target directory; the host writes the frame there and names
it after the timeline's own frame number (one run wrote `poc00108000.png`; do not
assume `<name>00000001.png`, see
[`references/resolve-automation.md`](../../references/resolve-automation.md) §14.7). The
check asserts width and height against the source. A teardown error from `finish()` sets the
run result to `fail` and exit code 1; `--keep` leaves the installed bundle and says
`bundle kept` in the finish step. `poc.py` still carries the full modes (`--plan`,
`--build-project`, `--import-project`, `--gui` alias, `--nogui` opt-in, kill
tests) and its own teardown; both scripts share `resolve_api.py`. `run-tests.sh`
runs the host-free self-tests with the other resolver checks. The 2026-12-28
outputs are in
[`resolve-selftests.log`](../../evidence/2026-12-28-backlog/resolve-selftests.log).

## What runs anywhere

```bash
python tests/resolve/poc.py --bundle build/bundle/Name.ofx.bundle --plan
python tests/resolve/poc.py --bundle build/bundle/Name.ofx.bundle --plan --expect 1920x1080
python tests/resolve/checks.py          # the pixel checks, with their self-test
python tests/resolve/test_stale_file.py # two runs in one directory, the second must fail
python tests/resolve/test_resolve_api.py # launch/connect/finish defaults, fake module
python tests/resolve/test_render_one.py # one-frame script, no host
```

`--plan` validates everything that needs no host - the bundle layout
(`Contents/<arch>/*.ofx`), the project path, the reference, the OFX directory, a
decoder - prints one line per step and writes the same JSON report a real run
writes. Its exit code is 2 when a path is wrong.

The step names and their order are one table (`poc.STEPS`): `--plan` prints it,
the run path reports into it, a name outside it raises, a step reported out of its
order raises, and a successful run that did not report one of its steps exits 1
rather than claiming a pass. Until 2026-11-26 the plan list and the run path were
two separate literals and drifted - `gpu` existed in neither shared list.

`checks.py` is pure Python on bytes and has twelve cases of its own; the self-test
fails when the checks stop catching a uniform frame, a black frame, a wrong size,
a wrong channel count, a reference that differs by one pixel, or a frame that
skipped the render at a non-default gain.

## The host dump probe

`host-dump/` is the throwaway plug-in of
[`host-resolve.md`](../../references/host-resolve.md) §2.10: a
Filter-context effect written in C against the C API (no C++ Support copy, no
generated entry points) that logs what the host offers and hands over, and renders
the source through unchanged. It is built the way a template is - a MODULE named
`HostDump.ofx` in `HostDump.ofx.bundle/Contents/Win64/`, written by the same
install rule:

```bash
cmake -S tests/resolve/host-dump -B tests/resolve/host-dump/build \
      -G "Visual Studio 18 2026" -A x64 \
      -DOFX_SOURCE_DIR="$PWD/.ofx-ref"
cmake --build tests/resolve/host-dump/build --config Release
```

The dump goes where `$OFX_HOST_DUMP` points and is one tab-separated record per
line: `#` session header; `host` the `OfxHost` struct; `suite-on-host` and
`suite-on-descriptor` every suite name this SDK names, with the pointer the host
returned; `host-prop` every host property this SDK names, with its type and value;
`descriptor` each write this probe makes, with its status; `descriptor-readback`
and `instance-prop` what reads back; `clip` and `clip-prop` the two clips;
`render` one line per `render()` call.

Run through the host exactly as above:

```bash
OFX_HOST_DUMP="$PWD/evidence/2026-12-04-windows/host-dump-resolve.log" \
python tests/resolve/poc.py \
    --bundle tests/resolve/host-dump/build/bundle/HostDump.ofx.bundle \
    --build-project --effect "Host Dump" --source build/resolve/source.png \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --ofx-dir "C:/Program Files/Common Files/OFX/Plugins" \
    --out build/resolve/frames-hostdump --expect 1920x1080 --timeout 420
```

The provider bundle was moved out of `C:/Program Files/Common Files/OFX/Plugins`
for those sessions and restored after them (the [`onnx-and-tensorrt.md`](../../references/onnx-and-tensorrt.md) §3 symptom: with it installed the
script server refused its client). Eight sessions ran and none rendered: General
alone was not listed at all, Filter and General together made the host exit before
its scripting API answered (twice), and Filter alone - with and without
plugin-level properties, then with descriptor depths and a gain parameter, whose
define the host answered `kOfxStatErrUnsupported` - was listed as
`Open FX/Host Dump` and refused by `AddEffect`. The Filter-only
configuration keeps the host up, so the dump holds its `load`, `describe` and
`describeInContext`, and no `createInstance` or `render`, which only `AddEffect`
reaching an item would add. The sessions and the per-configuration outcome are
[`evidence/2026-12-04-windows/resolve-host-dump.log`](../../evidence/2026-12-04-windows/resolve-host-dump.log);
the dump is
[`host-dump-resolve.log`](../../evidence/2026-12-04-windows/host-dump-resolve.log).

### The same probe through a Fusion page

`tests/resolve/fusion_dump.py` is the second route into the same host ([`host-resolve.md`](../../references/host-resolve.md) §2.10):
the one-clip timeline, then `item.AddFusionComp()` and
`comp.AddTool("ofx.com.ofxplugindeveloper.hostdump")` - Fusion's RegID for an
OFX plugin carries the `ofx.` prefix (Fusion's own `FusionToolReference.md`:
`comp.AddTool(id)`). `--tool-id` names the one RegID a session tries, because an
id Fusion does not know leaves the composition unusable for the rest of the
session (`GetToolList` then answers `attribute is None`), so each spelling needs
its own session. `--registry` writes what `fusion.GetRegList()` answers and
`--registry-only` stops after it; `--dump` is append-mode, so give each session
a fresh path.

The build has two switches for exactly this route, both OFF by default:

```bash
cmake -S tests/resolve/host-dump -B tests/resolve/host-dump/build-general \
      -G "Visual Studio 18 2026" -A x64 \
      -DOFX_SOURCE_DIR="$PWD/.ofx-ref" \
      -DHOST_DUMP_GENERAL=ON -DHOST_DUMP_NO_PARAM=ON
cmake --build tests/resolve/host-dump/build-general --config Release
```

`HOST_DUMP_GENERAL` declares `OfxImageEffectContextGeneral`, the context a
Fusion node is created in, instead of `Filter`; `HOST_DUMP_NO_PARAM` skips the
`gain` parameter, whose define the host answers `kOfxStatErrUnsupported`.

Run one RegID per session, with the provider moved out and restored again:

```bash
python tests/resolve/fusion_dump.py --gui \
    --bundle tests/resolve/host-dump/build-general/bundle/HostDump.ofx.bundle \
    --source build/resolve/source.png \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --tool-id ofx.com.ofxplugindeveloper.hostdump \
    --dump evidence/2026-12-04-windows/host-dump-fusion-general.log \
    --out build/resolve/frames-fusion
```

Two sessions are committed (2026-12-04, 21.2.1.7). A Filter build reached
`load`, `describe` and `describeInContext` with
`OfxImageEffectContextFilter`
([`host-dump-fusion-filter.log`](../../evidence/2026-12-04-windows/host-dump-fusion-filter.log)),
and a General build without the parameter reached the same with
`OfxImageEffectContextGeneral`
([`host-dump-fusion-noparam.log`](../../evidence/2026-12-04-windows/host-dump-fusion-noparam.log)):
the instance carries `OfxPropLabel: Host Dump`, `Source` and `Output` both
answer `kOfxStatOK` with `OfxImageComponentRGBA` at `OfxBitDepthByte` and
`OfxBitDepthFloat`, and the Filter build's `gain` define is refused while the
parameter-less build answers the same, so the refused parameter is not what
stops the tool. `AddTool` added no tool in either session, and immediately
afterwards the composition's tool list stopped answering through
`AddFusionComp`, `GetFusionCompByIndex(1)` and `fusion.GetCurrentComp()` alike,
so the render-settings call raised `TypeError: 'NoneType' object is not
callable` and no comp-placed frame could be queued
([`resolve-fusion-filter.log`](../../evidence/2026-12-04-windows/resolve-fusion-filter.log),
[`resolve-fusion-noparam.log`](../../evidence/2026-12-04-windows/resolve-fusion-noparam.log)).
`fusion.GetRegList()` does not help find the RegID: it answers 1544 registry
objects, and the entries do not expose the `GetID` the tool reference names.

**The working Fusion-page recipe is
[`references/resolve-automation.md`](../../references/resolve-automation.md) §17**
(2026-12-20, Resolve Studio 21.2.2.9): the RegID is the one
`resolve.Fusion().GetToolList()` lists, the comp is the object from
`item.AddFusionComp()`, the OFX input is `Source`, and the exported frame is the
source times the gain (`evidence/2026-12-20-windows/resolve-mcp-fusion-report.json`).
The 2026-12-04 host-dump sessions above still stand as that probe's answer.

`test_stale_file.py` covers the rule `output_files.py` owns: a render is credited
with the file that appeared after the directory was snapshotted **or changed
since**, so a second run in the same directory that writes nothing is a failure
rather than a pass on the first run's output, while a second run that overwrites
its own name counts as a write. It stands in for the host by writing files;
nothing about the OFX path is simulated.

## The run

```bash
# one still for the timeline; ffmpeg is already this harness's decoder
ffmpeg -v error -y -f lavfi -i "testsrc2=size=1920x1080:rate=24" -frames:v 1 build/resolve/source.png

python tests/resolve/poc.py \
    --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
    --build-project --effect "Reference Gain" \
    --source build/resolve/source.png \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --ofx-dir "C:/Program Files/Common Files/OFX/Plugins" \
    --out build/resolve/frames --expect 1920x1080 \
    --reference build/resolve/source.png
```

`--expect-gain 2` is for a bundle built with `REFERENCE_GAIN_DEFAULT=2.0`: it
compares against the reference times two instead of the reference itself, which
is what turns the pixel path into a measurement.

`--build-project` is the mode that needs no `.drp`: the host makes the project,
imports the still, appends it to a timeline, applies the effect named on the
command line and closes up after itself. `--effect` is the effect's **menu name**,
not its OFX identifier - the host lists it as
`Open FX/OFX Plugin Developer/Reference Gain` and `AddEffect` wants that id.

Requirements measured on that machine: Resolve **Studio** (the free version does
not expose external Python scripting since 21.1), the `Local` external-scripting
preference, `RESOLVE_SCRIPT_API` or the documented `%PROGRAMDATA%` default, and a
GPU with a display attached. `RESOLVE_SCRIPT_LIB` can be omitted: it is derived
from the executable's directory, which is what makes an install on a drive other
than `C:` work at all.

Any video clip works as `--source`, not only a still: the source size is read with
`ffprobe` stream dimensions (`decode.image_size`), checked on a generated
multi-frame MP4. A video source has not been rendered inside Resolve here, so
the timeline build from a video is still **[I]**. `MarkIn`/`MarkOut` are
timeline frame numbers, and the output PNG is named after the timeline frame
number. For a temporal effect, choose a frame far enough into the clip to cover
its look-back window.

`--import-project some.drp` is the mode that renders a project this host
exported itself, and it is the one that now reaches a frame
([`row19-imported-project.log`](../../evidence/2026-11-27-windows/row19-imported-project.log)):
`ImportProject` takes the file, the project lands under the file's base name, and
`LoadProject(<base name>)` opens it. `ImportProject` answering `False` means a
project of that name is already in the folder - the import was skipped, and the
existing one opens. Use a fresh file name for a fresh import measurement.

`--gui` starts the host with its UI. That is not a preference: on this machine the
`-nogui` start reached a live scripting API on some sessions and timed out at
300 s on others, while the UI start connected in 23 s, so a run that only worked
on the second kind of start says which one it used.

`--project some.drp` loads a prepared project by path, and the path is measured up
to the host's own answer, not past it: `LoadProject` refuses a `.drp` by path on
21.2.0.5, relative and absolute alike, which is why the mode above exists. That
refusal was re-measured on 2026-11-27 20:51 with the current provider-only
bundle, and it is still the answer - so this mode has no frame to compare, and
the round trip is the measured route
([`row19-project-roundtrip.log`](../../evidence/2026-11-27-windows/row19-project-roundtrip.log)). It needed four fixes first - an undefined `render_size`, a
`KeyError: 'resolve'` when `--resolve` was omitted, a `connect()` that waited for a
project the caller was about to load itself, and a relative path `LoadProject`
refuses. An export taken before the host has saved the project writes an empty
`<EffectFiltersBA/>`; one taken after it carries the effect, and `ImportProject`
followed by `LoadProject(<base name>)` reopens that project with the effect on the
item
([`resolve-project-route.log`](../../evidence/2026-11-26-windows/resolve-project-route.log)
§6). `modelPath` is no longer a parameter: the plug-in reads `ONNX_MODEL_PATH`,
else `Contents/Resources/model.onnx`, at instance creation.

`ExportFrame` - one frame without a render job - has its own measurement.
`tests/resolve/export_frame.py` builds the same project, renders one frame
through a job and then exports that frame twice, as a file and as base64 in
the answer. Both forms answered `1920x1080` in 172 ms, the size of the job's
own PNG, and all three frames were identical to the byte
([`resolve-export-frame.log`](../../evidence/2026-11-26-windows/resolve-export-frame.log),
`../../references/resolve-automation.md` §15.6).

## What the two runs prove

**Run 1, default gain.** The rendered frame was pixel-identical to the source
(`mae 0.0`, `max 0`), and that is the expected result rather than a proof: this
plug-in reports `isIdentity()` at its default gain of 1.0, so the host is entitled
to skip `render()` entirely. What it does prove is the host side - the bundle is
scanned (`OFX: loading com.ofxplugindeveloper.referencegain` in Resolve's own
log), listed in `GetEffectsList()`, instantiated and attached with `AddEffect`,
and a queued job reaches `Complete` and leaves a decodable 1920×1080 frame.

**Run 2, gain 2.0.** The scripting API cannot set an OFX parameter - `Effect`
exposes `GetInfo`, `GetIsEnabled`, `SetIsEnabled`, `GetFusionComp`, `GetIndex`
and `SetIndex`, nothing else - but the *default* is a build constant. Rebuilt with
`-DREFERENCE_GAIN_DEFAULT=2.0`, the plug-in no longer reports identity, so the
host has to call `render()`:

```bash
REFERENCE_GAIN_DEFAULT=2.0 templates/minimal-ofx/build.sh
python tests/resolve/poc.py \
    --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
    --build-project --effect "Reference Gain" \
    --source build/resolve/source.png \
    --reference build/resolve/source.png --expect-gain 2 \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --out build/resolve/frames-gain --expect 1920x1080
```

```
  check     pass     1920x1080 via ffmpeg, x2 mae 0.0 max 0
```

Every one of the 8,294,400 bytes equals `round(source x 2)` clamped at 255, so
this plug-in's `render()` ran inside Resolve, its float maths survived the host's
8-bit conversion, and the bright part of the test image exercised the clamp. Log:
[`evidence/2026-11-25-windows/resolve-poc-gain.log`](../../evidence/2026-11-25-windows/resolve-poc-gain.log).

`--expect-gain` compares against the reference times the gain instead of the
reference itself, so a frame that skipped the render is off by
`|gain - 1| x value` everywhere. `checks.py` proves that failure - `an undoubled
frame is caught by the gain check` - because a check that has never failed is a
check nobody has tested. The gain scales the colour channels only; alpha has its
own gain (default 1.0) and is compared unchanged. That distinction was measured
the hard way on run 4: the first pass scaled alpha too and failed with `max pixel
error 191` on a frame whose colour channels were exact to the byte.

**Run 3, the CUDA template (2026-11-26).** The same recipe with
`templates/minimal-cuda-ofx`, built as `GAIN_DEFAULT=2.0 CUDA_ARCHS=86
templates/minimal-cuda-ofx/build.bat Release`, rendered `1920x1080` and checked
against the source times two: `mae 0.0`, `max 0`, `x2`. The CUDA template has a
CPU fallback that produces identical pixels, so the frame alone would not say
which path ran. `--path-log` answers that: it sets `$MCOFX_PATH_LOG` for the host
it launches (Resolve does not log what a plug-in prints through
`OFX::Log::print`), the plug-in appends one line per render to that file, and all
eight renders declared `CUDA` - seven full frames and one `208x117` window.
Log: [`resolve-poc-cuda-gain.log`](../../evidence/2026-11-26-windows/resolve-poc-cuda-gain.log),
script: `../../references/resolve-automation.md` §14.13.

**Run 4, an upstream node and the analysis copy (2026-12-05).** The 4K version of
run 3, with two stacked CUDA effects at gain 0.5: `--upstream-effect` applies the
first and `--analysis-log` names the file the plug-in writes its analysis
statistics to. The frame is the source times 0.25 (`mae 0.0`, `max 0` against the
scaled reference over 33,177,600 bytes), and the downstream analysis mean is
twice the final frame's to within 0.0003 in each channel, so the copy read a
frame the upstream render had finished. All twenty-five renders declared the same
host stream (`CUDA 3840x2160 stream=00000150DDB61950`, the two analysis windows
included). Evidence:
[`report.json`](../../evidence/2026-12-05-cuda-upstream/report.json),
[`path.log`](../../evidence/2026-12-05-cuda-upstream/path.log),
[`analysis.log`](../../evidence/2026-12-05-cuda-upstream/analysis.log),
[`poc.log`](../../evidence/2026-12-05-cuda-upstream/poc.log) for the harness
failure and [`poc-gui.log`](../../evidence/2026-12-05-cuda-upstream/poc-gui.log)
for the passing run.

What neither run proves: **tiling or multi-resolution** (Resolve's profile asks
for neither), **parameter round-trips** (no accessor in the API), and the CUDA
template's stream handling is now run 4; it renders one frame, so a pipelined
host is still not measured.

## The failure path

A harness that has only ever succeeded is a harness nobody has tested, so the
same script can kill the host with a job in flight:

```bash
python tests/resolve/poc.py ... --kill-render-after 0.5 --timeout 240
```

The kill is issued from the render loop itself (`on_poll`), so it lands while the
job is rendering - a wall-clock timer outside the loop fired after a fast render
had already finished.

```
  kill      sent     pid 6792 with the render in flight
  error     fail     RuntimeError: the host exited (code 1) while render f152f638-... was in flight
  quit      pass     API quit, then the recorded PID
```

Exit code 1 after 47 s, no Resolve process left behind, report written
([`evidence/2026-11-25-windows/resolve-poc-kill.log`](../../evidence/2026-11-25-windows/resolve-poc-kill.log)).
`call_with_deadline` bounds the blocking calls, `_exit_code()` turns the
scripting layer's `'NoneType' object is not callable` into the host's exit code,
and cleanup is bounded too - the report records a failed close instead of
hanging on one.

Two bugs only this test could find, both state a killed run leaves behind: the
**project** (cleared by `new_project` on the next run) and the **partial frame**
(a second run into the same directory now counts an overwritten file as written).

A run that calls `quit_resolve()` without `close_project(...)` also leaves its
test project (for example `<ProjectName>_<pid>`) in Resolve's project library on
disk. Always close and delete the project before quitting, and expect a run
killed mid-render to leave its project folder until the next run cleans it.

## CPU/device parity

`parity.py` is the one tolerance table, under the policy of [`testing-layers.md`](../../references/testing-layers.md) §6. The matrix's
`CPU_GPU_TOLERANCE` is its `host-byte` row rather than a second constant, and
every backend with a device path has a row of its own:

| Tolerance | Unit | Bound | What it compares |
|---|---|---|---|
| `host-byte` | 0..255 codes | 1 code value, mae 0.05 | reference CPU vs CUDA, two 8-bit PNGs |
| `cuda-float` | 0..1 floats | 1e-6 | the CUDA suite's CPU maths vs its device frame |
| `opencl-float` | 0..1 floats | 1e-6 | the OpenCL suite's CPU maths vs its device frame |
| `vulkan-float` | 0..1 floats | 1e-6 | Vulkan's CPU loop vs its device frame |
| `onnx-float` | 0..1 floats | 1e-5 | the inference template's CPU frame vs its CUDA frame (`test.bat` `[5/7]`) |

The comparison is per channel, alpha included, so a failure names R, G, B or A.
A channel swap, a NaN, a size or channel mismatch, an undeclared tolerance and
a frame compared against the other unit's tolerance are failures by name; none of
them is clamped into the bound. The tool reads `.frame` files (two header lines,
then little-endian float32 - what the OpenCL and Vulkan suites write with
`--parity-out`) and 8-bit binary PPM/PGM; a 16-bit PPM is refused because a
code frame is 8-bit.

```bash
python tools/check-parity.py --selftest
python tools/check-parity.py \
    --cpu templates/minimal-opencl-ofx/build/parity/opencl-cpu.frame \
    --device templates/minimal-opencl-ofx/build/parity/opencl-device.frame \
    --tolerance opencl-float --json build/parity/opencl.json
```

The self-test is 23 cases with synthetic frames and no host: both directions
of every bound, the NaN and the channel swap included. The template runners
call the tool after their own device suite (`[7/8]` in the OpenCL `.bat`, the
step after the label in the Vulkan one), so a pass on the suite and a pass on
the bound are two statements, not one.

## The regression matrix

`matrix.py` is the suite [`resolve-automation.md`](../../references/resolve-automation.md) §14 asked for (closed 2026-12-05), built on
the three paths that were already measured: a case is a bundle, an effect and one
frame - exactly what `poc.py` renders - and the matrix adds a list of cases, a run
per case, a comparison between two renders, and results a machine can read. The
three cases are in `cases.json`:

| Case | Bundle | Effect |
|---|---|---|
| `reference-cpu` | `templates/minimal-ofx` at gain 2.0 | `Reference Gain` |
| `cuda-gpu` | `templates/minimal-cuda-ofx` at gain 2.0, `sm_86` | `Minimal CUDA Gain` |
| `opencl-own-device` | `templates/minimal-opencl-ofx` at gain 2.0 | `OpenCL Gain` |

The CPU/GPU comparison is byte-based and carries a written bound in
`matrix.py`: `CPU_GPU_TOLERANCE` allows a maximum pixel difference of **1** code
value and a mean absolute error of **0.05** in 0..255. The current CPU and CUDA
paths are exact, so the bound is not permission to loosen the comparison in an
optimisation patch: a candidate that needs more must change the constant with
measurements first. `--selftest` proves the bound accepts one code value and
rejects two, using synthetic frames and no host.

```bash
python tests/resolve/matrix.py --selftest   # the writers and the comparison, no host
python tests/resolve/matrix.py --plan       # the case list, no host
python tests/resolve/matrix.py \
    --cases tests/resolve/cases.json \
    --resolve "E:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe" \
    --source build/resolve/source.png --reference build/resolve/source.png \
    --out build/resolve/matrix
```

Before the suite existed the tree answered `No such file or directory` (exit 2)
for `ls tests/resolve/junit* tests/resolve/matrix*`, so there was no entry point
to run and no machine-readable result to fail in
([`backlog-blockers-2.log`](../../evidence/2026-12-02-windows/backlog-blockers-2.log)).

`--selftest` proves the two writers without a host or a frame (the JUnit file
counts a failure and the HTML page names it), and `--plan` prints one line per
case and stops before the host. A run reuses `poc.py` per case, so a case has
every step, the pixel check and the failure path that file already has; the
matrix adds what surrounds them: the two host-free cases first (`checks.py`,
`test_stale_file.py`), then one `poc.py` run per case into `cases/<id>/`, and
one comparison that decodes both frames with ffmpeg (`decode.py`, `checks.py`)
and compares each with the source times the gain and with the other frame. The
comparison is over pixels, not file names: `mae` and `max_pixel` are byte
differences with alpha included, and a size mismatch is a failure. `--path-log`
is the CUDA case's answer to which path ran: the plug-in appends one line per
render and the case passes only if every render declared CUDA, because a frame
alone cannot say which path produced it.

The results are `matrix.json` (`result`, every case with its command, exit code,
report and frame, and the comparison), `junit.xml` (one test case per case, so CI
names the failure) and `index.html` (a page for a human); each case's own
`report.json` and log stay beside its frames in `cases/<id>/`, and a failure
exits 1.

**Run, 2026-12-05.** Resolve Studio 21.2.1.7 on the RTX 3060, both bundles
built at gain 2.0: `reference-cpu` passed in 70.6 s, `cuda-gpu` passed in
41.7 s with all eight renders declaring CUDA (one `208x117` window among seven
1920x1080 frames), and the comparison passed - `mae 0.0` and `max 0` against
the source times two, and the same against the other frame over 8,294,400 bytes.
Exit 0, four test cases in `junit.xml` with no failure. Evidence:
[`matrix.json`](../../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/matrix.json),
[`junit.xml`](../../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/junit.xml),
[`index.html`](../../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix/index.html),
and the run's own log
([`matrix-run.log`](../../evidence/2026-12-05-windows/resolve-21.2.1.7/matrix-run.log)).

**Run, 2026-12-07.** The same host, re-run after `parity.py` became the one
tolerance table (`tests/resolve/parity.py`, policy: [`testing-layers.md`](../../references/testing-layers.md) §6), with all three cases: `reference-cpu` passed in 73.2 s,
`cuda-gpu` in 68.8 s and `opencl-own-device` in 58.3 s (209.3 s in all), and each
device case was compared with `reference-cpu` under `host-byte` - `mae 0.0`,
`max 0` in R, G, B and A over 8,294,400 bytes, and the same against the source
times two. All nine renders of each case declared their path (CUDA on the host's
stream; OpenCL `opencl=0 queue=null` on the plug-in's own device; one `288x162`
analysis window among eight 1920x1080 frames). Five test cases in `junit.xml`
with no failure, exit 0. The cases now carry `"gui": true`: `-nogui` stopped
answering on this machine between attempts (the host log's `Failed to connect to
script server`), and the UI start this README already documents connected at
once. Evidence: [`matrix-run.log`](../../evidence/2026-12-07-matrix/matrix-run.log),
[`matrix.json`](../../evidence/2026-12-07-matrix/matrix.json),
[`junit.xml`](../../evidence/2026-12-07-matrix/junit.xml),
[`index.html`](../../evidence/2026-12-07-matrix/index.html), and each case's
`report.json`, `path.log`, `run.log` and frame in `matrix/cases/<id>/`.

## What is not here yet

- The `.drp` projects and hand-made reference images: one still is enough for the
  built project, and a non-default parameter no longer needs a project either
  (run 2 sets it at build time). A `.drp` would only add the GUI-authored case.
- A prepared project per case: every case builds its own timeline with
  `--build-project`, so a case is `(bundle, effect, mode)` rather than a `.drp`
  this host exported and a run imports.
- Anything that would select a render backend: Resolve's GPU mode is a user
  preference, so the plug-in has to declare which path it took and the harness
  has to read that declaration back.
