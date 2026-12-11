# 00. 이름 대응표

[← 메인 문서](../README.md)

이름의 기준은 실제 코드다.

**저장소 경로:** 명세에서 "kim-gwanuk `X`"는 원본 웹플레이어(`lumi-vision/lumi-lab-kim-gwanuk`, 이후 `lumi-vision/lumi` `웹플레이어/`)의 경로,
"hamsungdo `X`"는 원본 MCP·파이프라인 저장소(`lumi-lab-hamsungdo`)의 경로다. 제출본에서의 위치는 아래 표를 따른다.

| 원래 위치 | 제출본 위치 |
|---|---|
| kim-gwanuk `웹플레이어/server/` (FastAPI 웹 백엔드) | `apps/web_player/backend/` |
| kim-gwanuk `웹플레이어/web/` | `apps/web_player/web/` |
| kim-gwanuk `웹플레이어/subtitle_mcp/` | `apps/web_player/subtitle_mcp/` |
| kim-gwanuk `웹플레이어/colab/` (Colab 워커·ROI·ONNX) | `apps/web_player/colab/` |
| kim-gwanuk `웹플레이어/colab/b2_video.py`, `lumi10/`, `lumi11/`, `lumi12/` (루미 실행기·엔진) | `core/engine/runner/` |
| hamsungdo `lumi_engine/` (E2E 공용 엔진 모듈) | `core/engine/` |
| hamsungdo `server/main.py`, `public.py`, `kg_tools.py`, `detection.py`, `jobs.py` 등 (MCP 서버) | `apps/mcp_server/` |
| hamsungdo `lumi_pipeline/` (게이트형 설명 파이프라인) | `core/explanation/` (설정 `pipeline.yaml`은 `config/`) |
| hamsungdo `server/hazard_subtitles/` (경고 자막·질의응답) | `core/explanation/hazard_subtitles/` |
| hamsungdo `server/hazard_subtitles/knowledge.py`, `research_graph.py` | `knowledge/graph/hazard_knowledge.py`, `knowledge/graph/research_graph.py` |
| hamsungdo `server/hazard_subtitles/pdf_rag.py`, `index_pdfs.py` | `knowledge/rag/` |
| hamsungdo `server/knowledge_graph/` | `knowledge/graph/` |
| hamsungdo `config/hazard_knowledge.json`, `hazard_research.json`, `pdf_evidence.json`, `kg_mapping.yaml`, `kg_snapshot.json` | `knowledge/sources/` |
| hamsungdo `server/media.py`, `server/scenes.py` | `shared/media.py`, `shared/scenes.py` |
| hamsungdo `vendor/`, `shared/`, `config/hazard_display.json` | 그대로 |

가져온 코드의 출처는 `apps/web_player/SOURCE.md`, `core/engine/SOURCE.md`, `vendor/lumi/SOURCE.md`에 저장소·경로·커밋으로 기록한다.

- 웹 쪽(브라우저·웹 API·탐지·보정): `apps/web_player/backend/contracts.py` (원본 kim-gwanuk `웹플레이어/server/contracts.py`)
- MCP·파이프라인 쪽: `core/explanation/contracts.py`

두 쪽 사이의 변환은 **웹 백엔드의 MCP 어댑터 한 곳**에서만 한다(§0). V2.1 이름은 §1~§4 표에만 남긴다.

## 0. 웹플레이어 ↔ MCP 파이프라인

