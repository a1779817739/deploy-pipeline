@echo off
rem ============================================================
rem  Deploy panel - START, with a console (full output)
rem
rem  For a start with NO console window at all, double-click
rem  start-panel.vbs instead - that is the normal entry point.
rem
rem  This is just the entry point. The real logic lives in
rem  start-panel.ps1, because starting it properly needs things
rem  plain batch cannot do:
rem    - read bind/port from projects.json
rem    - TCP-probe 127.0.0.1:8770 to avoid a second instance
rem    - launch via WMI Win32_Process.Create, so the panel's parent
rem      is WmiPrvSE.exe and it is NOT tied to this console session
rem
rem  Usage:  double-click, or run start-panel.bat -NoBrowser
rem ============================================================
setlocal
cd /d "%~dp0"

where powershell >nul 2>&1
if errorlevel 1 (
  echo [x] powershell.exe not found on PATH.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-panel.ps1" %*
set "RC=%errorlevel%"

if not "%RC%"=="0" (
  echo.
  echo [x] start-panel.ps1 returned %RC% - see the messages above
  echo     log: %~dp0data\panel.log
  pause
)

endlocal & exit /b %RC%
