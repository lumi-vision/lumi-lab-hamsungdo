@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal
rem LUMI 웹플레이어(http://127.0.0.1:8765/). 웹 환경(apps\web_player\.venv)으로 저장소 루트에서 실행한다.
rem 웹 환경이 없으면 만든다. 실행할 때마다 apps\web_player\requirements.txt를 맞춘다.
cd /d "%~dp0..\.."
set "WEB_PY=apps\web_player\.venv\Scripts\python.exe"
if not defined UVICORN_PORT set "UVICORN_PORT=8765"
call :check_port
if errorlevel 11 goto blocked
if errorlevel 10 exit /b 0
if errorlevel 1 goto failed
if not exist "%WEB_PY%" (
    echo 웹 환경 apps\web_player\.venv를 만듭니다.
    python -m venv "apps\web_player\.venv"
    if errorlevel 1 goto failed
)
"%WEB_PY%" -m pip install -r "apps\web_player\requirements.txt"
if errorlevel 1 goto failed
call :check_port
if errorlevel 11 goto blocked
if errorlevel 10 exit /b 0
if errorlevel 1 goto failed
echo.
echo LUMI Player: http://127.0.0.1:%UVICORN_PORT%/
echo 끝내려면 Ctrl+C를 누르세요.
"%WEB_PY%" -m uvicorn apps.web_player.backend.main:app --host 127.0.0.1 --port "%UVICORN_PORT%" --workers 1
if errorlevel 1 goto failed
exit /b 0

:check_port
if exist "%WEB_PY%" (
    "%WEB_PY%" scripts\run\check_local_port.py "%UVICORN_PORT%"
) else (
    python scripts\run\check_local_port.py "%UVICORN_PORT%"
)
exit /b %ERRORLEVEL%

:blocked
pause
exit /b 1

:failed
echo.
echo [문제] 웹플레이어를 시작하지 못했습니다. 위 오류를 확인하세요.
pause
exit /b 1
