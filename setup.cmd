@echo off
"%SystemRoot%\System32\chcp.com" 65001 >nul
setlocal
cd /d "%~dp0"
rem LUMI 설치: 루트 환경(lumi-venv), 엔진 환경(lumi-engine-venv), 웹 환경(apps\web_player\.venv),
rem .env 두 개(값은 비움), FFmpeg 확인. 이미 있는 환경과 .env는 덮어쓰지 않는다.
rem PATH에 System32가 없는 창(관리자 cmd 등)에서도 돌도록 Windows 명령은 전체 경로로 부른다.
set "ROOT_VENV=%USERPROFILE%\lumi-venv"
set "ENGINE_VENV=%USERPROFILE%\lumi-engine-venv"
set "WEB_VENV=apps\web_player\.venv"
set "TORCH_INDEX=https://download.pytorch.org/whl/cpu"
set "WHERE=%SystemRoot%\System32\where.exe"

set "PY=python"
if exist "%SystemRoot%\py.exe" (
    "%SystemRoot%\py.exe" -3.13 -c "import sys" >nul 2>&1 && set "PY=%SystemRoot%\py.exe -3.13"
) else (
    py -3.13 -c "import sys" >nul 2>&1 && set "PY=py -3.13"
)
%PY% -c "import os, sys; sys.exit(1 if sys.version_info[:2] != (3, 13) or os.path.isdir(os.path.join(sys.base_prefix, 'conda-meta')) else 0)" >nul 2>&1
if errorlevel 1 goto need_python
echo [OK] 파이썬 3.13

if exist "%ROOT_VENV%\Scripts\python.exe" (
    echo [그대로] 루트 환경 lumi-venv가 이미 있어 건드리지 않습니다.
) else (
    echo 루트 환경 lumi-venv를 만듭니다.
    %PY% -m venv "%ROOT_VENV%" || goto failed
    "%ROOT_VENV%\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)

if exist "%ENGINE_VENV%\Scripts\python.exe" (
    echo [그대로] 엔진 환경 lumi-engine-venv가 이미 있어 건드리지 않습니다.
) else (
    echo 엔진 환경 lumi-engine-venv를 만듭니다. torch CPU 설치에 몇 분 걸립니다.
    %PY% -m venv "%ENGINE_VENV%" || goto failed
    "%ENGINE_VENV%\Scripts\python.exe" -m pip install torch==2.13.0 --index-url %TORCH_INDEX% || goto failed
    "%ENGINE_VENV%\Scripts\python.exe" -m pip install -r requirements-engine.txt || goto failed
)

if exist "%WEB_VENV%\Scripts\python.exe" (
    echo [그대로] 웹 환경 apps\web_player\.venv가 이미 있어 건드리지 않습니다.
) else (
    echo 웹 환경 apps\web_player\.venv를 만듭니다.
    %PY% -m venv "%WEB_VENV%" || goto failed
    "%WEB_VENV%\Scripts\python.exe" -m pip install -r apps\web_player\requirements.txt || goto failed
)

if exist ".env" (
    echo [그대로] 루트 .env가 이미 있어 덮어쓰지 않습니다.
) else (
    copy ".env.example" ".env" >nul || goto failed
    echo [만듦] 루트 .env - 값은 비어 있습니다.
)
if exist "apps\web_player\.env" (
    echo [그대로] apps\web_player\.env가 이미 있어 덮어쓰지 않습니다.
) else (
    copy "apps\web_player\.env.example" "apps\web_player\.env" >nul || goto failed
    echo [만듦] apps\web_player\.env - 엔진 경로는 비어 있고, MCP 서버 주소는 기본값입니다.
)

rem FFmpeg·ffprobe: PATH에 없으면 두 .env의 LUMI_B2_FFMPEG_DIR을 본 뒤에만 경고한다(scripts\setup\preflight.py --ffmpeg).
set "FFMPEG_ON_PATH="
"%WHERE%" ffmpeg >nul 2>&1 && "%WHERE%" ffprobe >nul 2>&1 && set "FFMPEG_ON_PATH=1"
if defined FFMPEG_ON_PATH (
    echo [OK] ffmpeg·ffprobe - PATH
) else (
    "%ROOT_VENV%\Scripts\python.exe" scripts\setup\preflight.py --ffmpeg
)

echo.
echo 다음 순서:
echo  1. 두 .env 채우기: 루트 .env의 OPENAI_API_KEY, 그리고 루트 .env와 apps\web_player\.env 모두에 같은 엔진 경로
echo     LUMI_B2_PYTHON=%ENGINE_VENV%\Scripts\python.exe
echo     apps\web_player\.env의 LUMI_PIPELINE_MCP_URL=http://127.0.0.1:8000/mcp - 양식 기본값. 비우면 챗봇·장면 설명이 꺼집니다.
echo  2. 점검: "%ROOT_VENV%\Scripts\python.exe" scripts\setup\preflight.py
echo  3. 선택 - PDF 근거 색인: data\hazard_subtitles\pdf_rag 폴더를 받은 경우에만 scripts\knowledge\index-pdfs.cmd
echo     없으면 건너뛰세요. 챗봇은 근거 카드로만 답합니다.
echo  4. 실행: start.cmd - MCP 서버와 웹플레이어 http://127.0.0.1:8765/
pause
exit /b 0

:need_python
echo [문제] 파이썬 3.13이 필요합니다. Anaconda가 아닌 python.org 설치본을 설치한 뒤 다시 실행하세요.
pause
exit /b 1

:failed
echo [문제] 설치에 실패했습니다. 위 오류를 확인하세요. 만들다 만 환경 폴더가 있으면 지우고 다시 실행하세요.
pause
exit /b 1
