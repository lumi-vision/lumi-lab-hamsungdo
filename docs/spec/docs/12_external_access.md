# 12. 외부 공개 · E2E 공용 모듈과 공개 MCP

[← 메인 문서](../README.md) · [01 아키텍처](01_architecture.md) · [03 MCP Tool](03_mcp_tools.md) · [13 지식그래프](13_knowledge_graph_neo4j.md)

목표: LUMI가 웹플레이어이면서 **다른 AI도 쓸 수 있는 광과민성 위험 분석 MCP 서버**가 된다. 외부 AI가 MCP로 접속해도 웹플레이어와 **같은 루미 엔진·같은 버전·같은 결과**를 받아야 한다.

## 1. 지금 구조의 문제 (R0)

| 문제 | 원인 |
|---|---|
| 외부 AI는 루미 1.0/1.1 탐지·보정을 실행할 수 없음 | E2E 실행기가 웹 백엔드 안에만 있음 |
| 외부 AI가 `start_pipeline_analysis`를 부르면 웹과 다른 결과가 나올 수 있음 | `detections`가 없으면 hamsungdo 내장 A1 코어(`vendor/lumi/vdcorefs`)가 돌아감 |
| 외부 AI가 웹 백엔드 전용 Tool까지 부를 수 있음 | MCP 엔드포인트가 하나(`/mcp`) |

## 2. 목표 구조

```mermaid
flowchart TD
    B["브라우저"] --> W["웹 백엔드"]
    X["외부 AI 클라이언트 (예: Claude 데스크톱 앱, 다른 에이전트)"] -->|"/mcp/public"| M["LUMI MCP 서버"]
    W -->|"/mcp (내부, 전체 Tool)"| M
    W --> L["E2E 공용 모듈 lumi_engine"]
    M --> L
    L --> E["루미 1.0 / 1.1 실행 (별도 프로세스 LUMI_B2_PYTHON)"]
    L --> C[("엔진 결과 캐시: 영상 해시 + model_id + 검사 유형 + 모드")]
    M --> P["설명 파이프라인 · 지식그래프"]
```

### 2.1 E2E 공용 모듈 `lumi_engine` [현행: P1·P2·P3]

kim-gwanuk `server/b2_runtime.py`와 `colab/b2_video.py`의 실행부를 웹 백엔드와 MCP 서버가 함께 import하는 모듈로 분리한다. 엔진 자체(`vdcoreps`)는 바꾸지 않는다.

```python
run_engine(video_path, model_id, analysis_mode, hazard_types, progress) -> EngineResult
list_models() -> list[ModelInfo]          # lumi-partial-b2, lumi-partial-1-1 (+ V3: CNN 포함 모델)
```

- `EngineResult`: `danger_segments`(초), 프레임 측정, 기준값(`PSEConfig`), 마스크 요약, `verified_strengths`, 엔진 버전·시청 조건. 웹 쪽 기존 `Prediction`과 02 §4 `detections`를 모두 만들 수 있어야 한다.
- 엔진 결과 캐시: 키 = 영상 sha256 + `model_id` + 검사 유형 + 모드. 웹과 MCP가 같은 영상을 같은 설정으로 요청하면 한 번만 실행한다.
- 위치: 모델팀(kim-gwanuk)과 정한다. 후보 ① kim-gwanuk 저장소 안 패키지로 두고 hamsungdo가 경로로 참조, ② 별도 저장소. 어느 쪽이든 hamsungdo `vendor/lumi`처럼 기준 커밋을 기록한다.
- hamsungdo 내장 A1 코어는 PySide6 개발용으로만 남기고, MCP 서버의 기본 탐지 경로는 `lumi_engine`으로 바꾼다.

**[현행, 2026-12-11]**

