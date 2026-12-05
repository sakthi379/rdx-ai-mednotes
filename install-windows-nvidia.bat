@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if errorlevel 1 goto failed
rem Use PyTorch's CUDA 12.8 wheel. See README for changing the CUDA index.
.venv\Scripts\python.exe -m pip install --upgrade --force-reinstall torch --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -c "import sys, torch; print('PyTorch:', torch.__version__, 'CUDA build:', torch.version.cuda, 'NVIDIA available:', torch.cuda.is_available()); sys.exit(0 if torch.cuda.is_available() else 1)"
if errorlevel 1 goto cuda_unavailable
echo Setup complete. Next run: .venv\Scripts\hf.exe auth login
echo Then run: start-windows.bat --device cuda
exit /b 0
:cuda_unavailable
echo PyTorch is installed but could not use the NVIDIA GPU. Check your NVIDIA driver, GPU and CUDA compatibility.
exit /b 1
:failed
echo Setup failed. Check Python 3.11, internet access and the installation output above.
exit /b 1
