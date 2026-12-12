# LUMI · 광과민성 위험 구간 검출·설명 플레이어 (V2.5)

## 1. 프로젝트 소개 및 문제 정의

빠른 깜박임, 적색 섬광, 줄무늬 같은 영상 자극은 광과민성 발작을 일으킬 수 있다. 시청자는 재생 전에 어느 구간이 위험한지
알기 어렵고, 위험 구간을 피하거나 약하게 볼 방법도 마땅치 않다.

LUMI는 영상의 광과민성 위험 구간을 **규칙 기반 루미 엔진**으로 검출하고, 웹플레이어에서 위험 타임라인·건너뛰기·
부분 감광 보정본을 제공한다. 별도의 설명 계층(MCP 서버)은 근거를 모아 "무엇이 있었고 왜 건너뛰었는지"를 자막과 질의응답으로
설명한다.

- 판정 권한은 엔진에만 있다. 설명 기능(VLM·LLM·RAG·에이전트)은 판정을 바꾸지 않는다.
- 설명이 실패해도 재생·건너뛰기·보정본은 그대로 동작한다.
- 검출되지 않았다고 해서 안전이 보장되는 것은 아니다.

## 2. 주요 기능

- **위험 검출**: 루미 1.0(7개 유형), 루미 1.1(8개 유형, 움직이는 공간 패턴 추가), 루미 1.2(실험 모델)
- **부분 감광 보정**: 감광 후보 0~90%를 같은 엔진으로 재검사하고, 통과한 후보만 보정본으로 제공
- **재생 보조**: 위험 타임라인, 위험 3초 전 건너뛰기 버튼, 원본·보정본·비교 재생
- **건너뛰기 자막**: 건너뛴 장면의 내용(`scene_line`)과 건너뛴 이유(`reason_line`)
- **설명 파이프라인**: 근거 수집(키프레임·패턴 측정·장면 설명·앞뒤 장면) → 불확실성 게이트 → 제한형 보강 에이전트
- **질의응답 챗봇**: 분석 결과·지식그래프·근거 카드(선택: PDF 근거 검색)로 답하고 출처를 함께 제시
- **MCP 인터페이스**: 웹 백엔드용 내부 `/mcp`, 외부 AI용 조회 중심 공개 `/mcp/public`

## 3. 시스템 아키텍처

```mermaid
flowchart LR
  B["브라우저"] -->|HTTP| W["웹 백엔드 :8765<br/>apps/web_player"]
  W -->|"엔진 실행 (별도 프로세스)"| E["공용 엔진<br/>core/engine"]
  W -->|"/mcp (내부)"| M["MCP 서버 :8000<br/>apps/mcp_server"]
  X["외부 AI 클라이언트"] -->|"/mcp/public"| M
  M --> E
  M --> P["설명 파이프라인<br/>core/explanation"]
  P --> K["지식그래프·PDF RAG<br/>knowledge/"]
  P -->|"장면 설명·답변 생성"| O["OpenAI (기본)"]
```

- 웹 백엔드와 MCP 서버는 같은 엔진 패키지(`core/engine`)와 같은 **엔진 결과 캐시·작업 잠금**을 쓴다. 같은 영상·모델·검사 유형·
  모드는 엔진이 한 번만 돈다.
- 세 실행 환경을 분리한다: 웹 환경(`apps/web_player/.venv`), 루트 환경(`lumi-venv`, MCP 서버·설명), 엔진 환경
  (`lumi-engine-venv`, torch). 엔진 코드는 엔진 환경의 별도 프로세스에서만 돈다.
- 자세한 구조: [아키텍처 명세](docs/architecture/01_architecture.md) · [Mermaid 구조도](docs/architecture/architecture.mmd)

### 3.1 계층 책임과 의존 방향

