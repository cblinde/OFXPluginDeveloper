@echo off
rem SPDX-License-Identifier: BSD-3-Clause

rem A fixture template for one demonstration: the benchmark's flake gate
rem needs two runs of one task that end differently, and a build that
rem alternates gives that without any test hook in the tools. The state lives
rem in .validation/, which git ignores, so the tree stays clean for G3.
setlocal
set "STATE=%~dp0..\..\..\.validation\flake-fixture"
if not exist "%STATE%" mkdir "%STATE%"
set /a COUNT=0
if exist "%STATE%\count" set /p COUNT=<"%STATE%\count"
set /a COUNT+=1
> "%STATE%\count" echo %COUNT%
if %COUNT% GTR 1 (
  echo flake-fixture: this is run %COUNT%, and this build fails on purpose so the two runs disagree.
  exit /b 1
)
rem The first run hands the gates a real plug-in: the reference template's build,
rem copied where G3 looks for a .ofx.
call "%~dp0..\..\..\templates\minimal-ofx\build.bat" Release
if errorlevel 1 exit /b 1
set "DST=%~dp0build\bundle\ReferenceGain.ofx.bundle\Contents\Win64"
if not exist "%DST%" mkdir "%DST%"
copy /y "%~dp0..\..\..\templates\minimal-ofx\build\bundle\ReferenceGain.ofx.bundle\Contents\Win64\ReferenceGain.ofx" "%DST%\" >nul
if errorlevel 1 exit /b 1
echo flake-fixture: run %COUNT% built a plug-in
