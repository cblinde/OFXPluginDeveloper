# tests/openfx-runner - the reference plug-in through a third-party host

Every host this repository has run is its own: `testkit/fake_host.cpp` was
written to its expectations, and DaVinci Resolve is a seat that CI does not
have. This is neither. It is
[`openfx-runner`](https://github.com/nweston/openfx-runner) - the Rust,
scriptable, headless host named in
[`competitive-analysis.md`](../../references/competitive-analysis.md) §5 -
built from source at commit `d245541`, driven by the JSON command file its
README documents, and compared against committed goldens.

## What runs

```bash
# 1. the bundle: gain 2.0, so the host cannot skip render() as an identity
REFERENCE_GAIN_DEFAULT=2.0 templates/minimal-ofx/build.sh

# 2. the host (pinned; applies host.patch, builds into build/openfx-runner)
tests/openfx-runner/build-runner.sh

# 3. the CPU suites, decoded and compared to the goldens
python3 tests/openfx-runner/run.py \
    --runner build/openfx-runner/target/release/openfx-runner \
    --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
    --suite layout,sequence,timers,messages

# the GPU path: a second build of the same host, --features cuda, and the
# CUDA template's bundle (gain 2.0 by the case's own SetParams)
templates/minimal-cuda-ofx/build.sh
python3 tests/openfx-runner/run.py \
    --runner build/openfx-runner/target/release/openfx-runner \
    --cuda-runner build/openfx-runner/target-cuda/release/openfx-runner \
    --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
    --suite gpu

# the comparator, without a host or a decoder
python3 tests/openfx-runner/run.py --selftest
```

`--suite` takes a comma-separated list of `base`, `layout`, `sequence`,
`timers`, `gpu`, `messages` or `all`, and defaults to `base` so a run that
names no suite is the one render the first version of this test did. `run.py`
writes each command file, runs the host, finds the EXR that run wrote (a file
that appeared or changed after the directory was snapshotted, the same rule as
`tests/resolve/output_files.py`), decodes both frames with OpenEXR and compares
every channel. The bound is `--threshold`, which defaults to `max_abs` in
`thresholds.json` (`1e-6`), and the golden is exact float arithmetic, not an
8-bit round trip.

`run.py` decodes through OpenCV and falls back to the `OpenEXR` module. The
fallback is not decoration: OpenCV's Linux wheels carry no OpenEXR codec, so
`cv2.imread` answers None for the golden on Ubuntu while the Windows wheel reads
it (CI run 48153955581 stopped exactly there), and the CI job installs both.

The GPU suite builds its own host, because the feature is a compile-time one:

```bash
tests/openfx-runner/build-runner.sh --features cuda
# build/openfx-runner/target-cuda/release/openfx-runner, which --cuda-runner takes
```

`cust` finds the toolkit through `CUDA_PATH` - `C:\Program Files\NVIDIA GPU
Computing Toolkit\CUDA\v13.0` on the machine that measured this, `...\v12.9` in
CI, where the toolkit step installs that version. The 2026-12-08 build's tail is
[`gpu-build.log`](../../evidence/2026-12-08-openfx-runner/gpu-build.log), and the
binary it wrote is the one `--cuda-runner` names.

## The twelve cases

Measured 2026-12-08 on Windows, every case `PASS` with `mae 0, max 0, alpha max
0` against its golden
([`report.json`](../../evidence/2026-12-08-openfx-runner/report.json),
[`run.log`](../../evidence/2026-12-08-openfx-runner/run.log)):

| Case | Command the case adds | What it asks that `base` cannot |
|---|---|---|
| `base` | `Input` + `Render`, 64×64 at origin 0 | the first host render ([`test-runs-and-tools.md`](../../references/test-runs-and-tools.md) §1), still the default |
| `rowbytes` | `Input.rowbytes: 1028`, `RenderLayout.rowbytes: 1032` | the plug-in's pitch arithmetic: 4 bytes of padding on the input's 1024-byte row and 8 on the output's, so a plug-in that assumes `stride == width` disagrees from row 1 |
| `origin` | `Input.origin: [-8, -8]`, project 56×56, window `[0, 0, 56, 56]` | a buffer whose first pixel is not (0,0), and the window-to-buffer offset that follows: the expected frame is the golden's bottom-left 56×56 |
| `window` | `RenderLayout.render_window: [8, 8, 24, 24]` | a render window smaller than the project: the plug-in must allocate and fill only 16×16 |
| `roi` | `origin` + `crop_inputs_to_roi: true` | an input cropped to the RoI, so the source's origin is the window's, not (−8, −8) |
| `sequence-1` | `frame_range: [0, 8]`, `processing: {"MultiThread": 1}` | that nine frames out of one instance are nine frames, not one frame nine times |
| `sequence-4` | the same range, `{"MultiThread": 4}` | that the host's own chunking over one instance does not corrupt a frame |
| `sequence-time` | `sequence-4` + the probe bundle | the `kOfxPropTime` the host passed to each render, read from inside the plug-in |
| `timers` | `EnableTimers` / `FinishTimers` | what each action cost, not only what the frame cost |
| `gpu` | `processing: "Gpu"` on the `--cuda-runner` build, with `--cuda-bundle` (the CUDA template) | a host that hands device memory, and what it does *not* hand |
| `message-ok` | `ConfigureMessageSuiteResponses: ["OK"]` + the probe bundle | a plug-in that asks the host for something and is answered |
| `message-failed` | `ConfigureMessageSuiteResponses: ["Failed"]` | the same call answered `kOfxStatFailed` (1), and the plug-in continuing to a correct frame |

There is one golden, `fixtures/golden.exr`: the 64×64 source times two in every
channel, committed at float precision. A case with a smaller window, a shifted
origin or a cropped input compares the matching rectangle of that one file, so
`crop()` in `run.py` is the only place the layout arithmetic lives and every
case's expectation is still a file a reviewer can open.

`sequence-time` records `render time=0.000 … time=8.000 …` from the probe's own
log and asserts the list is `0..8`; the plug-in that computes it ignores time,
so what the case proves is the host's contract, not the plug-in's animation.

`gpu` also asserts the path log: the CUDA build prints
`CUDA 64x64 stream=none`, which says the frame went through a device buffer and
that no host stream was set (see §5.2 of the analysis for what that means).

## The decoder, and why it is not ffmpeg

The first version of this test decoded both frames with
`ffmpeg -f rawvideo -pix_fmt gbrapf32le` and compared the bytes. It measured
`mae 0` - and it would have measured `mae 0` for a frame that was wrong,
because ffmpeg 7.1 misassembles this host's tiled EXR: a 64×64 file holding one
white pixel at (0,0) decodes as 1027 bright samples out of 4096, with the last
16-row tile filled edge to edge. Both sides were wrong the same way
([`decoder.log`](../../evidence/2026-12-08-openfx-runner/decoder.log)).

`run.py` therefore decodes with OpenEXR itself, through OpenCV's
`IMREAD_UNCHANGED` with `OPENCV_IO_ENABLE_OPENEXR=1`, and converts BGR→RGBA.
With the correct decoder all five layout cases match their goldens exactly,
which is the opposite of the conclusion the broken decoder suggested: the host
was right, the comparison was not.

## The probe bundle

`probe/` is a small C plug-in (`com.ofxplugindeveloper.messageprobe`) built by
`run.py` on demand into `build/openfx-runner-probe`, with `/W4 /WX` on MSVC and
`-Wall -Wextra -Werror` elsewhere. It exists because no template can answer the
two questions the last rows ask: which time the host passes each frame, and
what the host answers a message. It logs to `$MCOFX_PROBE_LOG`:

```
render time=3.000 window=0,0,64,64
bounds srcb=0,0,64,64 srcrb=1024 dstb=0,0,64,64 dstrb=1024
```

and, only when `$MCOFX_PROBE_MESSAGE` is set (the two `message` cases), adds
`message=ok status=0` or `message=failed status=1` to the render line. The
suite fetches with `getPropertySet`/`getParamSet` rather than reusing the
handle from the action: this host keeps one handle registry per type, so a
render's `inArgs` handle is not an effect handle and `fetchSuite` on it
returns null.

## The golden

`fixtures/source.exr` is ffmpeg's `testsrc2` at 64×64, `gbrapf32le`.
`fixtures/golden.exr` is that source times two in every channel, generated once
at float precision and committed. The plug-in multiplies RGBA by the gain (its
own description says so), so this is the frame a correct host-side run must
produce; a frame that skipped `render()` differs everywhere by
`|2-1| × value`.

The measured run is exact: `mae 0, max 0, alpha max 0`. `--threshold 1e-6` is
written down so a future float difference is a decision, not a silent pass;
the comparator's self-test proves it can fail (a doubled frame, a changed
alpha, a shifted frame and a wrong crop each fail).

