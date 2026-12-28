// SPDX-License-Identifier: BSD-3-Clause
//
// Proves the `toHalf()` snippet of references/pixel-formats-and-pitch.md §3
// against the hardware conversion, and against an independent reference written
// in a different way, over the inputs where a conversion of this kind goes wrong:
//
//   * every one of the 65536 binary16 values round-tripped through float;
//   * every rounding tie between two adjacent half values, from the smallest
//     subnormal to the top of the normal range, plus the float just either side
//     of each tie (round-to-nearest-even against truncation);
//   * the boundaries: 2^-14 (smallest normal), just below it, 2^-24 (smallest
//     subnormal), everything below half the smallest subnormal, the overflow tie
//     at 65520 and the maximum finite 65504;
//   * +0, -0, +inf, -inf, quiet and signalling NaN of both signs;
//   * and a deterministic random sweep of float bit patterns (splitmix64: a
//     seed must mean the same bits on every compiler, SKILL.md rule 14).
//
// The hardware path is the F16C conversion instruction (VCVTPS2PH) under MSVC,
// reached through `_mm_cvtps_ph` - the packed form of the same operation, which
// is what a host's own SIMD conversion runs. It is compiled in only when the
// compiler was told to emit AVX/F16C, and the run prints which path it took, so
// a run without the hardware check is not mistaken for a run that compared
// against it.
//
// NaN is compared as "is a NaN, with the same sign", not bit for bit: the payload
// of a converted NaN is not part of the conversion's contract, and the hardware
// propagates a payload while the documented snippet normalises it to a quiet NaN
// with one mantissa bit set. Everything else is compared bit for bit.
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>

#if defined(_MSC_VER) && defined(__AVX__)
#include <immintrin.h>
#define HALF_TEST_HAVE_F16C 1
#endif

