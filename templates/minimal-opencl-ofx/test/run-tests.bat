@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Windows counterpart of test/run-tests.sh for the OpenCL template.
rem
rem   .\run-tests.bat
rem
rem What it does, in the same order the POSIX script does:
rem   1. build the plug-in (which already verifies the artifact with dumpbin);
rem   2. run the path decision - the gates between the host's queue and the CPU
rem      loop - with no device, no loader and no SDK: build\self-test\
rem      opencl_path_test.exe;
rem   3. compile the shared contract harness and run it over the CPU path, three
rem      host profiles, plus one run with OFXPLUGIN_OPENCL_MODE=cpu that asserts
rem      the Device label names the override;
rem   4. compile test/opencl_suite.cpp against the shared fake host and run it with
rem      a real OpenCL context, queue, cl_mem buffers and image2d images handed over
rem      by the host, using whatever OpenCL.dll the driver installed.
rem
rem What it cannot do on Windows: valgrind. The POSIX script runs both binaries
rem under memcheck; there is no equivalent here, so the stage is named as skipped
rem rather than quietly dropped.
rem
rem Environment:
rem   SUITE_THREADS  4 (default) | random - concurrent render threads
rem
rem Exit status: 0 both paths passed, 1 a check failed (a missing toolchain is
rem one), 77 no OpenCL device on this machine, so the suite did not run - 77 is
rem not a pass and the log says so.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions EnableDelayedExpansion
set "HERE=%~dp0"
set "TPL=%HERE%.."
set "ROOT=%TPL%\..\.."
if defined OFXPLUGIN_BUILD_DIR (set "BUILD=%OFXPLUGIN_BUILD_DIR%") else (set "BUILD=%TPL%\build")
set "FAILED=0"

echo [1/8] building the OpenCL plug-in (and verifying the artifact)
call "%TPL%\build.bat" || exit /b 1

set "OFX_FILE="
for /r "%BUILD%\bundle" %%F in (*.ofx) do if not defined OFX_FILE set "OFX_FILE=%%F"
if not defined OFX_FILE (
  echo error: no .ofx under %BUILD%\bundle
  exit /b 1
)

rem ---- where the headers came from: the cache the build just wrote ----------
set "OFX_DIR="
if exist "%BUILD%\CMakeCache.txt" (
  for /f "usebackq tokens=1,* delims==" %%A in (`findstr /B /C:"OFX_SOURCE_DIR:PATH" "%BUILD%\CMakeCache.txt"`) do set "OFX_DIR=%%B"
)
if not defined OFX_DIR set "OFX_DIR=%ROOT%\.ofx-ref"
if not exist "!OFX_DIR!\include\ofxCore.h" if exist "!OFX_DIR!\ofxCore.h" set "OFX_DIR=!OFX_DIR!\include"
if not exist "!OFX_DIR!\include\ofxCore.h" if not exist "!OFX_DIR!\ofxCore.h" (
  echo error: no openfx headers at "%OFX_DIR%" and no OFX_SOURCE_DIR to point at
  exit /b 1
)

set "HARNESS=%BUILD%\contract_test.exe"
set "SUITE=%BUILD%\opencl_suite.exe"

echo.
echo [3/8] compiling the shared contract harness
call "%ROOT%\testkit\build-contract-test.bat" "%HARNESS%" "%OFX_DIR%" || exit /b 1

