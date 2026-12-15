@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul 2>&1
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
  echo [SignalDesk] 未找到本地 Python 环境，请先运行 Start-SignalDesk.cmd 完成初始化。
  goto failed
)

".venv\Scripts\python.exe" -m signaldesk.launcher stop --force %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo.
echo [SignalDesk] 停止服务失败，请检查托盘图标或任务管理器中的 pythonw.exe 进程。
popd
pause
exit /b 1
