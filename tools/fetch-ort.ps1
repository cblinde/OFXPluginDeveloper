# SPDX-License-Identifier: BSD-3-Clause
#
# Fetches ONNX Runtime for building templates/onnx-inference-ofx, verifies the
# package's SHA-256 against a pinned hash, and unpacks the headers and DLLs into
# the layout ONNXRUNTIME_ROOT expects (include\ and bin\).
#
# Why this exists: packaging-and-install.md section 2 says ONNXRUNTIME_ROOT must
# point at an unpacked package, and nothing here fetched one. The paths that work
# today are NuGet - the GitHub release asset name the README era implies returns
# 404 for current versions - and the package's internal layout has moved: 1.20.1
# puts the headers under build\native\include, 1.32.0 under
# buildTransitive\native\include. This script finds either and says which it used.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch-ort.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch-ort.ps1 -Version 1.32.0 -Destination .validation\ort-1.32.0
#
# A version without a pinned hash is refused: the hash is what makes the download
# an input rather than a guess. Add one only after checking the package yourself.
#
# Exits 0 on success, 1 when the downloaded package does not match its hash,
# 2 on a usage error (unknown package, unpinned version, missing payload).

[CmdletBinding()]
param(
    [string]$Version = "1.32.0",
    [ValidateSet("gpu")]
    [string]$Variant = "gpu",
    [string]$Destination = "",
    [string]$Cache = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

# Pinned packages. Key: <package id>/<version>. The hash is of the .nupkg as
# nuget.org serves it, computed from the downloaded file in this repository.
$Known = @{
    "microsoft.ml.onnxruntime.gpu.windows/1.32.0" = "485c1af4e5719d7336c2f1cdf6d3342a3fcec88d3bad9621e33a283fff77c4c7"
}

$PackageIds = @{ "gpu" = "microsoft.ml.onnxruntime.gpu.windows" }
$PackageId = $PackageIds[$Variant]
$Key = "$PackageId/$Version"

if (-not $Known.ContainsKey($Key)) {
    Write-Host "error: no pinned SHA-256 for $Key" -ForegroundColor Red
    Write-Host "  Pinned packages:"
    foreach ($knownKey in $Known.Keys | Sort-Object) {
        Write-Host "    $knownKey"
    }
    Write-Host "  Download the package, check what it contains, then add its hash here."
    exit 2
}

if (-not $Destination) {
    $Destination = Join-Path (Split-Path -Parent $PSScriptRoot) ".validation\ort-$Version"
}
if (-not $Cache) {
    $Cache = Join-Path $env:TEMP "ofx-ort-cache"
}
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
New-Item -ItemType Directory -Force -Path $Destination | Out-Null

$Expected = $Known[$Key]
$PackagePath = Join-Path $Cache "$PackageId.$Version.nupkg"
$Url = "https://api.nuget.org/v3-flatcontainer/$PackageId/$Version/$PackageId.$Version.nupkg"

function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -Path $Path).Hash.ToLowerInvariant()
}

if ($Force -or -not (Test-Path $PackagePath)) {
    $Partial = "$PackagePath.part"
    if (Test-Path $Partial) {
        Remove-Item -Force $Partial
    }
    Write-Host "fetching $Url"
    try {
        Invoke-WebRequest -Uri $Url -OutFile $Partial -UseBasicParsing
    } catch {
        if (Test-Path $Partial) {
            Remove-Item -Force $Partial
        }
        Write-Host "error: the download failed: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
    Move-Item -Force $Partial $PackagePath
}

$Actual = Get-Sha256 $PackagePath
if ($Actual -ne $Expected) {
    Write-Host "FAIL: $PackagePath is not the package this script pins" -ForegroundColor Red
    Write-Host "  expected $Expected"
    Write-Host "  actual   $Actual"
    Write-Host "  The file was removed, so the next run downloads it again."
    Remove-Item -Force $PackagePath
    exit 1
}

# Expand to a scratch directory, not over the destination: a half-written include
# directory is worse than none, because the build then fails on a header that is
# present but stale.
$Extract = Join-Path $Cache "extract-$Version"
if (Test-Path $Extract) {
    Remove-Item -Recurse -Force $Extract
}
New-Item -ItemType Directory -Force -Path $Extract | Out-Null
$AsZip = Join-Path $Cache "$PackageId.$Version.zip"
Copy-Item -Force $PackagePath $AsZip
Expand-Archive -Path $AsZip -DestinationPath $Extract -Force
Remove-Item -Force $AsZip

$HeaderCandidates = @("build\native\include", "buildTransitive\native\include", "include")
$HeaderDir = $null
foreach ($candidate in $HeaderCandidates) {
    $probe = Join-Path $Extract $candidate
    if (Test-Path (Join-Path $probe "onnxruntime_cxx_api.h")) {
        $HeaderDir = $probe
        break
    }
}
if (-not $HeaderDir) {
    Write-Host "FAIL: no include directory with onnxruntime_cxx_api.h in the package" -ForegroundColor Red
    Write-Host "  looked for: $($HeaderCandidates -join ', ')"
    exit 2
}

$NativeDir = Join-Path $Extract "runtimes\win-x64\native"
if (-not (Test-Path $NativeDir)) {
    Write-Host "FAIL: no runtimes\win-x64\native in the package" -ForegroundColor Red
    exit 2
}

$IncludeOut = Join-Path $Destination "include"
$BinOut = Join-Path $Destination "bin"
foreach ($dir in @($IncludeOut, $BinOut)) {
    if (Test-Path $dir) {
        Remove-Item -Recurse -Force $dir
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
}

Copy-Item -Path (Join-Path $HeaderDir "*.h") -Destination $IncludeOut -Force
$Dlls = Get-ChildItem -Path $NativeDir -Filter "*.dll"
Copy-Item -Path (Join-Path $NativeDir "*.dll") -Destination $BinOut -Force
$Licence = Join-Path $Extract "LICENSE"
if (Test-Path $Licence) {
    Copy-Item -Force $Licence (Join-Path $Destination "LICENSE")
}

$HeaderCount = @(Get-ChildItem -Path $IncludeOut -Filter "*.h").Count
$Layout = $HeaderDir.Substring($Extract.Length).TrimStart("\")
Write-Host "onnxruntime $Version ($Variant): sha256 ok"
Write-Host "  headers : $HeaderCount .h from $Layout"
Write-Host "  dlls    : $($Dlls.Count) under bin\ -> $Destination"
Write-Host "  next    : set ONNXRUNTIME_ROOT=$Destination and run templates\onnx-inference-ofx\test\test.bat"
exit 0
