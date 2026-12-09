@echo off
rem ============================================================
rem  NE-View  Industrial Dashboard  -  portable launcher
rem  Double-click to start. No Python installation required.
rem  Usage:  start.bat [port]      (default port 8000)
rem ============================================================
setlocal
cd /d "%~dp0"

set "PY=%~dp0runtime\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [ERROR] Python runtime not found.
  echo         Expected: runtime\python.exe
  echo         If you downloaded the source package, run install.bat first
  echo         ^(requires Python 3.10+ on this machine^).
  pause
  exit /b 1
)

set "PORT=%~1"
if "%PORT%"=="" set "PORT=8000"

echo ============================================
echo    NE-View  starting ...
echo    Dashboard  http://127.0.0.1:%PORT%/
echo    Editor     http://127.0.0.1:%PORT%/editor
echo    Admin      http://127.0.0.1:%PORT%/admin
echo    LAN        http://YOUR-IP:%PORT%/
echo    Default account: admin / admin123
echo    Close this window to stop the service.
echo ============================================
echo.

"%PY%" "backend\run.py" %PORT%

echo.
echo Service stopped.
pause