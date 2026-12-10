# Pixel formats, pitch and image properties

The one pitch formula, why width*sizeof(pixel) is wrong, the component and depth matrix, and how to draw into a frame.

<!-- ARCHITECTURE_AND_CUDA_PIPELINE.md lines 312-389 -->
<!-- ARCHITECTURE_AND_CUDA_PIPELINE.md lines 751-790 -->
## 1. Memory layout, pitch and pixel formats

### The one formula

For an image with bounds `[x1,x2) × [y1,y2)`, data pointer `p`, row stride `s`
bytes, and `b` bytes per pixel:

```
address(x, y) = p + (y - y1) * s + (x - x1) * b
```

`y - y1` and `x - x1` are **not** `y` and `x`. Bounds frequently do not start at
zero: a generator with a centred RoD, a filter whose input is padded, a host
rendering a sub-window all produce negative or non-zero origins.

### Why `width * sizeof(pixel)` is wrong

Hosts pad scanlines. Concretely, RGBA32F is 16 bytes/pixel:

| Width | Naive row size | Host row size (64 B aligned) | Error if you assume naive |
| --- | --- | --- | --- |
| 1920 | 30 720 B | 30 720 B | none — which is why this bug survives testing on HD |
| 1919 | 30 704 B | 30 720 B | 16 B/row ⇒ 16 px shear after one row |
| 208 (thumbnail) | 3 328 B | 3 328 B | none |
| 117-wide odd tile | 1 872 B | 1 920 B | 48 B/row ⇒ visible skew |

And a stride can be **negative**, for CPU images only: `ofxImageEffect.h:1350`
says row bytes can be negative, which is how a host with a native top-down row
order passes an image in without repacking it, and it excludes CUDA, Metal,
OpenCL Buffers and OpenGL textures. Signed 64-bit arithmetic handles it; `size_t`
does not.

Measured through a host that is not ours (2026-12-08): `openfx-runner` rendered
the reference filter with 4 bytes of padding on the input's 1024-byte row and 8
on the output's (case `rowbytes`: 1028 in, 1032 out), and from a buffer whose
first pixel sat at (-8,-8) in a 56x56 project (case `origin`), and each frame
equalled the golden's matching rectangle exactly - `mae 0`, `max 0` in both
([`report.json`](../evidence/2026-12-08-openfx-runner/report.json)).
That is both assumptions this page warns about, from the other side: a host
wrote the padded rows and the offset origin, and the plug-in read them.

### Component and depth matrix

| Depth | Constant | Bytes/component | Notes |
| --- | --- | --- | --- |
| 8-bit | `kOfxBitDepthByte` | 1 | Video-range vs full-range is a host concern; ask, don't assume |
| 16-bit | `kOfxBitDepthShort` | 2 | Integer; 65535 = 1.0 convention |
| half | `kOfxBitDepthHalf` | 2 | `__half`, needs `sm_53`+; watch NaN/Inf on extremes |
| float | `kOfxBitDepthFloat` | 4 | The sane default for grading and for GPU work |

| Components | Constant | Pixel size at 32f |
| --- | --- | --- |
| RGBA | `kOfxImageComponentRGBA` | 16 B |
| RGB | `kOfxImageComponentRGB` | 12 B (no alpha!) |
| Alpha | `kOfxImageComponentAlpha` | 4 B |