## What the host cannot do

The upstream README states some of the limits and the source states the rest;
they are not this repository's claims to fix:

- **Filter context only.** The other five contexts are advertised, and the
  README says Filter "works".
- **Float RGBA/Alpha only.** `CreateFilter` refuses a descriptor that does not
  name float at index 0.
- **One instance per run.** The command file can create several, but the
  parameter and property suites are addressed by one registry.
- **No host stream.** The CUDA path allocates and copies device buffers and
  never sets `kOfxImageEffectPropCudaStream`, so the plug-in is always on its
  own-stream branch.
- **A stub multithread suite.** `Processing::MultiThread(n)` is real (it
  chunks the range over `n` threads against one instance), but the plug-in-
  facing suite the patch supplies calls the function on the calling thread.
- **No conformance checking.** It is explicitly not a goal.

This test therefore says nothing about tiles, multi-resolution, parameter
animation driven by the plug-in, or the General context; those are `testkit`
and Resolve claims, recorded elsewhere.

## The patches

The pinned commit does not run a bundle built on the C++ support library, so
`host.patch` is committed beside the test and applied by `build-runner.sh`.
Every hunk is a host bug a run here found:

- `openfx-rs`/`openfx-sys` are not crates.io packages; the patch forwards
  both to their git repositories;
