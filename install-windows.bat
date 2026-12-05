@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Dependencies installed. For NVIDIA, install a CUDA-enabled PyTorch build as described in README.md.
exit /b 0
:failed
echo Setup failed. Check that Python 3.11 is installed and the internet is reachable.
exit /b 1
