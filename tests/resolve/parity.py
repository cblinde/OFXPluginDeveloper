# SPDX-License-Identifier: BSD-3-Clause
"""CPU/GPU parity: one tolerance table, one comparison, every backend.

This table applies the tolerance policy of `testing-layers.md` §6. The Resolve matrix compared the reference CPU bundle with the
CUDA bundle, for one gain case, against a byte bound written in `matrix.py`.
A CPU-only suite pass was never the same statement: the OpenCL, Vulkan and
inference templates each checked their own bound, in their own units, in their
own file, so nothing in the tree said what "parity" means for more than one
backend. This module is that statement.

The table, and where each bound comes from:

    name           unit    bound                     what it compares
    host-byte      code    1 code value, mae 0.05     reference CPU vs CUDA, two 8-bit PNG frames
    cuda-float     float   1e-6 in 0..1               the CUDA suite's CPU maths vs its device frame
    opencl-float   float   1e-6 in 0..1               the OpenCL suite's CPU maths vs its device frame
    vulkan-float   float   1e-6 in 0..1               Vulkan's CPU loop vs its device frame
    onnx-float     float   1e-5 in 0..1               the inference template's existing CPU/CUDA bound

`host-byte` is the matrix's pre-existing constant, not a new one: one 8-bit code
value at the last bit, and at most 5% of bytes allowed to move by one, which is
what keeps a channel swap or a half-pixel shift out of the accepted set. The
three float bounds are the suites' own 1e-6 checks; `onnx-float` is the 1e-5 the
inference template already uses for its C++/Python comparison, kept rather than
tightened so this table does not change a bound another document measured.

Two units, so a tolerance cannot be borrowed across them: a byte frame is
compared in 0..255 codes, a device frame in 0..1 floats, and comparing one
against the other's bound is refused by name rather than converted. The suites
write their two frames as `.frame` files (raw little-endian float32) and the
host path compares two decoded PNGs as codes; both land in `compare()`.
"""

import math
import operator
import struct
from pathlib import Path

TOLERANCES = {
    "host-byte": {
        "unit": "code",
        "max_pixel": 1,
        "max_mae": 0.05,
        "what": "the Resolve matrix: reference CPU vs CUDA, two 8-bit PNG frames",
    },
    "cuda-float": {
        "unit": "float",
        "max_delta": 1e-6,
        "what": "the CUDA suite's CPU maths vs its device frame",
    },
    "opencl-float": {
        "unit": "float",
        "max_delta": 1e-6,
        "what": "the OpenCL suite's CPU maths vs its device frame",
    },
    "vulkan-float": {
        "unit": "float",
        "max_delta": 1e-6,
        "what": "Vulkan's CPU loop vs its device frame",
    },
    "onnx-float": {
        "unit": "float",
        "max_delta": 1e-5,
        "what": "the inference template's existing CPU/CUDA bound",
    },
}

CHANNEL_NAMES = {1: ["Y"], 3: ["R", "G", "B"], 4: ["R", "G", "B", "A"]}


def channel_names(channels):
    """One name per channel, so a failure names the channel, not an index."""
    if channels in CHANNEL_NAMES:
        return list(CHANNEL_NAMES[channels])
    return [f"c{index}" for index in range(channels)]


class Frame:
    """One frame: interleaved samples, plus what a sample is in.

    `unit` is `"code"` (0..255, what a decoded 8-bit PNG holds) or `"float"`
    (0..1, what a device path and the inference template compute). `source`
    is only for a message: the file or case the frame came from.
    """

    def __init__(self, width, height, channels, values, unit="code", source=""):
        self.width = width
        self.height = height
        self.channels = channels
        self.values = list(values)
        self.unit = unit
        self.source = source
        expected = width * height * channels
        if expected != len(self.values):
            raise ValueError(f"{source}: {len(self.values)} samples for "
                             f"{width}x{height}x{channels}")

    @classmethod
    def from_image(cls, image):
        """A decoded `decode.Image` from the host path, as 8-bit codes."""
        return cls(image.width, image.height, image.channels, list(image.pixels),
                   "code", getattr(image, "decoder", "") or "image")

    def sample(self, pixel, channel):
        return self.values[pixel * self.channels + channel]