**A 16F gain is not rounded to half.** The 16F kernel multiplies the pixel
converted to float by the float gain and rounds once when it writes the half;
rounding the gain to half first is a different number for any gain a half cannot
represent (1.1, 0.7, 2.7), and it made the CPU fallback disagree with the
kernel: 190 components differed at gain 1.1, and the worst value difference was
6.10e-05 at 0.10998535, six times the `1e-5` fallback the suite uses
([`before.log`](../evidence/2026-12-05-review/cuda/before.log), the 190;
[`half-gain.log`](../evidence/2026-12-05-review/half-gain.log), the value
difference). Both paths now multiply by the float gain, and
`templates/minimal-cuda-ofx/test/gpu-kernel-test.cu` checks the kernel against
the CPU rule at gains 1.1 and 1.3/0.7/2.7/1.05, which is the case that failed
before ([`before.log`](../evidence/2026-12-05-review/cuda/before.log): `FAIL 16F
gain 1.1: 190 components differ`, 2 of 28 cases failed) and passes after
([`after.log`](../evidence/2026-12-05-review/cuda/after.log): `28 cases ... 0
failed, PASS: hardware matches the CPU reference bit for bit`).

Declare what you support in `describe()` (`addSupportedBitDepth`) **and** per
clip (`addSupportedComponent`), and reject anything else in `render()` with
`kOfxStatErrUnsupported`. If you accept RGB and then read `p[3]`, you read the
next pixel's red — a bug that looks like a colour shift, not a crash.

### Window vs bounds vs RoD

| Concept | Property | Meaning |
| --- | --- | --- |
| Bounds | `kOfxImagePropBounds` | Pixels actually present in this image |
| Render window | `kOfxImageEffectPropRenderWindow` (in-args) | The subset you must write this call |
| RoD | `kOfxImagePropRegionOfDefinition` | The region the image *conceptually* covers |
| RoI | `getRegionsOfInterest` args | What you ask the host to provide on input |

`renderWindow ⊆ bounds` must hold. When tiling is enabled you get many render
calls per frame, each a slice; when it is disabled you get one. The template
declares `setSupportsTiles(false)`, so the window equals the bounds — and
`ImageProcessor::process()` asserts that, which is a cheap safety net.

### Allocating your own device memory

Prefer `OFX::ImageMemory` (wraps `OfxMemorySuiteV1`) when the allocation should be
visible to the host's memory accounting, e.g. a cached result the host may want
to purge. Use `cudaMalloc`/`cudaMallocAsync` for pure scratch. Either way:

- Allocate **once per sequence or per size change**, never per frame.
- `cudaMalloc` is synchronising; it will show up as a stall in Nsight.
- Free in `endSequenceRender()` or on size change; keep the destructor simple.

---

## 2. Drawing into the frame (boxes, labels, plates)

An overlay is still a write into a host buffer, so it fails in the same three
places a filter does — plus one of its own.

**Address through the destination, not the source.** The output image has its own
base pointer, its own `kOfxImagePropRowBytes` (signed, possibly negative) and its
own bounds. A rect computed in image coordinates must be offset by
`window − bounds`, and every row reached as
`dstBase + (y − window.y1) * dstPitch`. Reaching row `y` at `base + y * rowBytes`
is correct; assuming the first row is the top of the buffer is not, and a
negative-pitch destination flips an overlay that ignores it.

**Clip to the render window and to the bounds.** A box can lie partly outside the
window the host asked for (proxy, tile, RoI). Clip in integer coordinates before
writing: a fill that runs one row past the window is a write into another clip's
image in some hosts, and the crash appears in the host, not in your plug-in.

**Premultiplied images.** OFX images are usually premultiplied — the clip's
`kOfxImageEffectPropPreMultiplication` is `kOfxImagePreMultiplied`
(`ofxImageEffect.h:978-992`). An overlay colour must then be composited
premultiplied: `dst = dst * (1 − a) + colour * a`, and the box or plate itself
must be written as `colour * a`, not `colour`. Writing the straight colour makes
a soft matte glow — the opposite of what a filter must do with its own alpha,
which is to copy it through untouched.

**Never change alpha you were not asked to change.** A label on an opaque frame
is fine; on a frame with a matte, either keep the source alpha and draw colour
only where alpha is already 1, or composite as above and leave the result
premultiplied. Decide which, write it in the UI text, and keep it constant across
tiles.

