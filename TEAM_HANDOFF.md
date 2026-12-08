# 함승도 LUMI 작업 공유

기준일: 2026-11-29

업로드 대상: **lumi-vision/lumi-lab-hamsungdo**
목적: 팀원이 현재 구현 범위와 연결 지점을 이해하고, 자신의 PC에서 실행·검증할 수 있도록 정리한다.

> **V2.5 갱신:** 지금 서비스는 `web_player/` 웹플레이어 + 루트 MCP 서버(설명 파이프라인 `lumi_pipeline/`)다. 위험 구간의 장면 설명·건너뛰기 자막 문장·챗봇 답변은 OpenAI `gpt-4.1-mini`가 기본이고(키는 루트 `.env`의 `OPENAI_API_KEY`), Gemini는 `vlm.backend: gemini`로 고르는 선택 백엔드다. 아래 1~8절은 기준일의 PySide6 플레이어 구조다. PySide6 플레이어의 일반 장면 설명·위험 경고 자막의 장면 설명·유형 설명 생성·장면을 골라 묻는 질문은 아직 Gemini를 쓴다. 진행 단계는 `docs/spec/docs/07_implementation_validation.md` §2, 웹 변경은 `web_player/SOURCE.md`에 있다.

## 1. 이 저장소에서 확인할 수 있는 것

Windows 로컬 영상 플레이어에 MCP 분석 서버를 연결한 실험 프로젝트다.
현재 기능은 세 가지 흐름으로 나뉜다.

| 흐름 | 동작 | 주요 코드 |
| --- | --- | --- |
| 일반 장면 설명 | 장면 전환 감지 → 대표 이미지 추출 → Gemini 설명 → 시간축 검증·자막 | `server/agent.py`, `server/scenes.py`, `server/features/vlm.py` |
| 위험 구간 경고 | 로컬 LUMI 엔진 검출 → 위험 구간 이미지 설명 → 시작 3초 전부터 경고 자막 | `server/hazard_subtitles/service.py`, `detector.py`, `player/timeline.py` |
| 위험 유형·장면 질문 | Gemini의 도구 선택 → 영상 집계·복수 구간 기록·그래프 근거 검색 → 답변과 조회 기록 | `server/hazard_subtitles/chat.py`, `video_chat.py`, `rag_generator.py`, `pdf_rag.py` |

**직접 추가한 부분:** 플레이어, MCP 입출력, 비동기 작업·캐시, 모델 어댑터, 오케스트레이터,
위험 검출 엔진 호출 어댑터, 경고 자막, 유형 설명·질문·검색 UI.

**가져온 부분:** 위험 판정 코어는 팀의 LUMI 엔진을 고정 버전으로 포함했다.
원본은 `lumi-vision/lumi-lab-rockrovks`의 `Fullscreen/A1/vdcorefs/`,
기준 커밋은 `8f70d413b7cece00bf310158c836dff6dc46359f`다.
출처와 로컬 확장은 [vendor/lumi/SOURCE.md](vendor/lumi/SOURCE.md)에 기록했다.
이 원본 저장소에 코드를 푸시하는 구조가 아니라, **함승도 저장소 안의 vendor 복사본을 호출**한다.

FFmpeg·Qt Multimedia·MCP Python SDK·LangChain의 `ChatPromptTemplate`을 활용한다. 생성 모델은 웹플레이어 경로가 OpenAI Responses API(기본), PySide6 경로가 Gemini API다.
`ChatPromptTemplate`은 메시지 구성에 사용하며, PySide6 경로의 모델 호출은 Gemini HTTP 어댑터가 수행한다.

## 2. 전체 연결 구조

```text
사용자 PC
  PySide6 플레이어
    └─ MCP 클라이언트 ── Streamable HTTP ── 로컬 MCP 서버 (:8000/mcp)
                                             ├─ 일반 장면 설명 Agent
                                             │   ├─ FFmpeg 메타데이터·전환 감지
                                             │   ├─ JPEG 추출
                                             │   └─ Gemini API → 시간축 검증
                                             ├─ 위험 자막 서비스
                                             │   ├─ 별도 Python 프로세스 → vendor LUMI 엔진
                                             │   ├─ 대표 JPEG → Gemini 짧은 설명
                                             │   └─ 위험 시작 3초 전 예고
                                             ├─ 위험 유형·장면 질문
                                             │   ├─ 저장된 검출 측정값
                                             │   ├─ JSON 정의·근거 카드
                                             │   ├─ 선택적 로컬 PDF 의미 검색
                                             │   └─ Gemini 답변 또는 검색 근거 표시
                                             └─ SQLite·JSON·프레임·검색 기록 저장
```