- an optional OFX 1.4 `MessageSuite` v2 made `fetchSuite` assert instead of
  answering null;
- `propGetDimension` answered `ErrUnknown` for a missing property where the
  property suite says zero: every `addSupportedContext` then failed and the
  host reported `ErrMissingHostFeature`;
- the memory and multi-thread suites were declared and panicked
  (`Not implemented!`); they are now a real allocator and a single-threaded
  call;
- images did not carry `kOfxImagePropUniqueIdentifier`, which the support
  library reads unconditionally when it wraps an image;
- the CUDA path returned a slice into a temporary: `CudaStorage::as_pixels`
  copied the device buffer into a `Vec` that was dropped before the slice was
  used, so a render read freed host memory and measured values up to `5e34` and
  NaN. The storage now keeps the host copy alive
  (`src/cuda.rs`, the hunk the 2026-12-08 run added);

The first refusal is kept in
[`host-before-errors.log`](../../evidence/2026-12-05-windows/openfx-runner/host-before-errors.log):
`Error running command: CreatePlugin` then
`OfxActionLoad failed: OfxStatus(ErrMissingHostFeature)`. That is the state
`host.patch` answers; it is not a failure of the plug-in.

The patch is not a change to the plug-in: it is the difference between the
host as published and a host that can load a support-library bundle and read
back a device frame. The plug-in side needed one fix of its own, now in the
reference template: `GetRegionOfDefinition` (the host asks for it before a
render). The host also reads `Contents/Info.plist`, which a Win64-only bundle
does not carry - and `testkit/check-ofx-artifact.bat` refuses one for an
architecture that is not macOS - so `run.py` copies the built bundle, adds the
plist to the copy and gives the host that copy. The template's own artifact is
unchanged.

`host.patch` applies to a clean checkout of `d245541` (`git apply --check`),
and `build-runner.sh` applies it after checking out the pinned commit.

The CI jobs for this test are `openfx-runner` in
[`.github/workflows/linux.yml`](../../.github/workflows/linux.yml), which runs
the layout, sequence, timers and message suites on the CPU, and two steps in
[`windows.yml`](../../.github/workflows/windows.yml): one builds the host with
`--features cuda` against the toolkit that job installs - `CUDA_PATH` is
`C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.9` on `windows-latest`,
and the step names it because `cust` finds the toolkit through that variable -
and the other runs `--suite gpu` on any runner whose `nvidia-smi -L` answers.
`windows-latest` has no device, so there the compile is the coverage and the
step says why it stopped; the frame numbers on this page are the 2026-12-08 run
on the machine with an RTX 3060, not a CI measurement.
