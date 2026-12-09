# SPDX-License-Identifier: BSD-3-Clause
#
# Stage a Windows bundle: copy a manifest of files from the first *complete*
# source into <Target>.staging, verify every copy by SHA-256, then move the
# staging directory into place in one rename. A failure at any point leaves the
# previous target exactly as it was - a half-written bundle is a host that loads
# half a runtime (packaging-and-install.md).
#
# Why a script and not a Copy-Item per file: the failure this exists for is the
# one observed in the field, where a copy of a DLL list ran out of a source
# directory mid-set and left a bundle that loaded, named a compatible provider,
# and crashed on the first convolution. Every check here is one of those
# failures, and each one names the file and the generation it found.
#
# Usage:
#   powershell -NoProfile -File tools/stage-bundle.ps1 `
#       -Manifest staging\onnx-win64.txt `
#       -Source D:\bundle\cuda13, D:\bundle\cuda12 `
#       -Target build\bundle\OnnxInference.ofx.bundle\Contents\Win64 `
#       -Licence LICENSES\onnxruntime-LICENSE.txt `
#       -ExpectGeneration 9
#
# Exit codes: 0 staged, 1 nothing staged and the target untouched, 2 bad usage.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Manifest,
    [Parameter(Mandatory = $true)][string[]]$Source,
    [Parameter(Mandatory = $true)][string]$Target,
    # Path relative to the source; checked to exist, never assumed to.
    [string]$Licence = '',
    # CUDA generation the target imports, e.g. 9 for cudnn64_9.dll. When set, a
    # cudnn64_<n>.dll with another <n> is a named failure rather than a copy.
    [string]$ExpectGeneration = '',
    [switch]$Quiet
)

$ErrorActionPreference = 'Stop'

# PowerShell binds `-Source a,b` from `-File` as one string and `-Source a b` as
# a positional argument, so both spellings are accepted here and split once.
$Source = @($Source | ForEach-Object { $_ -split ',' } | Where-Object { $_ -ne '' })
if ($Source.Count -eq 0) {
    [Console]::Error.WriteLine('stage-bundle: -Source names no directory')
    exit 2
}

function Say([string]$Text) {
    if (-not $Quiet) { Write-Host $Text }
}

function Fail([string]$Text) {
    [Console]::Error.WriteLine("stage-bundle: $Text")
}

function Read-Manifest([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Fail "manifest '$Path' does not exist"
        exit 2
    }
    $entries = @()
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if ($trimmed -eq '' -or $trimmed.StartsWith('#')) { continue }
        $entries += $trimmed
    }
    if ($entries.Count -eq 0) {
        Fail "manifest '$Path' lists no files"
        exit 2
    }
    return $entries
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

# Everything wrong with one source, in the terms a reader can act on. Empty means
# the source is complete.
function Get-SourceProblems([string]$Root, [string[]]$Entries, [string]$LicenceRel) {
    $problems = @()
    foreach ($entry in $Entries) {
        $path = Join-Path $Root $entry
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            $problems += "missing $entry"
        } elseif ((Get-Item -LiteralPath $path).Length -eq 0) {
            $problems += "empty $entry"
        }
    }
    if ($LicenceRel -ne '') {
        $licence = Join-Path $Root $LicenceRel
        if (-not (Test-Path -LiteralPath $licence -PathType Leaf)) {
            # Not assumed: a licence copied from a path nobody checked is how an
            # AGPL notice goes missing from a bundle that ships the weights.
            $problems += "licence $LicenceRel is not in this source"
        }
    }
    return $problems
}

# A cudnn64_<n>.dll whose <n> is not the expected generation: the copy would
# succeed and the plug-in would fail on the first convolution with a message about
# a missing symbol, so the mismatch is named here instead.
function Assert-Generation([string]$Root, [string]$Expected) {
    if ($Expected -eq '') { return }
    $found = Get-ChildItem -LiteralPath $Root -Recurse -File -Filter 'cudnn64_*.dll'
    foreach ($file in $found) {
        if ($file.Name -match '^cudnn64_(\d+)\.dll$') {
            $generation = $Matches[1]
            if ($generation -ne $Expected) {
                throw ("found {0}, this build imports cudnn {1}" -f $file.Name, $Expected)
            }
        }
    }
}

$entries = Read-Manifest $Manifest
$staging = "$Target.staging"
$backup = "$Target.previous"

