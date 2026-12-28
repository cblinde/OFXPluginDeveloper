@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem
rem Windows counterpart of the artifact checks in build.sh (nm, readelf, file).
rem
rem   check-ofx-artifact.bat <plugin.ofx> [--cuda] [--strict] [--no-runtime-dlls]
rem
rem dumpbin /exports      ~ nm -D --defined-only : two entry points, or three
rem                                               with the optional OfxSetHost
rem dumpbin /dependents   ~ readelf -d           : what must be found at load
rem                                               time, each name against the
rem                                               allowlist below
rem cuobjdump -lelf       ~ readelf -S | grep nv_fatbin : device code is present
rem Contents\Resources    ~ the same directory on Linux : one notice per runtime,
rem                        and one licence text per model beside the weights
rem
rem The tools are looked up, not assumed to be on PATH. A build with the Visual
rem Studio generator never calls vcvars64.bat - MSBuild gets its environment
rem internally, and the caller's cmd has neither cl.exe nor dumpbin. Trusting
rem PATH there turns every artifact check into a printed skip.
rem
rem   dumpbin    PATH, %VCToolsInstallDir%\bin\Hostx64\x64, vswhere installationPath
rem   cuobjdump  PATH, %CUDA_PATH%\bin, %CUDA_HOME%\bin, the toolkit roots
rem
rem --strict makes a missing tool a failure, and build.bat passes it: a build
rem that could not inspect its own artifact must not report success. Standalone
rem use keeps the skip, so a bundle can be checked on a machine without VS.
rem
rem --no-runtime-dlls narrows the import allowlist to Windows system DLLs
rem (KERNEL32.dll and api-ms-win-core-*.dll). The default allowlist accepts the
rem Visual C++ runtime DLLs because a dynamic MSVC build needs them, which means
rem the user must install the Visual C++ Redistributable. Pass this flag to fail
rem on those imports (for example to verify a static /MT build).
rem
rem Exits 1 on a wrong export set, a dependency outside the load-time
rem allowlist, missing device code or a runtime shipped without its notice,
rem 3 on a missing tool under --strict, 0 otherwise. --selftest exercises the
rem allowlist on fixtures and needs no tool.
rem
rem TOOL SHADOWING: nothing here may call the legacy `find` utility. Git-for-Windows
rem ships a GNU find.exe and puts its usr\bin ahead of System32 on PATH, so
rem   findstr ... | find /c /v ""
rem ran GNU find with /c as a PATH ARGUMENT and walked the whole of C:\ (measured:
rem 4000+ "Permission denied" lines and a build that never returned). Every count
rem below is done with `set /a` over `for /f` instead, which needs no external tool.
rem findstr, where, dumpbin and cuobjdump have no MSYS namesake; those are safe.
setlocal EnableExtensions EnableDelayedExpansion

set "OFX="
set "WANT_CUDA=0"
set "STRICT=0"
set "SELFTEST=0"
set "NO_RUNTIME=0"
set "DEPENDENTS_ALLOWED=KERNEL32.dll MSVCP140*.dll VCRUNTIME140*.dll api-ms-win-*.dll ucrtbase.dll onnxruntime*.dll cudart64_*.dll nvinfer*.dll cublas*.dll cudnn*.dll cufft*.dll"
set "DEPENDENTS_SYSTEM=KERNEL32.dll api-ms-win-core-*.dll"

:parse
if "%~1"=="" goto :parsed
if /I "%~1"=="--cuda" (
  set "WANT_CUDA=1"
) else if /I "%~1"=="--strict" (
  set "STRICT=1"
) else if /I "%~1"=="--selftest" (
  set "SELFTEST=1"
) else if /I "%~1"=="--no-runtime-dlls" (
  set "NO_RUNTIME=1"
) else if not defined OFX (
  set "OFX=%~1"
) else (
  echo error: unexpected argument "%~1"
  echo usage: check-ofx-artifact.bat ^<plugin.ofx^> [--cuda] [--strict] [--no-runtime-dlls] [--selftest]
  exit /b 2
)
shift
goto :parse

