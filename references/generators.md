# Generator plug-ins: a frame with no source clip

A generator invents the picture. It is the one context where the four habits a
filter teaches are all wrong, and [`templates/minimal-generator-ofx/`](../templates/minimal-generator-ofx/)
is the scaffold that keeps them right: a solid-gradient page with a canvas size,
an optional source clip, and a test that turns the frame over if the row mapping
is wrong.

One sentence covers the difference, and it comes from the SDK's own generator:
**there has to be an input clip, even for generators**
(`.ofx-ref/Support/Plugins/Generator/noise.cpp:253`). A generator declares the
source clip and marks it optional; it declares no source *image*, and it fills
every pixel it is asked for.

## 1. The four differences from a filter

| | Filter | Generator |
|---|---|---|
| Context | `eContextFilter` (and/or `eContextGeneral`) | `eContextGenerator` |
| Clips | source + output, source required | output, plus an **optional** source |
| Region of definition | copied from the source clip | asked of the project, or from a canvas parameter |
| `isIdentity` | true at neutral settings, and worth having | always false - there is no frame to hand back |
| `render` | may leave pixels alone | must write every pixel of the render window |

The `isIdentity` row is why a generator cannot reuse the reference filter's
cheapest optimisation: a filter that returns `kOfxStatOK` with the source clip is
free, and a generator that does the same hands the host a clip that does not
exist. `minimal-generator-ofx/src/Plugin.cpp` overrides it with
`return false;` and a comment saying why, so nobody "optimises" it back.

`render` fills the window for the same reason: a filter's unwritten pixels are a
bug the destination copy hides, and a generator's are the host's uninitialised
memory. [`SKILL.md`](../SKILL.md) §1 rule 10 is the status half of the same
rule: a render that cannot fill the frame fails the frame.

## 2. Clips: the output, the optional source, the mask

`describeInContext` for a generator declares:

```cpp
OFX::ClipDescriptor* srcClip = desc.defineClip(kOfxImageEffectSimpleSourceClipName);
srcClip->addSupportedComponent(OFX::ePixelComponentRGBA);
srcClip->setSupportsTiles(false);
srcClip->setIsMask(false);
srcClip->setOptional(true);          // a host may place the effect with nothing connected

OFX::ClipDescriptor* dstClip = desc.defineClip(kOfxImageEffectOutputClipName);
dstClip->addSupportedComponent(OFX::ePixelComponentRGBA);
dstClip->setSupportsTiles(false);

// optional: the mask a compositing user connects (item 3 below)
OFX::ClipDescriptor* maskClip = desc.defineClip("Mask");
maskClip->addSupportedComponent(OFX::ePixelComponentAlpha);
maskClip->addSupportedComponent(OFX::ePixelComponentRGBA);
maskClip->setSupportsTiles(false);
maskClip->setIsMask(true);
maskClip->setOptional(true);
```

Three rules follow from that pair, and each one is a crash or a missing menu entry
when it is broken:

1. **Declare the source clip even if you never read it.** `fetchClip()` for an
   undeclared clip throws `OFX::Exception::Suite` out of the constructor - it calls
   `clipGetHandle` and re-throws the status with `throwSuiteStatusException`
   (`Support/Library/ofxsImageEffect.cpp:1398`) - and the plug-in never appears.
   It does **not** return null, so a null check is not the guard you need - the
   declaration is.
2. **`setOptional(true)` is what makes "no source" legal.** Without it the host
   treats the unconnected clip as a configuration error and refuses to place the
   effect. At render time the question is `_srcClip->isConnected()`, asked every
   render and never once in the constructor: a host may connect the clip between
   two frames.
3. **A mask is the same pair with `setIsMask(true)`.** Two clips of one effect can
   differ in bounds, pixel format and pixel aspect ratio, so a mask must be mapped
   rather than cast: build the destination rectangle in canonical coordinates,
   convert the mask's bounds into it, and read through
   the mask's own `kOfxImagePropRowBytes` - never the output's. A mask whose
   components are `Alpha` has one channel per pixel, a mask whose components are
   `RGBA` has four; `Clip::getPixelComponents()` answers which one this render is.
   Sampling a mask through the wrong pitch is the "mask checks passed and the
   picture was upside down" class of bug: both were sampled the same wrong way,
   so they agreed with each other. Outside the mask's bounds there is no sample:
   this repository's rule is 0 - a mask that does not cover a pixel leaves it
   unmasked, and a premultiplied output takes its colour with it. The template
   compares the mask's bounds against the window's coordinates directly because
   it declares `setSupportsMultipleClipPARs(false)`, so both clips carry one pixel
   aspect ratio; a plug-in that allows several has to scale by the ratio first.
   A mask in any *other* component set is unsupported: the template refuses the
   frame with `kOfxStatErrUnsupported` and composes nothing, which is the one
   outcome a host will not report for it.

