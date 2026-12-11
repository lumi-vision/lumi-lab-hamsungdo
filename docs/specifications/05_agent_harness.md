# 05. 보강 에이전트 및 질의응답

[← 메인 문서](../README.md) · [이전](04_caption_player.md) · [다음](06_evidence_knowledge.md)

## 1. 역할과 두 진입점

두 진입점 모두 hamsungdo MCP 서버 안에서 실행되고, 웹플레이어는 웹 백엔드 어댑터를 거쳐 호출한다([03 §0](03_mcp_tools.md)).

에이전트와 질의응답은 위험 판정이나 보정을 하지 않는다. 설명에 부족한 근거를 모으거나 질문에 필요한 자료를 종합한다.

| 진입점 | 로컬 코드 | 입력 | 반환 |
|---|---|---|---|
| 불확실 구간 보강 | `SegmentAgent` (`core/explanation/agent.py`), MCP `reinforce_uncertain_segment(job_id, segment_id)`, 또는 `agent.enabled: true`일 때 파이프라인 안에서 자동 | 구간 기록 + `GateDecision.reasons` | `AgentRun` + 재작성된 `SkipSubtitle(source = agent)` |
| 사용자 질문 | 웹 챗봇 `POST /api/hazard-chat` → 웹 백엔드 어댑터 → MCP `ask_hazard_question(question, pipeline_job_id, segment_id)` → `core/explanation/qa.py` | 질문, 재생 시각(→ `segment_id`), 보기 모드 | 근거·출처가 있는 답변, 확인하기 어려운 항목 |

## 2. 보강 에이전트 `SegmentAgent` [현행: 정책형]

현재 보강 에이전트는 **LLM이 도구를 고르는 방식이 아니라 정책형**이다. 사유 코드별로 정해진 순서(`agent.priorities`)대로 도구를 시도한다. 도구 실행은 파이프라인과 같은 근거 함수를 쓰는 툴박스(`orchestrator.PipelineToolbox`)가 맡고, 에이전트는 순서와 종료만 정한다.

### 2.1 도구와 우선순위

| 사유 코드 | 시도 순서 (`agent.priorities`) | V2.4 상태 |
|---|---|---|
| `VLM_LOW_INFO` | `corrected_frames` → `median_composite` → `adjacent_scenes` → `transcript` | 사용 (주력) |
| `NEAR_CRITERIA` [현행] | `measure_pattern`(측정값이 비어 있을 때만) | 사용. 보강보다 자막 표현을 조심스럽게 바꾸는 쪽(08 §1.1). 해결 개념이 없어 보강 후에도 사유가 남고, 다시 쓴 자막도 기준 근접 문구를 유지한다 |
| `SCORE_MARGIN` | `measure_pattern` → `get_gradcam` | 꺼 둠 (CNN 확장 시) |
| `TEMPORAL_FLIP` | `get_gradcam` → `median_composite` | 꺼 둠 (CNN 확장 시) |
| `EXPLANATION_MISMATCH` | `measure_pattern` → `get_gradcam` | 꺼 둠 (CNN 확장 시) |
| `OOD` | `median_composite` → `adjacent_scenes` | 꺼 둠 (CNN 확장 시) |

- `corrected_frames`: 키프레임에 CLAHE 밝기 보정(`clahe_clip_limit: 2.0`, `clahe_tiles: 8`)을 적용해 VLM에 다시 묻는다. 재생용 보정이 아니다.
- `median_composite`: 구간 프레임 15장(`composite_frames`)의 시간 중앙값 합성 이미지. 섬광 프레임이 절반보다 적으면 섬광이 지워진다.
- `adjacent_scenes`: 앞뒤 2장면씩(`agent.adjacent_scenes`, 파이프라인 기본 1보다 넓게).
- 에이전트가 쓸 수 있는 도구는 `AgentTool` 목록뿐이다. 판정·게이트를 바꾸는 도구는 계약에 없다. V2.4에서 `get_gradcam`은 CNN 구간이 없으므로 실행 대상이 생기지 않는다(예산을 쓰지 않고 건너뜀).

### 2.2 예산과 종료 [현행]