rem ---- MSVC environment, needed for the suite's own compile ------------------
set "VCVARS="
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if exist "%VSWHERE%" (
  for /f "usebackq tokens=*" %%I in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSINSTALL=%%I"
)
if defined VSINSTALL if exist "%VSINSTALL%\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%VSINSTALL%\VC\Auxiliary\Build\vcvars64.bat"
for /d %%D in ("%ProgramFiles(x86)%\Microsoft Visual Studio\18\BuildTools" "%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools" "%ProgramFiles%\Microsoft Visual Studio\2022\Community" "%ProgramFiles%\Microsoft Visual Studio\2022\Professional" "%ProgramFiles%\Microsoft Visual Studio\2022\Enterprise" "%ProgramFiles(x86)%\Microsoft Visual Studio\2019\Community" "%ProgramFiles(x86)%\Microsoft Visual Studio\2019\BuildTools") do (
  if exist "%%~D\VC\Auxiliary\Build\vcvars64.bat" if not defined VCVARS set "VCVARS=%%~D\VC\Auxiliary\Build\vcvars64.bat"
)
if not defined VCVARS (
  echo error: no vcvars64.bat found; run from a Developer Command Prompt
  rem A missing toolchain is a failure of this run, not a machine without a
  rem device: 77 is reserved for that one, so it cannot be read as a green run.
  exit /b 1
)
call "%VCVARS%" >nul || exit /b 1

echo.
echo.
echo [2/8] the path decision (six gates, no device needed)
rem PathDecision.h decides between the host's queue and the CPU loop, and this is
rem the only caller that needs no device: the binary links the header, not the
rem plug-in, so it runs on a machine with no driver, no loader and no SDK. Without
rem it the CPU path is only ever taken by accident - on this machine it is the
rem forced-CPU run below, on a machine without a device it is the only path - and
rem the gates themselves would be reviewed, not executed.
if not exist "%BUILD%\self-test\opencl_path_test.exe" (
  echo error: %BUILD%\self-test\opencl_path_test.exe was not built
  exit /b 1
)
"%BUILD%\self-test\opencl_path_test.exe"
if errorlevel 1 (
  echo error: the path decision failed
  exit /b 1
)

echo.
echo [4/8] the host protocol, on the CPU path (3 profiles)
rem SUITE_THREADS=random picks a different concurrent-render count per run, the
rem way FATE's threads=randomN does: not for determinism, but so that a race has
rem to show up in some run instead of in the one configuration someone hard-coded.
set "THREADS=4"
if defined SUITE_THREADS set "THREADS=%SUITE_THREADS%"
if /i "!THREADS!"=="random" (
  set /a THREADS=!RANDOM! %% 4 + 1
  echo   SUITE_THREADS=random: !THREADS! concurrent render threads this run
)
rem The same protocol every other template certifies, with the host never
rem offering a device: kOfxImageEffectPropOpenCLEnabled stays 0, which is the CPU
rem path this plug-in keeps for hosts that have no OpenCL at all.
for %%P in (nuke resolve natron) do (
  echo   host profile: %%P
  "%HARNESS%" "%OFX_FILE%" --host-profile %%P ^
    --id com.ofxplugindeveloper.openclgain --version 1.0 ^
    --param gain:double --clip Source --clip Output ^
    --byte-dst-rejected --src-bounds-inset 2 --dst-bounds-inset 2 ^
    --negative-pitch --concurrency-param gain --concurrency-threads !THREADS!
  if errorlevel 1 set "FAILED=1"
)
if "!FAILED!"=="1" (
  echo error: the contract harness failed
  exit /b 1
)

rem The one thing a machine with a device cannot otherwise reach: the override
rem makes PathDecision.h's first gate answer CPU, the plug-in writes that decision
rem into the Device parameter after a real render, and --label-contains fails the
rem run if the label does not carry it. Without the switch this assertion could
rem only be made on a machine whose host offers no OpenCL.
echo   host profile: resolve, OFXPLUGIN_OPENCL_MODE=cpu (forced CPU path)
set "OFXPLUGIN_OPENCL_MODE=cpu"
"%HARNESS%" "%OFX_FILE%" --host-profile resolve ^
  --id com.ofxplugindeveloper.openclgain --version 1.0 ^
  --param gain:double --clip Source --clip Output ^
  --label-param device ^
  --label-contains "device=CPU - OFXPLUGIN_OPENCL_MODE=cpu was set"
set "FORCED_STATUS=%ERRORLEVEL%"
set "OFXPLUGIN_OPENCL_MODE="
if not "%FORCED_STATUS%"=="0" (
  echo error: the forced-CPU run did not report the override in the Device label
  exit /b 1
)

