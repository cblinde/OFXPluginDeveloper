@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Windows counterpart of test/run-tests.sh for the transform template.
rem
rem   test\run-tests.bat                 build, artifact, contract, install
rem   test\run-tests.bat Release nobuild reuse build\ instead of calling build.bat
rem
rem   [1/8] build     build.bat, then the artifact check it already runs
rem   [2/8] artifact  testkit\check-ofx-artifact.bat --strict
rem   [3/8] contract  identity at the default (0, 0) offset, three host profiles
rem   [4/8] contract  a host that refuses the CPU capability write still loads
rem   [5/8] golden    offset (+9, -5): interior moves, borders clamp
rem   [6/8] golden    offset (+80, -60) with negative pitch: every pixel clamps
rem   [7/8] control   the unshifted golden must NOT match a shifted render
rem   [8/8] install   cmake --install, then load and render the installed copy
rem
rem All scratch files go under <repo>\.validation\template-transform.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions EnableDelayedExpansion

set "HERE=%~dp0"
set "TPL=%HERE%.."
for %%I in ("%TPL%") do set "TPL=%%~fI"
for %%I in ("%TPL%\..\..") do set "ROOT=%%~fI"
set "HERE=%HERE:~0,-1%"

set "CONFIG=Release"
if not "%~1"=="" set "CONFIG=%~1"
set "NOBUILD=0"
if /I "%~2"=="nobuild" set "NOBUILD=1"

if defined OFXPLUGIN_BUILD_DIR (set "BUILD_DIR=%OFXPLUGIN_BUILD_DIR%") else (set "BUILD_DIR=%TPL%\build")
set "OFX_FILE=%BUILD_DIR%\bundle\PanTransform.ofx.bundle\Contents\Win64\PanTransform.ofx"
set "SCRATCH=%ROOT%\.validation\template-transform"
if exist "%SCRATCH%" rmdir /s /q "%SCRATCH%" 2>nul
mkdir "%SCRATCH%"

echo == [0/8] fixture regeneration check ==
python "%TPL%\test\make_fixture.py" --check || goto :error

rem ---- [1] build -----------------------------------------------------------
if "%NOBUILD%"=="0" (
  echo == [1/8] build ^(%CONFIG%^) ==
  call "%TPL%\build.bat" %CONFIG% || goto :error
) else (
  echo == [1/8] build skipped ^(nobuild^)
)
if not exist "%OFX_FILE%" (
  echo error: no .ofx at %OFX_FILE%
  echo        run ".\build.bat %CONFIG%" first, or drop the nobuild argument.
  exit /b 1
)

rem ---- [2] artifact --------------------------------------------------------
echo.
echo == [2/8] artifact (exports, dependents) ==
call "%ROOT%\testkit\check-ofx-artifact.bat" "%OFX_FILE%" --strict || goto :error

rem ---- [3] host contract: identity -----------------------------------------
echo.
echo == [3/8] host contract: identity at offset 0,0 ==
set "OFX_INC=%OFX_SOURCE_DIR%"
if not defined OFX_INC if exist "%BUILD_DIR%\CMakeCache.txt" (
  for /f "usebackq tokens=1,* delims==" %%A in (`findstr /B /C:"OFX_SOURCE_DIR:PATH=" "%BUILD_DIR%\CMakeCache.txt"`) do set "OFX_INC=%%B"
)
if not defined OFX_INC if exist "%ROOT%\.ofx-ref\include\ofxCore.h" set "OFX_INC=%ROOT%\.ofx-ref"
if not defined OFX_INC (
  for /d %%D in ("%BUILD_DIR%\_deps\openfx-src") do set "OFX_INC=%%~fD"
)
if not exist "%OFX_INC%\include\ofxCore.h" (
  echo error: no openfx include directory; set OFX_SOURCE_DIR
  exit /b 2
)
set "HARNESS=%BUILD_DIR%\contract_test.exe"
call "%ROOT%\testkit\build-contract-test.bat" "%HARNESS%" "%OFX_INC%" || goto :error