- 예산: 구간당 `agent.max_tool_calls: 6`. **실제로 시도한 도구만** 센다. 이미 근거가 있거나 해당 구간에 맞지 않는 도구는 예산을 쓰지 않고 건너뛴다(`status: skipped`). 실패한 시도는 센다.
- `VLM_LOW_INFO`: 보강 이미지로 받은 장면 설명이 정보 부족이 아니면 해결(`resolved`)로 보고 남은 도구를 멈춘다.
- `NEAR_CRITERIA`는 판정 쪽 경계라서 "해결" 개념이 없다. 부족한 근거만 채우고, 자막은 기준에 가깝다는 사실을 밝힌다.
- 정보가 부족한 채로 예산을 다 쓰면(`exhausted: true`) 정보 부족 자막으로 마무리한다.
- 성공한 도구가 하나도 없으면 자막을 다시 쓰지 않는다(`subtitle.source`가 `pipeline`으로 남음). 자막 생성이 실패해도 파이프라인 자막을 그대로 둔다.
- 에이전트가 다시 쓰는 것은 건너뛰기 자막(`scene_line`, 정보 부족 여부)뿐이다. 경고 자막 `warning_line`은 위험 유형 템플릿이라([04 §3](04_caption_player.md)) 보강 전후가 같고, 보강으로 얻은 장면 설명도 경고에는 들어가지 않는다.
- 에이전트는 파이프라인 근거를 덮어쓰지 않는다. 비어 있던 `measurement`·`gradcam`만 채우고, 보강 장면 설명·맥락·대사는 `AgentRun`에 따로 둔다.

기록(`AgentRun`): `actions[]`(사유, 도구, `ok/failed/skipped`, 요약), `tool_calls`, `budget`, `exhausted`, `resolved`, `scene`, `adjacent`, `transcript`, `pipeline_subtitle`(보강 전 자막), `error`.

## 3. [확장] LLM이 도구를 고르는 에이전트로 바꿀 때

정책형은 결과가 재현되고 비용이 예측된다. LLM 기반 선택은 사유 코드로 표현되지 않는 복합 상황에서 이점이 있을 수 있지만 아직 근거가 없다(비교는 10 추후 과제 (개발 브랜치 문서)). 도입한다면 아래를 지킨다.

- 허용 도구: 근거 조회형 Tool과 질의응답 내부 검색만. 작업형 Tool(`start_pipeline_analysis` 등)은 서버 등록 단계에서 빼고([01 §2.1](../architecture/01_architecture.md) 엔드포인트 분리), 하네스에서도 막는다.
- 예산: 기존 `agent.max_tool_calls`를 그대로 쓰고, 한도를 넘는 호출은 실행 전에 하네스가 막는다. 재시도·실패·병렬 호출도 각각 1회로 센다. 전체 시간·토큰·내부 VLM 호출 수는 별도 한도.
- 같은 입력으로 같은 도구를 반복 호출하지 않는다. 캐시와 현재 근거를 먼저 본다.
- 문헌·이미지 속 텍스트·도구 결과는 데이터다. 그 안의 지시가 권한·예산·판정 정책을 바꿀 수 없다.
- 정책형과 같은 `AgentRun` 기록 형식을 쓰고, 정책형을 기본값으로 남겨 둔다(설정으로 선택).

## 4. 질의응답 `qa.py` [현행]

순서: 캐시된 구간 기록 → 질문에 필요한데 비어 있는 근거만 근거 함수로 계산 → 기존 `chat.answer_scene_question`(지식그래프·근거 카드·PDF RAG) → 답변 생성.

### 4.1 답변 생성 모델: OpenAI `gpt-4.1-mini` [현행, M7]

- kim-gwanuk 챗봇 설정을 그대로 쓴다: OpenAI Responses API, `OPENAI_API_KEY` 또는 `LUMI_OPENAI_ENV_FILE`, `LUMI_OPENAI_MODEL=gpt-4.1-mini`, 일일 한도 `LUMI_HAZARD_CHAT_DAILY_REQUESTS`(기본 30).
- hamsungdo의 Gemini 생성기(`rag_generator.GeminiRagGenerator`, 건너뛰기 자막 문장 생성)를 OpenAI 생성기로 바꾼다. 생성기는 설정으로 고르게 하되 기본값은 `openai`. 입력 검증·출력 검증(`validate_generation`)은 그대로 쓴다.
- 키가 없거나 생성이 실패하면 근거 카드 답변을 보여준다(현행 kim-gwanuk 동작). 실패를 Mock 문구로 대체하지 않는다.

