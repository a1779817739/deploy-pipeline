@echo off
rem ============================================================
rem  Deploy panel - STOP  (frees port 8770)
rem
rem  Entry point only. stop-panel.ps1 does the work: it finds the
rem  process listening on the configured port, double-checks that
rem  it is really "python panel.py", and only then kills it.
rem  A foreign program sitting on that port is left alone.
rem
rem  Usage:  double-click, or run stop-panel.bat -All
rem          (-All also kills python panel.py processes on other ports)
rem ============================================================
setlocal
cd /d "%~dp0"

where powershell >nul 2>&1
if errorlevel 1 (
  echo [x] powershell.exe not found on PATH.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-panel.ps1" %*
set "RC=%errorlevel%"

if not "%RC%"=="0" (
  echo.
  echo [x] stop-panel.ps1 returned %RC% - see the messages above
  pause
)

endlocal & exit /b %RC%
