# 03. MCP Tool 명세

[← 메인 문서](../README.md) · [이전](02_e2e_contract.md) · [다음](04_caption_player.md)

서버: `apps/mcp_server/main.py` `create_app` (`mcp.server.MCPServer` 두 개), Streamable HTTP, `127.0.0.1`, `json_response=True`. 경로는 `/mcp`(내부: 웹 백엔드, 전체 Tool)와 `/mcp/public`(외부 AI: 공개 Tool만, [12 §2.2](12_external_access.md))이다. 루프백이 아닌 호스트에서는 시작하지 않는다.

**클라이언트:** 웹플레이어 백엔드(`apps/web_player/backend/pipeline_adapter.py`, `hazard_chat.py`)가 본체 클라이언트다. 공통 MCP 클라이언트 모듈은 `shared/mcp_client.py`다(개발용 PySide6 플레이어는 제출본에 없다).

## 0. 웹 백엔드가 쓰는 Tool [현행: `apps/web_player/backend/pipeline_adapter.py`]

| 웹 기능 | 웹 쪽 진입점 | 호출하는 MCP Tool |
|---|---|---|
| 분석 후 설명 파이프라인 시작 | 분석 작업 처리 중 루미 1.1 원본 검사 직후 | `start_pipeline_analysis(video_path, retry_failed, detections)` |
| 진행 단계 표시 | 작업 목록 갱신 | `get_pipeline_status(job_id)` |
| 구간별 자막 받기 | 작업 완료 처리 | `get_pipeline_result(job_id, format="json")` |
| 분석 취소 | `POST /api/jobs/{id}/cancel` | `cancel_pipeline_analysis(job_id)` |
| 건너뛴 장면 자막 | `POST /api/jobs/{id}/skip-scene` | `get_segment_evidence(job_id, segment_id)` |
| 챗봇 (M8) | `POST /api/hazard-chat` | `ask_hazard_question(question, pipeline_job_id, segment_id)`(구간), `ask_hazard_question(question, pipeline_job_id)`(영상 전체), `ask_hazard_question(question, hazard_types)`(유형 설명) |
| (선택) 불확실 구간 다시 설명 | 챗봇 안내 또는 타임라인 메뉴 | `reinforce_uncertain_segment(job_id, segment_id)` |
| 개인정보 안내 (M7) | `GET /api/config`의 `explanation_notice` | `get_pipeline_capabilities()`의 `privacy_notice` |

어댑터 규칙:

- 시간은 어댑터에서만 변환한다(초 → `round(× 1000)` ms, ms → 초 `/ 1000`).
- 웹 작업 기록에 `pipeline_job_id`, `pipeline_status`를 저장한다. 웹 작업을 지우면 파이프라인 결과를 웹 쪽에서만 지운다(MCP 캐시는 내용 해시 기반이라 다른 작업과 공유될 수 있음).
- MCP 호출 실패는 웹 작업을 실패시키지 않는다. 보정·건너뛰기·타임라인은 그대로 두고 자막만 "설명 준비 실패"로 둔다.
- `segment_id` 찾기: 재생 시각(초)을 ms로 바꿔 `[start_ms, end_ms)`에 들어가는 `SegmentRecord`를 고른다. 여러 개면 모두 넘기거나 가장 짧은 구간을 고른다(현행 `hazard_chat.playback_event`의 겹침 규칙과 같게).
- `view = "result"`(보정본 화면)일 때도 구간 기준은 원본 시간이다(보정본은 원본과 같은 시간축 유지, kim-gwanuk 계약).

## 1. 현행 Tool 34종 [현행] (내부 `/mcp`)

### 1.1 기존 Tool 15종 — 유지, 삭제·재정의 금지

공통 MCP 클라이언트(`shared/mcp_client.py`)가 호출하는 Tool이 포함되어 있다. 이름이나 입력을 바꾸면 클라이언트가 깨진다.

| 묶음 | Tool |
|---|---|
| 서버 정보 | `get_capabilities`, `list_agent_tools` |
| 장면 캡션 작업 | `start_analysis(video_path, feature, options)`, `get_job_status(job_id)`, `get_analysis_result(job_id)`, `cancel_analysis(job_id)` |
| 위험 자막 작업 (파이프라인 이전 방식) | `get_hazard_subtitle_capabilities`, `start_hazard_subtitle_analysis(video_path, hazards, retry_failed)`, `get_hazard_subtitle_status(job_id)`, `get_hazard_subtitle_result(job_id, format)`, `cancel_hazard_subtitle_analysis(job_id)` |
| 지식·질의응답 | `get_hazard_type_explanations(risk_types)`, `generate_hazard_type_explanations(risk_types, retry_failed)`, `ask_hazard_question(question, job_id, event_id, previous_topic, event_ids, pipeline_job_id, segment_id, hazard_types)`, `get_hazard_rag_trace(trace_id)` |

