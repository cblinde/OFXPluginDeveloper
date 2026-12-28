@echo off
rem SPDX-License-Identifier: BSD-3-Clause
rem ---------------------------------------------------------------------------
rem Windows counterpart of build-contract-test.sh: compiles the shared contract
rem harness (fake_host.cpp, contract_cli.cpp, contract_metrics.cpp and
rem contract_main.cpp) into one binary with MSVC.
rem
rem   build-contract-test.bat <out-binary> <ofx-include-dir> [main-source] [cuda]
rem
rem [main-source] defaults to contract_main.cpp; pass bench_main.cpp to build the
rem frame benchmark, which links the same fake host and times one render per frame.
rem
rem [cuda] adds the CUDA runtime API to the harness, so it can hand a plug-in
rem device pointers (references/cuda-streams-and-memory.md §2). Only the CUDA template's runner asks for it:
rem every other template would link a library this machine may not have, for a
rem path none of them uses.
rem
rem <ofx-include-dir> is the directory that contains ofxCore.h, i.e. the
rem "include" subdirectory of an openfx checkout (the templates pass the value
rem they read from build\CMakeCache.txt).
rem
rem The harness itself is identical to the one the Linux scripts build; only the
rem loader differs (LoadLibraryExW vs dlopen), which is why it belongs in that
rem translation unit rather than in a second copy of the checks.
rem ---------------------------------------------------------------------------
setlocal EnableDelayedExpansion
set "HERE=%~dp0"
set "OUT=%~1"
set "INC=%~2"
set "MAIN=%~3"
set "WANT_CUDA=%~4"
if "%MAIN%"=="" set "MAIN=contract_main.cpp"

if "%OUT%"=="" (
  echo usage: build-contract-test.bat ^<out-binary^> ^<ofx-include-dir^>
  exit /b 2
)
if "%INC%"=="" (
  echo error: pass the openfx checkout directory that contains ofxCore.h
  exit /b 2
)
rem Accept either the checkout root or its include directory.
if not exist "%INC%\ofxCore.h" if exist "%INC%\include\ofxCore.h" set "INC=%INC%\include"
if not exist "%INC%\ofxCore.h" (
  echo error: "%INC%\ofxCore.h" not found
  exit /b 2
)

rem ---- MSVC environment ------------------------------------------------------
rem vswhere finds any edition or version that actually has the C++ toolset;
rem hard-coded "Visual Studio 1x" paths are how this family of scripts first
rem broke on a machine whose only C++ toolset was VS 18.
set "VCVARS="
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if exist "%VSWHERE%" (
  for /f "usebackq tokens=*" %%I in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSINSTALL=%%I"
)
if defined VSINSTALL if exist "%VSINSTALL%\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%VSINSTALL%\VC\Auxiliary\Build\vcvars64.bat"
for /d %%D in ("%ProgramFiles(x86)%\Microsoft Visual Studio\18\BuildTools" "%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools" "%ProgramFiles%\Microsoft Visual Studio\2022\Community" "%ProgramFiles%\Microsoft Visual Studio\2022\Professional" "%ProgramFiles%\Microsoft Visual Studio\2022\Enterprise" "%ProgramFiles%\Microsoft Visual Studio\2019\Community" "%ProgramFiles%\Microsoft Visual Studio\2019\BuildTools") do (
  if exist "%%~D\VC\Auxiliary\Build\vcvars64.bat" if not defined VCVARS set "VCVARS=%%~D\VC\Auxiliary\Build\vcvars64.bat"
)
if not defined VCVARS (
  echo error: no vcvars64.bat found; run from a Developer Command Prompt
  exit /b 2
)
call "%VCVARS%" >nul || exit /b 2

rem ---- compile ---------------------------------------------------------------
rem Objects go to a private directory next to the binary and are removed again.
rem Without this, cl.exe writes contract_main.obj and fake_host.obj into whatever
rem directory the caller happens to be in - measured: the repository root and
rem templates\minimal-cuda-ofx\ both collected two untracked .obj files per run.
for %%I in ("%OUT%") do set "OUT=%%~fI"
for %%I in ("%OUT%") do set "OBJDIR=%%~dpIcontract-obj"
if not exist "%OBJDIR%" mkdir "%OBJDIR%" || exit /b 1

rem /D_CRT_SECURE_NO_WARNINGS: the harness parses option values with sscanf,
rem which MSVC flags as C4996 ("unsafe"). It is a test binary reading its own
rem argv, but an unqualified build should not print a warning nobody will act
rem on - measured here as the only warning the harness produced.
rem
rem [cuda]'s three flags are built in a subroutine, not in an `if (...)` block:
rem inside a block %VAR% is expanded when the block is parsed, so the block that
rem set CUDA_PATH still passed an empty /I - measured, and the reason this file
rem asks for delayed expansion at the top.
set "CUDA_DEF="
set "CUDA_INC="
set "CUDA_LIB="
if /i "%WANT_CUDA%"=="cuda" (
  call :cuda_flags || exit /b 2
)

rem pushd, not /Fo: every path passed to cl below is absolute, so the current
rem directory only decides where the .obj files land.
pushd "%OBJDIR%" || exit /b 1
cl /nologo /std:c++17 /O2 /EHsc /W3 /D_CRT_SECURE_NO_WARNINGS %CUDA_DEF% ^
  /I "%HERE%." /I "%INC%" %CUDA_INC% ^
  "%HERE%fake_host.cpp" "%HERE%contract_cli.cpp" "%HERE%contract_metrics.cpp" ^
  "%HERE%%MAIN%" ^
  /Fe:"%OUT%" /link /SUBSYSTEM:CONSOLE %CUDA_LIB%
set "CL_STATUS=%ERRORLEVEL%"
popd
if not "%CL_STATUS%"=="0" (
  echo error: contract harness failed to compile
  exit /b 1
)
rmdir /s /q "%OBJDIR%" >nul 2>&1
exit /b 0

:cuda_flags
rem The toolkit's installer sets CUDA_PATH; a shell that merely has nvcc on PATH
rem does not - measured here, "nvcc --version" answered 13.0 while %CUDA_PATH%
rem was empty. Derive it from the nvcc on PATH, which is the compiler the
rem template's own kernel goes through and therefore the headers and cudart.lib
rem this harness should link against.
if not defined CUDA_PATH (
  for /f "delims=" %%N in ('where nvcc 2^>nul') do if not defined NVCC set "NVCC=%%N"
)
if defined NVCC for %%N in ("!NVCC!") do set "CUDA_PATH=%%~dpN.."
if not defined CUDA_PATH (
  echo error: the caller asked for a CUDA-aware harness but no CUDA toolkit was found
  exit /b 2
)
set "CUDA_DEF=/DOFXPLUGIN_WITH_CUDA=1"
set "CUDA_INC=/I "!CUDA_PATH!\include""
set "CUDA_LIB=/LIBPATH:"!CUDA_PATH!\lib\x64" cudart.lib"
echo   cuda: !CUDA_PATH!
exit /b 0
