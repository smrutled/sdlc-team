@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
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
echo [FIX PYTHON] Python 3.12 or later is required. Install it or ask IT for access, then try again.
exit /b 2

:use_launcher
py -3 %*
exit /b %errorlevel%

:use_python
python %*
exit /b %errorlevel%

:use_explicit
"%SDLC_PYTHON%" %*
exit /b %errorlevel%
