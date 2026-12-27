@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Context Handoff - uninstall
set "rc=1"
pushd "%~dp0" || goto incomplete
if not exist "context-handoff\setup.cmd" goto incomplete
call "context-handoff\setup.cmd" uninstall
set "rc=%errorlevel%"
popd
goto done
:incomplete
echo [错误] 请先将 ZIP 全部解压，保留 context-handoff 文件夹，再双击脚本。
:done
echo.
echo 操作已结束，可以关闭窗口。
pause >nul
exit /b %rc%