echo.
echo [5/8] compiling the suite against the shared fake host
rem /D_CRT_SECURE_NO_WARNINGS: the shared fake host parses with sscanf, which MSVC
rem flags as C4996. The suite and the harness are the same binary shape the other
rem templates build, so the flag travels with them.
set "SUITE_OBJ=%BUILD%\suite-obj"
if not exist "%SUITE_OBJ%" mkdir "%SUITE_OBJ%" || exit /b 1
pushd "%SUITE_OBJ%"
cl /nologo /std:c++17 /O2 /EHsc /W3 /D_CRT_SECURE_NO_WARNINGS ^
  /I "%ROOT%\testkit" /I "%TPL%\src" /I "!OFX_DIR!\include" /I "!OFX_DIR!" ^
  "%HERE%opencl_suite.cpp" "%TPL%\src\GainKernelGenerator.cpp" ^
  "%ROOT%\testkit\fake_host.cpp" ^
  /Fe:"%SUITE%" /link /SUBSYSTEM:CONSOLE
set "CL_STATUS=%ERRORLEVEL%"
popd
rmdir /s /q "%SUITE_OBJ%" >nul 2>&1
if not "%CL_STATUS%"=="0" (
  echo error: the OpenCL suite failed to compile
  exit /b 1
)

echo.
echo [6/8] running the OpenCL suite against %OFX_FILE%
echo   loader : %OPENCL_LOADER_LIB% (default OpenCL.dll from the driver)
rem The parity frames for [7/8]: the suite writes the CPU maths and the device
rem frame, and the directory is the runner's to make - the suite only opens the
rem files it is told to write.
if not exist "%BUILD%\parity" mkdir "%BUILD%\parity" || exit /b 1
"%SUITE%" "%OFX_FILE%" --parity-out "%BUILD%\parity"
set "SUITE_STATUS=%ERRORLEVEL%"
if "%SUITE_STATUS%"=="77" (
  echo no OpenCL device on this machine: the suite did not run ^(not a pass, 77^)
)
if not "%SUITE_STATUS%"=="0" if not "%SUITE_STATUS%"=="77" (
  echo error: the OpenCL suite failed with exit %SUITE_STATUS%
  exit /b 1
)

echo.
echo [7/8] CPU vs device parity (tolerance opencl-float)
rem references/testing-layers.md §6: the two frames the suite just wrote, compared by
rem tools\check-parity.py against the bound declared in tests\resolve\parity.py.
rem A machine with no interpreter says so instead of skipping silently; a
rem machine with one is held to the bound, because that is the check.
if not "%SUITE_STATUS%"=="0" (
  echo   skipped: the suite did not run, so there are no two frames to compare
  goto :valgrind
)
set "PARITY_PY="
if exist "%ROOT%\.venv\Scripts\python.exe" set "PARITY_PY=%ROOT%\.venv\Scripts\python.exe"
if not defined PARITY_PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PARITY_PY set "PARITY_PY=%%P"
if not defined PARITY_PY (
  echo   NOT RUN: no Python interpreter, so tools\check-parity.py did not run
  goto :valgrind
)
"%PARITY_PY%" "%ROOT%\tools\check-parity.py" ^
  --cpu "%BUILD%\parity\opencl-cpu.frame" ^
  --device "%BUILD%\parity\opencl-device.frame" ^
  --tolerance opencl-float ^
  --json "%BUILD%\parity\opencl-parity.json"
if errorlevel 1 (
  echo error: the CPU and device frames are outside the opencl-float tolerance
  exit /b 1
)

:valgrind
echo.
echo [8/8] valgrind memcheck
echo   skipped: no valgrind on Windows. The POSIX script runs both binaries under
echo   memcheck; this run does not, and says so instead of implying it did.

echo.
if "%SUITE_STATUS%"=="0" (
  echo OK: the OpenCL template passed on this machine
) else (
  echo NOT A PASS: built and contract-checked, but no OpenCL device was found
)
exit /b %SUITE_STATUS%
