@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Windows counterpart of run-tests.sh: build the generator (which inspects the
rem artifact), compile the binary16 conversion test, drive the shared contract
rem harness in the generator context, and compare the frame against the committed
rem golden in both legal image layouts. Two controls must fail: the upside-down
rem golden, and a host that claims its pointer addresses the frame top.
rem
rem   .\run-tests.bat
rem
rem Two things to keep: --context wants OfxImageEffectContextGenerator (the OFX
rem constant's value, not the word "generator"), and the plug-in declares the
rem source clip optional but still declares it - the Support library cannot
rem describe a plug-in that has no source clip at all.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions EnableDelayedExpansion
set "HERE=%~dp0"
set "TPL=%HERE%.."
for %%I in ("%TPL%") do set "TPL=%%~fI"
for %%I in ("%TPL%\..\..") do set "ROOT=%%~fI"
if defined OFXPLUGIN_BUILD_DIR (set "BUILD_DIR=%OFXPLUGIN_BUILD_DIR%") else (set "BUILD_DIR=%TPL%\build")

echo [1/9] building the generator ^(and verifying the artifact^)
call "%TPL%\build.bat" || exit /b 1

set "OFX_FILE="
for /r "%BUILD_DIR%\bundle" %%F in (*.ofx) do if not defined OFX_FILE set "OFX_FILE=%%F"
if not defined OFX_FILE (
  echo FAIL: no .ofx in %BUILD_DIR%\bundle
  exit /b 1
)

set "OFX_INC=%OFX_SOURCE_DIR%"
if not defined OFX_INC if exist "%BUILD_DIR%\CMakeCache.txt" (
  for /f "usebackq tokens=1,* delims==" %%A in (`findstr /B /C:"OFX_SOURCE_DIR:PATH=" "%BUILD_DIR%\CMakeCache.txt"`) do set "OFX_INC=%%B"
)
rem build.sh keeps the headers in <repo>/.ofx-ref; the CMake fetch uses _deps.
if not defined OFX_INC if exist "%ROOT%\.ofx-ref\include\ofxCore.h" (
  set "OFX_INC=%ROOT%\.ofx-ref"
)
if not defined OFX_INC (
  for /d %%D in ("%BUILD_DIR%\_deps\openfx-src") do set "OFX_INC=%%~fD"
)
if not exist "%OFX_INC%\include\ofxCore.h" if not exist "%OFX_INC%\ofxCore.h" (
  echo error: no openfx include directory; set OFX_SOURCE_DIR
  exit /b 2
)
set "HARNESS=%BUILD_DIR%\contract_test.exe"

set "HALF="
for /f "delims=" %%F in ('dir /b /s "%BUILD_DIR%\SolidGradient-half-test.exe" 2^>nul') do set "HALF=%%F"
if not defined HALF (
  echo FAIL: the binary16 conversion test was not built
  exit /b 1
)
echo [2/9] the binary16 conversion against the platform conversion
"%HALF%" || exit /b 1

echo [3/9] compiling the shared contract harness
call "%ROOT%\testkit\build-contract-test.bat" "%HARNESS%" "%OFX_INC%" || exit /b 1

set "GOLDEN=%TPL%\test\golden-gradient.bin"
if not exist "%GOLDEN%" (
  echo FAIL: %GOLDEN% is missing; run test\make_golden.py
  exit /b 1
)

set "ARGS=--id com.ofxplugindeveloper.solidgradient --context OfxImageEffectContextGenerator --clip Source --clip Output --param topColor:rgb --param bottomColor:rgb --param canvasWidth:int --param canvasHeight:int --non-identity --size 64x48 --concurrency-threads 0"

echo [4/9] the frame in the two legal image layouts
call :run "" "bottom-up, positive pitch" || exit /b 1
call :run "--negative-pitch" "bottom-up, negative pitch" || exit /b 1

echo [5/9] the two controls must not match
set "SCRATCH=%TEMP%\solidgradient-flip"
if not exist "%SCRATCH%" mkdir "%SCRATCH%"
python "%TPL%\test\make_golden.py" --flip "%SCRATCH%\golden-flipped.bin" >nul || exit /b 1
"%HARNESS%" "%OFX_FILE%" %ARGS% --golden "%SCRATCH%\golden-flipped.bin" > "%SCRATCH%\flipped.log" 2>&1
if not errorlevel 1 (
  echo FAIL: the upside-down golden matched, so the comparison cannot see a flip
  exit /b 1
)
%SystemRoot%\System32\findstr.exe /C:"render matches the golden" "%SCRATCH%\flipped.log" >nul || (
  echo FAIL: the control failed for another reason; see %SCRATCH%\flipped.log
  exit /b 1
)
%SystemRoot%\System32\findstr.exe /C:"FAIL render matches" "%SCRATCH%\flipped.log"
rem The second control: the host says its pointer addresses the frame's top while
rem bounds still says y1, so a plug-in that trusts the pointer draws mirrored.
"%HARNESS%" "%OFX_FILE%" %ARGS% --image-origin top --golden "%GOLDEN%" > "%SCRATCH%\top-origin.log" 2>&1
if not errorlevel 1 (
  echo FAIL: the top-origin host matched, so the render is not row-mapped at all
  exit /b 1
)
%SystemRoot%\System32\findstr.exe /C:"render matches the golden" "%SCRATCH%\top-origin.log" >nul || (
  echo FAIL: the top-origin control failed for another reason; see %SCRATCH%\top-origin.log
  exit /b 1
)
%SystemRoot%\System32\findstr.exe /C:"FAIL render matches" "%SCRATCH%\top-origin.log"
echo.
echo [6/9] the mask clip: an in-bounds Alpha mask, one channel a pixel
"%HARNESS%" "%OFX_FILE%" %ARGS% --clip Mask --mask alpha || exit /b 1
echo [7/9] the mask clip: bounds inset, so the window has pixels no mask covers
"%HARNESS%" "%OFX_FILE%" %ARGS% --clip Mask --mask alpha --mask-inset 6 || exit /b 1
echo [8/9] the mask clip: RGBA, where the mask is the alpha channel and not the first
"%HARNESS%" "%OFX_FILE%" %ARGS% --clip Mask --mask rgba || exit /b 1
echo.
echo [9/9] the mask clip: an unsupported RGB mask is refused and nothing is composed
"%HARNESS%" "%OFX_FILE%" %ARGS% --clip Mask --mask rgb || exit /b 1
echo.
echo OK: generator frame matches the golden in both layouts, both controls are refused,
 echo     the documented binary16 conversion matches the platform conversion, and the mask
 echo     clip's bounds, components and pitch are composed, and an unsupported mask is refused,
 echo     as references/generators.md section 2 says
exit /b 0

:run
echo   layout: %~2
"%HARNESS%" "%OFX_FILE%" %ARGS% %~1 --golden "%GOLDEN%" || exit /b 1
exit /b 0
