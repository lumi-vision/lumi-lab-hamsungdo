@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal
rem 선택: PDF 근거 색인 만들기(knowledge.rag.index_pdfs). 적법하게 확보한 PDF가 있을 때만 실행한다.
cd /d "%~dp0..\.."
if not defined LUMI_PYTHON set "LUMI_PYTHON=%USERPROFILE%\lumi-venv\Scripts\python.exe"
if not exist "%LUMI_PYTHON%" (
    echo [문제] 루트 환경 lumi-venv가 없습니다. 저장소 루트의 setup.cmd를 먼저 실행하세요.
    exit /b 1
)
"%LUMI_PYTHON%" -B -m knowledge.rag.index_pdfs %*
if errorlevel 1 (
    echo [문제] PDF 색인을 만들지 못했습니다. 위 오류를 확인하세요.
    pause
    exit /b 1
)
pause