| 개념 | 웹 쪽 (kim-gwanuk) | MCP 쪽 (hamsungdo) | 변환 |
|---|---|---|---|
| 영상 식별 | `video_id` (업로드 항목 ID), 파일은 `data/web_player/videos/` 아래 | `video_path` → `media_id`(sha256) | 어댑터가 `video_id`의 실제 경로를 넘긴다. 웹 업로드 폴더(`data/web_player/videos`)는 `LUMI_ALLOWED_DIRS` 기본값에 들어 있다 |
| 작업 | 웹 `job["id"]` (분석 작업, `kind: analysis`) | 파이프라인 `job_id` | 웹 작업 기록에 `pipeline_job_id`를 추가해 연결 |
| 엔진 버전 | `model_id` = `lumi-partial-b2`(루미 1.0, 7종) / `lumi-partial-1-1`(루미 1.1, 8종) | `detections.engine`, `DetectedSegment.model{name: lumi-1.0 / lumi-1.1, version}` | 모든 결과·캐시 키에 기록. 버전이 다르면 다른 작업 |
| 위험 구간 | `DangerSegment{start, end, risk, scene}` (초, `[start, end)`) | `DetectedSegment{segment_id, start_ms, end_ms, hazard_type, source, …}` | ms = round(초 × 1000). 되돌릴 때 `export.to_danger_segments` |
| 장면 설명 | `DangerSegment.scene` (240자) | `SkipSubtitle.scene_line` (+ `reason_line`, `low_info`) | `scene` ← `scene_line`. `reason_line`·`low_info`는 웹 계약에 필드를 추가(04 §2) |
| 프레임 측정·기준값 | 엔진 `frame_metrics_df`, `PSEConfig` (현재 웹 래퍼는 저장 안 함) | `detections.measurements`, `detections.criteria` | 래퍼에서 저장 추가 후 그대로 전달 (02 §4) |
| 보정 결과 | `verified_strengths[]{reduction_percent, output_path, corrections}`, `processed_danger_segments` | `PipelineResult.correction` (02 §5) | 웹 백엔드가 웹 결과에서 만들어 웹 작업 기록의 `correction`에 둔다(M5). 구간은 파이프라인 `segment_id`로 부른다 |
| 검사 유형 선택 | `hazard_types` (버전이 지원하는 유형 중 선택, `B2_HAZARD_TYPES`) | `detections.hazard_types_checked` | 선택하지 않은 유형·버전이 지원하지 않는 유형은 "검사 안 함"으로 구분 |
| 분석 모드 | `analysis_mode: detect / verify` | — | `detect`면 보정 없음(`correction.status: not_requested`) |
| 챗봇 | `HazardQuestion{question, video_id, model_id, analysis_job_id, at_seconds, view}` | `ask_hazard_question(question, …, pipeline_job_id, segment_id)` | 어댑터가 `at_seconds`로 `segment_id`를 찾는다 |
| 건너뛴 장면 | `POST /api/jobs/{id}/skip-scene` `SkipSceneRequest{view, start, end, strength}` | `get_segment_evidence(job_id, segment_id)` | 어댑터가 구간을 찾아 저장된 자막을 반환(새로 설명 생성 안 함) |
| LLM | OpenAI Responses API, `LUMI_OPENAI_MODEL=gpt-4.1-mini` | 기존 Gemini 생성기 → 교체 | 06 §2.4, 05 §4 |

## 1. 식별자·시간

| V2.1 | 로컬 코드 | 위치 | 비고 |
|---|---|---|---|
| `video_id` | `video_path`(허용 폴더 안 로컬 경로) → `media_id`(파일 sha256) | `start_pipeline_analysis`, `SegmentRecord.media_id` | 서버가 경로를 검증하고 내용 해시로 식별 |
| `analysis_id` | `job_id` | 모든 작업형·근거 조회형 Tool | |
| `request_id` | 없음 | | 같은 영상·모델·설정이면 캐시 재사용(`cached: true`)으로 중복 실행을 막는다 |
| `scene_id` | `segment_id` (`<media_id 앞 12자>-s003`) | `DetectedSegment.segment_id` | |
| `start_sec` / `end_sec` (실수 초) | `start_ms` / `end_ms` (정수 ms, `[start, end)`) | 모든 계약 | 초 단위는 vendor 엔진 출력을 ms로 바꾸는 한 곳(`detector_worker.py`)과 웹플레이어 내보내기에서만 쓴다 |
| `model_version` | `model: {name, version}` (`version` = 가중치 sha256 앞 12자) | `DetectedSegment.model` | |
| (없음) | `config_hash` (`pipeline.yaml` sha256 앞 12자) | `GateDecision.config_hash` | 캐시 키에 포함 |

## 2. 위험 유형 ID

계약의 기준은 **한글 라벨 8종**이다(루미 1.0은 그중 7종만 검사). 웹 쪽 `HazardType`(kim-gwanuk)은 이미 8종이고, MCP 쪽 `core/explanation/contracts.py` `HazardType`과 `core/explanation/hazard_subtitles/contracts.py` `risk_types` 검증(현재 7종, `max_length=7`)은 **[미구현]** 8종으로 늘린다. 다른 이름은 변환할 때만 쓴다.

