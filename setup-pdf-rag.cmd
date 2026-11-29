@echo off
setlocal
cd /d "%~dp0"
set "LUMI_PYTHON=%USERPROFILE%\lumi-venv\Scripts\python.exe"
if not exist "%LUMI_PYTHON%" (
    echo Install the project dependencies listed in README.md first.
    exit /b 1
)
"%LUMI_PYTHON%" -B -m server.hazard_subtitles.index_pdfs %*
if errorlevel 1 (
    echo PDF indexing failed. See the error above.
    pause
    exit /b 1
)
pause