영상 경로 해석·재생·위험 검출·검색은 로컬에서 수행한다.
Gemini를 사용하는 경로에서는 대표 이미지 또는 질문·검색 근거가 외부 API로 전달된다.
원본 영상 전체를 Gemini에 업로드하는 방식은 아니다.

장면 전환 감지·프레임 추출은 MCP 서버 안의 Python 함수다.
`local::detect_scenes` 같은 표기는 Agent 단계의 이름이며, 각각 독립 MCP RPC로 노출한 것은 아니다.
외부 MCP는 `config/mcp_servers.example.json`을 참고해 등록하고, 이름·허용 도구·실행 경로로 연결한다.
아직 임의의 외부 MCP나 범용 자율 에이전트를 자동 연결하는 구현은 아니다.

위험 장면 채팅은 별도 경로다. 현재 분석 ID와 선택한 장면들을 `ask_hazard_question`으로 전달한다.
Gemini가 중간 결과를 읽고 영상 집계·장면 기록·그래프/PDF 근거 검색 중 다음 동작을 선택한다.
`video_chat.py`의 도구는 이 MCP 호출 내부에서 실행하며, 각각을 독립 MCP RPC로 노출하지 않는다.
채팅의 **에이전트 조회 기록**과 MCP 응답의 `agent_steps`에서 실제 조회를 확인한다.
질문당 최대 6회 모델 호출·95초 제한이 있으며, 모델 연결과 일일 한도를 기존 위험 설명 기능과 공유한다.

## 3. 새 PC에서 실행

Windows, Python 3.11 이상을 기준으로 한다. 깊은 OneDrive 경로의 가상환경·DB 쓰기 문제가 있어
소스와 실행 환경·데이터를 분리하는 구성을 권한다. 관리자 권한을 기본 전제로 하지 않는다.

```powershell
git clone https://github.com/lumi-vision/lumi-lab-hamsungdo.git
cd lumi-lab-hamsungdo
python -m venv "$env:USERPROFILE\lumi-venv"
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pip install -r requirements.txt
Copy-Item .env.example .env
```

이미 `.env`가 있다면 덮어쓰지 않는다. 웹플레이어 서비스는 루트 `.env`에 `OPENAI_API_KEY`를 넣는다. 아래 Gemini 항목은 PySide6 플레이어용이다. 파일에서 아래 항목을 자기 환경에 맞게 설정한다.

```dotenv
LUMI_ALLOWED_DIRS=media
LUMI_DATA_DIR=${LOCALAPPDATA}/LUMI/data
LUMI_CAPTION_BACKEND=gemini
LUMI_MODEL_VERSION=
LUMI_GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=본인_키
LUMI_GEMINI_FREE_PROJECT_CONFIRMED=false
LUMI_DETECTOR_PYTHON=
LUMI_DETECTOR_DEVICE=cpu
```

- 키와 실제 `.env`는 공유하지 않는다. 예제 파일의 모델 이름은 현재 코드 기본값이며 계정의 사용 가능 여부는 별도 확인한다.
- `LUMI_ALLOWED_DIRS`는 세미콜론으로 여러 영상 폴더를 지정할 수 있다.
- `LUMI_DETECTOR_PYTHON`이 비어 있으면 사용자 홈의 `lumi-detector-venv/Scripts/python.exe`를 사용한다.
- `LUMI_GEMINI_FREE_PROJECT_CONFIRMED`는 프로젝트의 Free Tier·결제 미연결 상태를 직접 확인한 후 설정한다.
  위험 설명 서비스는 미확인 시 실제 AI 호출을 비활성화한다. 키만으로 요금 상태를 검증하는 기능은 아니다.
- 위 확인 플래그와 일일 제한은 **위험 자막·유형 RAG·질문 경로**의 설정이다.
  일반 장면 설명 Agent의 Gemini 호출까지 무료로 보장하거나 일괄 차단하는 스위치는 아니다.

### 위험 검출용 별도 환경

