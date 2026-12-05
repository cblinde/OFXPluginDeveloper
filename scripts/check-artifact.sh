#!/bin/sh
# SPDX-License-Identifier: BSD-3-Clause
#
# POSIX counterpart of testkit/check-ofx-artifact.bat. Checks the artifact a
# build produced, not the source it came from: an OFX module is loadable only if
# it exports exactly the two entry points (or the third, optional OfxSetHost),
# links only what the host provides or the bundle ships, and (for a CUDA build)
# carries device code in the image.
#
#   check-artifact.sh <plugin.ofx> [--cuda] [--strict]
#   check-artifact.sh --selftest
#
#   nm -D --defined-only   ~ dumpbin /exports    : two entry points, or three
#                                                  with the optional OfxSetHost
#   readelf -d             ~ dumpbin /dependents : every NEEDED is on the allowlist
#   readelf -S / cuobjdump ~ cuobjdump -lelf     : device code is present
#
# The tools are looked up, not assumed to be on PATH: build.sh may run with a
# stripped environment, and a cross build puts nm/readelf under a target prefix.
# A missing tool is a skip by default and a failure under --strict, which is what
# build.sh passes: a build that could not inspect its own artifact must not
# report success.
#
# Exits 1 on a wrong export set, a dependency outside the load-time allowlist or
# missing device code, 2 on a usage error, 3 on a missing tool under --strict,
# 0 otherwise. --selftest exercises both decisions on fixtures and needs neither
# tool, so they can be reviewed on a machine without binutils.
#
# Not yet exercised on a real ELF bundle in this repository - this machine has
# no binutils and every bundle it builds is PE. The Windows twin has the
# measured evidence; the decisions here are covered by --selftest and a stub nm
# and readelf (evidence/2026-12-05-review/artifact/posix-stub.log).

set -u

OFX=""
WANT_CUDA=0
STRICT=0
SELFTEST=0

usage() {
    echo "usage: check-artifact.sh <plugin.ofx> [--cuda] [--strict]" >&2
    echo "       check-artifact.sh --selftest" >&2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --cuda)     WANT_CUDA=1 ;;
        --strict)   STRICT=1 ;;
        --selftest) SELFTEST=1 ;;
        -h|--help)  usage; exit 0 ;;
        -*) echo "error: unexpected argument \"$1\"" >&2; usage; exit 2 ;;
        *)  if [ -z "$OFX" ]; then OFX="$1"; else
                echo "error: unexpected argument \"$1\"" >&2; usage; exit 2
            fi ;;
    esac
    shift
done

# ---- what the loader may find ------------------------------------------------
# A NEEDED entry is a SONAME, never a path: $ORIGIN is a RUNPATH token, so a
# bundle that ships a runtime beside the .ofx resolves it through
# RUNPATH=$ORIGIN. The allowlist is the system C/C++ runtime, the ONNX Runtime
# the inference bundle pre-empts, and the CUDA runtime a build links. Anything
# else is a load-time dependency nobody planned for, which is exactly what a
# checked list exists to catch.
DEPENDENTS_ALLOWED='libc.so.* libm.so.* libpthread.so.* libdl.so.* librt.so.* libgcc_s.so.* libstdc++.so.* ld-linux*.so.* linux-vdso.so.* libcudart.so.* libonnxruntime.so.* $ORIGIN/*'

# Every strong `T` definition nm reports, and the two names a host resolves.
# A third is accepted only when it is OfxSetHost (ofxCore.h:577): the symbol is
# legal and optional, so a gate that rejects it rejects a more compliant binary,
# and any other third is a leaked Support symbol.
# stdin: the "T name" and "W name" rows of `nm -D --defined-only`.
exports_check() {
    _strong=$(awk '$1 == "T" {print $2}')
    _weak=$(awk '$1 == "W" {print $2}')
    _count=$(printf '%s\n' "$_strong" | grep -c . || true)
    _missing=""
    printf '%s\n' "$_strong" | grep -qx "OfxGetNumberOfPlugins" || _missing="$_missing OfxGetNumberOfPlugins"
    printf '%s\n' "$_strong" | grep -qx "OfxGetPlugin" || _missing="$_missing OfxGetPlugin"
    if [ -n "$_missing" ]; then
        echo "FAIL: not exported as a strong definition:$_missing"
        return 1
    fi
    if [ "$_count" != "2" ] && [ "$_count" != "3" ]; then
        echo "FAIL: nm reports $_count strong text exports, expected 2, or 3 with OfxSetHost"
        printf '%s\n' "$_strong"
        return 1
    fi
    if [ "$_count" = "3" ] && ! printf '%s\n' "$_strong" | grep -qx "OfxSetHost"; then
        echo "FAIL: nm reports 3 strong text exports, and the third is not OfxSetHost"
        echo "      OfxSetHost is the only optional export a plug-in may add (ofxCore.h:577)"
        printf '%s\n' "$_strong"
        return 1
    fi
    _weak_count=$(printf '%s\n' "$_weak" | grep -c . || true)
    if [ "$_count" = "3" ]; then
        echo "  exports: 3 (OfxGetNumberOfPlugins, OfxGetPlugin, OfxSetHost)"
    elif [ "$_weak_count" = "0" ]; then
        echo "  exports: 2 (OfxGetNumberOfPlugins, OfxGetPlugin)"
    else
        echo "  exports: 2 (OfxGetNumberOfPlugins, OfxGetPlugin), plus $_weak_count weak C++ helper(s)"
        echo "           a version script (templates/minimal-ofx/exports.map) drops the weak ones"
    fi
}

