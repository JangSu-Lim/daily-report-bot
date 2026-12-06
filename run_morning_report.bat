@echo off
chcp 65001 > nul
set PYTHONUTF8=1

REM ============================================================
REM  Daily report - review window then send (Tkinter)
REM  Settings live in .env (same folder).
REM  Optional: pass a date, e.g.  run_morning_report.bat 2026-07-08
REM ============================================================

cd /d "%~dp0"

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

echo [python] %PY%
"%PY%" -c "import requests" 2>nul
if errorlevel 1 (
  echo.
  echo [ERROR] "requests" is missing for this interpreter.
  echo         Install it with:
  echo             "%PY%" -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

"%PY%" morning_report.py %1
pause