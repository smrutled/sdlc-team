@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "SDLC_TEAM_HOME=%CD%"
if defined COPILOT_EXE goto start_chat
where.exe copilot.exe >nul 2>nul
if errorlevel 1 (
    echo GitHub Copilot CLI is required for this shortcut.
    echo Open this folder in VS Code or the GitHub Copilot app to start from chat.
    echo See README.md for setup.
    pause
    exit /b 1
)
set "COPILOT_EXE=copilot.exe"

:start_chat
"%COPILOT_EXE%" --plugin-dir "%SDLC_TEAM_HOME%" --agent "sdlc-team:sdlc-intake"
if errorlevel 1 pause