# A previous run killed between the two renames leaves the target missing and the
# backup holding the only copy. Restoring it comes first, before any check that can
# exit: "a failure never leaves half a directory" has to include the process being
# killed, not only an error this script catches.
if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $Target)) {
    Move-Item -LiteralPath $backup -Destination $Target
    Say "stage-bundle: restored '$Target' from a previous run's backup"
}

$complete = @()
$reasons = @()
foreach ($root in $Source) {
    if (-not (Test-Path -LiteralPath $root -PathType Container)) {
        $reasons += ("{0}: not a directory" -f $root)
        continue
    }
    $problems = Get-SourceProblems -Root $root -Entries $entries -LicenceRel $Licence
    if ($problems.Count -eq 0) {
        $complete += $root
    } else {
        $reasons += ("{0}: {1}" -f $root, ($problems -join '; '))
    }
}

if ($complete.Count -eq 0) {
    foreach ($reason in $reasons) { Fail "no complete source - $reason" }
    Fail "nothing staged; '$Target' was not touched"
    exit 1
}

# A skipped source is named even when another one works: a bundle that silently
# came from a different folder than the caller expected is the confusion this
# line prevents.
foreach ($reason in $reasons) { Say "stage-bundle: skipped $reason" }

$staged = $false
$failure = ''
foreach ($root in $complete) {
    try {
        Say "stage-bundle: staging from $root"
        if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
        # A backup next to an intact target is debris from an interrupted run; one
        # next to a missing target was already restored above, so nothing here may
        # delete the only copy.
        if ((Test-Path -LiteralPath $backup) -and (Test-Path -LiteralPath $Target)) {
            Remove-Item -LiteralPath $backup -Recurse -Force
        }
        New-Item -ItemType Directory -Path $staging -Force | Out-Null

        foreach ($entry in $entries) {
            $from = Join-Path $root $entry
            $to = Join-Path $staging $entry
            $parent = Split-Path -Parent $to
            if ($parent -and -not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
            }
            # The source may lose a file between the completeness check and here;
            # that is a read error, not a reason to keep a partial staging.
            Copy-Item -LiteralPath $from -Destination $to -Force
            $sourceHash = Get-Sha256 $from
            $stagedHash = Get-Sha256 $to
            if ($sourceHash -ne $stagedHash) {
                throw ("copy of {0} does not match its source (sha256 {1} against {2})" -f
                    $entry, $stagedHash, $sourceHash)
            }
        }

        if ($Licence -ne '') {
            $licenceFrom = Join-Path $root $Licence
            $licenceTo = Join-Path $staging $Licence
            $licenceDir = Split-Path -Parent $licenceTo
            if ($licenceDir -and -not (Test-Path -LiteralPath $licenceDir)) {
                New-Item -ItemType Directory -Path $licenceDir -Force | Out-Null
            }
            Copy-Item -LiteralPath $licenceFrom -Destination $licenceTo -Force
            if ((Get-Sha256 $licenceFrom) -ne (Get-Sha256 $licenceTo)) {
                throw ("copy of the licence {0} does not match its source" -f $Licence)
            }
        }

        Assert-Generation -Root $staging -Expected $ExpectGeneration

        # One rename in, one rename out: a host reading the folder either sees the
        # previous bundle or the complete new one.
        if (Test-Path -LiteralPath $Target) {
            Move-Item -LiteralPath $Target -Destination $backup
        }
        Move-Item -LiteralPath $staging -Destination $Target
        if (Test-Path -LiteralPath $backup) {
            Remove-Item -LiteralPath $backup -Recurse -Force
        }
        $staged = $true
        break
    } catch {
        $failure = $_.Exception.Message
        Say "stage-bundle: $root failed: $failure"
        if (Test-Path -LiteralPath $staging) {
            Remove-Item -LiteralPath $staging -Recurse -Force
        }
        if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $Target)) {
            Move-Item -LiteralPath $backup -Destination $Target
        }
        if ($failure -match 'this build imports cudnn') {
            # A wrong generation is not a source that ran out of files: the next
            # source would have to be a different CUDA generation, and that is the
            # caller's decision, not a fallthrough.
            Fail $failure
            Fail "nothing staged; '$Target' was not touched"
            exit 1
        }
    }
}

if (-not $staged) {
    Fail "every complete source failed: $failure"
    Fail "nothing staged; '$Target' was not touched"
    exit 1
}

$count = (Get-ChildItem -LiteralPath $Target -Recurse -File).Count
Say ("stage-bundle: staged {0} file(s) into {1}" -f $count, $Target)
exit 0