**The mask rules are `[V]`.** `templates/minimal-generator-ofx` declares a `Mask`
clip (`setIsMask(true)`, optional, `Alpha` and `RGBA`), composes it into the frame,
and its ladder runs it four ways: an `Alpha` mask over the whole frame, the same
mask with its bounds inset six pixels - so the window holds pixels no mask pixel
covers - an `RGBA` mask whose first channel is a marker and whose alpha channel
carries the mask, and a mask in an unsupported `RGB` component set, which the
plug-in must refuse. The host stub in [`../testkit/fake_host.cpp`](../testkit/fake_host.cpp)
builds that image with its own pitch, two padding pixels wider than the other
images', so the mask's stride is not the output's even when both carry four
channels. Each run renders the frame once without the mask first, then asserts: the image
is there and declares the components the run asked for; the mask's row pitch
differs from the output's; the unmasked frame's own alpha is 1, which the stage
asserts by name rather than assuming it inside the mask comparison (a build that
writes 0.5 fails there with `worst deviation 0.500000 at pixel 0` and harness exit
1 - [`alpha-half.log`](../evidence/2026-12-11-mask-baseline/alpha-half.log)); the composed
alpha inside the mask's bounds is the unmasked frame's alpha times the mask,
within 1e-6; every colour channel there is the unmasked frame scaled by the mask,
within 1e-6 - a plug-in that scales alpha alone passes the alpha check and fails
this one; outside the bounds both are 0; and an `RGBA` mask was read through
its alpha channel. The fourth run asserts the refusal instead: the baseline render
without the mask, then a render with the `RGB` mask, which must answer
`kOfxStatErrUnsupported` and leave the destination byte for byte as the baseline
left it. Results **[V]**: `100 checks, 8 skipped, 0 failed`, `104 checks, 6 skipped,
0 failed`, `102 checks, 6 skipped, 0 failed` and, for the refusal, `76 checks, 0
skipped, 0 failed`; before the baseline-alpha check these were 98, 102 and 100
(`../evidence/2026-12-10-feedback/mask-runs.log` for the first run,
`../evidence/2026-12-11-mask-baseline/mask-baseline-alpha.log` for the counts above). Four controls
are in that log, on purpose-broken builds: reading channel 0 as the mask fails with
`max deviation 0.625000 at pixel (2,0)`, clamping to the mask's edge instead of
reading 0 outside the bounds fails with `worst 0.750000 at pixel (8,0)`, letting
the `RGB` mask through fails with `kOfxStatOK` where `kOfxStatErrUnsupported` was
required, and scaling only the alpha fails with `mask: the colour inside the mask's
bounds is the unmasked frame scaled by it: 3072 pixels, max deviation 0.637500 at
pixel (0,0)`. What
is *not* measured is a host's own mask behaviour - which components it publishes,
whether its mask covers the window - because no host has rendered this template
(§7).

An optional clip that is connected but whose image the host cannot deliver
(`fetchImage` returns null) is a failed frame, not a fallback: report
`kOfxStatFailed` and write nothing. [`SKILL.md`](../SKILL.md) §1 rule 10 is the
same rule for every context.

## 3. Region of definition: ask the project

There is no input region to copy, and `describeInContext` is too early to know the
project format. `getRegionOfDefinition` is asked per render, so that is where the
answer lives:

```cpp
bool SolidGradientPlugin::getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args,
                                                OfxRectD& rod)
{
    OfxPointD size = getProjectSize();                 // pixels
    double par = getProjectPixelAspectRatio();         // canonical units are pixels / par
    if (!(par > 0.0)) par = 1.0;                       // a host that answers 0 must not divide
    rod = {0.0, 0.0, size.x / par, size.y};
    return rod.x2 > 0.0 && rod.y2 > 0.0;               // false: "unknown, use the clip"
}
```

`getProjectSize()` and `getProjectPixelAspectRatio()` are on `OFX::ImageEffect`
(`.ofx-ref/Support/include/ofxsImageEffect.h:1022` and `:1031`). Return `false`
when the size is not real: a generator has no clip to fall back to, and a host
handles "unknown" better than a zero-sized region. The template adds two integer
canvas parameters that override the project format - 0 means "follow the
project" - because a page size is what a generator's user actually changes, and
the arithmetic then lives in exactly one function.

