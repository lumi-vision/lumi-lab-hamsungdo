@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
rem LUMI 새 컴퓨터 설치: 루트 환경(lumi-venv), 엔진 환경(lumi-engine-venv), .env 두 개(값은 비움), FFmpeg 확인.
rem 이미 있는 환경과 .env는 덮어쓰지 않는다. 웹 환경(web_player\.venv)은 web_player\start.cmd가 처음 실행할 때 만든다.
set "ROOT_VENV=%USERPROFILE%\lumi-venv"
set "ENGINE_VENV=%USERPROFILE%\lumi-engine-venv"
set "TORCH_INDEX=https://download.pytorch.org/whl/cpu"

set "PY=py -3.13"
py -3.13 -c "import sys" >nul 2>&1
if errorlevel 1 set "PY=python"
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

if exist ".env" (
    echo [그대로] 루트 .env가 이미 있어 덮어쓰지 않습니다.
) else (
    copy ".env.example" ".env" >nul || goto failed
    echo [만듦] 루트 .env - 값은 비어 있습니다.
)
if exist "web_player\.env" (
    echo [그대로] web_player\.env가 이미 있어 덮어쓰지 않습니다.
) else (
    copy "web_player\.env.example" "web_player\.env" >nul || goto failed
    echo [만듦] web_player\.env - 값은 비어 있습니다.
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [확인 필요] ffmpeg가 PATH에 없습니다. FFmpeg를 설치하고 bin 폴더를 PATH나 두 .env의 LUMI_B2_FFMPEG_DIR에 넣으세요.
) else (
    echo [OK] ffmpeg
)
where ffprobe >nul 2>&1
if errorlevel 1 (
    echo [확인 필요] ffprobe가 PATH에 없습니다. ffmpeg와 같은 bin 폴더에 있어야 합니다.
) else (
    echo [OK] ffprobe
)

echo.
echo 다음 순서:
echo  1. 두 .env 채우기: 루트 .env의 OPENAI_API_KEY, 그리고 루트 .env와 web_player\.env 모두에 같은 엔진 경로
echo     LUMI_B2_PYTHON=%ENGINE_VENV%\Scripts\python.exe
echo  2. 점검: "%ROOT_VENV%\Scripts\python.exe" scripts\preflight.py
echo  3. PDF 근거 색인을 처음 한 번: setup-pdf-rag.cmd
echo  4. MCP 서버: start-server.cmd
echo  5. 웹플레이어: web_player\start.cmd - 웹 환경은 처음 실행할 때 만들어집니다.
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
