@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal
rem LUMI 실행: MCP 서버(:8000)를 새 창에서 켜고, 이 창에서 웹플레이어(:8765)를 켠다.
rem 개별 실행: scripts\run\start-mcp-server.cmd, scripts\run\start-web-player.cmd
cd /d "%~dp0"
if not exist "%USERPROFILE%\lumi-venv\Scripts\python.exe" (
    echo [문제] 설치가 끝나지 않았습니다. 먼저 setup.cmd를 실행하세요.
    pause
    exit /b 1
)
start "LUMI MCP 서버" /D "%CD%" "%ComSpec%" /k scripts\run\start-mcp-server.cmd
call scripts\run\start-web-player.cmd
exit /b %ERRORLEVEL%