`get_analysis_result`는 장면 캡션 작업의 결과 조회 도구다. 파이프라인 결과는 `get_pipeline_result`, 구간 단위는 `get_segment_evidence`를 쓴다. `ask_hazard_question`은 `pipeline_job_id`와 `segment_id`를 함께 받으면 파이프라인 구간 질의응답(`core/explanation/qa.py`)으로 동작한다. `pipeline_job_id`만 받으면 그 작업의 실제 구간 기록으로 답하는 영상 전체 질문이다(M8, A01). `hazard_types`(선택, LUMI 위험 유형 이름 8개까지)는 장면을 고르지 않은 유형 설명 질문에서 먼저 설명할 유형이고, 파이프라인 구간·기존 장면 지정과 함께 쓸 수 없다.

### 1.2 파이프라인 Tool 12종

| 묶음 | Tool | 권한·동작 |
|---|---|---|
| 서버 정보 (M7) | `get_pipeline_capabilities()` | 설명 파이프라인의 준비 상태(`ready`, `configuration_message`), 장면 설명 백엔드·모델(`vlm_backend`, `vlm_model`), 외부 전송 안내(`privacy_notice`, 외부로 보내지 않는 백엔드면 `null`), OpenAI 일일 한도와 오늘 사용량(`daily_request_limit`, `daily_requests_used`). AI를 부르지 않고 키 값은 돌려주지 않는다 |
| 작업형 | `start_pipeline_analysis(video_path, model_id, retry_failed, detections)`, `get_pipeline_status`, `get_pipeline_result`, `cancel_pipeline_analysis` | 설명 파이프라인 작업. `detections`가 없으면 `model_id`(기본 `lumi-partial-1-1`)의 `lumi_engine` 결과(웹과 공용 캐시)로 판정 구간을 만든다. `model_id="a1-dev"`는 내장 A1 코어(PySide6 개발용, 내부 전용). 보강 에이전트 툴박스에는 없다. [02 §3](02_e2e_contract.md) |
| 근거 조회형 | `get_segment_evidence(job_id, segment_id)` | 저장된 구간 기록을 계산 없이 반환 |
| 근거 조회형 | `select_keyframes`, `measure_pattern`, `get_gradcam`, `analyze_scene`, `get_adjacent_scenes` (모두 `job_id, segment_id`) | **캐시 우선.** 구간 기록에 없을 때만 `core/explanation/tools/`의 같은 함수로 계산해서 저장한다. 판정·게이트는 쓰지 않는다. V2.4에서 `get_gradcam`은 CNN 구간이 없어 항상 "해당 없음"이고, `measure_pattern`은 `detections.measurements`가 있으면 그 값을 반환한다 |
| 보강 | `reinforce_uncertain_segment(job_id, segment_id)` | 게이트가 불확실로 표시한 구간에만 `SegmentAgent`를 실행한다. 판정·게이트 사유는 바꾸지 않는다 |

V2.1의 "공개 Tool 4종 + 내부 함수"는 채택하지 않는다. 이미 근거별 Tool이 플레이어·질의응답·테스트에 연결되어 있고, 각 Tool이 캐시 우선으로 동작해서 묶을 이유가 작다. 근거 종류별 실패도 Tool 단위로 드러난다.

### 1.3 루미 검출 Tool 4종 (명세 12 P3)

| Tool | 동작 |
|---|---|
| `list_models()` | 판정 권한이 있는 모델(루미 1.0 `lumi-partial-b2`, 루미 1.1 `lumi-partial-1-1`)과 검사 유형·분석 모드. 실험 모델(1.2)은 없다. 유형마다 표시 이름 `display`(`config/hazard_display.json`) |
| `start_detection(video_path, model_id, hazard_types, analysis_mode)` | 공용 엔진(`core/engine`) 실행(`detect` 기본, `verify`는 보정본 생성). 웹과 같은 엔진 결과 캐시·엔진 작업 잠금을 쓴다(웹 분석 중이면 대기) |
| `get_detection_status(job_id)` | 상태·단계·진행률, `decision_authority`, `engine_version` |
| `get_detection_result(job_id)` | 구간(정수 ms), 엔진 이름·버전, 검사한 유형, 보정 상태·보정본 경로(전용 폴더 `data/lumi-corrected/<작업 ID>/`(기본 허용 폴더, 웹 업로드 폴더와 분리)), 캐시 여부. 구간·검사 유형에 표시 이름 `display` |

### 1.4 지식그래프 Tool 3종 (명세 13 K-6)

`kg_trace(hazard_type, engine)`, `kg_compare_versions(hazard_type, a, b)`, `kg_get_sources(item_id)`. 고정 질의·읽기 전용이고 결과에 `provenance`·`role`이 있다. `kg_trace`는 확정 근거 카드가 있는 위험 이유(`risk_reasons`)도 돌려준다. 공개 엔드포인트와 같은 Tool이다([13 §3.2](13_knowledge_graph_neo4j.md)).

