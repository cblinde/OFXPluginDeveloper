# SPDX-License-Identifier: BSD-3-Clause
#
# The failure modes tools/stage-bundle.ps1 exists for, one fixture each
# (packaging-and-install.md). Every case runs the stager in a child PowerShell, so what is
# asserted is the script's exit code and the state of the target afterwards - not
# a function the test also wrote.
#
#   powershell -NoProfile -File tools/stage-bundle-test.ps1
#
# Exit 0 when every case behaves, 1 otherwise.

[CmdletBinding()]
param([string]$Stager = '')

$ErrorActionPreference = 'Stop'
$script:failures = 0
$script:checks = 0

function Check([string]$What, [bool]$Condition, [string]$Detail = '') {
    $script:checks++
    if ($Condition) {
        Write-Host ("ok {0} - {1}" -f $script:checks, $What)
    } else {
        $script:failures++
        $suffix = if ($Detail -ne '') { ": $Detail" } else { '' }
        Write-Host ("FAIL {0}{1}" -f $What, $suffix)
    }
}

function New-Fixture([string]$Root) {
    if (Test-Path -LiteralPath $Root) { Remove-Item -LiteralPath $Root -Recurse -Force }
    New-Item -ItemType Directory -Path $Root -Force | Out-Null
}

function Write-File([string]$Path, [string]$Content) {
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    Set-Content -LiteralPath $Path -Value $Content -NoNewline
}

function New-Source([string]$Root, [string]$Marker) {
    Write-File (Join-Path $Root 'OnnxInference.ofx') "module $Marker"
    Write-File (Join-Path $Root 'onnxruntime-ofx.dll') "runtime $Marker"
    Write-File (Join-Path $Root 'cudnn64_9.dll') "cudnn $Marker"
    Write-File (Join-Path $Root 'LICENSES/onnxruntime-LICENSE.txt') "notice $Marker"
}

function Invoke-Stager([string[]]$Arguments) {
    # A non-zero exit turns the child's stderr lines into PowerShell errors; they
    # are the text this test asserts on, so they are captured, not raised.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        # -Width: Out-String wraps at the host width otherwise, and a wrapped path
        # is a path the assertions below cannot match.
        $text = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:stager @Arguments 2>&1 |
            Out-String -Width 4096
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    return @{ Code = $code; Text = $text }
}

$script:stager = if ($Stager -ne '') { $Stager } else { Join-Path $PSScriptRoot 'stage-bundle.ps1' }
if (-not (Test-Path -LiteralPath $script:stager -PathType Leaf)) {
    Write-Host "FAIL: stager '$script:stager' does not exist"
    exit 1
}

$root = Join-Path ([System.IO.Path]::GetTempPath()) ("stage-bundle-test-" + $PID)
$manifest = Join-Path $root 'manifest.txt'
$target = Join-Path $root 'bundle/Contents/Win64'
$common = @()

New-Fixture $root
Write-File $manifest "# one file per line`nOnnxInference.ofx`nonnxruntime-ofx.dll`ncudnn64_9.dll"
$common = @('-Manifest', $manifest, '-Target', $target,
    '-Licence', 'LICENSES/onnxruntime-LICENSE.txt', '-ExpectGeneration', '9')

# 1. The happy path: the target is replaced by a complete set and the staging and
#    backup directories are gone, so a later run sees one directory and no debris.
$sourceA = Join-Path $root 'source-a'
New-Source $sourceA 'a'
Write-File (Join-Path $target 'keep.txt') 'previous'
$result = Invoke-Stager ($common + @('-Source', $sourceA))
Check 'a complete source stages into the target' ($result.Code -eq 0) $result.Text
Check 'the previous target is replaced' (-not (Test-Path -LiteralPath (Join-Path $target 'keep.txt')))
Check 'the staged module is the source module' `
    ((Get-Content -LiteralPath (Join-Path $target 'OnnxInference.ofx') -Raw) -eq 'module a')
Check 'the licence travelled with the files' `
    ((Get-Content -LiteralPath (Join-Path $target 'LICENSES/onnxruntime-LICENSE.txt') -Raw) -eq 'notice a')
Check 'no staging directory is left behind' (-not (Test-Path -LiteralPath "$target.staging"))
Check 'no backup directory is left behind' (-not (Test-Path -LiteralPath "$target.previous"))

