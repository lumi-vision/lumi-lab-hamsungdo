# LUMI · 광과민성 위험 구간 검출·설명 플레이어 (V2.5)

영상에서 광과민성 위험 구간(휘도·적색 플래시, 빠른 장면 전환, 공간 패턴 등)을 **루미 규칙 엔진**이 판정하고,
웹플레이어가 그 구간을 건너뛰기·보정본·위험 타임라인으로 보여 줍니다. 루트 MCP 서버의 설명 파이프라인이 구간마다
근거를 모아 건너뛰기 자막과 챗봇 답변을 만들고, 지식그래프가 기준·근거 출처를 연결합니다.

- **판정은 엔진만** 합니다. 장면 설명(VLM)·챗봇·에이전트·외부 AI는 판정을 바꾸지 않고 설명만 합니다.
- 검출되지 않았다고 안전이 보증되는 것은 아닙니다(공개 응답의 `notice`).
- 명세: [docs/spec/docs](docs/spec/docs) (V2.5). 남은 작업: [docs/post_demo_backlog.md](docs/post_demo_backlog.md).

## 지금 구조

원본: [docs/architecture.mmd](docs/architecture.mmd)

```mermaid
flowchart TB
  user(["사용자 · 브라우저<br/>업로드 · 재생 · 건너뛰기 · 챗봇"])
  extai(["외부 AI 클라이언트<br/>공개 MCP Tool 사용"])

  subgraph WEB["웹 백엔드 · FastAPI :8765 (web_player/server)"]
    direction TB
    jobs["분석 작업 관리<br/>업로드 · 검사 범위 선택"]
    store[("작업 · 결과 저장<br/>Prediction · 보정본")]
    correct["보정<br/>부분 감광 후보 → 같은 엔진으로 재검사<br/>통과한 후보만 제공"]
    display["표시 정책<br/>hazard_display.json<br/>정적·동적 → 공간 패턴<br/>교집합 → 휘도 플래시 + 빠른 장면 전환"]
    adapter["MCP 어댑터 (MCP 클라이언트)<br/>① 원본 검사 직후 ② 건너뛰기 ③ 챗봇"]
  end

  subgraph ENG["판정 계층"]
    direction TB
    lumi["E2E 공용 모듈 lumi_engine<br/>캐시 키: 영상 sha256 + model_id + 검사 유형 + 모드<br/>EngineResult → Prediction · detections"]
    e10["루미 1.0<br/>7개 유형"]
    e11["루미 1.1<br/>8개 유형 (+움직이는 공간 패턴)"]
  end

  subgraph MCP["루트 MCP 서버 · :8000 (server.main)"]
    direction TB
    ep["/mcp<br/>내부용 · 127.0.0.1 전용"]
    eppub["/mcp/public<br/>공개용 · 조회 Tool만 허용"]

    subgraph PIPE["설명 파이프라인 (lumi_pipeline)"]
      direction TB
      ev["근거 수집<br/>키프레임 · 측정값 · VLM 장면 설명 · 인접 장면<br/>(선택: 대사 추출 faster-whisper)"]
      gate{"불확실 게이트<br/>VLM_LOW_INFO<br/>NEAR_CRITERIA ±10%"}
      agent["SegmentAgent<br/>추가 근거 탐색 (최대 6회)"]
      sub["SkipSubtitle<br/>scene_line 80자 · reason_line 60자"]
      warn["warning_line<br/>유형 템플릿만 (LLM·장면 정보 없음)"]
    end

    subgraph QA["챗봇 Q&A · ask_hazard_question"]
      direction TB
      q1["① 모아 둔 근거"]
      q2["② 지식그래프 경로 탐색<br/>기준 · 위험 이유(왜 위험한가)"]
      q3["③ PDF 검색 (그래프에 연결된 문서만)"]
      q4["④ 답변 + 출처<br/>역할: 근거 / 참고 / 대조"]
    end

    kgapi["KnowledgeGraph 인터페이스<br/>kg_trace · kg_compare_versions · kg_get_sources<br/>(원본 Cypher 노출 없음)"]
  end

  subgraph DATA["외부 API · 데이터"]
    direction TB
    openai["VLM·LLM: OpenAI gpt-4.1-mini (기본)<br/>선택: 로컬 Qwen (qwen_llama)<br/>키는 루트 .env만"]
    pdf[("PDF 근거 색인<br/>evidence.sqlite3 · 로컬 임베딩")]
    subgraph KG["지식그래프"]
      direction TB
      src["원본 (정답)<br/>kg_mapping.yaml · hazard_research.json<br/>pdf_evidence.json · 엔진 config.py<br/>규칙 · 기준 · 근거 카드 · 위험 이유"]
      snap[("kg_snapshot.json<br/>기본 백엔드")]
      neo[("Neo4j AuraDB<br/>선택 백엔드 · 시각화")]
    end
  end

  rules["원칙<br/>① 판정은 엔진만 · MCP는 판정 권한 없음<br/>② 설명이 실패해도 재생·건너뛰기는 동작<br/>③ 엔진 버전별로 값·설명 분리"]:::note

  user -->|"HTTP"| jobs
  display --> user
  jobs --> lumi
  correct -->|"재검사"| lumi
  lumi --> e10
  lumi --> e11
  lumi -->|"Prediction"| store
  store --> correct
  store -->|"detections"| adapter

  adapter -->|"JSON-RPC"| ep
  ep --> ev
  ep -->|"유형만"| warn
  ev --> gate
  gate -->|"확실"| sub
  gate -->|"불확실"| agent
  agent --> sub
  ev -->|"장면 설명"| openai
  sub -->|"자막 · 장면 설명"| adapter

  ep --> q1
  q1 --> q2
  q2 --> q3
  q3 --> q4
  q2 --> kgapi
  q3 --> pdf
  q4 -->|"답변 생성"| openai
  q4 -->|"답변"| adapter

  extai -->|"MCP"| eppub
  eppub -->|"판정 결과 조회"| lumi
  eppub -->|"공개 지식그래프 Tool"| kgapi

  src -->|"kg_build.py"| snap
  snap -->|"kg_sync.py"| neo
  kgapi -->|"json"| snap
  kgapi -->|"neo4j"| neo

  classDef note fill:#FAEEDA,stroke:#BA7517,color:#633806
```