| 한글 라벨 (기준) | 지식그래프 노드 ID (`knowledge/sources/hazard_knowledge.json`) | CNN 체크포인트 `class_columns` ([11] 확장 시에만) | V2.1 예시 |
|---|---|---|---|
| (해당 없음, 구간 미생성) | — | `safe` (클래스 0) | — |
| 휘도 플래시 | `hazard:luminance_flash` | `luminance_flash` | |
| 교집합 | `hazard:intersection` | `intersection` | |
| 빠른 장면 전환 | `hazard:rapid_scene_change` | `scene_transition` | |
| 적색 플래시 | `hazard:red_flash` | `red_flash` | |
| 휘도 연장 | `hazard:luminance_extended` | `luminance_extended` | |
| 적색 연장 | `hazard:red_extended` | `red_extended` | |
| 정적 공간 패턴 | `hazard:static_spatial_pattern` | `static_pattern` | `static_pattern` |
| 동적 공간 패턴 | `hazard:dynamic_spatial_pattern` **[미구현: 노드 추가]** | (클래스 없음) | — |

빠른 장면 전환과 정적 공간 패턴은 지식그래프 ID와 CNN 열 이름이 다르다. 동적 공간 패턴은 루미 1.1만 검사한다. 새 코드는 둘 중 하나를 새 기준으로 만들지 말고 한글 라벨을 거쳐 변환한다.

## 3. MCP Tool

| V2.1 공개 Tool | 로컬 Tool | 차이 |
|---|---|---|
| `process_video(video_id, request_id)` | `start_pipeline_analysis(video_path, retry_failed)` + `get_pipeline_status(job_id)` + `get_pipeline_result(job_id, format)` + `cancel_pipeline_analysis(job_id)` | 작업형 4개로 나뉨. 보정 영상 출력은 아직 없음(02 §4) |
| `get_analysis_result(analysis_id, scope, scene_id)` | `get_pipeline_result(job_id, format)` (영상 단위), `get_segment_evidence(job_id, segment_id)` (구간 단위) | **`get_analysis_result`는 기존 장면 캡션 도구 이름(`job_id`만 받음)이다. 이 이름을 재정의하지 않는다.** |
| `investigate_scene(…, evidence_types)` | `select_keyframes`, `measure_pattern`, `get_gradcam`, `analyze_scene`, `get_adjacent_scenes` (모두 `job_id, segment_id`) | 근거 종류별 개별 Tool. 캐시 우선, 없을 때만 계산 |
| `retrieve_knowledge(query, hazard_type, top_k)` | `ask_hazard_question(question, …, pipeline_job_id, segment_id)`, `get_hazard_type_explanations(risk_types)`; 내부 `chat.answer_scene_question`, `pdf_rag.retrieve` | 검색 결과만 돌려주는 공개 Tool은 없음. 질의응답 Tool 안에서 검색한다 |
| (Agent 진입) | `reinforce_uncertain_segment(job_id, segment_id)` | 불확실 구간 보강 |

## 4. 게이트·에이전트

| V2.1 | 로컬 코드 | 비고 |
|---|---|---|
| `gate_status: sufficient / needs_more / limited` | `GateDecision{uncertain: bool, reasons: [ReasonCode], config_hash, criteria}` | `uncertain=false` ≈ sufficient, `uncertain=true` ≈ needs_more. limited는 자막 쪽 `SkipSubtitle.low_info=true`로 표현 |
| `low_confidence` (CNN 경계) | `SCORE_MARGIN` | V2.4: 꺼 둠(규칙 엔진에는 점수가 없음). 규칙 엔진의 대응 사유는 `NEAR_CRITERIA` [현행, M5] |
| `low_confidence` / `missing` (장면 서술) | `VLM_LOW_INFO` | 장면 설명 없음·정보 부족 표현·키프레임 포화를 모두 포함 |
| `conflict` (CNN–측정) | `EXPLANATION_MISMATCH` | V2.4: 꺼 둠(판정과 측정이 같은 엔진). CNN 확장 시 사용 |
| (없음) | `TEMPORAL_FLIP`, `OOD` | CNN 전용. V2.4에서 꺼 둠 |
| `agent_max_tool_calls: 4` | `agent.max_tool_calls: 6` | 실제로 시도한 도구만 센다(건너뛴 도구 제외) |
| Agentic RAG(LLM 하네스) | `SegmentAgent`(정책형: 사유 코드별 우선순위) + `qa.py` | 05 참조 |
| `evidence_types: visual / quantitative / attribution / context / transcript` | `EvidenceStep: keyframes / measurement / gradcam / scene / adjacent / transcript / subtitle` | |
| `confidence_policy_version` | `config_hash`, `pipeline_version: gated-v1` | |
