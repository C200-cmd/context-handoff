@echo off
setlocal EnableExtensions DisableDelayedExpansion
echo ==== Context Handoff for Windows ====
echo.
if "%~1"=="install" goto setup
if "%~1"=="uninstall" goto setup
if "%~1"=="check" goto setup
echo 请使用解压目录中的一键安装、检查安装或一键卸载。
exit /b 1
:setup
if not exist "context-handoff\install.py" goto incomplete
if not exist "context-handoff\scripts\common.py" goto incomplete
set "NoDefaultCurrentDirectoryInExePath=1"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "launcher="
set "opt="
for %%P in (python.exe) do set "candidate=%%~$PATH:P"
if defined candidate call :probe
if defined launcher goto run
for %%P in (py.exe) do set "candidate=%%~$PATH:P"
set "opt=-3"
if defined candidate call :probe
if defined launcher goto run
set "opt="
set "candidate=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%candidate%" call :probe
if defined launcher goto run
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do (
    set "candidate=%%~fD\python.exe"
    call :probe
    if defined launcher goto run
)
echo [错误] 没有找到可用的 Python 3.10 或更新版本。
echo 请从 https://www.python.org/downloads/windows/ 安装 Python 3，勾选 Add Python to PATH，再双击本脚本。
exit /b 2
:probe
if not exist "%candidate%" exit /b 1
if /i "%candidate%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" exit /b 1
"%candidate%" %opt% -I -B -X utf8 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 exit /b 1
set "launcher=%candidate%"
exit /b 0
:run
"%launcher%" %opt% -I -B -X utf8 "context-handoff\install.py" --desktop "%~1"
exit /b %errorlevel%
:incomplete
echo [错误] 安装包不完整，请重新下载并全部解压。
exit /b 1