| 폴더 | 역할 |
| --- | --- |
| `web_player/` | 웹플레이어(FastAPI `:8765`): 업로드, 분석·보정, 건너뛰기, 위험 타임라인, 챗봇 |
| `server/` | 루트 MCP 서버(`:8000`): 내부 `/mcp`, 공개 `/mcp/public`, 검출 Tool, 지식그래프 Tool |
| `lumi_engine/` | 루미 엔진 실행부(1.0·1.1, 실험 1.2). 엔진 환경(`LUMI_B2_PYTHON`)의 별도 프로세스, 결과 캐시·작업 잠금 |
| `lumi_pipeline/` | 설명 파이프라인: 근거 수집 → 불확실 게이트 → 보강 에이전트 → 건너뛰기 자막, 질의응답 |
| `config/` | 지식그래프 원본·스냅샷, 유형 표시 이름(`hazard_display.json`), PDF 근거 목록 |
| `player/`, `vendor/lumi/`, `start-player.cmd` | **개발용**(옛 PySide6 플레이어와 내장 A1 코어). 서비스에는 쓰지 않습니다 |
| `docs/` | 명세(`docs/spec/`), 구조도(`architecture.mmd`), 백로그·질문 목록. 옛 작업 문서는 `docs/archive/` |

## 새 컴퓨터 설치 순서

필요한 것: Windows 10/11, **python.org 파이썬 3.13**(Anaconda 아님), FFmpeg·ffprobe(원본만 검사할 때도 필요).

1. **`setup.cmd`** 실행: 루트 환경(`%USERPROFILE%\lumi-venv`), 엔진 환경(`%USERPROFILE%\lumi-engine-venv`,
   [requirements-engine.txt](requirements-engine.txt)), `.env` 두 개(값은 비어 있음)를 만들고 FFmpeg를 확인합니다.
   이미 있는 환경과 `.env`는 덮어쓰지 않습니다. 웹 환경(`web_player\.venv`)은 5번의 `start.cmd`가 처음 실행할 때 만듭니다.
