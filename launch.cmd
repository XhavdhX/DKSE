@echo off
setlocal DisableDelayedExpansion
rem Resolve paths before changing directories. Two paths suffice to signal a multi-drop.
set "first=%~1"
set "target=%~f1"
set "second=%~f2"
if not defined target goto start_app
rem Preserve drive-relative input and literal trailing dots/spaces for validation.
if "%first:~1,1%"==":" set "target=%first%"
if not defined second if "%first:~0,1%"=="-" set "target=%~1"
rem Double the final backslash so it cannot escape the closing quote.
if "%target:~-1%"=="\" set "target=%target%\"
if not defined second goto start_app
if "%second:~-1%"=="\" set "second=%second%\"
:start_app
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please follow README.md to install the desktop environment.
  pause
  exit /b 1
)
if defined second (
  start "" ".venv\Scripts\pythonw.exe" -B -m dkse.desktop "%target%" "%second%"
) else if defined target (
  start "" ".venv\Scripts\pythonw.exe" -B -m dkse.desktop "%target%"
) else (
  start "" ".venv\Scripts\pythonw.exe" -B -m dkse.desktop
)
