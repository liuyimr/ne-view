@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=New-Object -ComObject WScript.Shell; $p=Join-Path ([Environment]::GetFolderPath('Startup')) 'NE数据大屏.lnk'; $l=$s.CreateShortcut($p); $l.TargetPath='%~dp0启动大屏.bat'; $l.WorkingDirectory='%~dp0'; $l.WindowStyle=7; $l.Description='NE 工业数据大屏'; $l.Save(); Write-Host ('已创建开机自启: ' + $p)"
echo.
echo 下次开机将自动启动大屏（窗口最小化）。
echo 需要取消时，双击 "取消开机自启.bat"。
echo.
pause
