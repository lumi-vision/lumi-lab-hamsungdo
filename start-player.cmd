@echo off
setlocal
cd /d "%~dp0"
set "LUMI_PYTHON=%USERPROFILE%\lumi-venv\Scripts\python.exe"
if not exist "%LUMI_PYTHON%" (
    echo LUMI Python environment is missing. Follow README.md installation steps.
    pause
    exit /b 1
)
"%LUMI_PYTHON%" -B -m player.main %*
if errorlevel 1 (
    echo Player startup failed. Read the error above and README.md.
    pause
    exit /b 1
)
