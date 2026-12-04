# SPDX-License-Identifier: BSD-3-Clause
"""Regenerate `fixtures/source.exr` and `fixtures/golden.exr`.

Both are committed; this is how they were made, so a reader can check they are
the frames the README names. The source is ffmpeg's `testsrc2` at 64x64; the
golden is that source times two, made with `colorchannelmixer`, which (like the
host) clips to [0, 1]. The host's own frame IS clipped there too, so an unclipped
golden measured the clip rather than the gain; both frames are committed to keep
that written down.

    python3 tests/openfx-runner/make-fixtures.py
"""

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent / "fixtures"


def run(*arguments, **keywords):
    result = subprocess.run(["ffmpeg", "-v", "error", "-y", *arguments],
                            capture_output=True, **keywords)
    if result.returncode != 0:
        raise SystemExit(result.stderr.decode("utf-8", "replace") or
                         f"ffmpeg exited {result.returncode}")


def main():
    HERE.mkdir(parents=True, exist_ok=True)
    run("-f", "lavfi", "-i", "testsrc2=size=64x64:rate=1", "-frames:v", "1",
        "-pix_fmt", "gbrapf32le", str(HERE / "source.exr"))
    run("-i", str(HERE / "source.exr"),
        "-vf", "colorchannelmixer=rr=2:gg=2:bb=2",
        "-pix_fmt", "gbrapf32le", str(HERE / "golden.exr"))
    print(f"wrote 64x64 source and clipped source-times-two in {HERE}")


if __name__ == "__main__":
    main()