2. **`.env` 두 개 채우기**(값은 채팅·커밋에 넣지 않습니다).

   | 파일 | 이름 | 내용 |
   | --- | --- | --- |
   | 루트 `.env` | `OPENAI_API_KEY` | 장면 설명·건너뛰기 자막 문장·챗봇 답변(OpenAI `gpt-4.1-mini`). 없으면 이 기능만 꺼집니다 |
   | 루트 `.env` **와** `web_player/.env` | `LUMI_B2_PYTHON` | 엔진 환경의 `python.exe`. **두 파일에 같은 경로** |
   | 루트 `.env` **와** `web_player/.env` | `LUMI_B2_FFMPEG_DIR` | FFmpeg가 PATH에 없을 때만, 그 `bin` 폴더 |
   | 루트 `.env` | `LUMI_KG_BACKEND`, `NEO4J_*` | 선택. 비우면 지식그래프는 json |

   MCP 서버도 엔진을 직접 돌리므로(명세 12 P3) 엔진 경로는 루트와 `web_player` 두 `.env` 모두에 있어야 합니다.
3. **실행 전 점검**: 항목별 OK/문제와 고치는 방법을 보여 줍니다(값은 출력하지 않음).

   ```powershell
   & "$env:USERPROFILE\lumi-venv\Scripts\python.exe" scripts\preflight.py
   ```

   파이썬 버전, ffmpeg·ffprobe, 두 `.env`의 키·엔진 경로와 두 경로가 같은지, 엔진 import, `libiomp5md.dll` 중복,
   8000·8765 포트를 봅니다.
4. 선택 **`setup-pdf-rag.cmd`**: 챗봇의 PDF 근거 검색 색인. PDF 원문은 라이선스 때문에 git에 없으므로, 팀에서
   `data/hazard_subtitles/pdf_rag` 폴더를 받은 경우에만 실행합니다(없으면 건너뛰기, 챗봇은 근거 카드로만 답함).
5. **`start-server.cmd`**(MCP 서버 `http://127.0.0.1:8000`) → **`web_player\start.cmd`**(웹플레이어 `http://127.0.0.1:8765/`).

## 외부 AI 연결 (공개 MCP)

외부 AI 클라이언트는 `http://127.0.0.1:8000/mcp/public`(Streamable HTTP)에 붙습니다. 내부용 `/mcp`와 같은 서버이고, 공개
Tool 12개만 있습니다: `list_models`, `start_detection`, `get_detection_status`, `get_detection_result`,
`start_pipeline_analysis`, `get_pipeline_status`, `get_pipeline_result`, `get_segment_evidence`, `ask_hazard_question`,
`kg_trace`, `kg_compare_versions`, `kg_get_sources`.

- 응답마다 `decision_authority`(판정한 엔진)·`engine_version`·`notice`가 붙고, 설명 결과에는 `explanation_note`가 붙습니다.
- 위험 유형은 엔진 이름(`hazard_types`) 그대로 두고, 유형마다 표시 이름 `display`를 함께 줍니다
  (예: 교집합 → "휘도 플래시 + 빠른 장면 전환", 정적 공간 패턴 → "공간 패턴").
- `start_detection(analysis_mode="verify")`의 보정본은 `data/lumi-corrected/<작업 ID>/`에 만들어집니다(기본 허용 폴더).
- 영상은 `LUMI_ALLOWED_DIRS`(기본 `media`, `web_player/data/videos`, `data/lumi-corrected`) 안의 것만 읽습니다.