| 계층 | 책임 | 하지 않는 일 |
| --- | --- | --- |
| `apps/` | UI(`web_player/web`), 웹 API(`web_player/backend`), MCP 서버 어댑터(`mcp_server`): 요청을 받아 아래 계층을 부른다 | 판정 규칙, 설명 생성 규칙 보유 |
| `core/engine/` | 판정·보정(루미 1.0·1.1·1.2 실행부, 결과 캐시, 작업 잠금) | 설명, LLM 호출 |
| `core/explanation/` | 근거 수집, 게이트, 보강 에이전트, 건너뛰기 자막, 질의응답 | 판정 변경, 보정 |
| `knowledge/` | 지식그래프 구축·조회, PDF RAG 색인·검색, 연구 근거 원본(`sources/`) | 판정 변경 |
| `shared/` | 앱에 종속되지 않는 공통 규격(`schemas.py`), 경로(`paths.py`), 설정, 미디어 유틸리티 | 앱 정책(화면 규칙, Tool 구성) |
| `config/` | 파이프라인·게이트 정책(`pipeline.yaml`), 표시 정책(`hazard_display.json`) | 코드 |
| `vendor/` | 외부·기존 코어(내장 A1 `vdcorefs`). 그대로 둔다 | - |

의존 방향은 `apps → core/explanation → knowledge → shared`, `apps → core/engine`이다. 아래 계층은 위 계층을 부르지 않는다
(엔진은 표준 라이브러리만 쓰고 앱·설명·지식 계층을 import하지 않는다. `tests/engine/test_lumi_engine.py`의 `test_the_engine_code_moved_unchanged_and_the_package_stays_light`가 확인).
예외로 `shared/media_identity.py`가 `core.engine.digest`를 쓴다. 이런 경계가 모호한 파일(옮기지 않고 후보로만 둔다)은 [아키텍처 명세 §5](docs/architecture/01_architecture.md#5-계층-책임과-의존-방향)에 있다.

## 4. 핵심 설계 원칙

1. **판정은 엔진만**: 측정·VLM·RAG·에이전트·게이트는 판정과 게이트 사유를 바꾸지 않는다. 공개 MCP에는 판정 입력이나
   기준값을 바꾸는 Tool이 없다.
2. **버전 일관성**: 한 작업의 판정·측정·기준값·보정·설명은 같은 엔진 버전이다. 버전이 다르면 다른 작업·다른 캐시 키다.
3. **설명 격리**: MCP 서버·OpenAI가 꺼지거나 실패해도 재생·건너뛰기·보정본은 동작한다.
4. **근거 없는 내용은 만들지 않음**: 근거가 없거나 계산에 실패한 항목은 "확인하기 어려운 항목"으로 사유와 함께 적는다.
5. **제한된 에이전트**: 불확실 구간에서만 정해진 도구 목록 안에서 구간당 최대 6회(`config/pipeline.yaml`) 호출한다.
6. **사실대로 표시**: 미검출은 안전 보증이 아니며, "건너뛰었어요"·"검증된 보정본"은 실제 상태가 확인될 때만 쓴다.

## 5. 기술 스택

| 영역 | 사용 기술 |
| --- | --- |
| 언어·런타임 | Python 3.13 (Windows 10/11) |
| 판정 엔진 | PyTorch(CPU), OpenCV, NumPy, pandas, Pillow, FFmpeg·ffprobe |
| 웹 | FastAPI, Uvicorn, SQLite, HTML·CSS·JavaScript(프레임워크 없음) |
| MCP | MCP Python SDK(Streamable HTTP, 루프백 전용) |
| 설명·생성 | OpenAI Responses API(`gpt-4.1-mini` 기본), pydantic, LangChain Core(프롬프트 템플릿) |
| 지식 | JSON 스냅샷 지식그래프(기본), Neo4j AuraDB(선택, 공식 드라이버) |
| PDF RAG(선택) | PyMuPDF, ONNX Runtime + multilingual-e5-small(로컬 CPU 임베딩), SQLite 색인 |
| 선택 기능 | faster-whisper(대사 추출), llama.cpp + Qwen VL GGUF(로컬 장면 설명) |

## 6. 프로젝트 디렉터리 구조

```text
.
├─ setup.cmd / start.cmd        설치 / 실행 진입점
├─ pyproject.toml, requirements*.txt   메타데이터·pytest 설정, 환경별 의존성(7.1)
├─ apps/
│  ├─ web_player/               웹 프론트엔드(web/), 웹 백엔드(backend/), 자막 MCP(subtitle_mcp/),
│  │                            원격 GPU 워커(colab/, 선택), 웹 테스트(tests/), 웹 의존성·환경변수 예시
│  └─ mcp_server/               내부·공개 MCP 인터페이스와 서버 실행부(main.py, public.py, kg_tools.py, detection.py)
├─ core/
│  ├─ engine/                   루미 판정·보정 엔진(runner/lumi10·lumi11·lumi12), 실행부·결과 캐시·작업 잠금
│  └─ explanation/              근거 수집·게이트·보강 에이전트·자막·질의응답(hazard_subtitles/), 캘리브레이션 도구
├─ knowledge/
│  ├─ graph/                    지식그래프 구축·조회, Neo4j 백엔드
│  ├─ rag/                      PDF 색인·검색
│  └─ sources/                  연구 근거 카드, 그래프 관계 정의(kg_mapping.yaml), 기본 스냅샷(kg_snapshot.json)
├─ shared/                      공통 데이터 규격, 경로(paths.py)·설정, MCP 클라이언트, 미디어 유틸리티
├─ config/                      파이프라인 정책(pipeline.yaml), 표시 정책(hazard_display.json), MCP 레지스트리 예시
├─ vendor/lumi/vdcorefs         내장 A1 코어(패턴 측정 워커·개발용 탐지 경로가 사용)
├─ scripts/
│  ├─ setup/                    실행 전 점검(preflight.py), 환경변수 양식 비밀값 검사
│  ├─ run/                      MCP 서버·웹플레이어 개별 실행, 전체 테스트(run-tests.cmd)
│  └─ knowledge/                지식그래프 빌드·동기화, PDF 색인
├─ tests/                       루트 환경 테스트(engine·explanation·knowledge·mcp·shared), tests/README.md
├─ data/                        실행 중 생성되는 데이터(Git 제외)
├─ media/                       입력 영상(Git 제외)
└─ docs/                        기술 명세
```

`server`라는 같은 이름의 패키지가 둘 있던 구조를 `apps.web_player.backend`와 `apps.mcp_server`로 나눴다. 두 서버 모두
저장소 루트에서 실행하며, 저장소 경로는 `shared/paths.py`에서 정한다. 엔진 패키지(`core/engine`)는 웹 환경에서도
불러오므로 표준 라이브러리만 쓰고 같은 위치를 직접 계산한다.

## 7. 설치 및 실행 방법

필요한 것: Windows 10/11, **python.org 파이썬 3.13**(Anaconda 아님), FFmpeg·ffprobe(원본만 검사할 때도 필요).
지원 파이썬은 실제 새 설치·테스트로 확인한 **3.13**뿐이다(3.13.14, `pyproject.toml`의 `requires-python`). 다른 버전은 확인하지 않았다.
저장소 경로에 공백이나 한글이 있어도 된다.

1. **`setup.cmd`** 실행: 루트 환경(`%USERPROFILE%\lumi-venv`), 엔진 환경(`%USERPROFILE%\lumi-engine-venv`, torch CPU),
   웹 환경(`apps\web_player\.venv`), `.env` 두 개(키·엔진 경로는 비어 있음)를 만들고 FFmpeg를 확인한다. 이미 있는 환경과 `.env`는
   덮어쓰지 않는다.
2. **`.env` 두 개 채우기** (값은 채팅·커밋에 넣지 않는다)

   | 파일 | 이름 | 내용 |
   | --- | --- | --- |
   | `.env` | `OPENAI_API_KEY` | 장면 설명·건너뛰기 자막 문장·챗봇 답변. 없으면 이 기능만 꺼진다 |
   | `.env` **와** `apps\web_player\.env` | `LUMI_B2_PYTHON` | 엔진 환경의 `python.exe`. **두 파일에 같은 경로** |
   | `apps\web_player\.env` | `LUMI_PIPELINE_MCP_URL` | 양식 기본값 `http://127.0.0.1:8000/mcp`(MCP 서버 포트를 바꿨으면 그 포트). 비우면 웹이 루트 MCP 서버에 붙지 않아 설명 파이프라인·챗봇·건너뛰기 자막이 꺼진다(판정·재생은 된다). 점검에서 알려 준다 |
   | `.env` **와** `apps\web_player\.env` | `LUMI_B2_FFMPEG_DIR` | FFmpeg가 PATH에 없을 때만, 그 `bin` 폴더 |
   | `.env` | `LUMI_KG_BACKEND`, `NEO4J_*` | 선택. 비우면 지식그래프는 json 스냅샷 |

3. **실행 전 점검**: 항목별 OK/문제와 고치는 방법을 보여 준다(값은 출력하지 않는다).

   ```powershell
   & "$env:USERPROFILE\lumi-venv\Scripts\python.exe" scripts\setup\preflight.py
   ```

4. **`start.cmd`** 실행: MCP 서버(`http://127.0.0.1:8000/mcp`)를 새 창에서 켜고, 웹플레이어(`http://127.0.0.1:8765/`)를 연다.
   따로 켤 때는 `scripts\run\start-mcp-server.cmd`, `scripts\run\start-web-player.cmd`.

선택 단계

- **PDF 근거 색인**: PDF 원문은 라이선스 때문에 저장소에 없다. 적법하게 확보한 PDF를
  `data\hazard_subtitles\pdf_rag\papers`에 둔 경우에만 `scripts\knowledge\index-pdfs.cmd`를 실행한다. 없으면 챗봇은 근거 카드로만 답한다.
- **지식그래프**: 원본(`knowledge/sources/`)을 고친 뒤 `python scripts\knowledge\kg_build.py`로 스냅샷을 다시 만든다
  (`--check`: 커밋된 스냅샷이 원본과 같은지). Neo4j를 쓸 때는 `.env`에 `LUMI_KG_BACKEND=neo4j`와 `NEO4J_*`를 넣고
  `python scripts\knowledge\kg_sync.py`로 스냅샷을 옮긴다(`--dry-run`, `--check`).
- **외부 AI 연결**: MCP 클라이언트에 Streamable HTTP 주소 `http://127.0.0.1:8000/mcp/public`을 등록한다. 공개 Tool은
  `list_models`, `start_detection`, `get_detection_status`, `get_detection_result`, `start_pipeline_analysis`,
  `get_pipeline_status`, `get_pipeline_result`, `get_segment_evidence`, `ask_hazard_question`, `kg_trace`,
  `kg_compare_versions`, `kg_get_sources`다. 영상은 `LUMI_ALLOWED_DIRS`(기본 `media`, `data/web_player/videos`,
  `data/lumi-corrected`) 안의 것만 읽는다.
- **대사 추출·로컬 Qwen VLM**: `config/pipeline.yaml`의 `evidence.transcript`, `vlm.backend: qwen_llama`와
  [requirements-optional.txt](requirements-optional.txt). 기본은 꺼져 있다.
- **Git 훅**: `git config core.hooksPath .githooks`로 켜면 `.env.example` 양식에 실제 값이 들어간 커밋을 막는다.

### 7.1 의존성 파일과 실행 환경

세 실행 환경은 합치지 않는다. 버전을 한꺼번에 올리지 않는다.

| 파일 | 설치 대상 | 역할 |
| --- | --- | --- |
| `pyproject.toml` | - | 프로젝트 메타데이터(서비스 버전 V2.5 = `2.5.0`), 지원 파이썬 버전, 루트 pytest 설정·marker. 설치용 패키지 정의는 아니다 |
| `requirements.txt` | 루트 환경 `lumi-venv` | MCP 서버·설명 파이프라인·지식그래프·PDF RAG (`mcp==2.3.0`, OpenCV, ONNX Runtime, PyMuPDF, neo4j) |
| `requirements-engine.txt` | 엔진 환경 `lumi-engine-venv` | 루미 판정·보정 엔진 (`torch` CPU, `numpy==2.4.6`, OpenCV headless, pandas, Pillow) |
| `requirements-optional.txt` | 루트 환경(선택) | 대사 추출(faster-whisper) 등 기본으로 꺼진 기능 |
| `apps/web_player/requirements.txt` | 웹 환경 `apps\web_player\.venv` | 웹 백엔드 (FastAPI, Uvicorn, `mcp==1.30.0`) |
| `requirements-dev.txt`, `apps/web_player/requirements-dev.txt` | 루트·웹 환경 | 각 환경 의존성 + 테스트 도구(pytest). [tests/README.md](tests/README.md) |

환경을 나눈 이유

- **MCP SDK**: 루트 MCP 서버는 `mcp==2.3.0`, 웹 백엔드는 `mcp==1.30.0` 클라이언트를 쓴다. 두 버전은 한 환경에 함께 설치할 수 없다.
- **PyTorch·NumPy**: 엔진만 torch가 필요하고, torch와 맞춘 `numpy==2.4.6`을 고정한다. 루트·웹 환경에는 torch를 넣지 않는다
  (엔진은 별도 프로세스로만 돈다).
- **OMP 중복**: Anaconda 기반 환경에서 torch를 쓰면 Intel OpenMP 런타임(`libiomp5md.dll`)이 두 벌 올라와
  `OMP Error #15`로 멈춘다. 엔진 환경은 python.org 파이썬의 venv로 만든다(`setup.cmd`가 확인).

### 7.2 테스트

```powershell
scripts\run\run-tests.cmd
```

루트 환경 → 웹 환경 → 화면 JS 순서로 기본 테스트를 돌리고, 하나라도 실패하면 종료 코드 1로 끝난다. 기본 테스트는 API 키·PDF·Neo4j·GPU
없이 돌고 비용이 들지 않는다. 테스트 의존성 설치, marker, 선택 테스트 켜는 법: [tests/README.md](tests/README.md).

## 8. 기술 명세

[기술 명세 목차](docs/README.md)

- [아키텍처 및 안전 경계](docs/architecture/01_architecture.md)
- [데이터 계약](docs/specifications/02_e2e_contract.md) · [파이프라인 데이터 계약](docs/specifications/pipeline_schema.md)
- [MCP Tool 명세](docs/specifications/03_mcp_tools.md) · [외부 접근 정책](docs/specifications/12_external_access.md)
- [플레이어 및 자막](docs/specifications/04_caption_player.md) · [웹플레이어 API 명세](docs/specifications/web_player_api.md)
- [에이전트 실행 정책](docs/specifications/05_agent_harness.md) · [불확실성 게이트 정책](docs/specifications/08_confidence_gate_policy.md)
- [근거 및 지식 설계](docs/specifications/06_evidence_knowledge.md) · [지식그래프](docs/specifications/13_knowledge_graph_neo4j.md)
- [명칭 대응표](docs/specifications/00_naming_map.md) · [검증 현황](docs/evaluation/validation_status.md)

## 9. 연구 근거 및 시스템 한계

**연구 근거**: 판정 기준과 설명은 광과민성 관련 표준·연구 문헌(ITU-R BT.1702, W3C WCAG 이해 문서, Harding & Harding,
Wilkins et al., Fisher et al. 등)을 근거 카드로 정리한 지식그래프(`knowledge/sources/`)에 연결된다. 출처와 재배포 조건 확인
대상은 [출처와 라이선스 확인 대상](docs/references/sources_and_licenses.md)에 있다. 가져온 코드의 출처는
`core/engine/SOURCE.md`, `apps/web_player/SOURCE.md`, `vendor/lumi/SOURCE.md`에 있다.

**시스템 한계**

- 루미 엔진은 규칙 기반이며 의료 진단 도구가 아니다. 미검출은 안전 보증이 아니다.
- 루미 1.2는 실험 모델이다. CUDA GPU와 CuPy가 필요하고, 설명 파이프라인(장면 설명·건너뛰기 자막)을 지원하지 않는다.
- 장면 설명·답변 생성은 외부 API(OpenAI)에 의존하며, 위험 구간의 축소 프레임을 전송한다. 키가 없거나 한도를 넘으면
  설명 없이 위험 유형만 표시한다.
- CNN 탐지 확장은 코드만 있고 기본 설정에서 꺼져 있다(가중치 미포함).
- 서버는 로컬 루프백 전용이다. 다중 사용자 배포 구성은 제출본에 없다.
- 논문 PDF, API 키, 생성 데이터, 원본 영상, 분석 캐시는 제출본에 포함하지 않는다.