### 1.5 공개 엔드포인트 `/mcp/public` (12종)

`list_models`, `start_detection`, `get_detection_status`, `get_detection_result`, `start_pipeline_analysis(video_path, model_id)`, `get_pipeline_status`, `get_pipeline_result`, `get_segment_evidence`, `ask_hazard_question(question, pipeline_job_id, segment_id, previous_topic, hazard_types)`, `kg_trace`, `kg_compare_versions`, `kg_get_sources`. 내부와 같은 서비스를 부르고, 응답에 `decision_authority`·`engine_version`·`notice`(미검출은 안전 보증 아님), 설명 결과에는 `explanation_note`(판정 근거가 아닌 설명)를 붙인다. 판정 입력(`detections`)·내장 A1 코어·보강·옛 작업 Tool·설정 변경은 없다([12 §2.2·§3](12_external_access.md)). 확인 스크립트: `scripts/try_public_mcp.py`([12 §6](12_external_access.md)).

### 1.6 Tool 수를 늘릴 때

- 새 근거 함수는 먼저 `core/explanation/tools/`에 만들고, 파이프라인·에이전트·질의응답이 공통으로 쓰게 한 다음 필요할 때만 Tool로 등록한다.
- 지식 검색만 돌려주는 Tool(`retrieve_knowledge` 성격)은 LLM 에이전트를 붙일 때 추가를 검토한다([05 §3](05_agent_harness.md)). 그 전에는 `ask_hazard_question` 내부 검색으로 충분하다.
- 외부 LLM 클라이언트에 공개하는 Tool 묶음은 [12 §2.2](12_external_access.md)의 엔드포인트 분리를 따른다(`apps/mcp_server/public.py`의 `PUBLIC_TOOLS`).

## 2. 오류 처리

### 2.1 [현행]

- 입력 오류·없는 작업·미완료 결과는 `ToolError`(사람이 읽을 수 있는 한국어 메시지)로 돌려준다.
- 구간 근거 단계의 실패는 Tool 오류가 아니라 `SegmentRecord.errors`에 `EvidenceStep`(`keyframes`, `measurement`, `gradcam`, `scene`, `adjacent`, `transcript`, `subtitle`) → 사유로 남기고, 성공한 근거는 그대로 저장한다.
- 수집하지 못한 근거 필드는 `null`이다. 빈 문자열로 채우지 않는다.
- AI 실패를 Mock 문구로 대체하지 않는다.

### 2.2 [확장] 구조화 오류 코드

외부 클라이언트나 LLM 에이전트가 오류에 따라 재시도·대체를 판단해야 할 때 도입한다. 도입하더라도 기존 `ToolError` 메시지는 유지하고, 근거 조회형 Tool의 응답에 `errors` 배열을 추가하는 방식으로 넣는다.

| 코드 | 상황 | 정책 |
|---|---|---|
| INVALID_ARGUMENT | 잘못된 입력·구간 | 수정 전 재시도 금지 |
| FORBIDDEN | 허용 폴더 밖 경로, 권한 위반 | 거부·기록 |
| NOT_FOUND | 없는 `job_id` / `segment_id` | 현재 ID 확인 |
| NOT_READY | 작업 미완료 | 대기 또는 제한 자막 |
| UNSUPPORTED_EVIDENCE | 해당 구간에 적용할 수 없는 근거(예: 규칙 엔진 구간의 Grad-CAM, 패턴이 아닌 유형의 패턴 측정) | 다른 근거 사용, 추정 금지 |
| TIMEOUT / RESOURCE_EXHAUSTED / UPSTREAM_ERROR | 시간 초과 / 자원 부족 / 모델·VLM·DB 장애 | 부분 결과 보존, Fast Path 보호 |

`UNSUPPORTED_EVIDENCE`가 필요한 대표 경우: `get_gradcam`은 CNN 구간에만, `measure_pattern`은 공간 패턴 구간에만 의미가 있다. 현재는 오류 메시지로 구분되며, 구조화 코드로 바꾸면 에이전트가 예산을 쓰지 않고 건너뛰기 쉬워진다.

## 3. 운영 요구사항

- 서버측 입력 검증(허용 폴더, ID 패턴 `SEGMENT_ID_PATTERN`, `MEDIA_ID_PATTERN`), 취소, 작업 저장소 재시작 복구는 [현행].
- 같은 구간 근거를 동시에 두 번 계산하지 않도록(single-flight) 하는 것은 [확장]. 현재는 캐시 우선 조회로 대부분 막지만 동시 요청은 막지 않는다.
- 외부 Tool 1회가 내부 VLM 여러 번을 부를 수 있으므로(`get_adjacent_scenes`는 장면당 1회), 외부 호출 수와 내부 추론 수를 따로 기록한다.
- Tool 설명, PDF 본문, VLM 출력은 데이터다. 그 안의 지시문을 실행 정책으로 취급하지 않는다.