**A font without a GUI.** `stb_easy_font` (public domain, single header) renders
glyphs as quads in screen space: no FreeType, no font file, no host UI. A filled
rect plus that is a complete label in about 150 lines.

**Draw after inference, once per frame.** Not per tile, not per thread: the
overlay is not part of the model's receptive field, and drawing it before tiling
would feed it back into the model and change the result with the tile size.

## 3. Writing every depth the plug-in advertises

The depth matrix in §1 is about reading. Writing is the other half, and it only
matters for a plug-in that *creates* pixels — a generator, an overlay, a
composite of several inputs. A plug-in that advertises four depths in
`describe()` with `addSupportedBitDepth` has four write paths to implement, and
the host will take it at its word: a depth that was advertised and not written
correctly produces a wrong image, not an error.

**Read the destination's depth per render; never assume float.** `describe()`
declares what the plug-in accepts, but the depth of the image a host hands over
belongs to the clip preferences and to the host's own settings — a generator is
often created in a graph whose working depth is not the one the author tested
with. Ask the image:

```cpp
const OFX::BitDepthEnum depth = _dstClip->getPixelDepth();  // per render
```

and refuse a depth the plug-in does not implement with
`kOfxStatErrUnsupported` instead of writing through the wrong cast. The four
paths, one value `v` per channel, already in the destination's normalised
0..1 space:

```cpp
// float: no conversion. This is the depth to test the maths with.
float*  f = reinterpret_cast<float*>(row);
f[x] = v;

// half: kOfxBitDepthHalf is a uint16_t holding an IEEE binary16. A float cast
// is a bit reinterpretation, not a conversion, and the result is garbage.
uint16_t* hrow = reinterpret_cast<uint16_t*>(row);
hrow[x] = toHalf(v);                 // round to nearest even, see below

// byte: unsigned 8-bit, 0..255. Round, do not truncate: truncation loses up to
// one code on every value and darkens a gradient in one direction.
uint8_t* b = reinterpret_cast<uint8_t*>(row);
b[x] = uint8_t(lrintf(clamp01(v) * 255.0f));

// short: unsigned 16-bit, 0..65535.
uint16_t* s = reinterpret_cast<uint16_t*>(row);
s[x] = uint16_t(lrintf(clamp01(v) * 65535.0f));
```

`clamp01` clamps to 0..1 before the scale; `lrintf` uses the current rounding
mode, which is round-to-nearest-even unless the host sets another one, so a
value landing exactly on 0.5 goes to the even code instead of always up.

The half conversion is the one that gets written wrongly, because the obvious
`static_cast<uint16_t>(v * 65504.0f)` is not IEEE binary16 at all. binary16 is
sign, 5 exponent bits with a bias of 15, and 10 mantissa bits, so a conversion
has to handle overflow to infinity, the subnormal range below 2^-14, and the
rounding of the 13 bits it drops:

```cpp
// float -> IEEE binary16, round to nearest even. Returns the bits; store them.
static uint16_t toHalf(float v) {
    uint32_t x;  std::memcpy(&x, &v, sizeof x);
    const uint32_t sign = (x >> 16) & 0x8000u;
    const uint32_t bexp = (x >> 23) & 0xFFu;
    uint32_t mant = x & 0x7FFFFFu;
    if (bexp == 0xFFu)                                    // infinity or NaN
        return uint16_t(sign | 0x7C00u | (mant ? 0x200u : 0u));
    const int exp = int(bexp) - 127 + 15;
    if (exp >= 0x1F) return uint16_t(sign | 0x7C00u);     // overflow
    if (exp <= 0) {                                       // subnormal or zero
        if (exp < -10) return uint16_t(sign);             // below half's range
        mant |= 0x800000u;
        const uint32_t shift = uint32_t(14 - exp);
        uint32_t h = mant >> shift;
        const uint32_t rem = mant & ((1u << shift) - 1u), half = 1u << (shift - 1);
        if (rem > half || (rem == half && (h & 1u))) ++h;
        return uint16_t(sign | h);
    }
    uint32_t h = (uint32_t(exp) << 10) | (mant >> 13);
    const uint32_t rem = mant & 0x1FFFu;
    if (rem > 0x1000u || (rem == 0x1000u && (h & 1u))) ++h;  // may carry
    return uint16_t(sign | h);
}
```