위험 검출은 메인 GUI 환경과 분리된 Python 프로세스에서 실행한다.
별도 환경에는 `torch`, `numpy`, `pandas`, `opencv-python`이 필요하다.
기존 팀 검출 환경이 있으면 `LUMI_DETECTOR_PYTHON`에 해당 Python 실행 파일을 지정하면 된다.

CPU 환경을 새로 만드는 예:

```powershell
python -m venv "$env:USERPROFILE\lumi-detector-venv"
& "$env:USERPROFILE\lumi-detector-venv\Scripts\python.exe" -m pip install torch --index-url https://download.pytorch.org/whl/cpu
& "$env:USERPROFILE\lumi-detector-venv\Scripts\python.exe" -m pip install numpy pandas opencv-python
```

이는 환경 생성 예시이며 모든 버전 조합을 검증한 잠금 파일은 아니다.
이번 공유 시점의 검출 환경은 Python 3.14.6, PyTorch 2.13.0+cpu, OpenCV 5.0.0,
NumPy 2.4.6, pandas 3.0.3이다. 메인 플레이어 환경은 Python 3.13.14다.
본인의 Python에 맞는 CPU 휠이 설치되는지 확인한다.

### 서버·플레이어

1. `start-server.cmd`를 실행하고 창을 유지한다.
2. `start-player.cmd`를 실행한다.
3. `MCP 연결됨`을 확인하고 `media` 폴더의 영상을 연다.
4. 로컬 위험 검출이 자동 시작된다. 일반 장면 설명은 해당 분석 버튼으로 요청한다.
5. 위험 결과가 있으면 예고 자막과 유형 설명을 확인하고, `이 장면 질문하기` 또는 `@장면`으로 질문한다.

서버 연결만 확인하려면:

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m player.check_connection
```

`http://127.0.0.1:8000/mcp`는 웹페이지가 아니라 MCP 통신 주소다.
서버가 이미 동작 중이면 새 인스턴스가 저장소를 중복 복구하지 않도록 시작 확인 로직을 둔다.
서버 미연결이나 AI 키 미설정이어도 기본 재생은 사용할 수 있다.

## 4. RAG·PDF 검색을 구분해서 보기

| 자료 | 검색 방식 | 용도 |
| --- | --- | --- |
| `config/hazard_knowledge.json` | 유형 → 정의 → 출처 연결 탐색 | 위험 유형의 일반적인 뜻 |
| `config/hazard_research.json` | 질문·유형에 맞는 구현 기준·근거 카드 조회 | 유형 질문과 특정 구간 측정값 설명 |
| 로컬 PDF 색인 | multilingual-e5-small 양자화 ONNX·CPU 임베딩과 SQLite 검색 | 원문 단락·페이지가 있는 문헌 근거 |

정적 JSON 파일만 읽는 조회와, 검색 자료를 생성 모델(웹플레이어는 OpenAI, PySide6 장면 질문은 Gemini)에 전달하는 생성 요청은 다른 경로다.
장면 질문은 저장된 `job_id`, `event_id`, 측정값을 함께 사용한다.
검색 자료가 없거나 AI를 사용할 수 없으면 근거가 있는 범위의 조회 결과를 표시한다.
없는 PDF 페이지를 생성해 붙이지 않는다.

PDF 검색은 선택 사항이다. PDF·모델·SQLite 색인은 Git에 포함하지 않는다.
`setup-pdf-rag.cmd`가 CPU 임베딩 모델과 등록 PDF를 준비한다.
`config/pdf_evidence.json`에 판본 해시가 등록되어 있으며, 자동 다운로드 링크가 없는 논문은
접근 가능한 원문을 준비하고 `setup-pdf-rag.cmd --pdf "원문경로.pdf"`처럼 전달한다.
등록 판본이 다르거나 모든 유형을 뒷받침할 원문이 부족하면 색인 구성이 실패할 수 있다.
색인이 없을 때도 JSON 근거 카드 기반 경로는 사용할 수 있다.

유형 RAG 요청·검색·응답 예시는 [examples/rag_trace_example.json](examples/rag_trace_example.json),
설명은 [HAZARD_TYPE_KNOWLEDGE.md](HAZARD_TYPE_KNOWLEDGE.md)에 있다.

## 5. MCP 도구

`server/main.py`에서 15개 도구를 등록한다. 입력·출력 스키마는 실제 `tools/list`로 조회한다.

