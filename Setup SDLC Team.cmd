@echo off
setlocal
cd /d "%~dp0" || exit /b 1
py -3 -c "import sys; sys.exit(min(sys.version_info[:2], (3, 12)) != (3, 12))" >nul 2>&1
if not errorlevel 1 goto use_launcher
python -c "import sys; sys.exit(min(sys.version_info[:2], (3, 12)) != (3, 12))" >nul 2>&1
if not errorlevel 1 goto use_python
for %%P in (
  "%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
) do (
  if exist "%%~P" (
    set "SDLC_PYTHON=%%~P"
    goto use_explicit
  )
)
echo Install Python 3.12 or later and reopen this file.
echo https://www.python.org/downloads/
pause
exit /b 2

:use_launcher
py -3 -m sdlc_team setup %*
goto finish

:use_python
python -m sdlc_team setup %*
goto finish

:use_explicit
"%SDLC_PYTHON%" -m sdlc_team setup %*

:finish
set "setup_status=%errorlevel%"
pause
exit /b %setup_status%