One consequence for the render: the RoD is the frame, `args.renderWindow` is what
this call must fill, and the two are equal only while the plug-in declares
`setSupportsTiles(false)`. Keep it declared that way for a generator that
composes a whole page: tiled evaluation rebuilds the same layout per tile and
multi-resolution would need it re-derived per level
([`roi-tiling-and-render-hints.md`](roi-tiling-and-render-hints.md) §2).

## 4. Row order: row 0 of your buffer is the top

This is the trap a filter never meets. A filter copies row `y` to row `y`, so any
two sign errors cancel. A generator composes in its own buffer, top-down, and then
has to place that buffer in the host's image - and the host's `y1` is the
**bottom**.

```cpp
// compose top-down: row 0 of `scratch` is the top of the window
for (int r = 0; r < height; ++r) {
    float* row = scratch.data() + r * width * 4;
    fillRow(row, blend(top, bottom, height > 1 ? double(r) / (height - 1) : 0.0));
}

// place it through getPixelAddress(), one row at a time
for (int r = 0; r < height; ++r) {
    const int y = window.y2 - 1 - r;                  // 0 at the top -> y2-1
    float* dstRow = static_cast<float*>(dst->getPixelAddress(window.x1, y));
    std::memcpy(dstRow, scratch.data() + r * width * 4, width * 4 * sizeof(float));
}
```

Read `getPixelAddress(x, y)` and never `data + y * rowBytes`: the base pointer
addresses `bounds.y1`, not row 0, and `rowBytes` may be negative
([`pixel-formats-and-pitch.md`](pixel-formats-and-pitch.md) §1). Reading an input
(a mask, an optional source) goes the same way round: an input row `y` is not
your buffer's row `r` unless you subtract.

The failure is invisible to every check that does not know what the picture should
be. Coverage, containment, colour and mask comparisons all pass on an upside-down
page, and the customer sees it in the first second. So the template ships a test
that knows: a committed golden gradient, its top colour at the top, compared
pixel by pixel, and two controls that must fail - the upside-down golden, and a
host that claims its pointer addresses the frame's top.

## 5. What the template proves, and how to run it

`templates/minimal-generator-ofx/test/run-tests.sh` (and `.bat`) build the
bundle, compile and run `test/half_test.cpp` - the binary16 conversion of
[`pixel-formats-and-pitch.md`](pixel-formats-and-pitch.md) §3, compared with the
platform conversion - then run the shared contract harness in the generator
context, compare the frame against `test/golden-gradient.bin` in both legal image
layouts, require the two controls to be refused, and then run the harness four
times with a mask clip (`--mask alpha`, `--mask alpha --mask-inset 6`, `--mask
rgba`, and `--mask rgb` for the unsupported case). Nine stages, then. The results
here, on Windows, are in §7.

The root `./run-tests.sh` runs this ladder in both branches, next to the
reference filter's. It ran on Windows on 2026-12-10 and on Linux in CI on
2026-12-28 (run `52360802222`, `suites` job `161951975117`, commit `8d4d863`):
all nine stages passed on Linux-x86-64, with `half_test: 1158765 conversions, 0
mismatches` and the contract, golden, controls and mask runs green
([`linux-suites.log`](../evidence/2026-12-28-backlog/linux-suites.log)).

**Where this template comes from, and what stops it drifting.** It is a
hand-written fork of `templates/minimal-ofx`. `tools/new-template.py` emits a
template by substituting identity into its parent's committed bytes, and that
cannot produce this one: the context, the clip set, the `describe()` block, the
row mapping, the RoD and a nine-stage ladder are design, not names. So the fork
is held to a spec instead - `tools/template-specs/minimal-generator-ofx.json`
lists which files are byte-identical to the parent (`exports.map`,
`test/run-analysis.sh`) and which are its own, and
`python3 tools/new-template.py --check-fork` fails if a "same" file differs from
the parent, if an "own" file is identical to the parent's (then it belongs under
"same"), if the template has a file the spec does not list, or if the parent's
identifier or target name survives in the fork. A change to `minimal-ofx` that
this template should take now fails there instead of drifting quietly. The root
`./run-tests.sh` runs it beside `--check-spec` for `minimal-ofx` and the tool's
own eleven-case selftest.

One harness detail costs an hour if it is guessed: `--context` accepts either the
**value of the OFX constant** or its short name (`generator`), in any letter
case; an unknown value is refused before the module loads.

```sh
templates/minimal-generator-ofx/test/run-tests.sh

# or by hand, after building
testkit/build-contract-test.sh build/contract_test .ofx-ref
build/contract_test path/to/SolidGradient.ofx \
  --id com.ofxplugindeveloper.solidgradient \
  --context OfxImageEffectContextGenerator \
  --clip Source --clip Output \
  --param topColor:rgb --param bottomColor:rgb \
  --param canvasWidth:int --param canvasHeight:int \
  --non-identity --size 64x48 --concurrency-threads 0 \
  --golden templates/minimal-generator-ofx/test/golden-gradient.bin
```

