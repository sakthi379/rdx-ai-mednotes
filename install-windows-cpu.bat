@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install --upgrade --force-reinstall torch --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Setup complete. Next run: .venv\Scripts\hf.exe auth login
echo Then run: start-windows.bat --device cpu
exit /b 0
:failed
echo Setup failed. Check Python 3.11, internet access and the installation output above.
exit /b 1
