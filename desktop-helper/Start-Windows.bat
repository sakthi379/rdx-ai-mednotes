@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe helper.py
if errorlevel 1 goto failed
exit /b
:failed
echo Helper could not start. Install Python 3 with tkinter, then try again.
pause