namespace {

// ---------------------------------------------------------------------------
// The documented snippet, copied verbatim from
// references/pixel-formats-and-pitch.md §3. If this copy and the document ever
// disagree, the document is the thing to fix: this file is what runs.
// ---------------------------------------------------------------------------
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

// ---------------------------------------------------------------------------
// An independent reference: IEEE binary16 built from double arithmetic and
// std::nearbyint (round to nearest, ties to even), with no bit surgery at all.
// It shares no line with the snippet, so agreement is evidence rather than a
// restatement.
// ---------------------------------------------------------------------------
double halfToDouble(uint16_t h)
{
    const double sign = (h & 0x8000u) ? -1.0 : 1.0;
    const int e = (h >> 10) & 0x1F;
    const int m = h & 0x3FF;
    if (e == 0) {
        return sign * std::ldexp(static_cast<double>(m), -24);
    }
    if (e == 31) {
        return m ? std::numeric_limits<double>::quiet_NaN()
                 : sign * std::numeric_limits<double>::infinity();
    }
    return sign * std::ldexp(1.0 + static_cast<double>(m) / 1024.0, e - 15);
}

uint16_t referenceHalf(double v)
{
    if (std::isnan(v)) {
        return uint16_t((std::signbit(v) ? 0x8000u : 0u) | 0x7E00u);
    }
    const uint32_t sign = std::signbit(v) ? 0x8000u : 0u;
    const double a = std::fabs(v);
    if (std::isinf(v) || a >= 65520.0) {          // 65520 is the tie between the
        return uint16_t(sign | 0x7C00u);          // largest finite and infinity
    }
    if (a < std::ldexp(1.0, -14)) {               // subnormal range
        double units = std::nearbyint(a * 16777216.0);   // 2^24
        if (units >= 1024.0) {                    // rounds up into the normal range
            return uint16_t(sign | 0x0400u);      // the smallest normal
        }
        return uint16_t(sign | static_cast<uint32_t>(units));
    }
    int e = 0;
    const double m = std::frexp(a, &e);           // a = m * 2^e, m in [0.5, 1)
    const double frac = std::ldexp(m, 1) - 1.0;   // exact: [0, 1)
    double mant = std::nearbyint(frac * 1024.0);  // ties to even
    int E = e - 1 + 15;
    if (mant >= 1024.0) {
        mant = 0.0;
        ++E;
    }
    if (E >= 31) {
        return uint16_t(sign | 0x7C00u);
    }
    return uint16_t(sign | static_cast<uint32_t>(E << 10) | static_cast<uint32_t>(mant));
}

bool isHalfNaN(uint16_t h) { return (h & 0x7C00u) == 0x7C00u && (h & 0x03FFu) != 0u; }

// ---------------------------------------------------------------------------
// The comparison
// ---------------------------------------------------------------------------
struct Report {
    long long compared = 0;
    long long failed = 0;
    const char* firstWhere = "";
    float firstValue = 0.0f;
    uint16_t firstDoc = 0, firstRef = 0, firstHw = 0;
};

#ifdef HALF_TEST_HAVE_F16C
// Only the MSVC /arch:AVX build defines HALF_TEST_HAVE_F16C. Guarding the
// counter too keeps GCC's -Wunused-variable quiet under -Werror.
long long g_hardwareCompares = 0;
#endif

void compare(Report& r, float v, const char* where)
{
    const uint16_t doc = toHalf(v);
    const uint16_t ref = referenceHalf(static_cast<double>(v));
    ++r.compared;

    bool ok = true;
    if (std::isnan(v)) {
        // A NaN stays a NaN of the same sign; the payload is not the contract.
        if (!isHalfNaN(doc) || !isHalfNaN(ref) ||
            ((doc ^ ref) & 0x8000u) != 0u) {
            ok = false;
        }
    } else if (doc != ref) {
        ok = false;
    }

    uint16_t hw = 0;
    bool hwChecked = false;
#ifdef HALF_TEST_HAVE_F16C
    // imm8 is a rounding mode only (0 = nearest even); the suppress-exceptions
    // bit belongs to other instructions and is rejected here.
    const __m128i packed = _mm_cvtps_ph(_mm_set_ss(v), _MM_FROUND_TO_NEAREST_INT);
    hw = uint16_t(_mm_cvtsi128_si32(packed) & 0xFFFF);
    ++g_hardwareCompares;
    hwChecked = true;
    if (std::isnan(v)) {
        if (!isHalfNaN(hw) || ((hw ^ doc) & 0x8000u) != 0u) ok = false;
    } else if (hw != doc) {
        ok = false;
    }
#endif

    if (!ok && r.failed == 0) {
        r.firstWhere = where;
        r.firstValue = v;
        r.firstDoc = doc;
        r.firstRef = ref;
        // hw is already zero when the binding was not checked.
    r.firstHw = hw;
    }
    if (!ok) ++r.failed;
}

// The defect this test exists for: the same conversion with the rounding
// removed, i.e. truncation. It must disagree with the correct one on the ties,
// or the data has no tie in it and a passing run would prove nothing.
uint16_t truncatingHalf(float v)
{
    uint32_t x;
    std::memcpy(&x, &v, sizeof x);
    const uint32_t sign = (x >> 16) & 0x8000u;
    const uint32_t bexp = (x >> 23) & 0xFFu;
    uint32_t mant = x & 0x7FFFFFu;
    if (bexp == 0xFFu) return uint16_t(sign | 0x7C00u | (mant ? 0x200u : 0u));
    const int exp = int(bexp) - 127 + 15;
    if (exp >= 0x1F) return uint16_t(sign | 0x7C00u);
    if (exp <= 0) {
        if (exp < -10) return uint16_t(sign);
        mant |= 0x800000u;
        return uint16_t(sign | (mant >> uint32_t(14 - exp)));
    }
    return uint16_t(sign | ((uint32_t(exp) << 10) | (mant >> 13)));
}

long long g_truncationDiffs = 0;   // set by controlTruncation()

void controlTruncation()
{
    for (uint32_t h = 0; h < 0x7BFFu; ++h) {
        const double lo = halfToDouble(uint16_t(h));
        const double hi = halfToDouble(uint16_t(h + 1));
        const float f = static_cast<float>(std::ldexp(lo + hi, -1));
        if (static_cast<double>(f) != std::ldexp(lo + hi, -1)) continue;
        if (toHalf(f) != truncatingHalf(f)) ++g_truncationDiffs;
    }
}

// splitmix64: a fixed integer generator, so the sweep is the same on every
// compiler and every run (SKILL.md rule 14, references/generators.md §4).
struct SplitMix {
    uint64_t state;
    uint64_t next()
    {
        uint64_t z = (state += 0x9E3779B97F4A7C15ull);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
        return z ^ (z >> 31);
    }
};

float bitsToFloat(uint32_t bits)
{
    float f;
    std::memcpy(&f, &bits, sizeof f);
    return f;
}

void ties(Report& r)
{
    // Every tie between adjacent half values: the midpoint is exactly
    // representable in float (it needs 12 significant bits, float has 24), so
    // each one is a real round-to-nearest-even decision.
    for (uint32_t h = 0; h < 0x7BFFu; ++h) {
        const double lo = halfToDouble(uint16_t(h));
        const double hi = halfToDouble(uint16_t(h + 1));
        const double mid = std::ldexp(lo + hi, -1);
        const float f = static_cast<float>(mid);
        if (static_cast<double>(f) != mid) continue;     // not a float midpoint
        compare(r, f, "tie");
        compare(r, std::nextafter(f, -std::numeric_limits<float>::infinity()), "tie-1ulp");
        compare(r, std::nextafter(f, std::numeric_limits<float>::infinity()), "tie+1ulp");
    }
}

void boundaries(Report& r)
{
    const float inf = std::numeric_limits<float>::infinity();
    const float quietNaN = std::numeric_limits<float>::quiet_NaN();
    const float small = std::ldexp(1.0f, -24);           // smallest subnormal
    const float cases[] = {
        0.0f, -0.0f, 1.0f, -1.0f, 0.5f, -0.5f, 65504.0f, -65504.0f,
        65519.0f, 65519.996f, 65520.0f, 65521.0f, 131008.0f, 1.0e30f, -1.0e30f,
        std::ldexp(1.0f, -14),                               // smallest normal
        std::nextafter(std::ldexp(1.0f, -14), 0.0f),
        std::ldexp(1.0f, -15), std::ldexp(1.0f, -16),
        small, -small,
        std::nextafter(small, 0.0f),                         // half a subnormal
        small * 1.5f, small * 2.5f, small * 0.75f,
        1e-30f, 1e-40f, -1e-40f, 3.0e-8f,
        0.1f, 1.0f / 3.0f, 0.333333343f, 2.0f, 4.0f, 1024.0f, 32768.0f,
        inf, -inf, quietNaN, -quietNaN,
        bitsToFloat(0x7F800001u),                            // signalling NaN
        bitsToFloat(0xFF800001u),
        bitsToFloat(0x7FC00001u), bitsToFloat(0xFFC00001u),
        bitsToFloat(0x7FFFFFFFu), bitsToFloat(0xFFFFFFFFu),
    };
    for (float v : cases) {
        compare(r, v, "boundary");
    }
}

void roundTrip(Report& r)
{
    // Every half value, through float and back: exactly representable, so the
    // conversion must return the code it started from.
    for (uint32_t h = 0; h <= 0xFFFFu; ++h) {
        if (isHalfNaN(uint16_t(h))) continue;     // payload is not the contract
        const float f = static_cast<float>(halfToDouble(uint16_t(h)));
        compare(r, f, "round trip");
        uint16_t want = uint16_t(h);
        // -0 converts to -0 and the sign is checked by the comparison above.
        const uint16_t got = toHalf(f);
        if (got != want) {
            if (r.failed == 0) {
                r.firstWhere = "round trip code";
                r.firstValue = f;
                r.firstDoc = got;
                r.firstRef = want;
                r.firstHw = 0;
            }
            ++r.failed;
        }
    }
}

void sweep(Report& r)
{
    SplitMix rng{0x0F0F0F0F0F0F0F0Full};
    for (int i = 0; i < 1000000; ++i) {
        compare(r, bitsToFloat(static_cast<uint32_t>(rng.next())), "random bits");
    }
}

const char* hex16(uint16_t v, char (&buf)[7])
{
    std::snprintf(buf, sizeof buf, "0x%04X", v);
    return buf;
}

} // namespace

