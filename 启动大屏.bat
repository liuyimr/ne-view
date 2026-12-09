@echo off
chcp 936 >nul
setlocal
title NE 数据大屏
cd /d "%~dp0"

set "PY=%~dp0runtime\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [提示] 还没有可用的运行环境，正在自动检查...
  call "%~dp0install.bat"
  set "PY=%~dp0runtime\python.exe"
  if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
)
if not exist "%PY%" (
  echo [需要处理] 运行环境缺失，请把完整的 ned-dashboard 目录整体拷贝过来。
  pause
  exit /b 1
)

set "PORT=8000"
if not "%~1"=="" set "PORT=%~1"

echo ============================================
echo    NE 数据大屏  正在启动...
echo    本机访问   http://127.0.0.1:%PORT%
echo    配置后台   http://127.0.0.1:%PORT%/admin
echo    其它电脑   http://本机IP:%PORT%
echo    端口被占用时会自动顺延，实际地址看下面输出
echo    关闭本窗口即停止服务
echo ============================================
echo.

"%PY%" "backend\run.py" %PORT%

echo.
echo 服务已停止。
pause
