@echo off
rem ============================================================
rem  DSH deploy panel - background runner
rem  Launched by start-panel.ps1 (detached, survives its caller).
rem  Do not run this directly unless you want a visible console.
rem ============================================================
cd /d "%~dp0"
if not exist "data" mkdir "data"

set "LOG=data\panel.log"
set "PY="

rem Prefer the python on PATH, fall back to the py launcher.
where python >nul 2>&1
if not errorlevel 1 set "PY=python"

if defined PY goto run

where py >nul 2>&1
if not errorlevel 1 set "PY=py -3"

if defined PY goto run

echo [%date% %time%] ERROR: no python interpreter found on PATH. >> "%LOG%"
echo ERROR: python not found on PATH.>> "%LOG%"
exit /b 1

:run
echo. >> "%LOG%"
echo [%date% %time%] ---- panel starting (%PY%) ---- >> "%LOG%"
%PY% -u panel.py >> "%LOG%" 2>&1
echo [%date% %time%] ---- panel exited, code %errorlevel% ---- >> "%LOG%"
exit /b %errorlevel%