set "BASE=--id com.ofxplugindeveloper.pantransform --version 1.0 --param offsetX:int --param offsetY:int --clip Source --clip Output --spatial-aware --identity --byte-dst-rejected --src-bounds-inset 2 --dst-bounds-inset 2 --negative-pitch --concurrency-threads 0"
for %%P in (nuke resolve natron) do (
  echo   host profile: %%P
  "%HARNESS%" "%OFX_FILE%" --host-profile %%P %BASE% || goto :error
)

rem ---- [4] strict host: capability write refused ----------------------------
echo.
echo == [4/8] host refuses CPURenderSupported: the guard keeps it loading ==
"%HARNESS%" "%OFX_FILE%" --host-profile resolve --reject-property kOfxImageEffectPropCPURenderSupported %BASE% || goto :error

rem ---- [5] golden: offset (+9, -5) -----------------------------------------
echo.
echo == [5/8] golden: offset +9,-5 ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.pantransform --version 1.0 --param offsetX:int --param offsetY:int --clip Source --clip Output --spatial-aware --src "%TPL%\test\transform-source.bin" --golden "%TPL%\test\golden-shift.bin" --size 64x48 --set offsetX=9 --set offsetY=-5 --set-status-only --not-identity-after-set --concurrency-threads 0 || goto :error

rem ---- [6] golden: every pixel clamps, negative pitch -----------------------
echo.
echo == [6/8] golden: offset +80,-60, negative pitch ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.pantransform --version 1.0 --param offsetX:int --param offsetY:int --clip Source --clip Output --spatial-aware --negative-pitch --src "%TPL%\test\transform-source.bin" --golden "%TPL%\test\golden-clamped.bin" --size 64x48 --set offsetX=80 --set offsetY=-60 --set-status-only --not-identity-after-set --concurrency-threads 0 || goto :error

rem ---- [7] control: unshifted golden must fail for a shifted render --------
echo.
echo == [7/8] control: unshifted golden must NOT match offset +9,-5 ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.pantransform --version 1.0 --param offsetX:int --param offsetY:int --clip Source --clip Output --spatial-aware --src "%TPL%\test\transform-source.bin" --golden "%TPL%\test\golden-identity.bin" --size 64x48 --set offsetX=9 --set offsetY=-5 --set-status-only --not-identity-after-set --concurrency-threads 0 > "%SCRATCH%\control.log" 2>&1
if not errorlevel 1 (
  echo FAIL: the unshifted golden matched a shifted render, so the comparison cannot see geometry
  goto :error
)
%SystemRoot%\System32\findstr.exe /C:"render matches the golden" "%SCRATCH%\control.log" >nul || (
  echo FAIL: the control failed for another reason; see %SCRATCH%\control.log
  goto :error
)
%SystemRoot%\System32\findstr.exe /C:"FAIL render matches" "%SCRATCH%\control.log"

rem ---- [8] install ---------------------------------------------------------
echo.
echo == [8/8] install and load the installed copy ==
set "PREFIX=%SCRATCH%\install"
cmake --install "%BUILD_DIR%" --prefix "%PREFIX%" --config %CONFIG% > "%SCRATCH%\install.log" 2>&1
if errorlevel 1 (
  type "%SCRATCH%\install.log"
  goto :error
)
set "INSTALLED="
for /r "%PREFIX%\OFX\Plugins" %%F in (*.ofx) do if not defined INSTALLED set "INSTALLED=%%F"
if not defined INSTALLED (
  echo   FAIL: cmake --install wrote no .ofx under "%PREFIX%\OFX\Plugins"
  goto :error
)
echo   %INSTALLED%
"%HARNESS%" "%INSTALLED%" --host-profile resolve %BASE% || goto :error

echo.
echo all Windows checks passed: transform identity, shift and clamped goldens match, the
echo unshifted control failed as required, and the installed copy loads
exit /b 0

:error
echo.
echo FAILED (see the step above)
exit /b 1
