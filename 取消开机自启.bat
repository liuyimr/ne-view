@echo off
chcp 936 >nul
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=Join-Path ([Environment]::GetFolderPath('Startup')) 'NE数据大屏.lnk'; if(Test-Path $p){Remove-Item -LiteralPath $p -Force; Write-Host '已取消开机自启'} else {Write-Host '当前没有设置开机自启'}"
echo.
pause