def compare(cpu_frame, device_frame, tolerance):
    """Compare two frames; returns (problems, stats).

    A problem names what failed and in which channel, because "parity failed"
    is not a result someone can act on. An empty problem list is a pass, which
    is the same convention `checks.compare_to_reference` uses.
    """
    problems = []
    spec = TOLERANCES.get(tolerance)
    if spec is None:
        return ([f"tolerance '{tolerance}' is not declared "
                 f"(one of: {', '.join(sorted(TOLERANCES))})"], {})
    if cpu_frame.unit != device_frame.unit:
        return ([f"the two frames are in different units: '{cpu_frame.unit}' "
                 f"and '{device_frame.unit}'"], {})
    if spec["unit"] != cpu_frame.unit:
        return ([f"a {cpu_frame.unit} frame cannot be compared against the "
                 f"{spec['unit']} tolerance '{tolerance}'"], {})
    if (cpu_frame.width, cpu_frame.height) != (device_frame.width, device_frame.height):
        return ([f"size {device_frame.width}x{device_frame.height} != "
                 f"{cpu_frame.width}x{cpu_frame.height}"], {})
    if cpu_frame.channels != device_frame.channels:
        return ([f"channels {device_frame.channels} != {cpu_frame.channels}"], {})

    stats = {
        "tolerance": tolerance,
        "unit": cpu_frame.unit,
        "max": 0.0,
        "mae": 0.0,
        "compared_samples": 0,
        "channels": [],
    }

    if spec["unit"] == "float":
        # A NaN compares false against everything, including itself, so a max
        # loop would accept a frame no bound can describe. It is a failure of
        # its own, and says where.
        for label, frame in (("cpu", cpu_frame), ("device", device_frame)):
            for index, value in enumerate(frame.values):
                if math.isfinite(value):
                    continue
                pixel = index // frame.channels
                channel = channel_names(frame.channels)[index % frame.channels]
                problems.append(f"{label} frame: {value} at pixel {pixel} "
                                 f"({pixel % frame.width},{pixel // frame.width}) "
                                 f"channel {channel}")
                break
        if problems:
            return (problems, stats)

    names = channel_names(device_frame.channels)
    total = 0.0
    for channel in range(device_frame.channels):
        # One channel at a time, through `map` and C arithmetic rather than a
        # Python loop: a 1920x1080 frame is 8.3 million samples a channel,
        # and the per-sample loop this replaces spent most of the run here.
        device_channel = device_frame.values[channel::device_frame.channels]
        cpu_channel = cpu_frame.values[channel::device_frame.channels]
        differences = list(map(abs, map(operator.sub, device_channel, cpu_channel)))
        samples = len(differences)
        worst = max(differences) if differences else 0.0
        mae = sum(differences) / samples if samples else 0.0
        stats["channels"].append({"channel": names[channel], "max": worst,
                                  "mae": mae, "samples": samples})
        stats["max"] = max(stats["max"], worst)
        total += mae * samples
        stats["compared_samples"] += samples
        if spec["unit"] == "code":
            if worst > spec["max_pixel"]:
                problems.append(f"channel {names[channel]}: max {worst:g} > "
                                 f"{spec['max_pixel']:g} code value(s) "
                                 f"(tolerance {tolerance})")
            if mae > spec["max_mae"]:
                problems.append(f"channel {names[channel]}: mae {mae:.4g} > "
                                 f"{spec['max_mae']:g} (tolerance {tolerance})")
        elif worst > spec["max_delta"]:
            problems.append(f"channel {names[channel]}: max {worst:.3g} > "
                             f"{spec['max_delta']:g} (tolerance {tolerance})")
    stats["mae"] = total / stats["compared_samples"] if stats["compared_samples"] else 0.0
    return (problems, stats)


def describe(stats):
    """The per-channel lines a log or a page prints after a comparison."""
    lines = []
    for entry in stats.get("channels", []):
        lines.append(f"  {entry['channel']:<2} max {entry['max']:.3e}  "
                     f"mae {entry['mae']:.3e}  ({entry['samples']} sample(s))")
    return lines


