@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run install-windows.bat first.
  exit /b 1
)
.venv\Scripts\python.exe server.py %*