# 2. An incomplete first source is skipped by name, and the second one is used.
$sourceB = Join-Path $root 'source-b'
New-Source $sourceB 'b'
Remove-Item -LiteralPath (Join-Path $sourceA 'cudnn64_9.dll')
$result = Invoke-Stager ($common + @('-Source', "$sourceA,$sourceB"))
Check 'an incomplete source falls through to the next complete one' ($result.Code -eq 0) $result.Text
Check 'the fallthrough names the file it was missing' ($result.Text -match 'missing cudnn64_9\.dll') $result.Text
Check 'the target came from the second source' `
    ((Get-Content -LiteralPath (Join-Path $target 'OnnxInference.ofx') -Raw) -eq 'module b')

# 3. A source that loses a file between the check and the copy: the read fails,
#    the staging is dropped, and the next complete source is staged instead.
New-Source $sourceA 'a'
$locked = [System.IO.File]::Open((Join-Path $sourceA 'onnxruntime-ofx.dll'),
    [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::None)
try {
    $result = Invoke-Stager ($common + @('-Source', "$sourceA,$sourceB"))
} finally {
    $locked.Dispose()
}
Check 'a mid-copy read failure falls through to the next source' ($result.Code -eq 0) $result.Text
Check 'the reading failure is named, not swallowed' ($result.Text -match 'failed:') $result.Text
Check 'the target is the complete second source, not a half copy' `
    ((Get-Content -LiteralPath (Join-Path $target 'OnnxInference.ofx') -Raw) -eq 'module b')
Check 'no staging directory survives the failed attempt' (-not (Test-Path -LiteralPath "$target.staging"))

# 4. The wrong CUDA generation: named, and the previous target is untouched.
#    Its own manifest lists the file it actually has, or the run would stop at
#    "missing cudnn64_9.dll" and never reach the generation check.
$sourceOld = Join-Path $root 'source-cuda8'
New-Source $sourceOld 'old'
Move-Item -LiteralPath (Join-Path $sourceOld 'cudnn64_9.dll') -Destination (Join-Path $sourceOld 'cudnn64_8.dll')
$manifestOld = Join-Path $root 'manifest-cuda8.txt'
Write-File $manifestOld "OnnxInference.ofx`nonnxruntime-ofx.dll`ncudnn64_8.dll"
$commonOld = @('-Manifest', $manifestOld, '-Target', $target,
    '-Licence', 'LICENSES/onnxruntime-LICENSE.txt', '-ExpectGeneration', '9')
Write-File (Join-Path $target 'keep.txt') 'previous'
$result = Invoke-Stager ($commonOld + @('-Source', $sourceOld))
Check 'a wrong cudnn generation fails' ($result.Code -eq 1) $result.Text
Check 'the failure names the file and the generation it imports' `
    ($result.Text -match 'found cudnn64_8\.dll, this build imports cudnn 9') $result.Text
Check 'the previous target survives a refused stage' (Test-Path -LiteralPath (Join-Path $target 'keep.txt'))
Check 'no staging directory survives a refused stage' (-not (Test-Path -LiteralPath "$target.staging"))

# 5. A licence path that does not exist is checked, not assumed: a source without
#    it is not complete, and with one source the run stages nothing at all.
Remove-Item -LiteralPath $target -Recurse -Force
$sourceNoLicence = Join-Path $root 'source-no-licence'
New-Source $sourceNoLicence 'none'
Remove-Item -LiteralPath (Join-Path $sourceNoLicence 'LICENSES/onnxruntime-LICENSE.txt')
$result = Invoke-Stager ($common + @('-Source', $sourceNoLicence))
Check 'a source without its licence is refused' ($result.Code -eq 1) $result.Text
Check 'the refusal names the licence path' ($result.Text -match 'licence LICENSES/onnxruntime-LICENSE\.txt is not in this source') $result.Text
Check 'nothing is created when no source is complete' (-not (Test-Path -LiteralPath $target))

# 6. A run killed between the two renames: the target is missing and
#    `<target>.previous` holds the only copy. The next run restores it before it
#    does anything else, and an incomplete source then exits 1 with the target back.
New-Source $sourceB 'b'
$result = Invoke-Stager ($common + @('-Source', "$sourceB"))
Check 'the fixture stages a target to crash on' ($result.Code -eq 0) $result.Text
Move-Item -LiteralPath $target -Destination "$target.previous"
$sourceBroken = Join-Path $root 'source-broken'
New-Source $sourceBroken 'broken'
Remove-Item -LiteralPath (Join-Path $sourceBroken 'onnxruntime-ofx.dll')
$result = Invoke-Stager ($common + @('-Source', $sourceBroken))
Check 'an interrupted run is repaired before the next check' `
    ($result.Text -match 'restored .* from a previous run') $result.Text
Check 'the restored target is the previous bundle, not a half copy' `
    ((Get-Content -LiteralPath (Join-Path $target 'OnnxInference.ofx') -Raw) -eq 'module b')
Check 'the run that could not stage still fails' ($result.Code -eq 1) $result.Text
Check 'no backup directory is left after the repair' (-not (Test-Path -LiteralPath "$target.previous"))

Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue

if ($script:failures -eq 0) {
    Write-Host ("`nstage-bundle-test: {0} checks, 0 failed" -f $script:checks)
    exit 0
}
Write-Host ("`nstage-bundle-test: {0} checks, {1} failed" -f $script:checks, $script:failures)
exit 1
