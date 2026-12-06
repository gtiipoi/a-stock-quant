@echo off
chcp 936 >nul
title A股量化工具
cd /d "%~dp0"
if not exist "webapp.py" (
    echo [错误] 没找到 webapp.py，当前目录: %CD%
    pause
    exit /b 1
)
netstat -ano | findstr ":5000" | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo 工具已经在运行，直接打开页面...
    start "" "http://127.0.0.1:5000"
    ping -n 3 127.0.0.1 >nul
    exit /b 0
)
echo 正在启动量化工具，请稍候...
echo 浏览器会自动打开，别关这个黑色窗口！
echo.
py webapp.py
if errorlevel 1 (
    echo.
    echo [提示] py 启动失败，改用 python 重试...
    python webapp.py
)
echo.
echo 服务已退出。按任意键关闭窗口。
pause
