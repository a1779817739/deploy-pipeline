@echo off
REM ============================================================
REM  启动部署面板（演示环境）
REM  双击运行即可。关掉这个窗口 = 停止面板。
REM ============================================================
setlocal
cd /d "%~dp0"

set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

REM 清理上一次残留的端口占用
netstat -ano | findstr ":8770 " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [提示] 端口 8770 已被占用，尝试结束旧进程...
    for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8770 " ^| findstr "LISTENING"') do (
        taskkill /F /PID %%p >nul 2>&1
    )
    timeout /t 2 /nobreak >nul
)

echo.
echo ============================================
echo   部署面板演示环境
echo   地址：http://127.0.0.1:8770/
echo   关闭本窗口即可停止
echo ============================================
echo.

REM 稍等服务起来再打开浏览器
start "" /b cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8770/"

python demo_local.py --port 8770

echo.
echo 面板已停止。
pause
