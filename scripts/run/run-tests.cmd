@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal EnableDelayedExpansion
rem LUMI 기본 테스트: 환경별로 차례로 실행한다. 하나라도 실패(또는 실행 못 함)하면 0이 아닌 종료 코드로 끝난다.
rem   1) 루트 tests\          - 루트 환경(LUMI_PYTHON, 기본 %USERPROFILE%\lumi-venv)
rem   2) apps\web_player\tests - 웹 환경(apps\web_player\.venv)
rem   3) 화면 JS(*.cjs)        - Node.js
rem 추가 인자는 두 pytest에 그대로 넘긴다(예: run-tests.cmd -m "not integration"). 자세한 내용: tests\README.md
rem 실제 OpenAI·Neo4j·PDF·GPU가 필요한 선택 테스트는 해당 환경변수가 없으면 사유와 함께 건너뛴다(비용 없음).
cd /d "%~dp0..\.."
if not defined LUMI_PYTHON set "LUMI_PYTHON=%USERPROFILE%\lumi-venv\Scripts\python.exe"
set "WEB_PY=apps\web_player\.venv\Scripts\python.exe"
set "FAILED="

echo.
echo === 1/3 루트 테스트 (lumi-venv) ===
if exist "%LUMI_PYTHON%" (
    "%LUMI_PYTHON%" -m pytest -q %*
    if errorlevel 1 set "FAILED=!FAILED! 루트"
) else (
    echo [문제] 루트 환경이 없습니다: %LUMI_PYTHON%
    set "FAILED=!FAILED! 루트(환경없음)"
)

echo.
echo === 2/3 웹 테스트 (apps\web_player\.venv) ===
if exist "%WEB_PY%" (
    "%WEB_PY%" -m pytest -q apps\web_player\tests %*
    if errorlevel 1 set "FAILED=!FAILED! 웹"
) else (
    echo [문제] 웹 환경이 없습니다: %WEB_PY%
    set "FAILED=!FAILED! 웹(환경없음)"
)

echo.
echo === 3/3 화면 JS 테스트 (Node.js) ===
set "NODE_COUNT=0"
"%SystemRoot%\System32\where.exe" node >nul 2>&1
if errorlevel 1 (
    echo [문제] node를 찾지 못했습니다. Node.js를 설치하거나 PATH에 넣으세요.
    set "FAILED=!FAILED! JS(node없음)"
) else (
    for %%F in (apps\web_player\tests\*.cjs) do (
        set /a NODE_COUNT+=1
        node "%%F" >nul
        if errorlevel 1 (
            echo [실패] %%~nxF
            set "FAILED=!FAILED! JS:%%~nxF"
        ) else (
            echo [통과] %%~nxF
        )
    )
)

echo.
if defined FAILED (
    echo [결과] 실패:!FAILED!
    exit /b 1
)
echo [결과] 모두 통과 (JS !NODE_COUNT!개 포함)
exit /b 0