`--context generator` fails with `kOfxStatFailed` at
`DescribeInContext` before any plug-in code runs, because Support maps the context
string to an enum and cannot map that one; `../testkit/README.md` §3 carries the same
note. `--clip Source` is passed even though the plug-in treats the clip as
optional: the harness declares the clips it is told about, and a generator's
source clip is declared, just not required.

`test/make_golden.py` regenerates the golden, and `--flip` writes the control.
Never hand-edit either file: a golden that was edited to match the render is the
one check that can no longer fail.

## 6. The rest of a composed frame

Three subjects a generator meets first, each with its own document:

- **Writing every depth you advertise.** A generator that lists byte, short, half
  and float needs four write paths, and the half conversion is the one that is
  easy to get wrong ([`pixel-formats-and-pitch.md`](pixel-formats-and-pitch.md) §3).
  The template declares float only and refuses the rest with
  `kOfxStatErrUnsupported`, which is the honest minimum.
- **Caching the layout, mask or atlas.** A composed product that survives
  scrubbing is not rebuilt per frame, and the key holds exactly what it depends
  on ([`performance-model.md`](performance-model.md) §2). "No unconditional
  rebuild in render" belongs next to "no `cudaMalloc` in render": both are the
  same anti-pattern at different levels.
- **Finding a bundled asset** - a font, a LUT, a texture. OFX has no file
  parameter and `kOfxPluginPropFilePath` is not set by every host, so the module's
  own directory is the anchor ([`packaging-standards.md`](packaging-standards.md) §1,
  "Finding a bundled file at run time"). A font path arrives as a string
  parameter with a bundled fallback; `StringParamDescriptor::setFilePathExists` is
  a hint to the host's file chooser and nothing more.

## 7. What has run

Windows, 2026-12-10, this machine (MSVC 19.50, OpenFX 1.5.1 at the pinned commit):

| Check | Command | Result |
|---|---|---|
| Build and artifact | `templates/minimal-generator-ofx/build.bat` | exit 0 **[V]**; `SolidGradient.ofx.bundle/Contents/Win64`, 2 exports (`OfxGetNumberOfPlugins`, `OfxGetPlugin`), imports on the allowlist |
| Contract, generator context | `test/run-tests.bat` | **88 checks, 4 skipped, 0 failed** in both legal layouts, twice per process (two load/unload cycles) **[V]** |
| Golden comparison | the same run, `--golden test/golden-gradient.bin` | `render matches the golden` in both layouts |
| Binary16 conversion | `test/half_test.cpp`, built by the same CMake project | **1,158,765 conversions, 0 mismatches** against the F16C instruction, and its truncating twin differs on 15,871 ties **[V]** (`../evidence/2026-12-10-feedback/half-test.log`) |
| Mask, in bounds | `test/run-tests.bat`, `--mask alpha` | **100 checks, 8 skipped, 0 failed** **[V]** ([`mask-baseline-alpha.log`](../evidence/2026-12-11-mask-baseline/mask-baseline-alpha.log)): the unmasked frame's alpha is 1 as its own check, the composed alpha is that alpha times the mask to 1e-6, every colour channel is the unmasked frame scaled by it to 1e-6, and the mask's pitch is not the output's |
| Mask, bounds inset | the same, `--mask alpha --mask-inset 6` | **104 checks, 6 skipped, 0 failed** **[V]**: the 1,200 pixels outside the mask's bounds are 0, in colour and in alpha |
| Mask, RGBA | the same, `--mask rgba` | **102 checks, 6 skipped, 0 failed** **[V]**: the alpha channel was read, not the 0.125 marker in channel 0 (`../evidence/2026-12-10-feedback/mask-runs.log`) |
| Mask, unsupported | the same, `--mask rgb` | **76 checks, 0 skipped, 0 failed** **[V]**: `kOfxStatErrUnsupported`, and the destination is byte-identical to the baseline render without the mask |
| Upside-down control | `make_golden.py --flip` | refused **[V]**: `max deviation 0.750000 at pixel 0,0 channel 0: 0.850000 vs 0.100000` |
| Top-origin control | `test/run-tests.bat`, `--image-origin top` | refused **[V]**: `max deviation 0.750000 at pixel 0,0 channel 0: 0.100000 vs 0.850000` - the host's pointer/`bounds` disagreement reads back mirrored, the flip the other way round (`../evidence/2026-12-10-feedback/generator-ladder.log`) |
| Rendering inside `openfx-runner` | `tests/openfx-runner/render-templates.py` | **64x48 Generator frame matches `test/golden-gradient.bin`: mae 0.0 and max 0.0, alpha max 0.0 [V]** (`../evidence/2026-12-15-backlog/render-templates.log`) |
| Rendering inside a commercial host | - | **not run [U]**: no Resolve, Nuke, SCRATCH or Natron session has rendered this template |

