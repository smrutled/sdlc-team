@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call ".\tools\run-python.cmd" -m sdlc_team chat %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