확인 스크립트(서버가 켜져 있어야 함):

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" scripts\try_public_mcp.py
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" scripts\try_public_mcp.py --video "<허용 폴더 안 영상>"
```

`--pipeline`·`--ask`를 더하면 서버 설정에 따라 OpenAI를 부르고 하루 요청 한도(`LUMI_HAZARD_CHAT_DAILY_REQUESTS`)를 씁니다.
자세한 규칙: [명세 12](docs/spec/docs/12_external_access.md), Tool 목록: [명세 03](docs/spec/docs/03_mcp_tools.md).

## 지식그래프

- 원본(정답)은 git의 `config/kg_mapping.yaml`, `config/hazard_research.json`, `config/pdf_evidence.json`과 엔진 설정 코드입니다.
- `scripts/kg_build.py`가 원본을 검증·병합해 `config/kg_snapshot.json`을 만듭니다(`--check`: 커밋된 스냅샷이 원본과 같은지).
- 기본 백엔드는 **json**(스냅샷)입니다. Neo4j(AuraDB)는 선택입니다: 루트 `.env`에 `LUMI_KG_BACKEND=neo4j`와 `NEO4J_URI`·
  `NEO4J_USERNAME`·`NEO4J_PASSWORD`를 넣고 `scripts/kg_sync.py`로 스냅샷을 옮깁니다(`--dry-run`, `--check`, 인자 없으면 동기화).
- Neo4j에 쓰는 코드는 `kg_sync.py`뿐이고, PDF 본문은 올리지 않습니다(쪽·절·짧은 시작·끝 문구만). Neo4j에서 직접 고치지 않습니다.
- 자세한 내용: [명세 13](docs/spec/docs/13_knowledge_graph_neo4j.md).

## 선택 기능 (기본 꺼짐)

- **대사 추출**: `lumi_pipeline/config/pipeline.yaml`의 `evidence.transcript: true`와
  [requirements-optional.txt](requirements-optional.txt)(faster-whisper). 다른 환경에 설치했다면 루트 `.env`의 `LUMI_STT_PYTHON`.
- **로컬 Qwen VLM**: `vlm.backend: qwen_llama`. llama.cpp `llama-server`와 Qwen VL GGUF·mmproj 경로(`LUMI_SCENE_*`).
  프레임이 이 PC 밖으로 나가지 않습니다. 기본 백엔드는 `openai`입니다.

## 테스트

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q
```

웹플레이어는 `web_player` 폴더에서 `.\.venv\Scripts\python.exe -m pytest -q`와 `node tests\<이름>.cjs`.
실제 모델·외부 API 없이 도는 테스트가 기본이고, 실제 호출 테스트는 환경변수가 있을 때만 돕니다.

## 문제 해결

- **OMP Error #15**(엔진이 멈춤): 엔진 환경을 Anaconda에서 빌려 쓰면 `libiomp5md.dll`이 두 번 올라갑니다. python.org 파이썬
  3.13으로 `lumi-engine-venv`를 새로 만들고 [requirements-engine.txt](requirements-engine.txt)대로 설치합니다. 점검 스크립트의
  "libiomp5md.dll 중복"이 1개 이하여야 합니다.
- **FFmpeg 없음**: 원본만 검사할 때도 엔진이 FFmpeg·ffprobe를 씁니다. `bin` 폴더를 PATH나 두 `.env`의 `LUMI_B2_FFMPEG_DIR`에 넣습니다.
- **포트 사용 중(8000·8765)**: 이미 켜진 LUMI가 있으면 그대로 씁니다. 아니면 `netstat -ano | findstr :8000`으로 찾은
  프로그램을 끄거나 루트 `.env`의 `LUMI_PORT`·웹의 `UVICORN_PORT`를 바꿉니다.
- **"루미 실행 환경(LUMI_B2_PYTHON)이 연결되지 않아…"**: 루트 `.env`에 엔진 경로가 없습니다. `web_player/.env`와 같은 값을 넣고
  MCP 서버를 다시 켭니다.
- **Neo4j 연결 실패**: AuraDB Free는 3일 동안 쓰지 않으면 일시 정지됩니다. Aura 콘솔에서 재개합니다. 그동안
  `LUMI_KG_BACKEND`를 비우거나 `json`으로 두면 스냅샷으로 동작합니다.
- **옛 결과("영상 없음, 다시 분석 필요", 위험도 그래프·자막 없음)**: 옛 코드로 만든 결과이거나 원본 위치가 바뀐 결과입니다.
  같은 영상을 다시 분석합니다. 같은 설정이면 엔진 결과 캐시를 씁니다.
- **OpenAI 키 없음·한도 초과**: 분석·건너뛰기·재생은 그대로 되고 장면 설명·자막 문장·답변 생성만 빠집니다. 실패를 가짜 문구로
  채우지 않습니다.
- **허용 폴더 밖 영상**: 영상 폴더를 루트 `.env`의 `LUMI_ALLOWED_DIRS`(세미콜론 구분)에 넣습니다. 드라이브 루트는 넣지 않습니다.
