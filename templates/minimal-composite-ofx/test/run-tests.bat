@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Windows counterpart of test/run-tests.sh for the composite template.
rem
rem   test\run-tests.bat                 build, artifact, contract, install
rem   test\run-tests.bat Release nobuild reuse build\ instead of calling build.bat
rem
rem   [1/8] build     build.bat, then the artifact check it already runs
rem   [2/8] artifact  testkit\check-ofx-artifact.bat --strict
rem   [3/8] contract  identity at the default opacity 0, three host profiles
rem   [4/8] contract  a host that refuses the CPU capability write still loads
rem   [5/8] golden    colour (0.25, 0.5, 0.75), opacity 0.5: half blend
rem   [6/8] golden    colour (0.25, 0.5, 0.75), opacity 1.0: full overlay, negative pitch
rem   [7/8] control   the unblended golden must NOT match a blended render
rem   [8/8] install   cmake --install, then load and render the installed copy
rem
rem All scratch files go under <repo>\.validation\template-composite.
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
set "OFX_FILE=%BUILD_DIR%\bundle\ColourComposite.ofx.bundle\Contents\Win64\ColourComposite.ofx"
set "SCRATCH=%ROOT%\.validation\template-composite"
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
echo == [3/8] host contract: identity at opacity 0 ==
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

set "BASE=--id com.ofxplugindeveloper.colourcomposite --version 1.0 --param red:double --param green:double --param blue:double --param opacity:double --clip Source --clip Output --identity --byte-dst-rejected --src-bounds-inset 2 --dst-bounds-inset 2 --negative-pitch --concurrency-threads 0"
for %%P in (nuke resolve natron) do (
  echo   host profile: %%P
  "%HARNESS%" "%OFX_FILE%" --host-profile %%P %BASE% || goto :error
)

rem ---- [4] strict host: capability write refused ----------------------------
echo.
echo == [4/8] host refuses CPURenderSupported: the guard keeps it loading ==
"%HARNESS%" "%OFX_FILE%" --host-profile resolve --reject-property kOfxImageEffectPropCPURenderSupported %BASE% || goto :error

rem ---- [5] golden: half blend ----------------------------------------------
echo.
echo == [5/8] golden: colour 0.25,0.5,0.75 opacity 0.5 ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.colourcomposite --version 1.0 --param red:double --param green:double --param blue:double --param opacity:double --clip Source --clip Output --src "%TPL%\test\composite-source.bin" --golden "%TPL%\test\golden-blend.bin" --size 64x48 --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=0.5 --set-status-only --not-identity-after-set --concurrency-threads 0 || goto :error

rem ---- [6] golden: full overlay, negative pitch ----------------------------
echo.
echo == [6/8] golden: colour 0.25,0.5,0.75 opacity 1.0, negative pitch ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.colourcomposite --version 1.0 --param red:double --param green:double --param blue:double --param opacity:double --clip Source --clip Output --negative-pitch --src "%TPL%\test\composite-source.bin" --golden "%TPL%\test\golden-full.bin" --size 64x48 --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=1.0 --set-status-only --not-identity-after-set --concurrency-threads 0 || goto :error

rem ---- [7] control: unblended golden must fail for a blended render --------
echo.
echo == [7/8] control: unblended golden must NOT match opacity 0.5 ==
"%HARNESS%" "%OFX_FILE%" --id com.ofxplugindeveloper.colourcomposite --version 1.0 --param red:double --param green:double --param blue:double --param opacity:double --clip Source --clip Output --src "%TPL%\test\composite-source.bin" --golden "%TPL%\test\golden-identity.bin" --size 64x48 --set red=0.25 --set green=0.5 --set blue=0.75 --set opacity=0.5 --set-status-only --not-identity-after-set --concurrency-threads 0 > "%SCRATCH%\control.log" 2>&1
if not errorlevel 1 (
  echo FAIL: the unblended golden matched a blended render, so the comparison cannot see the blend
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
echo all Windows checks passed: composite identity, half blend and full overlay match,
echo the unblended control failed as required, and the installed copy loads
exit /b 0

:error
echo.
echo FAILED (see the step above)
exit /b 1