int main()
{
    Report r;
    controlTruncation();
    boundaries(r);
    ties(r);
    roundTrip(r);
    sweep(r);

#ifdef HALF_TEST_HAVE_F16C
    std::printf("hardware conversion: _mm_cvtps_ph (F16C VCVTPS2PH), %lld values\n", g_hardwareCompares);
#else
    std::printf("hardware conversion: not compiled in (no F16C: the run compares the "
                "snippet with the independent reference only)\n");
#endif

    // Half of the ties round down and half round up, so truncation must differ
    // on the ties that round up; zero means the tie data is gone.
    if (g_truncationDiffs == 0) {
        std::printf("FAIL control: the tie data no longer tells round-to-nearest-even "
                    "from truncation\n");
        return 1;
    }
    std::printf("control: truncation differs on %lld tie(s)\n", g_truncationDiffs);

    if (r.failed != 0) {
        char a[7], b[7], c[7];
        std::printf("FAIL toHalf: first mismatch at %s, value %.9g: snippet %s, reference %s, "
                    "hardware %s\n",
                    r.firstWhere, static_cast<double>(r.firstValue),
                    hex16(r.firstDoc, a), hex16(r.firstRef, b), hex16(r.firstHw, c));
        std::printf("half_test: %lld conversions, %lld mismatches\n", r.compared, r.failed);
        return 1;
    }
    std::printf("half_test: %lld conversions, 0 mismatches\n", r.compared);
    return 0;
}