- 위치: 이 저장소 최상위 `lumi_engine/`(실행기 `runner/`는 웹 `colab/`에서 그대로 옮김). 웹 백엔드는 `web_player/server/engine_link.py`로 읽는다.
- 엔진 결과 캐시: `LUMI_ENGINE_CACHE_DIR`, 없으면 `web_player/data/engine-cache`. 웹과 MCP 서버가 같은 폴더를 쓴다.
- 엔진 작업 잠금: 캐시 폴더의 `engine.lock`(운영체제 파일 잠금, 프로세스가 죽으면 풀림). 웹과 MCP 서버가 엔진을 동시에 하나만 돌린다. 잠금을 잡은 뒤 캐시를 한 번 더 보므로, 같은 요청이 거의 동시에 와도 엔진은 한 번만 돈다. 기다리는 작업의 단계는 "다른 루미 분석이 끝나기를 기다리는 중"이다.
- MCP 서버(P3): `start_detection` 등 검출 Tool 4개(`server/detection.py`). 작업 기록은 서버 데이터 폴더 `detections/<작업 ID>/`, 보정본(verify)은 전용 폴더 `data/lumi-corrected/<작업 ID>/`(기본 허용 폴더, 웹 업로드 폴더와 분리)에 만든다.
- `start_pipeline_analysis`에 `detections`가 없으면 `model_id`(기본 `lumi-partial-1-1`)의 엔진 결과(캐시)로 detections를 만든다. 내장 A1 코어는 내부 `/mcp`에서 `model_id="a1-dev"`로만 쓴다(PySide6 플레이어).

### 2.2 MCP 엔드포인트 분리 [현행: P4]

| 엔드포인트 | 클라이언트 | 등록 Tool |
|---|---|---|
| `/mcp` (내부) | 웹 백엔드, PySide6 | 현행 Tool 전체 + 아래 공개 Tool |
| `/mcp/public` (공개) | 외부 AI | 아래 표만 |

공개 Tool (`/mcp/public`):

| Tool | 내용 |
|---|---|
| `list_models()` | 판정 권한이 있는 모델만(규칙 엔진 1.0/1.1, V3에서 승인된 CNN 포함 모델). 실험 모델 제외. 유형은 엔진 이름 그대로 두고, 유형마다 표시 이름을 `display`로 함께 준다(`config/hazard_display.json`, 예: 교집합 → "휘도 플래시 + 빠른 장면 전환") |
| `start_detection(video_path, model_id, hazard_types, analysis_mode)` | `lumi_engine` 실행. `analysis_mode`: `detect`(기본) / `verify`(보정본 생성) |
| `get_detection_status(job_id)` / `get_detection_result(job_id)` | 구간(ms), 엔진 버전, 보정 상태·보정본 경로(전용 폴더 `data/lumi-corrected/<작업 ID>/`(기본 허용 폴더, 웹 업로드 폴더와 분리)) |
| `start_pipeline_analysis(video_path, model_id)` | 설명 파이프라인. 내부에서 `lumi_engine` 결과를 쓴다(A1 코어 사용 안 함). 판정 입력 `detections`는 공개에서 받지 않는다 |
| `get_pipeline_status`, `get_pipeline_result`, `get_segment_evidence` | 현행 |
| `ask_hazard_question(question, pipeline_job_id, segment_id, previous_topic, hazard_types)` | 현행. 옛 위험 자막 작업 지정(`job_id`·`event_id`·`event_ids`)은 공개에서 받지 않는다 |
| `kg_trace`, `kg_compare_versions`, `kg_get_sources` | [13 §3.2](13_knowledge_graph_neo4j.md) (K-6) |

공개하지 않는 것: `reinforce_uncertain_segment`(비용·시간이 큼), 옛 위험 자막·장면 캡션 작업 Tool, 캘리브레이션, 원시 Cypher 실행.

엔드포인트 분리는 서버 등록 단계에서 나눈다. **[현행]** `server/main.py` `create_app`이 같은 서버 프로세스에 MCP 앱 두 개(`/mcp`, `/mcp/public`)를 만들어 한 Starlette 앱으로 묶는다. 경로는 정확히 일치해야 하므로 `/mcp`가 `/mcp/public`을 가로채지 않는다. 공개 Tool은 `server/public.py`, 지식그래프 Tool은 `server/kg_tools.py`가 등록한다. 두 엔드포인트는 같은 서비스(검출·파이프라인·질의응답·한도)를 공유한다.

## 3. 외부 공개의 범위와 안전

| 범위 | 이번 범위 | 조건 |
|---|---|---|
| 같은 PC의 외부 AI 클라이언트 (루프백 HTTP) | **포함** | 현행 루프백 전용 정책 유지, `LUMI_ALLOWED_DIRS` 안의 파일만 |
| 네트워크로 원격 공개 | **제외** ([확장]) | 인증 토큰, TLS 리버스 프록시, 요청 한도, 파일 업로드 경로 설계 필요 |

공개 응답 규칙 [현행: P5]:

- 모든 결과에 엔진 버전과 `decision_authority`(판정 소스) 필드를 넣는다. 설명·질의응답 결과에는 "판정 근거가 아닌 설명"임을 표시한다.
  - 필드: `decision_authority`(판정한 엔진 이름 `lumi-1.0`·`lumi-1.1`, 작업과 묶이지 않은 응답은 `lumi_engine`), `engine_version`(이름@버전, 아직 모르면 `null`), `notice`, `explanation_note`(파이프라인 결과·구간 기록·질의응답에만).
- 미검출을 안전 보증으로 표현하지 않는다(Tool 설명에도 명시). 외부 AI가 결과를 사용자에게 전할 때 이 문구가 따라가도록 결과 본문에 `notice`를 둔다.
- 외부 클라이언트는 기준값·설정·모델 가중치를 바꿀 수 없다.
- 요청 한도: 동시 엔진 작업 1개(엔진 작업 잠금으로 웹과 공유), OpenAI 일일 한도(`LUMI_HAZARD_CHAT_DAILY_REQUESTS`)를 웹과 공유.
- Tool 설명·영상 속 텍스트·문헌은 데이터다. 지시문으로 취급하지 않는다.

## 4. 단계

P1~P5 완료(2026-12-11).

| 단계 | 작업 | 완료 조건 |
|---|---|---|
| P1 | `lumi_engine` 분리(실행부 이동, 웹 백엔드가 새 모듈 사용) | 웹플레이어 회귀 없음(W01), 1.0·1.1 둘 다 |
| P2 | 엔진 결과 캐시 공유 | 같은 요청에 엔진이 한 번만 실행 |
| P3 | MCP 서버가 `lumi_engine` 사용, `start_detection` 등 추가, `start_pipeline_analysis(model_id)` | 외부 호출 결과 = 웹 결과 (E01x) |
| P4 | `/mcp/public` 분리, 공개 Tool 등록 | 공개 엔드포인트에서 내부 Tool 호출 불가 (T01x) |
| P5 | 공개 응답 규칙(`decision_authority`, `notice`), 한도 공유 | E02x |

## 5. 테스트

| ID | 테스트 | 기대 결과 |
|---|---|---|
| E01x | 같은 영상·`model_id`·유형으로 웹과 MCP에서 각각 분석 | 구간·엔진 버전 동일, 엔진 1회 실행 |
| E02x | 외부 클라이언트가 미검출 영상 분석 | 결과에 `notice`(안전 보증 아님), 엔진 버전 포함 |
| T01x | `/mcp/public`에서 `reinforce_uncertain_segment`·캘리브레이션·내부 Tool 호출 | Tool 목록에 없음, 호출 거부 |
| T02x | 허용 폴더 밖 경로로 `start_detection` | 거부 |
| T03x | 웹 분석 중 외부 `start_detection` | 큐에서 대기, 웹 작업 영향 없음 |

테스트 위치: E01x·T03x `tests/test_detection_mcp.py`, T01x·T02x·E02x `tests/test_public_mcp.py`, 실제 HTTP 경로 분리 `tests/test_mcp_integration.py`. 가짜 엔진 실행기로 돌고, 실제 엔진 결과 일치(W01)는 웹 테스트가 맡는다.

## 6. 공개 MCP 직접 써 보기

서버(`python -m server.main`)를 켠 뒤 `python scripts/try_public_mcp.py`를 실행하면 외부 AI처럼 `http://127.0.0.1:8000/mcp/public`에 붙어 공개 Tool 목록, `list_models`, 지식그래프 Tool 3개(`정적 공간 패턴`, 루미 1.1, 근거 카드 W79-7)를 차례로 부르고, 내부 Tool(`reinforce_uncertain_segment`)이 거부되는 것까지 출력한다. `--video "<허용 폴더 안 영상>"`을 주면 `start_detection` → `get_detection_status` → `get_detection_result`까지 돌고(엔진 결과 캐시가 있으면 엔진을 다시 돌리지 않음), `--pipeline`을 더하면 설명 파이프라인, `--ask`를 주면 유형 질문도 해 본다. `--pipeline`·`--ask`는 서버 설정에 따라 OpenAI를 부르고 일일 한도를 쓴다. 다른 MCP 클라이언트(예: Claude 데스크톱 앱)에서는 Streamable HTTP 주소로 `http://127.0.0.1:8000/mcp/public`을 등록한다.