Linux, 2026-12-28, GitHub Actions `linux` run `52360802222` (`suites` job
`161951975117`, commit `8d4d863`, log
[`../evidence/2026-12-28-backlog/linux-suites.log`](../evidence/2026-12-28-backlog/linux-suites.log)):
`test/run-tests.sh` ran all nine stages on Linux-x86-64 and exited 0 - build and
artifact check OK, `half_test: 1158765 conversions, 0 mismatches` (reference-only
path, no F16C in that build), contract **90 checks, 4 skipped, 0 failed** in both
legal layouts and the golden matched in both, both controls refused, and the four
mask runs at **100 / 104 / 102 / 76 checks, 0 failed** (skips 8 / 6 / 6 / 0). The
root `linux.yml` step also asserts the generator stage and the `half_test` line
are present in the log.

The two measured runs are the reason this document can state the row mapping as a
rule instead of advice: the comparison names the pixel row it found wrong.

## 8. The two ladders, and the check that keeps them one list

`templates/minimal-generator-ofx/test/run-tests.bat` and `run-tests.sh` carry the
same nine stages, one for Windows and one for POSIX, and each is written by hand.
They have already diverged once: the top-origin control lived only in the `.sh`,
while the `.bat` printed "both controls are refused" after running one, and
nothing failed, because the platform that ran was the platform with the gap.

`tools/check-generator-stages.py` reads both files and refuses a ladder that is not
numbered 1..9 in order, a stage that exists on one platform only, and a stage whose
text differs between the ladders after the Windows `^` escapes and a trailing
parenthetical are removed - the `.sh` names the sanitizer it compiled with, and the
`.bat` has none, which is the one legitimate difference. The comparison is of the
printed text because that text is the stage name in the run log: two ladders that
print different names are two logs a reader cannot compare, and a matching count
proves nothing when one of them lies. Measured 2026-12-12: nine stages, the two
ladders agree, and the check found the `[2/9]` label worded two ways before this
pass made it one sentence
([`generator-stages.log`](../evidence/2026-12-12-generator-stages/generator-stages.log),
and the three faults in
[`fault-injection.md`](../evidence/2026-12-12-generator-stages/fault-injection.md)).

## 9. The controls the host cannot store: a preset file, and its round trip

A generator has no source clip to carry its settings, and a host has no preset
browser for one, so a `name=value` file the plug-in writes and reads is the only
way a user keeps a look. The rules that make it a feature rather than a text dump:

- **Every parameter that reaches the engine appears in the file, with its kind.**
  A control that changes the picture and is missing from the table is lost on the
  next load, silently.
- **A choice is written as its option text, not its index.** A hand id survives a
  menu that gains an entry; an index does not.
- **Trim the name only, never the value.** A prompt that ends in spaces must
  round-trip; trimming the whole line loses them.
- **An integer that does not fit `int` is skipped and counted**, not wrapped.
- **The check is a round trip, and it covers a control the node only shows after
  another is set** (a mix that is hidden while its mode is None). The load path
  must refresh that visibility too, so the check sets the values, saves, changes
them, loads, and asserts every one - including the hidden one.

`templates/onnx-inference-ofx` carries the first implementation of this rule
(`src/Preset.{h,cpp}`): `presetPath`, `savePreset` and `loadPreset` parameters,
a committed golden `test/presets/reference.preset`, and
`test/preset_host_test.cpp`, which drives the built module through the fake host
and checks the golden preset, a hidden precision control restored across CPU
mode, and an out-of-range integer skipped while later values load. Measured
2026-12-15: 30 checks, 0 failed
([`onnx-preset-host.log`](../evidence/2026-12-15-backlog/onnx-preset-host.log)).
`templates/minimal-generator-ofx` still has no preset file: its two canvas
parameters are the only state.

## Provenance labels

**[V]** verified here, by the command in the row: compiled, run or measured in
this repository. **[I]** inferred from a header or from documented behaviour and
not demonstrated here. **[U]** not measured. The vocabulary is the one
[`cmake-and-linking.md`](cmake-and-linking.md) defines; a row without a mark is
design guidance that follows from the API, not a measurement.
