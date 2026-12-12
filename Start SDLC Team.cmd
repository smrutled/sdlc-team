@echo off
setlocal
cd /d "%~dp0" || exit /b 1
py -3 -c "import sys; sys.exit(min(sys.version_info[:2], (3, 12)) != (3, 12))" >nul 2>&1
if not errorlevel 1 goto use_launcher
python -c "import sys; sys.exit(min(sys.version_info[:2], (3, 12)) != (3, 12))" >nul 2>&1
if not errorlevel 1 goto use_python
echo Run Setup SDLC Team.cmd first.
pause
exit /b 2

:use_launcher
py -3 -m sdlc_team chat %*
goto finish

:use_python
python -m sdlc_team chat %*

:finish
set "chat_status=%errorlevel%"
if not "%chat_status%"=="0" pause
exit /b %chat_status%