:parsed
if "%SELFTEST%"=="1" goto :selftest_mode
if not defined OFX (
  echo usage: check-ofx-artifact.bat ^<plugin.ofx^> [--cuda] [--strict] [--no-runtime-dlls] [--selftest]
  exit /b 2
)
if not exist "%OFX%" (
  echo error: no such file: %OFX%
  exit /b 1
)

rem ---- layout: the packaging spec, checked where the link table cannot ------
rem A host finds the binary by walking NAME.ofx.bundle/Contents/<ARCH>/NAME.ofx.
rem An architecture directory it does not know is a plug-in that never loads, an
rem Info.plist outside a macOS bundle is a file the host never reads, and a
rem directory whose name starts with '@' is skipped by the scan altogether. None
rem of that shows up in dumpbin, so it is checked here - first, because it needs
rem no tool. A .ofx passed from outside a bundle keeps the old behaviour: the
rem layout stage says it was skipped instead of inventing a verdict.
for %%I in ("%OFX%\..") do set "ARCH=%%~nxI"
for %%I in ("%OFX%\..\..") do set "CONTENTS=%%~nxI"
for %%I in ("%OFX%\..\..\..") do set "BUNDLE=%%~nxI"
for %%I in ("%OFX%\..\..\..") do set "BUNDLE_ROOT=%%~fI"
set "IN_BUNDLE=0"
if /i "%CONTENTS%"=="Contents" (
  echo %BUNDLE%|findstr /e /i /c:".ofx.bundle" >nul
  if not errorlevel 1 set "IN_BUNDLE=1"
)
if "%IN_BUNDLE%"=="0" (
  echo   layout: skipped ^(not a .ofx.bundle/Contents/^<arch^> path^)
  goto :layout_done
)
set "KNOWN=0"
for %%A in (Win64 Win-arm64ec MacOS Linux-x86-64 Linux-aarch64) do if /i "%ARCH%"=="%%A" set "KNOWN=1"
if "%KNOWN%"=="0" (
  echo FAIL: the architecture directory "%ARCH%" is not one the spec names
  echo   expected one of: Win64, Win-arm64ec, MacOS, Linux-x86-64, Linux-aarch64
  exit /b 1
)
if /i "%ARCH%"=="MacOS" (
  if not exist "%BUNDLE_ROOT%\Contents\Info.plist" (
    echo FAIL: a MacOS bundle needs Contents\Info.plist
    exit /b 1
  )
) else (
  if exist "%BUNDLE_ROOT%\Contents\Info.plist" (
    echo FAIL: Info.plist is a macOS bundle file, not one for %ARCH%
    exit /b 1
  )
)
for /d /r "%BUNDLE_ROOT%\Contents" %%D in (*) do (
  set "PARENT_NAME=%%~nxD"
  if "!PARENT_NAME:~0,1!"=="@" (
    echo FAIL: "%%~nxD" starts with '@', which the host's scan skips
    exit /b 1
  )
)
echo   layout: %BUNDLE%/Contents/%ARCH% ^(an architecture the spec names, no '@' directory^)
:layout_done