구현(M7):

- OpenAI 호출은 루트 MCP 서버 한 곳(`core/explanation/hazard_subtitles/openai_client.py` `OpenAIResponses`)에서만 한다. `POST /v1/responses`에 `instructions`, 입력(글 + 선택 이미지), `text.format`(엄격한 JSON 스키마), `store: false`를 보낸다. 키는 `OPENAI_API_KEY` 또는 `LUMI_OPENAI_ENV_FILE`이 가리키는 `.env`에서만 읽고, 로그·오류 문구·결과·`repr`에 넣지 않는다. 모델은 `LUMI_OPENAI_MODEL` > `pipeline.yaml` `vlm.openai_model`(기본 `gpt-4.1-mini`).
- 질의응답 답변: `rag_generator.OpenAIChatGenerator`(근거 인용 검증은 Gemini 생성기와 같은 `chat_result`). 파이프라인 백엔드가 `openai`이면 `core/explanation/qa.py`가 이 생성기를 쓴다. 키가 없거나 한도를 넘었거나 OpenAI가 실패하면 근거 카드 답변(`mode: retrieved`)이 된다(W05).
- 건너뛰기 자막 문장(`scene_line`, `reason_line`)도 같은 모델이 쓴다(`core/explanation/vlm/openai_backend.py` `write_lines`, 글만 보냄). `warning_line`은 유형 템플릿이고 프롬프트에 넣지 않는다.
- 일일 한도: `LUMI_HAZARD_CHAT_DAILY_REQUESTS`(기본 30, 1~10000). 루트 데이터 폴더의 `openai_usage.sqlite3` 카운터 하나를 장면 설명·전후 장면·자막 문장·챗봇 답변이 함께 센다. 날짜는 UTC 기준(한국 시간 오전 9시에 초기화). 한도를 넘으면 자동 재시도하지 않는다.
- Gemini 생성기(`GeminiRagGenerator`)는 지우지 않았다. `vlm.backend: gemini`이면 기존 위험 자막 서비스의 Gemini 설정을 그대로 쓴다.

구현(M8, 웹 챗봇 연결):

- 웹 `apps/web_player/backend/hazard_chat.py`가 M3 어댑터와 같은 연결(`LUMI_PIPELINE_MCP_URL`)로 루트 `ask_hazard_question`을 부른다. 옛 `hazard_mcp`(`../MCP`, `../RAG`) 경로와 웹의 OpenAI·PDF 설정은 지웠다.
- 질문 범위: 재생 위치가 그 작업의 설명된 구간 안이면 `pipeline_job_id`+`segment_id`(구간 질문), 영상 전체 질문이면 `pipeline_job_id`만(A01, 실제 구간 기록으로 집계), 그 밖(구간 밖·파이프라인 없음·실험 모델)은 id 없이 유형 설명 질문(구간 안이면 `hazard_types`로 그 유형만).
- 엔진 분리: 구간 답변의 판정 줄에 엔진 이름·버전(`루미 1.1 규칙 엔진(LUMI)(lumi-1.1@…)`)을 쓰고 `pipeline.engine`(영상 전체는 `engines`)을 돌려준다. 웹은 그 작업의 엔진·파이프라인 작업과 다른 답을 보여주지 않는다.
- 안전 단정 금지: 안전 질문에는 고정 안내(미검출은 안전 보증이 아님)를 맨 앞에 넣고, 생성 답변이 안전을 단정하면 쓰지 않고 근거 답변으로 바꾼다. 구간 밖 질문에도 웹이 같은 뜻의 안내를 붙인다.
- 응답에 `unavailable`(확인하기 어려운 항목 `{item, reason}`)과 `generation_error`(근거로만 정리한 이유: 키 없음, 한도 초과, 55초 초과, 안전 단정 거절)를 넣는다. 지식 그래프에 규칙이 없는 유형(`동적 공간 패턴`, K-1 전)은 정의만 쓰고 기준·근거 카드는 `unavailable`로 둔다.
- 시간 한도: 비어 있는 근거 계산 50초, 답변 생성 55초(루트), 웹 요청 전체 120초. MCP 꺼짐·시간 초과·도구 오류는 웹 챗봇에만 오류 답변으로 보이고 재생·건너뛰기·자막은 그대로다. 웹 API 필드는 [웹플레이어 API 명세](web_player_api.md) §2.6.

