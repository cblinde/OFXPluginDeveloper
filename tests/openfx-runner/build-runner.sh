#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
#
# Build the pinned third-party host this test drives. The commit is pinned
# because `openfx-rs`/`openfx-sys` are not crates.io packages and the pin is
# also what the recorded `host.patch` applies to; a floating checkout would
# turn a host regression into a test failure this repository did not cause.
#
#   tests/openfx-runner/build-runner.sh           build if needed, print path
#   tests/openfx-runner/build-runner.sh --force   rebuild from scratch
#
# The build directory is `build/openfx-runner` (ignored), so no checkout is
# committed; the patch is.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "${here}/../.." && pwd)"
commit="d245541260255883ffc7bc8310dca3bce23946f1"
url="https://github.com/nweston/openfx-runner"
work="${OPENFX_RUNNER_DIR:-${repo}/build/openfx-runner}"
binary="${work}/target/release/openfx-runner"

if [[ "${1:-}" != "--force" && -x "${binary}" ]]; then
  echo "${binary}"
  exit 0
fi

command -v cargo >/dev/null 2>&1 || {
  echo "error: cargo is not on PATH; install https://rustup.rs first" >&2
  exit 2
}

if [[ ! -d "${work}/.git" ]]; then
  git clone --depth 1 "${url}" "${work}"
fi
git -C "${work}" fetch --depth 1 origin "${commit}" 2>/dev/null || true
git -C "${work}" checkout -q "${commit}"

# A patch that does not apply is a different host than the one measured, so it
# is an error rather than a warning: the next step would grade a host nobody
# ran.
git -C "${work}" apply --check "${here}/host.patch"
git -C "${work}" apply --whitespace=nowarn "${here}/host.patch"

cargo build --manifest-path "${work}/Cargo.toml" --release
echo "${binary}"