def write_frame(path, width, height, channels, values):
    """Write one frame the suites and this module both read.

    Two header lines, then little-endian float32: both machines this template
    builds on are little-endian, and the header states the type so a reader can
    refuse a file it does not understand instead of decoding bytes as floats.
    """
    path = Path(path)
    if len(values) != width * height * channels:
        raise ValueError(f"{path}: {len(values)} values for "
                         f"{width}x{height}x{channels}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(f"PFRAME 1\n{width} {height} {channels} float32\n".encode("ascii"))
        handle.write(struct.pack(f"<{len(values)}f", *values))
    return path


def read_frame(path):
    """Read a `.frame` file, or an 8-bit binary PPM/PGM (P5/P6)."""
    path = Path(path)
    data = path.read_bytes()
    if data.startswith(b"PFRAME"):
        # Two header lines, then little-endian float32.
        first = data.index(b"\n")
        second = data.index(b"\n", first + 1)
        header = data[first + 1:second].decode("ascii").split()
        if len(header) != 4 or header[3] != "float32":
            raise ValueError(f"{path}: the header is '{' '.join(header)}', "
                             "not '<w> <h> <channels> float32'")
        width, height, channels = (int(header[0]), int(header[1]), int(header[2]))
        body = data[second + 1:]
        count = width * height * channels
        if len(body) != count * 4:
            raise ValueError(f"{path}: {len(body)} bytes for {count} float32 "
                             f"sample(s)")
        values = struct.unpack(f"<{count}f", body)
        return Frame(width, height, channels, values, "float", str(path))

    if data[:2] in (b"P5", b"P6"):
        return _read_ppm(path, data)
    raise ValueError(f"{path}: not a .frame file and not a binary PPM/PGM (P5/P6)")


def _read_ppm(path, data):
    """A binary PGM/PPM, 8-bit only: 16-bit samples are refused by name."""
    tokens = []
    index = 2
    while len(tokens) < 3 and index < len(data):
        while index < len(data) and data[index:index + 1].isspace():
            index += 1
        if data[index:index + 1] == b"#":
            index = data.index(b"\n", index) + 1
            continue
        start = index
        while index < len(data) and not data[index:index + 1].isspace():
            index += 1
        tokens.append(data[start:index])
    if len(tokens) != 3:
        raise ValueError(f"{path}: the header stopped at {tokens}")
    width, height, maxval = (int(token) for token in tokens)
    if maxval > 255:
        raise ValueError(f"{path}: maxval {maxval} is a 16-bit frame; a code "
                         "frame is 8-bit, so write a .frame for float frames")
    channels = 1 if data[:2] == b"P5" else 3
    body = data[index + 1:]
    count = width * height * channels
    if len(body) < count:
        raise ValueError(f"{path}: {len(body)} bytes for {count} sample(s)")
    return Frame(width, height, channels, list(body[:count]), "code", str(path))


def selftest():
    """The table and the comparison, with no host and no device.

    Every bound is checked in both directions: something inside it must pass,
    and something outside it must fail with the channel named. A tolerance that
    has never rejected a frame is not a tolerance.
    """
    cases = 0

    def case(name, condition, detail=""):
        nonlocal cases
        cases += 1
        if not condition:
            raise AssertionError(f"{name}: {detail}")

    def floats(width, height, channels, value=0.0):
        return Frame(width, height, channels,
                     [value] * (width * height * channels), "float", "selftest")

    def codes(width, height):
        """A code frame whose channels differ, so a swap is visible."""
        values = []
        for y in range(height):
            for x in range(width):
                values.extend([10 + x, 20 + y, 30 + (x + y) % 7, 255])
        return Frame(width, height, 4, values, "code", "selftest")

    base = floats(8, 6, 4, 0.25)
    problems, stats = compare(base, floats(8, 6, 4, 0.25), "opencl-float")
    case("identical float frames pass", not problems, problems)
    case("the stats name the tolerance", stats["tolerance"] == "opencl-float", stats)
    case("the stats name every channel", [entry["channel"] for entry in stats["channels"]]
         == ["R", "G", "B", "A"], stats)

    inside = floats(8, 6, 4, 0.25)
    inside.values[5] = 0.25 + 1e-6  # exactly at the bound: 1e-6 is not more than 1e-6
    problems, _ = compare(base, inside, "opencl-float")
    case("a float at exactly the bound passes", not problems, problems)

    outside = floats(8, 6, 4, 0.25)
    outside.values[5] = 0.25 + 2e-6
    problems, stats = compare(base, outside, "opencl-float")
    case("a float beyond the bound fails", bool(problems), problems)
    case("the failure names the channel", any("channel G" in problem for problem in problems),
         problems)

    # The same frame, on a tolerance that is 1e-5: the 2e-6 difference is
    # inside the inference template's bound and outside the device one.
    problems, _ = compare(base, outside, "onnx-float")
    case("a difference the other backend allows is not a failure here", not problems,
         problems)

    nan = floats(8, 6, 4, 0.25)
    nan.values[9] = float("nan")
    problems, _ = compare(base, nan, "vulkan-float")
    case("a NaN in the device frame fails", bool(problems), problems)
    case("the NaN failure names the pixel", any("pixel 2" in problem for problem in problems),
         problems)

    cpu_codes = codes(8, 6)
    one = list(cpu_codes.values)
    one[5] += 1
    problems, _ = compare(cpu_codes, Frame(8, 6, 4, one, "code", "one"), "host-byte")
    case("one code value at one sample is inside host-byte", not problems, problems)

    # The mean bound is what makes a uniform one-code shift a failure: every
    # byte moved, so the frame is not one rounding at the last bit.
    uniform = list(cpu_codes.values)
    uniform = [value + 1 for value in uniform]
    problems, _ = compare(cpu_codes, Frame(8, 6, 4, uniform, "code", "uniform"), "host-byte")
    case("a uniform one-code shift fails host-byte's mae", bool(problems), problems)

    two = list(cpu_codes.values)
    two[5] += 2
    problems, stats = compare(cpu_codes, Frame(8, 6, 4, two, "code", "two"), "host-byte")
    case("two code values fail host-byte", bool(problems), problems)
    case("the code failure names a channel", any("channel G" in problem for problem in problems),
         problems)

    swapped = list(cpu_codes.values)
    for pixel in range(8 * 6):
        swapped[pixel * 4 + 0], swapped[pixel * 4 + 2] = \
            swapped[pixel * 4 + 2], swapped[pixel * 4 + 0]
    problems, stats = compare(cpu_codes,
                              Frame(8, 6, 4, swapped, "code", "swapped"), "host-byte")
    case("a channel swap fails", bool(problems), problems)
    case("the swap names R and B", {entry["channel"] for entry in stats["channels"]
                                    if entry["max"] > 0} == {"R", "B"}, stats)

    problems, _ = compare(cpu_codes, codes(8, 5), "host-byte")
    case("a size mismatch fails", bool(problems), problems)
    problems, _ = compare(cpu_codes, Frame(8, 6, 3, [1] * (8 * 6 * 3), "code"), "host-byte")
    case("a channel-count mismatch fails", bool(problems), problems)
    problems, _ = compare(cpu_codes, codes(8, 6), "not-declared")
    case("an undeclared tolerance is refused", bool(problems), problems)
    problems, _ = compare(cpu_codes, codes(8, 6), "opencl-float")
    case("a code frame and a float tolerance are refused", bool(problems), problems)

    with __import__("tempfile").TemporaryDirectory() as folder:
        folder = Path(folder)
        values = [0.0, 0.5, 1.0, 0.125] * 6
        path = write_frame(folder / "round-trip.frame", 2, 3, 4, values)
        back = read_frame(path)
        case("a .frame file round-trips exactly", back.values == values, back.source)
        case("a .frame file is a float frame", back.unit == "float", back.unit)
        ppm = folder / "codes.ppm"
        ppm.write_bytes(b"P6\n2 2\n255\n" + bytes([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120]))
        image = read_frame(ppm)
        case("an 8-bit PPM is a code frame",
             image.unit == "code" and image.channels == 3 and image.values[:3] == [10, 20, 30],
             image.values[:3])
        wide = folder / "sixteen.ppm"
        wide.write_bytes(b"P6\n1 1\n65535\n" + b"\x00\x01" * 3)
        refused = ""
        try:
            read_frame(wide)
        except ValueError as error:
            refused = str(error)
        case("a 16-bit PPM is refused by name", "16-bit" in refused, refused)

    print(f"parity self-test: {cases} cases, 0 failed")
    return 0


def main(argv=None):
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(
        description="compare two frames against a named CPU/GPU tolerance")
    parser.add_argument("--cpu", help="the CPU reference frame (.frame or 8-bit PPM)")
    parser.add_argument("--device", help="the device frame (.frame or 8-bit PPM)")
    parser.add_argument("--tolerance", help="one name from the table: "
                        + ", ".join(sorted(TOLERANCES)))
    parser.add_argument("--json", help="write the comparison as JSON here")
    parser.add_argument("--selftest", action="store_true",
                        help="compare synthetic frames; no host and no device")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cpu or not args.device or not args.tolerance:
        parser.print_usage(sys.stderr)
        print("check-parity.py: --cpu, --device and --tolerance are all required "
              "unless --selftest", file=sys.stderr)
        return 2
    try:
        cpu = read_frame(args.cpu)
        device = read_frame(args.device)
    except (OSError, ValueError) as error:
        print(f"check-parity.py: {error}", file=sys.stderr)
        return 2
    problems, stats = compare(cpu, device, args.tolerance)
    spec = TOLERANCES[args.tolerance]
    bound = (f"max pixel {spec['max_pixel']:g}, mae {spec['max_mae']:g}"
             if spec["unit"] == "code"
             else f"max delta {spec['max_delta']:g}")
    print(f"parity: {'pass' if not problems else 'fail'} "
          f"(tolerance {args.tolerance}: {bound}; "
          f"{device.width}x{device.height}x{device.channels} {device.unit}, "
          f"max {stats.get('max', 0):.3e})")
    for line in describe(stats):
        print(line)
    for problem in problems:
        print(f"  FAIL {problem}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"result": "pass" if not problems else "fail",
                        "cpu": str(args.cpu), "device": str(args.device),
                        "stats": stats, "problems": problems}, indent=2) + "\n",
            encoding="utf-8")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
