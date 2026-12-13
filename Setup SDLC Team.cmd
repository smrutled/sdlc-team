@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call ".\tools\run-python.cmd" -m sdlc_team setup %*
set "result=%errorlevel%"
pause
exit /b %result%