rem ---- the texts a bundled runtime owes --------------------------------------
rem A bundle that carries ONNX Runtime carries its MIT notice obligation with it,
rem and one that carries the CUDA provider owes NVIDIA's terms as well. Checked
rem here rather than in a template's own test because it is a property of the
rem artifact: the rule has to hold for a four-file provider-only bundle assembled
rem by hand, not only for the bundle a build just made. The listing goes to a temp
rem file and the counting is `set /a` over `for /f`, for the TOOL SHADOWING reason
rem above.
set "TMPART=%TEMP%\ofx-artifact-%RANDOM%%RANDOM%.txt"
dir /b /s /a-d "%BUNDLE_ROOT%\Contents" > "%TMPART%" 2>nul
if not exist "%TMPART%" (
  echo FAIL: could not list %BUNDLE_ROOT%\Contents, so the notices were not checked
  exit /b 1
)
set "N_RUNTIME=0"
for /f "delims=" %%L in ('findstr /i /c:"onnxruntime" "%TMPART%"') do set /a N_RUNTIME+=1
set "N_PROVIDER=0"
for /f "delims=" %%L in ('findstr /i /c:"onnxruntime_providers_cuda" "%TMPART%"') do set /a N_PROVIDER+=1
set "N_ORT_TEXT=0"
for /f "delims=" %%L in ('findstr /i /c:"\Resources\ONNXRuntime-" "%TMPART%"') do set /a N_ORT_TEXT+=1
set "N_NV_TEXT=0"
for /f "delims=" %%L in ('findstr /i /c:"\Resources\NVIDIA-" "%TMPART%"') do set /a N_NV_TEXT+=1
rem Weights are a third-party item of their own (packaging-and-install.md
rem section 2): a .onnx or .engine in Contents\Resources carries its licence
rem text beside it, named <stem>-LICENSE* or <stem>.LICENSE*, so
rem model.onnx is covered by model-LICENSE.txt. The notice that travels with
rem Apache-2.0 weights inside an MIT plug-in is the one nobody remembers, and
rem it is a property of the artifact, not of the template that built it.
set "N_MODELS=0"
set "MODEL_UNLICENSED="
for /f "delims=" %%L in ('findstr /i /r /c:"[.][Oo][Nn][Nn][Xx]$" /c:"[.][Ee][Nn][Gg][Ii][Nn][Ee]$" "%TMPART%"') do (
  set /a N_MODELS+=1
  set "RESDIR=%%~dpL"
  set "MODEL=%%~nxL"
  set "STEM=%%~nL"
  set "FOUND=0"
  dir /b /a-d "!RESDIR!!STEM!-LICENSE*" >nul 2>nul
  if not errorlevel 1 set "FOUND=1"
  if "!FOUND!"=="0" (
    dir /b /a-d "!RESDIR!!STEM!.LICENSE*" >nul 2>nul
    if not errorlevel 1 set "FOUND=1"
  )
  if "!FOUND!"=="0" (
    echo FAIL: the bundle ships !MODEL! with no licence text beside it
    echo   expected "!RESDIR!!STEM!-LICENSE.txt" beside the weights: a third-party
    echo   model's notice travels with the model ^(packaging-and-install.md section 2^).
    set "MODEL_UNLICENSED=1"
  )
)
del "%TMPART%" >nul 2>&1
if !N_RUNTIME! gtr 0 if !N_ORT_TEXT! equ 0 (
  echo FAIL: the bundle ships ONNX Runtime but Contents\Resources carries no notice
  echo   The configure copies templates\onnx-inference-ofx\licenses\ONNXRuntime-LICENSE.txt;
  echo   a bundle without it redistributes MIT code with no notice at all
  echo   ^(packaging-and-install.md section 2^).
  exit /b 1
)
if !N_PROVIDER! gtr 0 if !N_NV_TEXT! equ 0 (
  echo FAIL: the bundle ships onnxruntime_providers_cuda but Contents\Resources has no
  echo   NVIDIA licence text. The CUDA Toolkit EULA and the cuDNN SLA belong there;
  echo   the configure copies them when it finds them beside the toolkit
  echo   ^(packaging-and-install.md section 2^).
  exit /b 1
)
if !N_RUNTIME! gtr 0 echo   notices: !N_ORT_TEXT! ONNX Runtime text^(s^), !N_NV_TEXT! NVIDIA
if !N_MODELS! gtr 0 if "!MODEL_UNLICENSED!"=="" echo   models: !N_MODELS! model file^(s^), each with a licence text beside it
if "!MODEL_UNLICENSED!"=="1" exit /b 1