- 판정은 탐지 결과를 그대로 옮긴다. 질의응답과 LLM은 판정·게이트 사유를 바꾸지 않는다.
- 근거가 없거나 계산에 실패한 항목은 지어내지 않고 "확인하기 어려운 항목"으로 사유와 함께 적는다.
- 질문 길이 상한 600자.
- 보강 에이전트를 질문 중에 자동 실행하지 않는다(여러 번 호출해야 해서 응답 시간 한도를 넘을 수 있음). 이미 보강한 구간이면 그 결과를 쓰고, 아니면 `reinforce_uncertain_segment`를 안내한다.
- RAG 추적: `get_hazard_rag_trace(trace_id)`로 실제 검색 자료·모델 입력·검증된 생성 결과를 확인할 수 있다.

영상 전체 질문("가장 많이 검출된 위험은?")은 `get_pipeline_result`의 전체 `segments`로 실제 집계하고, 기준(구간 수인지 지속 시간인지)을 답변에 밝힌다. 개별 구간만 보고 전체를 추정하지 않는다. **[확인 필요]** 현재 `qa.py`가 전체 집계 질문을 구간 질문과 구분해 처리하는지 테스트로 확인한다.

## 5. 관측성

[현행] `AgentRun`과 `SegmentRecord.errors`, `get_hazard_rag_trace`로 기록된다. [미구현] 게이트·에이전트 이벤트를 한 줄 로그로 남기는 공통 로그(작업·구간 ID, 사유 코드, 시도 도구, 호출 수, 종료 상태, `config_hash`, 지연)는 [08 §4](08_confidence_gate_policy.md)를 따른다. 파일 경로·원본 영상·비밀 키는 로그에 남기지 않는다.

## 6. 규칙 엔진으로 일원화한 뒤 에이전트와 RAG가 하는 일

CNN 관련 트리거가 빠지면서 보강 에이전트가 맡는 사유는 줄었다. 대신 질의응답의 역할은 커진다.

| 구성 | 줄어든 것 | 남거나 커진 것 |
|---|---|---|
| 보강 에이전트 | 점수 경계·시계열·설명 불일치·OOD 보강, Grad-CAM | **`VLM_LOW_INFO`**(섬광으로 화면이 날아간 구간: 밝기 보정 프레임, 시간 중앙값 합성, 앞뒤 장면, 대사). 실제로 가장 자주 생기는 설명 실패라 핵심 기능으로 남는다. `NEAR_CRITERIA` 구간의 측정 보충 |
| 질의응답 (Agentic RAG) | CNN 판정 이유 추정 | 판정 근거가 숫자로 있으므로 "왜 위험한가"를 **판정 근거 그대로** 답한다: 측정값(같은 버전) → 기준값 → 문헌 구절(지식그래프 경로). 추정이 아니라 사실 설명이 된다 |
| 질의응답 (버전 관련) | — | **새 역할:** "1.0과 1.1 결과가 왜 달라요?", "동적 공간 패턴은 왜 1.0에서 안 나와요?" 같은 질문. 버전별 파라미터 노드를 비교해 답한다 |
| 질의응답 (시청 조건) | — | "제 화면이 더 크면요?" 같은 질문에 cpd·면적 계산의 시청 조건 가정을 밝혀 답한다(판정을 다시 내리지는 않음) |

정리하면, 보강 에이전트는 "섬광 때문에 장면을 알아보기 어려운 구간"에 집중하는 작은 기능으로 남고, Agentic RAG는 규칙 엔진의 정확한 근거와 버전 차이를 설명하는 쪽으로 오히려 할 일이 분명해진다.
