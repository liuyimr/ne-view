@echo off
chcp 936 >nul
setlocal
title NE 数据大屏 - 环境检查
cd /d "%~dp0"

echo ============================================
echo    NE 工业数据大屏   环境检查 / 安装
echo ============================================
echo.

set "RT=%~dp0runtime\python.exe"
set "RT_OK=0"
if exist "%RT%" (
  "%RT%" -c "import fastapi, uvicorn, pymodbus, snap7, pymcprotocol, serial, asyncua" >nul 2>nul
  if not errorlevel 1 set "RT_OK=1"
)

if "%RT_OK%"=="1" (
  echo [1/1] 便携运行环境就绪（runtime 目录自带 Python），无需安装任何软件。
  goto ready
)

echo [1/2] 便携环境不完整，改用本机 Python 建立独立环境 .venv ...
echo.

where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py -3"
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    set "PY=python"
  ) else (
    echo [需要处理] 本机没有可用的 Python，且 runtime 目录缺失或不完整。
    echo            请把完整的 ned-dashboard 目录（含 runtime 子目录）整体拷贝过来。
    echo.
    pause
    exit /b 1
  )
)

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, pymodbus, snap7, pymcprotocol, serial, asyncua" >nul 2>nul
  if not errorlevel 1 goto ready
  echo       旧环境不可用，正在重建...
  rmdir /s /q ".venv"
)

%PY% -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo [需要处理] 建立 .venv 失败，请确认 Python 3.10 及以上版本可用。
  pause
  exit /b 1
)

echo [2/2] 安装依赖（优先用离线包，约 1-3 分钟）...
if exist "offline-packages" (
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links "offline-packages" -r "backend\requirements.txt"
) else (
  ".venv\Scripts\python.exe" -m pip install -r "backend\requirements.txt"
)
if errorlevel 1 (
  echo.
  echo [需要处理] 依赖安装失败，请检查 offline-packages 目录是否完整。
  pause
  exit /b 1
)

:ready
echo.
echo ============================================
echo    环境就绪
echo    双击 "启动大屏.bat" 启动服务
echo    大屏    http://127.0.0.1:8000
echo    后台    http://127.0.0.1:8000/admin
echo    账号    admin / admin123（登录后请及时修改）
echo ============================================
echo.
pause
