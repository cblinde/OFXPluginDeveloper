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
#   tests/openfx-runner/build-runner.sh --features cuda
#                                                 the host's GPU path, built into
#                                                 target-cuda/; the path it prints
#                                                 is what `--cuda-runner` takes
#
# The build directory is `build/openfx-runner` (ignored), so no checkout is
# committed; the patch is.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "${here}/../.." && pwd)"
commit="d245541260255883ffc7bc8310dca3bce23946f1"
url="https://github.com/nweston/openfx-runner"
work="${OPENFX_RUNNER_DIR:-${repo}/build/openfx-runner}"

force=0
features=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force)
      force=1
      shift
      ;;
    --features)
      if [[ $# -lt 2 ]]; then
        echo "error: --features wants a value, e.g. --features cuda" >&2
        exit 2
      fi
      features="$2"
      shift 2
      ;;
    --features=*)
      features="${1#--features=}"
      shift
      ;;
    *)
      echo "error: unknown argument $1" >&2
      exit 2
      ;;
  esac
done

# A separate target directory, because the feature is a build-time one: the CPU
# binary and the GPU binary have to exist side by side, since run.py takes one as
# `--runner` and the other as `--cuda-runner`.
target="${work}/target"
if [[ -n "${features}" ]]; then
  target="${work}/target-cuda"
fi
exe=""
case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*) exe=".exe" ;;
esac
binary="${target}/release/openfx-runner${exe}"

if [[ "${force}" -eq 0 && -x "${binary}" ]]; then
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
# ran. A tree that already carries the patch is that same host, so a second call
# for the other feature set (`--features cuda` beside the CPU build) is not a
# refusal.
if git -C "${work}" apply --check "${here}/host.patch" 2>/dev/null; then
  git -C "${work}" apply --whitespace=nowarn "${here}/host.patch"
elif ! git -C "${work}" apply --check --reverse "${here}/host.patch" 2>/dev/null; then
  echo "error: ${here}/host.patch neither applies to ${work} nor is applied there" >&2
  exit 2
fi

if [[ -n "${features}" ]]; then
  cargo build --manifest-path "${work}/Cargo.toml" --release --features "${features}" --target-dir "${target}"
else
  cargo build --manifest-path "${work}/Cargo.toml" --release
fi
echo "${binary}"