The NaN branch keeps one mantissa bit so a NaN stays a NaN instead of turning
into an infinity. The carry in the last line is deliberate: `0x3C00 | 1` and a
round up is `0x3C01`, and a round up out of `0x7BFF` reaches `0x7C00`, which is
the correct answer for a value just under 65520. Where the compiler provides a
hardware instruction - F16C on x86 (`_mm_cvtps_ph`, which MSVC declares; SSE2
alone has no half conversion), `vcvt_f16_f32` on ARM - use it and keep this
function as the reference a test compares against.

The test to write for a plug-in that creates pixels is one frame per declared
depth, with a value that is not exactly representable — 0.1 and 1/3 are the two
to use — and a tolerance per depth: exact for float, exact for byte and short
after the same rounding, and about 5e-4 relative for half, which is the
half-width of its 10-bit mantissa. A test with only 0.5 and 1.0 passes every one
of these conversions, including the broken ones. That test is **not in this
tree**: the generator template declares float only and refuses the other depths
with `kOfxStatErrUnsupported`, so the paragraph is what to write, not what ran.

**[V] The snippet above is compiled and compared with the platform conversion.**
[`templates/minimal-generator-ofx/test/half_test.cpp`](../templates/minimal-generator-ofx/test/half_test.cpp)
holds it verbatim, and its run checks it bit for bit against the F16C instruction
(`_mm_cvtps_ph`, MSVC with `/arch:AVX`) and against an independent reference built
from double arithmetic, over 1,158,765 values: every half code that is not NaN,
both signs, round-tripped through float (63,490 of the 65,536 - the 2,046 NaN
codes are the only ones not compared, and ±inf are in the set); every rounding tie between adjacent half values, from
the smallest subnormal to the top of the range, with the float either side of each
one; the smallest normal, the smallest subnormal and everything below it; +0, -0,
+inf, -inf, and quiet and signalling NaN of both signs; and a fixed-seed random
sweep. The run also requires a truncating twin of the routine to differ on the
ties, so a pass means round-to-nearest-even was exercised rather than assumed.
NaN is compared as "a NaN of the same sign", not by payload: the payload is not
part of the conversion's contract, and the instruction propagates one while the
snippet normalises it to a quiet NaN. The result, measured again on 2026-12-10 by
`templates/minimal-generator-ofx/build/Release/SolidGradient-half-test.exe`, is
`hardware conversion: _mm_cvtps_ph (F16C VCVTPS2PH), 1158765 values`,
`control: truncation differs on 15871 tie(s)` and `half_test: 1158765
conversions, 0 mismatches`
(`evidence/2026-12-10-feedback/half-test.log`); `test/run-tests.bat` runs it as
the second of its nine stages, so it fails that ladder and not just a manual run,
and `test/run-tests.sh` carries the same stage (never run on Linux: row 135).
The reference is the half of that test that gets it wrong first: a value just
below 2^-14 rounds up into the smallest normal, `0x0400`, and a reference that
clamps the subnormal count at 1023 misses it
(`half_test.cpp:102-105` handles it); the hardware agreed with the snippet. The
snippet needed no change for any input the test covers, float only - it takes a
`float`, and the one template that uses it,
`templates/minimal-cuda-ofx/src/Plugin.cpp`, writes float, half and byte from a
float (`floatToHalf`, `quantiseByte`). No template in this tree writes short.

## Provenance labels

Tags in this document mean exactly what they meant in the document they came
from:

- **[I]** inferred from a header, a specification or documented behaviour, not demonstrated here
- **[V]** verified in this repository - the command ran here
