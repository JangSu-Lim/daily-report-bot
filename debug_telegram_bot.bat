@echo off
chcp 65001 > nul
set PYTHONUTF8=1

REM ============================================================
REM  Diagnose the telegram bot (run in a visible console)
REM  1) Stop the scheduled task first, or the bot runs twice.
REM  2) This posts today's draft immediately and shows all logs.
REM ============================================================

cd /d "%~dp0"

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

echo [python] %PY%
echo.
echo Starting bot with --now (posts today's draft right away)
echo Press Ctrl+C to stop.
echo.

"%PY%" morning_report_telegram.py --now
pause
