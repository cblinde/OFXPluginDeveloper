#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Compare two rendered frames against the named CPU/GPU tolerance.

The table and the comparison live in `tests/resolve/parity.py`, so the Resolve
matrix and this command cannot disagree about what parity means. This file is the
command line the template runners call:

    python tools/check-parity.py --selftest
    python tools/check-parity.py \
        --cpu build/parity/opencl-cpu.frame \
        --device build/parity/opencl-device.frame \
        --tolerance opencl-float [--json build/parity/report.json]

Exit status: 0 every channel is inside the bound, 1 a channel is outside it (or
a frame cannot be read), 2 a missing argument or an unreadable frame.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests" / "resolve"))

import parity  # noqa: E402  (the path insert above is what finds it)


if __name__ == "__main__":
    raise SystemExit(parity.main())
