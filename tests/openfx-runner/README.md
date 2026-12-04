# tests/openfx-runner - the reference plug-in through a third-party host

Every host this repository has run is its own: `testkit/fake_host.cpp` was
written to its expectations, and DaVinci Resolve is a seat that CI does not
have. This is neither. It is
[`openfx-runner`](https://github.com/nweston/openfx-runner) - the Rust,
scriptable, headless host named in
[`competitive-analysis.md`](../../references/competitive-analysis.md) §5 -
built from source at commit `d245541`, driven by the JSON command file its
README documents, and compared against a committed golden.

## What runs

```bash
# 1. the bundle: gain 2.0, so the host cannot skip render() as an identity
REFERENCE_GAIN_DEFAULT=2.0 templates/minimal-ofx/build.sh

# 2. the host (pinned; applies host.patch, builds into build/openfx-runner)
tests/openfx-runner/build-runner.sh

# 3. one Filter render, decoded and compared to the golden
python3 tests/openfx-runner/run.py \
    --runner build/openfx-runner/target/release/openfx-runner \
    --bundle templates/minimal-ofx/build/bundle/ReferenceGain.ofx.bundle \
    --json evidence/2026-12-05-windows/openfx-runner-report.json

# the comparator, without a host or a decoder
python3 tests/openfx-runner/run.py --selftest
```

`run.py` writes the command file, runs the host, finds the EXR this run wrote
(a file that appeared or changed after the directory was snapshotted, the same
rule as `tests/resolve/output_files.py`), decodes both frames to
`gbrapf32le` with ffmpeg, and compares every channel. The bound is
`--threshold`, default `1e-6`, and the golden is exact float arithmetic, not
an 8-bit round trip.

## The golden

`fixtures/source.exr` is ffmpeg's `testsrc2` at 64×64, `gbrapf32le`.
`fixtures/golden.exr` is that source times two in every channel,
generated once at float precision and committed. The plug-in multiplies RGBA by the gain (its own description says so), so
this is the frame a correct host-side run must produce; a frame that skipped `render()` differs
everywhere by `|2-1| × value`.

The measured run is exact: `mae 0, max 0, alpha max 0`. `--threshold 1e-6` is
written down so a future float difference is a decision, not a silent pass;
the comparator's self-test proves it can fail (a doubled frame and a changed
alpha both fail).

## What the host cannot do

The upstream README states the limits, and they are not this repository's
claims to fix: single-threaded, still images only, Filter context only, no
timelines. It does not check conformance. This test therefore says nothing
about tiles, multi-resolution, parameter animation, or the General context;
those are `testkit` and Resolve claims, recorded elsewhere.

## The patches

The pinned commit does not run a bundle built on the C++ support library, so
`host.patch` is committed beside the test and applied by `build-runner.sh`.
Every hunk is a host bug this test found, with the evidence in the row 114
report:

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
  library reads unconditionally when it wraps an image.

The first refusal is kept in
[`host-before-errors.log`](../../evidence/2026-12-05-windows/openfx-runner/host-before-errors.log):
`Error running command: CreatePlugin` then
`OfxActionLoad failed: OfxStatus(ErrMissingHostFeature)`. That is the state
`host.patch` answers; it is not a failure of the plug-in.

The patch is not a change to the plug-in: it is the difference between the
host as published and a host that can load a support-library bundle. The
plug-in side needed one fix of its own, now in the reference template:
`GetRegionOfDefinition` (the host asks for it before a render). The host also
reads `Contents/Info.plist`, which a Win64-only bundle does not carry - and
`testkit/check-ofx-artifact.bat` refuses one for an architecture that is not
macOS - so `run.py` copies the built bundle, adds the plist to the copy and
gives the host that copy. The template's own artifact is unchanged.

The CI job for this test is `openfx-runner` in
[`.github/workflows/linux.yml`](../../.github/workflows/linux.yml).
