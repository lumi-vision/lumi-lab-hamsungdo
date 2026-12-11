@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal
rem LUMI MCP 서버(http://127.0.0.1:8000/mcp, 공개 /mcp/public). 루트 환경(lumi-venv)으로 저장소 루트에서 실행한다.
cd /d "%~dp0..\.."
if not defined LUMI_PYTHON set "LUMI_PYTHON=%USERPROFILE%\lumi-venv\Scripts\python.exe"
if not exist "%LUMI_PYTHON%" (
    echo [문제] 루트 환경 lumi-venv가 없습니다. 저장소 루트의 setup.cmd를 먼저 실행하세요.
    pause
    exit /b 1
)
"%LUMI_PYTHON%" -B -m apps.mcp_server.main
if errorlevel 1 (
    echo [문제] MCP 서버를 시작하지 못했습니다. 위 오류와 README.md를 확인하세요.
    pause
    exit /b 1
)
