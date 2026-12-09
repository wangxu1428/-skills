@echo off
chcp 65001 >nul
setlocal

cd /d "%~dp0"

set "PY_CMD="

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if %errorlevel%==0 (
        set "PY_CMD=py -3"
    )
)

if not defined PY_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if %errorlevel%==0 (
            set "PY_CMD=python"
        )
    )
)

if not defined PY_CMD (
    echo.
    echo [错误] 未检测到可用的 Python 3.10+ 运行环境。
    echo 请先安装 Python 3.10 或更高版本（安装时请勾选 "Add python.exe to PATH"），然后再双击启动本工具。
    echo 下载地址参考: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo 正在启动《饥荒联机版》本地可视化 Mod 工坊（零依赖离线版）...
echo 请勿关闭此窗口；按 Ctrl+C 可停止本地服务。
echo.
%PY_CMD% scripts\dst_studio_web.py %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [提示] 工坊服务已退出，退出码: %EXIT_CODE%
    pause
)
exit /b %EXIT_CODE%