# $1: a file with one NEEDED name per line. Every allowed name is printed; an
# unexpected one is named and fails, so the caller can stop before the rest.
dependents_check() {
    _rc=0
    while IFS= read -r _lib || [ -n "$_lib" ]; do
        [ -n "$_lib" ] || continue
        case "$_lib" in
            libc.so.*|libm.so.*|libpthread.so.*|libdl.so.*|librt.so.*|\
            libgcc_s.so.*|libstdc++.so.*|ld-linux*.so.*|linux-vdso.so.*|\
            libcudart.so.*|libonnxruntime.so.*|\
            '$ORIGIN'/*|'${ORIGIN}'/*|'@loader_path'/*)
                echo "    $_lib"
                ;;
            *)
                echo "FAIL: unexpected dependency at load time: $_lib"
                echo "      not one of: $DEPENDENTS_ALLOWED"
                _rc=1
                ;;
        esac
    done < "$1"
    return "$_rc"
}

if [ "$SELFTEST" = "1" ]; then
    _dir="${TMPDIR:-/tmp}/check-artifact-selftest.$$"
    rm -rf "$_dir" || exit 3
    mkdir -p "$_dir" || exit 3
    _fail=0

    if ! printf 'T OfxGetNumberOfPlugins\nT OfxGetPlugin\nW _ZN3OFX1XE\n' |
            exports_check > "$_dir/two.out" 2>&1; then
        echo "selftest: FAIL - two exports were rejected"
        cat "$_dir/two.out"
        _fail=1
    fi
    if ! printf 'T OfxGetNumberOfPlugins\nT OfxGetPlugin\nT OfxSetHost\n' |
            exports_check > "$_dir/three.out" 2>&1; then
        echo "selftest: FAIL - three exports with OfxSetHost were rejected"
        cat "$_dir/three.out"
        _fail=1
    fi
    if printf 'T OfxGetNumberOfPlugins\nT OfxGetPlugin\nT _ZN3OFX4LeakE\n' |
            exports_check > "$_dir/leak.out" 2>&1; then
        echo "selftest: FAIL - a third export that is not OfxSetHost was accepted"
        _fail=1
    fi
    if printf 'T OfxGetNumberOfPlugins\n' |
            exports_check > "$_dir/one.out" 2>&1; then
        echo "selftest: FAIL - a missing OfxGetPlugin was accepted"
        _fail=1
    fi

    printf 'libc.so.6\nlibm.so.6\nlibstdc++.so.6\nlibonnxruntime.so.1\nlibcudart.so.12\n' > "$_dir/needed.ok"
    if ! dependents_check "$_dir/needed.ok" > "$_dir/dep.ok" 2>&1; then
        echo "selftest: FAIL - the allowlisted dependency set was rejected"
        cat "$_dir/dep.ok"
        _fail=1
    fi
    printf 'libc.so.6\nlibweird.so.1\n' > "$_dir/needed.bad"
    if dependents_check "$_dir/needed.bad" > "$_dir/dep.bad" 2>&1; then
        echo "selftest: FAIL - an unexpected dependency was accepted"
        _fail=1
    elif ! grep -q 'libweird.so.1' "$_dir/dep.bad"; then
        echo "selftest: FAIL - the unexpected dependency was not named"
        _fail=1
    fi
    rm -rf "$_dir"
    if [ "$_fail" = "0" ]; then
        echo "selftest: pass (two exports accepted, OfxSetHost accepted, another third and a missing name refused, allowlisted dependencies accepted, an unexpected one named)"
    else
        echo "selftest: FAIL"
    fi
    exit "$_fail"
fi

if [ -z "$OFX" ]; then
    usage
    exit 2
fi
if [ ! -f "$OFX" ]; then
    echo "error: no such file: $OFX" >&2
    exit 1
fi

# ---- resolve a binutils tool -------------------------------------------------
# Order: $CROSS_COMPILE prefix (a cross build's nm is not the host nm), then
# PATH; a tool that is in neither is reported as missing, not guessed.
find_tool() {
    name="$1"
    if [ -n "${CROSS_COMPILE:-}" ] && command -v "${CROSS_COMPILE}${name}" >/dev/null 2>&1; then
        command -v "${CROSS_COMPILE}${name}"
        return 0
    fi
    if command -v "$name" >/dev/null 2>&1; then
        command -v "$name"
        return 0
    fi
    return 1
}

NM=$(find_tool nm) || NM=""
READELF=$(find_tool readelf) || READELF=""

if [ -z "$NM" ]; then
    if [ "$STRICT" = "1" ]; then
        echo "check-artifact: FAILED - nm not found"
        echo "  looked on PATH and under \$CROSS_COMPILE. Install binutils."
        exit 3
    fi
    echo "  artifact: skipped (nm not found on PATH)"
fi

# ---- exports ----------------------------------------------------------------
# nm -D lists the dynamic symbol table; --defined-only drops the undefined
# references that would otherwise inflate the count. A host resolves the module
# through two symbols, and both must be strong text definitions: a third `T`
# is a leaked Support symbol unless it is the optional OfxSetHost, which a host
# that dlsyms it before falling back to plugin->setHost finds.
#
# Weak `W` template instantiations are counted separately and do not fail it.
# They are what `-fvisibility=hidden` alone leaves behind, the templates without
# a version script ship five or six of them, and counting them as exports made
# this check reject two correct bundles (2026-11-26) while the build's own count,
# which greps ' T ', printed the same set. The version script in
# templates/minimal-ofx/exports.map is what removes them.
if [ -n "$NM" ]; then
    if ! "$NM" -D --defined-only "$OFX" 2>/dev/null |
            awk '$2 ~ /^[TtWw]$/ {print $2, $3}' | exports_check; then
        exit 1
    fi
fi

# ---- dependents --------------------------------------------------------------
# What the loader must find, checked rather than printed. On Linux the bundle
# ships its runtime beside the .ofx and resolves it through RUNPATH=$ORIGIN, so
# a NEEDED entry is the runtime's SONAME and the allowlist in
# DEPENDENTS_ALLOWED is what the loader may be asked for; an unexpected name is
# a dependency nobody planned for, the failure this check exists for. A missing
# one is the loader's error, not this check's.
if [ -n "$READELF" ]; then
    _needed="${TMPDIR:-/tmp}/ofx-needed.$$"
    if ! "$READELF" -d "$OFX" 2>/dev/null |
            awk '/NEEDED/ {gsub(/[][]/, "", $5); print $5}' > "$_needed"; then
        echo "FAIL: readelf could not read the dynamic section of $OFX"
        rm -f "$_needed"
        exit 1
    fi
    if [ ! -s "$_needed" ]; then
        echo "FAIL: readelf lists no NEEDED entry, so this is not a dynamically linked image"
        rm -f "$_needed"
        exit 1
    fi
    echo "  dependents (allowed: $DEPENDENTS_ALLOWED):"
    if ! dependents_check "$_needed"; then
        rm -f "$_needed"
        echo "FAIL: the bundle depends on a library the loader is not expected to find"
        echo "      bundle a runtime beside the .ofx and resolve it through RUNPATH=\$ORIGIN"
        exit 1
    fi
    rm -f "$_needed"
elif [ "$STRICT" = "1" ]; then
    echo "check-artifact: FAILED - readelf not found"
    exit 3
else
    echo "  dependents: skipped (readelf not found on PATH)"
fi

[ "$WANT_CUDA" = "1" ] || exit 0

# ---- device code -------------------------------------------------------------
# readelf -S finds the fatbin section in a host-linked image; cuobjdump -lelf
# names the cubins and is the closer analogue of the Windows check. Either is
# enough evidence that device code is in the file, so try readelf first and fall
# back to cuobjdump when it is installed.
found=0
if [ -n "$READELF" ]; then
    if "$READELF" -S "$OFX" 2>/dev/null | grep -q "nv_fatbin"; then
        echo "  device code: nv_fatbin section present"
        found=1
    fi
fi
if [ "$found" = "0" ]; then
    CUOBJDUMP=$(find_tool cuobjdump) || CUOBJDUMP=""
    if [ -n "$CUOBJDUMP" ]; then
        cubins=$("$CUOBJDUMP" -lelf "$OFX" 2>/dev/null | grep -c "\.cubin" || true)
        if [ "$cubins" != "0" ]; then
            echo "  device code: $cubins cubin(s)"
            found=1
        fi
    fi
fi

if [ "$found" = "0" ]; then
    if [ -z "$READELF" ] && [ "$STRICT" = "1" ]; then
        echo "check-artifact: FAILED - neither readelf nor cuobjdump found"
        exit 3
    fi
    echo "FAIL: --cuda was requested but the image contains no device code"
    exit 1
fi

exit 0
