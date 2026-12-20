@echo off
cd /d "%~dp0"
set "PYTHON=%LocalAppData%\Python\bin\python.exe"
if not exist "%PYTHON%" set "PYTHON=python.exe"
"%PYTHON%" "%~dp0run.py" %*
if errorlevel 1 (
  echo Desktop UI failed with exit code %errorlevel%.
  pause
)