| 구분 | 도구 |
| --- | --- |
| 일반 분석 | `get_capabilities`, `list_agent_tools`, `start_analysis`, `get_job_status`, `get_analysis_result`, `cancel_analysis` |
| 위험 자막 | `get_hazard_subtitle_capabilities`, `start_hazard_subtitle_analysis`, `get_hazard_subtitle_status`, `get_hazard_subtitle_result`, `cancel_hazard_subtitle_analysis` |
| 유형·질문·기록 | `get_hazard_type_explanations`, `generate_hazard_type_explanations`, `ask_hazard_question`, `get_hazard_rag_trace` |

일반 분석과 위험 자막은 작업 저장소·결과 계약이 다르므로 같은 `job_id`라고 가정하지 않는다.
모든 영상 시간은 원본 기준 정수 ms, 구간은 시작 포함·종료 제외다.
재생·Seek는 메모리의 타임라인을 조회하며 그때마다 AI를 다시 부르지 않는다.

## 6. 팀에서 수정할 위치

- 플레이어·채팅 UI: `player/ui.py`, `player/hazard_chat.py`, `player/timeline.py`
- MCP 공개 계약: `server/main.py`, `shared/schemas.py`, `server/hazard_subtitles/contracts.py`
- 일반 분석 순서·모델: `server/agent.py`, `server/features/`, `server/scenes.py`
- 외부 MCP: `server/mcp_registry.py`, `config/mcp_servers.example.json`
- 위험 엔진 교체·호출: `server/hazard_subtitles/detector.py`, `detector_worker.py`, `vendor/lumi/SOURCE.md`
- 위험 구간·경고·캐시·요청 제한: `server/hazard_subtitles/service.py`
- 유형 정의·검색 근거: `config/hazard_knowledge.json`, `config/hazard_research.json`
- RAG 메시지·생성: `server/hazard_subtitles/rag_generator.py`
- PDF 판본·색인·검색: `config/pdf_evidence.json`, `index_pdfs.py`, `pdf_rag.py`

공통으로 쓰는 계약을 바꾸면 대응하는 UI·MCP 클라이언트·테스트를 함께 확인한다.
검출 엔진은 고정 버전과 로컬 확장을 구분해 기록하고, 새 원본을 가져올 때 측정값·시간축 회귀 테스트를 실행한다.
문헌 설명과 실제 구현의 임계값·판정 조건이 같다고 가정하지 않는다.

## 7. 현재 범위와 후속 과제

구현된 위험 검출은 가져온 연구용 엔진과 어댑터의 실행 결과다. 안전 인증이나 의료적 판단을 제공하지 않는다.
위험 구간을 감지했다고 해서 생성 모델(OpenAI·Gemini)이 위험성을 판정한 것은 아니다. 생성 모델은 장면·유형·근거를 설명만 한다.
일반 장면 설명과 위험 장면 설명은 대표 정지 이미지 기반이며 움직임·음성 전체를 이해하는 분석은 아니다.

Shot-by-Shot 맥락 처리, 로컬 Qwen·SmolVLM, Colab, 영상 보정·위험 영역 오버레이는 아직 구현하지 않았다.
Colab은 사용자가 **“코랩한다!!!”**라고 명시적으로 재개할 때까지 보류한다.
외부 MCP는 등록·허용 도구 기반 연결 구조이며 LLM이 임의의 도구를 선택하는 범용 자율 Agent는 아니다.

## 8. 검증과 공유 파일

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q
```

실제 OpenAI·Gemini 과금 호출 없이 합성 영상·가짜 API 응답·로컬 MCP 테스트 서버로 검증할 수 있다.
별도 검출 Python 환경, Windows 심볼릭 링크 권한, PDF 원문·색인이 필요한 검증은 환경에 따라 건너뛸 수 있다.
이번 업로드 직전의 실제 실행 결과는 [TEST_RESULTS.md](TEST_RESULTS.md)의 2026-11-29 절에 기록한다.
과거의 테스트 수와 현재 전체 테스트 수를 구분해서 확인한다.

업로드에는 코드·공통 설정 예제·근거 목록·테스트·문서만 포함한다.
실제 `.env`, API 키, 영상, 분석 DB·JSON·프레임, PDF 원문·다운로드 모델·개인 외부 MCP 설정은 제외한다.
GitHub 저장소에는 기존 초기 커밋을 보존하고 이 작업을 추가한다.
다른 팀원 저장소나 이전 개인 백업 저장소에는 이번 변경을 푸시하지 않는다.
