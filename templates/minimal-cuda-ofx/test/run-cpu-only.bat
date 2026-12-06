@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Row 130: prove a CPU-only build where CMake cannot find CUDA.
rem
rem This does not pass -DOFXPLUGIN_ENABLE_CUDA=OFF. It asks for the CUDA path,
rem hides the compiler, and requires the configure to report that no compiler was
rem found and to build the CPU path itself. The cache keeps the ON request, so a
rem later configure retries when a toolkit appears. A .cu file in the build graph,
rem a CUDA import or launcher symbol, or a Device label other than CPU_ONLY all
rem fail the gate.
rem
rem The build directory is dedicated and erased first, so a stale configure cannot
rem make a CPU-only run look clean.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions EnableDelayedExpansion

set "HERE=%~dp0"
set "ROOT=%HERE%.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "HERE=%HERE:~0,-1%"
set "BUILD_DIR=%ROOT%\build-cpu-only-gate"
if defined OFXPLUGIN_BUILD_DIR set "BUILD_DIR=%OFXPLUGIN_BUILD_DIR%"

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
set "VSROOT="
if exist "!VSWHERE!" (
  for /f "usebackq delims=" %%P in (`"!VSWHERE!" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%P"
)
if not defined VSROOT (
  echo error: no Visual Studio C++ toolset found by vswhere
  exit /b 2
)
set "VCVARS=!VSROOT!\VC\Auxiliary\Build\vcvars64.bat"
if not exist "!VCVARS!" (
  echo error: no vcvars64.bat under "!VSROOT!"
  exit /b 2
)
call "!VCVARS!" >nul 2>&1 || (
  echo error: vcvars64.bat failed
  exit /b 2
)
where ninja >nul 2>&1 || (
  echo error: ninja is not on PATH
  exit /b 2
)

echo == [1/5] configure with CUDA unavailable ==
if exist "%BUILD_DIR%" rmdir /s /q "%BUILD_DIR%" || exit /b 1
mkdir "%BUILD_DIR%" || exit /b 1
set "CONFIGURE_LOG=%BUILD_DIR%\configure.log"
set "OFX_ARGS="
if defined OFX_SOURCE_DIR set "OFX_ARGS=-DOFX_SOURCE_DIR=%OFX_SOURCE_DIR%"
if not defined OFX_SOURCE_DIR if exist "%ROOT%\..\..\.ofx-ref\include\ofxCore.h" set "OFX_ARGS=-DOFX_SOURCE_DIR=%ROOT%\..\..\.ofx-ref"

rem CUDA_PATH/CUDA_HOME and the toolkit roots are cleared for this process, and
rem CMAKE_CUDA_COMPILER is explicitly NOTFOUND. CMAKE_CUDA_COMPILER=NOTFOUND is
rem what makes check_language() answer "no compiler" even when a toolkit is
rem installed on the machine that runs this gate.
set "CUDA_PATH="
set "CUDA_HOME="
set "CUDAToolkit_ROOT=%BUILD_DIR%\no-cuda-toolkit"
cmake -S "%ROOT%" -B "%BUILD_DIR%" -G Ninja ^
  -DCMAKE_BUILD_TYPE=Release ^
  -DOFXPLUGIN_ENABLE_CUDA=ON ^
  -DCMAKE_CUDA_COMPILER=NOTFOUND ^
  -DCUDAToolkit_ROOT="%CUDAToolkit_ROOT%" ^
  -DGAIN_DEFAULT=2.0 ^
  !OFX_ARGS! > "%CONFIGURE_LOG%" 2>&1 || goto :error

findstr /c:"OFXPLUGIN_ENABLE_CUDA=ON but no CUDA compiler was found" "%CONFIGURE_LOG%" >nul || (
  echo FAIL: the configure did not report that CUDA was unavailable
  goto :error
)
findstr /c:"CPU-only render path" "%CONFIGURE_LOG%" >nul || (
  echo FAIL: the configure warning did not say it fell back to the CPU path
  goto :error
)
findstr /c:"OFX plugin : MinimalCudaGain (CUDA OFF)" "%CONFIGURE_LOG%" >nul || (
  echo FAIL: the configure did not print the CPU-only plugin choice
  goto :error
)

echo == [2/5] assert no CUDA source, header or define in the build graph ==
findstr /i /c:"Kernel.cu" /c:"cuda_runtime" /c:"cuda_fp16" /c:"OFXPLUGIN_WITH_CUDA" "%BUILD_DIR%\build.ninja" >nul
if not errorlevel 1 (
  echo FAIL: the build graph still names CUDA source, header or define
  goto :error
)
echo   no Kernel.cu, cuda_runtime.h, cuda_fp16.h or OFXPLUGIN_WITH_CUDA

echo == [3/5] build ==
set "BUILD_LOG=%BUILD_DIR%\build.log"
cmake --build "%BUILD_DIR%" --parallel > "%BUILD_LOG%" 2>&1 || goto :error

set "OFX=%BUILD_DIR%\bundle\MinimalCudaGain.ofx.bundle\Contents\Win64\MinimalCudaGain.ofx"
if not exist "%OFX%" (
  echo FAIL: no .ofx at %OFX%
  goto :error
)

echo == [4/5] assert no CUDA import, symbol or advertisement ==
set "DUMPBIN="
for /f "delims=" %%D in ('where dumpbin 2^>nul') do if not defined DUMPBIN set "DUMPBIN=%%~D"
if not defined DUMPBIN if defined VCToolsInstallDir if exist "%VCToolsInstallDir%bin\Hostx64\x64\dumpbin.exe" set "DUMPBIN=%VCToolsInstallDir%bin\Hostx64\x64\dumpbin.exe"
if not defined DUMPBIN (
  echo FAIL: dumpbin not found, so the artifact was not inspected
  goto :error
)

set "DEP_LOG=%BUILD_DIR%\dependents.log"
"%DUMPBIN%" /nologo /dependents "%OFX%" > "%DEP_LOG%" 2>&1 || goto :error
findstr /i /r /c:"cudart" /c:"nvcuda" /c:"cuda[0-9_-]*\.dll" "%DEP_LOG%" >nul
if not errorlevel 1 (
  echo FAIL: the CPU-only artifact imports a CUDA runtime
  findstr /i /c:"cuda" "%DEP_LOG%"
  goto :error
)
echo   dependents: no cudart, nvcuda or cuda*.dll

set "SYMBOL_LOG=%BUILD_DIR%\symbols.log"
"%DUMPBIN%" /nologo /symbols "%OFX%" > "%SYMBOL_LOG%" 2>&1 || goto :error
findstr /i /c:"LaunchGain" "%SYMBOL_LOG%" >nul
if not errorlevel 1 (
  echo FAIL: the CPU-only artifact carries a CUDA launcher symbol
  goto :error
)
echo   symbols: no LaunchGain launcher

set "CHECKER=%ROOT%\..\..\testkit\check-ofx-artifact.bat"
if not exist "%CHECKER%" (
  echo FAIL: no artifact checker at %CHECKER%
  goto :error
)
set "CHECK_LOG=%BUILD_DIR%\artifact.log"
rem --strict but no --cuda: exports and dependencies are required, device code
rem is not, because this build must not have any.
call "%CHECKER%" "%OFX%" --strict > "%CHECK_LOG%" 2>&1 || goto :error

echo == [5/5] render one CPU frame and assert the Device label ==
set "OFX_INC="
for /f "usebackq tokens=1,* delims==" %%A in (`findstr /B /C:"OFX_SOURCE_DIR:PATH=" "%BUILD_DIR%\CMakeCache.txt"`) do set "OFX_INC=%%B"
if not defined OFX_INC (
  echo FAIL: no OFX_SOURCE_DIR in CMakeCache.txt
  goto :error
)
set "CONTRACT=%BUILD_DIR%\contract_test.exe"
set "CONTRACT_BUILD_LOG=%BUILD_DIR%\contract-build.log"
if exist "%CONTRACT%" del "%CONTRACT%"
call "%ROOT%\..\..\testkit\build-contract-test.bat" "%CONTRACT%" "%OFX_INC%" > "%CONTRACT_BUILD_LOG%" 2>&1 || goto :error

set "CONTRACT_LOG=%BUILD_DIR%\contract.log"
"%CONTRACT%" "%OFX%" ^
  --host-profile resolve ^
  --id com.ofxplugindeveloper.minimalcudagain ^
  --param gain:double --param gainAlpha:double ^
  --clip Source --clip Output ^
  --set gain=2.0 ^
  --label-param device ^
  --label-contains "device=CPU_ONLY" > "%CONTRACT_LOG%" 2>&1 || goto :error

findstr /c:"CPU_ONLY - the host did not set kOfxImageEffectPropCudaEnabled" "%CONTRACT_LOG%" >nul || (
  echo FAIL: the rendered frame did not carry the CPU_ONLY Device label
  goto :error
)
findstr /c:"kOfxImageEffectActionRender" "%CONTRACT_LOG%" >nul || (
  echo FAIL: the contract run did not render
  goto :error
)

echo.
echo OK: CMAKE_CUDA_COMPILER was NOTFOUND, the configure printed CUDA OFF, the
echo     artifact has no CUDA import or launcher, and one CPU frame rendered as
echo     CPU_ONLY.
exit /b 0

:error
echo.
echo FAILED (see the log beside the failing step)
echo   configure: %BUILD_DIR%\configure.log
echo   build:     %BUILD_DIR%\build.log
echo   contract:  %BUILD_DIR%\contract.log
exit /b 1
