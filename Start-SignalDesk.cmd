@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul 2>&1
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" goto setup
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist "frontend\dist\index.html" goto setup
if not exist "frontend\dist\assets\*.js" goto setup
goto launch

:setup
echo [SignalDesk] 正在初始化 Python 环境与前端静态资源...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\scripts\setup.ps1"
if errorlevel 1 goto failed

:launch
".venv\Scripts\python.exe" -m signaldesk.launcher start %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo.
echo [SignalDesk] 启动未成功。如怀疑旧进程残留，请先运行 Stop-SignalDesk.cmd 后重试；
echo              或执行 .venv\Scripts\python.exe -m signaldesk.desktop --headless --port 8765 查看完整日志。
popd
pause
exit /b 1