rem ---- resolve dumpbin -------------------------------------------------------
set "DUMPBIN="
for /f "delims=" %%D in ('where dumpbin 2^>nul') do if not defined DUMPBIN set "DUMPBIN=%%~D"
if not defined DUMPBIN if defined VCToolsInstallDir if exist "%VCToolsInstallDir%bin\Hostx64\x64\dumpbin.exe" set "DUMPBIN=%VCToolsInstallDir%bin\Hostx64\x64\dumpbin.exe"
if not defined DUMPBIN (
  set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
  set "VSPATH="
  if exist "!VSWHERE!" (
    rem -property installationPath, not -find: a for /f command that begins AND
    rem ends with a quote loses both before cmd /c runs it, so
    rem   "C:\Program Files (x86)\...\vswhere.exe" ... -find "VC\..."
    rem starts with C:\Program and fails on every default install. The -property
    rem form ends unquoted, which is why build.bat's generator lookup works.
    for /f "usebackq delims=" %%P in (`"!VSWHERE!" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSPATH=%%P"
  )
  if defined VSPATH (
    rem One wildcard per for /d: FindFirstFile accepts them only in the last
    rem path element. Version directories sort lexically, and the last one is
    rem the newest toolset that was actually installed.
    for /d %%M in ("!VSPATH!\VC\Tools\MSVC\*") do (
      if exist "%%~fM\bin\Hostx64\x64\dumpbin.exe" set "DUMPBIN=%%~fM\bin\Hostx64\x64\dumpbin.exe"
    )
  )
)
if not defined DUMPBIN (
  rem Fallback when vswhere is missing or reports no instance: the documented
  rem layout is Program Files\Microsoft Visual Studio\<year>\<edition>\VC\Tools\MSVC.
  rem One wildcard per for /d, because FindFirstFile takes wildcards only in the
  rem last path element.
  for /d %%Y in ("%ProgramFiles%\Microsoft Visual Studio\*") do (
    for /d %%E in ("%%~fY\*") do (
      for /d %%M in ("%%~fE\VC\Tools\MSVC\*") do (
        if exist "%%~fM\bin\Hostx64\x64\dumpbin.exe" set "DUMPBIN=%%~fM\bin\Hostx64\x64\dumpbin.exe"
      )
    )
  )
)
if not defined DUMPBIN (
  if "%STRICT%"=="1" (
    echo check-ofx-artifact: FAILED - dumpbin not found
    echo   looked on PATH, in %%VCToolsInstallDir%%\bin\Hostx64\x64, under vswhere's
    echo   installationPath and in the Program Files layout. Install the MSVC C++
    echo   toolset ^(Desktop development with C++^), or run this from a
    echo   Developer Command Prompt.
    exit /b 3
  )
  echo   artifact: skipped ^(dumpbin not found on PATH, in VCToolsInstallDir or via vswhere^)
  goto :cuda
)
echo   dumpbin: %DUMPBIN%

rem ---- exports ---------------------------------------------------------------
set "TMPEXP=%TEMP%\ofx-exports-%RANDOM%%RANDOM%.txt"
"%DUMPBIN%" /nologo /exports "%OFX%" > "%TMPEXP%" 2>nul
call :exports_check "%TMPEXP%"
set "EXP_STATUS=%ERRORLEVEL%"
del "%TMPEXP%" >nul 2>&1
if not "%EXP_STATUS%"=="0" exit /b 1

rem Every library dumpbin lists is a load-time dependency, and each one is
rem checked against the allowlist set at the top: the system C/C++ runtime, the
rem UCRT's api-set stubs and the runtimes this repository bundles. An
rem unexpected name is a dependency nobody planned for - what the check exists
rem to catch - so it fails at the name instead of being printed beside it.
set "DEPENDENTS_ACTIVE=%DEPENDENTS_ALLOWED%"
if "%NO_RUNTIME%"=="1" set "DEPENDENTS_ACTIVE=%DEPENDENTS_SYSTEM%"
echo   dependents (allowed: %DEPENDENTS_ACTIVE%):
set "TMPDEP=%TEMP%\ofx-dependents-%RANDOM%%RANDOM%.txt"
"%DUMPBIN%" /nologo /dependents "%OFX%" > "%TMPDEP%" 2>nul
call :dependents_check "%TMPDEP%"
set "DEP_STATUS=%ERRORLEVEL%"
del "%TMPDEP%" >nul 2>&1
if not "%DEP_STATUS%"=="0" (
  echo FAIL: the bundle depends on a library the loader is not expected to find
  echo   bundle a runtime beside the .ofx and resolve it through its own directory
  exit /b 1
)

:cuda
if "%WANT_CUDA%"=="0" exit /b 0

rem ---- resolve cuobjdump ------------------------------------------------------
set "CUOBJDUMP="
for /f "delims=" %%D in ('where cuobjdump 2^>nul') do if not defined CUOBJDUMP set "CUOBJDUMP=%%~D"
if not defined CUOBJDUMP if defined CUDA_PATH if exist "%CUDA_PATH%\bin\cuobjdump.exe" set "CUOBJDUMP=%CUDA_PATH%\bin\cuobjdump.exe"
if not defined CUOBJDUMP if defined CUDA_HOME if exist "%CUDA_HOME%\bin\cuobjdump.exe" set "CUOBJDUMP=%CUDA_HOME%\bin\cuobjdump.exe"
if not defined CUOBJDUMP (
  for /d %%V in ("%ProgramFiles%\NVIDIA GPU Computing Toolkit\CUDA\v*") do (
    if exist "%%~fV\bin\cuobjdump.exe" set "CUOBJDUMP=%%~fV\bin\cuobjdump.exe"
  )
)
if not defined CUOBJDUMP (
  if "%STRICT%"=="1" (
    echo check-ofx-artifact: FAILED - cuobjdump not found
    echo   looked on PATH, under CUDA_PATH/CUDA_HOME and in
    echo   %%ProgramFiles%%\NVIDIA GPU Computing Toolkit\CUDA\v*.
    exit /b 3
  )
  echo   device code: skipped ^(cuobjdump not found on PATH or in a CUDA install^)
  exit /b 0
)
echo   cuobjdump: %CUOBJDUMP%

set "TMPCUB=%TEMP%\ofx-cubins-%RANDOM%%RANDOM%.txt"
"%CUOBJDUMP%" -lelf "%OFX%" > "%TMPCUB%" 2>nul
rem One cubin per output line, shaped "ELF file    N: <name>.cubin".
rem
rem Counting every line was wrong in the other direction: a binary with no
rem device code makes cuobjdump print
rem   cuobjdump info    : File '...' does not contain device code
rem on stdout, which counted as "1 cubin(s)" - so a CPU_ONLY build passed the
rem --cuda check it should have failed (or, once build.bat stops asking for it,
rem printed a device-code line that was not true). Match the .cubin names only.
rem The count itself uses `set /a` rather than find (TOOL SHADOWING above).
set "CUBINS=0"
for /f "tokens=*" %%L in ('findstr /i /c:".cubin" "%TMPCUB%"') do set /a CUBINS+=1
del "%TMPCUB%" >nul 2>&1
if "%CUBINS%"=="0" (
  echo FAIL: --cuda was requested but the image contains no cubin
  exit /b 1
)
echo   device code: %CUBINS% cubin^(s^)
exit /b 0

rem ---- the allowlist, shared by the check and --selftest ---------------------
:dependents_check
rem %1: dumpbin's /dependents output. Every .dll name below the header is
rem matched against %DEPENDENTS_ALLOWED%; an unexpected one is named and fails.
rem Anchored findstr alternatives, not `for %%A in (...)` with wildcards: for
rem does not expand wildcards in its set, so it would compare the literal `*`.
set "BAD_DEP="
for /f "tokens=1 delims= " %%L in ('findstr /i /r /c:"[A-Za-z0-9_-]*\.dll$" "%~1"') do (
  set "DEP=%%L"
  if "%NO_RUNTIME%"=="1" (
    echo !DEP!|findstr /i /r /c:"^KERNEL32\.dll$" /c:"^api-ms-win-core-.*\.dll$" >nul
    if errorlevel 1 (
      echo FAIL: dependency outside Windows system DLLs: !DEP!
      echo   --no-runtime-dlls allows only: %DEPENDENTS_SYSTEM%
      set "BAD_DEP=1"
    ) else (
      echo     !DEP!
    )
  ) else (
    echo !DEP!|findstr /i /r /c:"^KERNEL32\.dll$" /c:"^MSVCP140.*\.dll$" /c:"^VCRUNTIME140.*\.dll$" /c:"^api-ms-win-.*\.dll$" /c:"^ucrtbase\.dll$" /c:"^onnxruntime.*\.dll$" /c:"^cudart64_.*\.dll$" /c:"^nvinfer.*\.dll$" /c:"^cublas.*\.dll$" /c:"^cudnn.*\.dll$" /c:"^cufft.*\.dll$" >nul
    if errorlevel 1 (
      echo FAIL: unexpected dependency at load time: !DEP!
      echo   not one of: %DEPENDENTS_ALLOWED%
      set "BAD_DEP=1"
    ) else (
      echo     !DEP!
    )
  )
)
if defined BAD_DEP exit /b 1
exit /b 0

rem ---- the export set, shared by the check and --selftest --------------------
:exports_check
rem %1: dumpbin's /exports output. Two required names are the contract;
rem OfxSetHost (declared in ofxCore.h:577) is the only optional third, and
rem any other third name is a leaked symbol, not a compliant export. A missing
rem required name or a count other than 2 or 3 is a failure.
rem
rem The RVA is spelled out as eight hex digits instead of `[0-9A-Fa-f]*` on
rem purpose. A loose pattern also matches dumpbin's file-header line
rem     00000000 characteristics
rem ('c' is a hex digit, so the name group starts at the 'c' of
rem "characteristics"), which counted 3 names for a 2-export DLL and failed every
rem correct build. Measured on the CUDA template's bundle.
rem
rem Count the matching rows, one `set /a` per line (see TOOL SHADOWING above).
set "NAMES=0"
for /f "delims=" %%C in ('findstr /r /c:"^ *[0-9][0-9]* *[0-9][0-9]* *[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f] *[A-Za-z_?]" "%~1"') do set /a NAMES+=1
if not "%NAMES%"=="2" if not "%NAMES%"=="3" (
  echo FAIL: dumpbin reports %NAMES% exported names, expected 2 or 3
  findstr /r /c:"^ *[0-9][0-9]* *[0-9][0-9]* *[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f] *[A-Za-z_?]" "%~1"
  exit /b 1
)
set "HAS_COUNT=0"
set "HAS_PLUGIN=0"
set "HAS_SETHOST=0"
rem Extract the fourth space-separated token from each export row and compare
rem the whole name: a substring match accepted OfxGetPluginExtra as OfxGetPlugin.
for /f "tokens=4" %%N in ('findstr /r /c:"^ *[0-9][0-9]* *[0-9][0-9]* *[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f] *[A-Za-z_?]" "%~1"') do (
  if /i "%%N"=="OfxGetNumberOfPlugins" set "HAS_COUNT=1"
  if /i "%%N"=="OfxGetPlugin" set "HAS_PLUGIN=1"
  if /i "%%N"=="OfxSetHost" set "HAS_SETHOST=1"
)
if "%HAS_COUNT%"=="0" (
  echo FAIL: OfxGetNumberOfPlugins is not exported
  exit /b 1
)
if "%HAS_PLUGIN%"=="0" (
  echo FAIL: OfxGetPlugin is not exported
  exit /b 1
)
if "%NAMES%"=="3" if "%HAS_SETHOST%"=="0" (
  echo FAIL: the third export is not OfxSetHost, the only optional name accepted
  exit /b 1
)
if "%NAMES%"=="3" (
  echo   exports: 3 ^(OfxGetNumberOfPlugins, OfxGetPlugin, OfxSetHost^)
) else (
  echo   exports: 2 ^(OfxGetNumberOfPlugins, OfxGetPlugin^)
)
exit /b 0

:selftest_mode
set "ST=0"
set "TMPST=%TEMP%\ofx-dep-selftest-%RANDOM%%RANDOM%.txt"
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo.
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     MSVCP140.dll
>> "%TMPST%" echo     api-ms-win-crt-runtime-l1-1-0.dll
>> "%TMPST%" echo     onnxruntime.dll
call :dependents_check "%TMPST%" >nul 2>&1
if errorlevel 1 (
  echo selftest: FAIL - the allowlisted set was rejected
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     libweird.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - an unexpected dependency was accepted
  set "ST=1"
)
rem --no-runtime-dlls: system DLLs pass, the C++ runtime and a shipped runtime fail.
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     api-ms-win-core-libraryloader-l1-1-0.dll
set "NO_RUNTIME=1"
call :dependents_check "%TMPST%" >nul 2>&1
if errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls rejected Windows system DLLs
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     MSVCP140.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls accepted the C++ runtime DLL
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     api-ms-win-crt-runtime-l1-1-0.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls accepted a C runtime api-set DLL
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     VCRUNTIME140.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls accepted VCRUNTIME140.dll
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     ucrtbase.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls accepted ucrtbase.dll
  set "ST=1"
)
> "%TMPST%" echo Image has the following dependencies:
>> "%TMPST%" echo     KERNEL32.dll
>> "%TMPST%" echo     onnxruntime.dll
call :dependents_check "%TMPST%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - --no-runtime-dlls accepted a third-party runtime DLL
  set "ST=1"
)
set "NO_RUNTIME=0"
del "%TMPST%" >nul 2>&1

rem ---- export shapes, the same rule the check uses ----------------------------
set "TMPEXP2=%TEMP%\ofx-exp-selftest-%RANDOM%%RANDOM%.txt"
> "%TMPEXP2%" echo Export Table
>> "%TMPEXP2%" echo.
>> "%TMPEXP2%" echo     ordinal hint RVA      name
>> "%TMPEXP2%" echo           1    0 00001000 OfxGetNumberOfPlugins
>> "%TMPEXP2%" echo           2    1 00001010 OfxGetPlugin
call :exports_check "%TMPEXP2%" >nul 2>&1
if errorlevel 1 (
  echo selftest: FAIL - a two-export set was rejected
  set "ST=1"
)
>> "%TMPEXP2%" echo           3    2 00001020 OfxSetHost
call :exports_check "%TMPEXP2%" >nul 2>&1
if errorlevel 1 (
  echo selftest: FAIL - the optional OfxSetHost export was rejected
  set "ST=1"
)
> "%TMPEXP2%" echo Export Table
>> "%TMPEXP2%" echo.
>> "%TMPEXP2%" echo     ordinal hint RVA      name
>> "%TMPEXP2%" echo           1    0 00001000 OfxGetNumberOfPlugins
>> "%TMPEXP2%" echo           2    1 00001010 OfxGetPlugin
>> "%TMPEXP2%" echo           3    2 00001020 LeakedSymbol
call :exports_check "%TMPEXP2%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - a leaked third export was accepted
  set "ST=1"
)
> "%TMPEXP2%" echo Export Table
>> "%TMPEXP2%" echo.
>> "%TMPEXP2%" echo     ordinal hint RVA      name
>> "%TMPEXP2%" echo           1    0 00001000 OfxGetNumberOfPlugins
>> "%TMPEXP2%" echo           2    1 00001010 OfxSetHost
call :exports_check "%TMPEXP2%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - a set without OfxGetPlugin was accepted
  set "ST=1"
)
> "%TMPEXP2%" echo Export Table
>> "%TMPEXP2%" echo.
>> "%TMPEXP2%" echo     ordinal hint RVA      name
>> "%TMPEXP2%" echo           1    0 00001000 OfxGetNumberOfPlugins
>> "%TMPEXP2%" echo           2    1 00001010 OfxGetPluginExtra
call :exports_check "%TMPEXP2%" >nul 2>&1
if not errorlevel 1 (
  echo selftest: FAIL - a substring export name was accepted as OfxGetPlugin
  set "ST=1"
)
del "%TMPEXP2%" >nul 2>&1
if "%ST%"=="0" echo selftest: pass ^(two exports and the optional OfxSetHost accepted, a missing entry point, a substring name and a leaked third refused, an unexpected dependency refused, --no-runtime-dlls accepts system DLLs and refuses runtime DLLs^)
exit /b %ST%
