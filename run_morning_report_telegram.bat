@echo off
chcp 65001 > nul
set PYTHONUTF8=1

REM ============================================================
REM  Telegram approval bot for daily report
REM  19:00 draft to group -> approve -> next day 09:00 auto send
REM  Settings live in .env (same folder).
REM  Keep this window open. Closing it stops the bot.
REM ============================================================

cd /d "%~dp0"

REM --- pick interpreter: prefer the local virtualenv ---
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

"%PY%" morning_report_telegram.py