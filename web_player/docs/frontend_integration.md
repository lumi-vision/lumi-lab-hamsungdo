# 웹플레이어 화면 연동 안내 (프론트엔드 개발자용)

이 문서는 웹플레이어 UI를 새로 만드는 분을 위한 안내예요. 서버 API가 화면에 주는 값과 화면이 지켜야 할 규칙을 정리했어요.

- 기준 코드: 2026-12-08부터 원본은 `lumi-vision/lumi` `260f170`의 새 웹플레이어예요(브랜치 `feat/lumi-v2-ui`). 이전 원본 `lumi-lab-kim-gwanuk` `d7b1e87` 위에서 만든 V2.5 M3~M8과 표시 유형을 새 화면 위에 다시 붙였어요. 병합 기록은 `SOURCE.md` "새 원본으로 교체"에 있어요.
- 명세: `docs/spec/docs/04_caption_player.md`(화면), `02_e2e_contract.md` §5(`correction`), `05_agent_harness.md` §1·§4(챗봇), `07_implementation_validation.md`(수용 테스트 W01~W07, V01~V05, A01).
- 진행 방식: 새 데이터는 **서버 API에 먼저** 넣었어요. 지금 화면에는 최소한만 붙였어요. 화면 문구 규칙은 DOM을 쓰지 않는 **별도 JS 파일**에 모았어요. 새 UI에서도 그 파일을 그대로 불러 쓰거나, 같은 규칙으로 옮기면 돼요.

## 1. 화면 코드(`web/`) 변경

### 1.1 새 원본(260f170) 화면에서 달라진 것

| 바뀐 점 | 연동에 주는 영향 |
|---|---|
| 결과 상태 줄(`#result-status`)이 없어요 | 엔진 이름은 작업 목록 제목, 위험 타임라인 접두어, 건너뛴 뒤 자막 툴팁, 챗봇 머리글에 나와요. `resultStatus()`는 다른 화면을 위해 남겨 두었어요 |
| 분석 시작이 분석 메뉴 안으로 옮겨졌어요(`#menu-analyze`, 안내 `#analyze-hint`) | 개인정보 안내 `#ai-notice`는 `#analyze-hint` 바로 아래에 있어요 |
| 모델 업로드가 없어요(`POST /api/models` → 405, `#model-dialog` 없음) | 모델 목록은 내장 루미 1.0·1.1·1.2와 ROI 실험 모델, 예전에 올린 모델뿐이에요 |
| 위험도 그래프(`#seek-risk-curve`) | `result.risk_curve`·`processed_risk_curve`를 그려요(§3.3) |
| 영상 여러 개 삭제, 처리 내역 지우기 | §3.7 |
| 챗봇 대화가 영상마다 따로예요. 답변 본문은 글자 단위로 타이핑돼요 | 머리글·안내는 먼저 보이고, 답변 문단(`.chat-answer`)만 타이핑해요. 참고 자료·확인하기 어려운 항목은 타이핑이 끝난 뒤 붙어요 |
| 자산 주소에 버전이 붙어요(`/assets/app.js?v=…`) | `tools/build_preview.py`가 새로 계산해요. 우리 규칙 파일(`hazard-display.js` 등)은 버전 없이 불러요 |

### 1.2 원본 대비 우리 변경

| 파일 | 변경 | 이유 |
|---|---|---|
| `web/danger-skip.js` | 건너뛰기 버튼을 누른 뒤 영상이 실제로 목표 시각에 도착(`seeked`, 0.25초 이내)했을 때만 자막을 띄워요. 위험 유형을 먼저 보여주고, `describe(range)`로 저장된 설명을 받으면 `장면 설명 줄` + `건너뛴 이유 줄`로 바꿔요. 다른 결과를 열거나 다시 건너뛰면 늦게 온 응답은 버려요. `engineTitle()`로 자막 툴팁에 엔진 이름을 넣어요. 원본에서 쓰던 구간별 `scene` 합치기는 지웠어요. | 04 §2.1: "건너뛰었어요"는 실제로 건너뛴 경우에만. 설명은 서버 파이프라인이 미리 만든 것만 쓰고, 화면에서 새로 만들지 않아요(M4). 04 §2.3 엔진 표시(M5) |
| `web/app.js` | `describeSkip`(→ `POST /api/jobs/{id}/skip-scene`) 추가. 처음 불러올 때 `/api/config`의 `explanation_notice`를 `#ai-notice`에 넣어요(없으면 숨김). 작업 목록 제목·위험 타임라인 접두어를 `engine-label.js`로 만들어요(새 화면에는 결과 상태 줄이 없어요). 작업 목록에 진행 줄 하나를 더 넣었어요(`job-progress.js`). 설명이 진행 중이면 작업이 완료돼도 목록을 계속 새로 고쳐요(`jobIsActive`). 원본의 `lumi-partial-1-1` 하드코딩과 `B2` 접두어는 지웠어요. 챗봇 답변은 `chat-reply.js`의 `chatReplyView`로 그려요(머리글·안내·답변·확인하기 어려운 항목·fallback 사유·참고 자료). 질문에는 늘 지금 모델(`model_id`)과 작업(`analysis_job_id`)을 함께 보내요. | M4, M5, M6, M7, M8 |
| `web/engine-label.js` (새 파일) | 엔진 이름, 실험 모델, "검사하지 않음" 문구 규칙. 유형 이름은 표시 유형으로(`hazard-display.js`) | 04 §2.3, V02, V05 (M5) |
| `web/hazard-display.js` (새 파일) | 엔진 유형 → 표시 유형. 위험 구간·건너뛰기 자막·타임라인은 구간을 표시 유형별로 나눠 같은 이름을 한 번만, 유형 선택 체크박스는 표시 유형 하나에 하나 | 2026-12-08 결정 |
| `web/job-progress.js` (새 파일) | 두 진행률(보정·장면 설명)과 "재생 가능" 문구 규칙 | 04 §2.2, W04 (M6) |
| `web/chat-reply.js` (새 파일) | 챗봇 답변 한 개에 보여줄 것: 엔진·범위 머리글, 안내, 확인하기 어려운 항목, fallback 사유, 참고 자료(웹 주소만 링크) | 05 §4.1, A01 (M8) |
| `web/index.html` | `hazard-display.js`, `engine-label.js`, `job-progress.js`, `chat-reply.js`를 `app.js` 앞에 불러와요. 분석 메뉴의 `#analyze-hint` 아래에 개인정보 안내 한 줄(`<p id="ai-notice" class="ai-notice" hidden>`)을 넣었어요. | 06 §2.4 (M7), M8 |
| `web/styles.css` | `.ai-notice` 한 줄(작은 회색 글씨). 챗봇의 `.chat-reply-heading`(엔진·범위), `.chat-notice`(안내 상자), `.chat-fallback`(근거로만 정리한 이유), 오류 답변 글씨색 | M7, M8 |
| `LUMI-preview.html` | `tools/build_preview.py`로 다시 만든 단독 미리보기 파일 (위 스크립트 포함) | |

`web/local.js`는 바꾸지 않았어요(로컬 미리보기에는 안내 문구가 없어요). 작업 목록의 새 진행 줄은 기존 `.job-item small` 스타일을 그대로 써요(클래스 `job-phases`).

## 2. 화면 규칙 파일 (DOM 없음, Node로 테스트)

| 파일 | 함수 | 테스트 |
|---|---|---|
| `web/engine-label.js` | `engineLabel(model)`, `jobTitle(job, model)`, `resultStatus(job, model, config)` → `{text, title}`, `dangerViewPrefix(model)`, `skipCaptionTitle(model)`, `uncheckedHazardTypes(model, config)` | `node tests/test_engine_label.cjs` |
| `web/job-progress.js` | `jobProgressSummary(job)`, `jobProgressTitle(job)`, `jobIsActive(job)` | `node tests/test_job_progress.cjs` |
| `web/danger-skip.js` | `createDangerSkip(...)`의 `skipCaption`(건너뛴 뒤 자막 문구), `mergeDangerSegments` | `node tests/test_danger_skip.cjs` |
| `web/hazard-display.js` | `hazardDisplayTable(config, model)`, `displayHazardTypes(types, table)`, `explainHazardType(type, table)`, `displayDangerSegments(segments, table)`, `hazardOptionGroups(types, table)` | `node tests/test_hazard_display.cjs` |
| `web/chat-reply.js` | `chatReplyView(response)` → `{heading, notices, text, error, unavailable, fallback, sources[{title, href}]}`, `chatSafeHref(url)` | `node tests/test_chat_reply.cjs` |

새 UI가 React 같은 프레임워크라면 이 함수들을 그대로 가져가 쓰는 것을 권해요. 문구를 바꾸고 싶으면 함수와 테스트를 함께 고쳐 주세요. 서버 값의 의미는 그대로 두고 문구만 바꾸면 돼요.

## 3. 화면이 쓰는 API 필드

### 3.1 `GET /api/models` — 엔진 표시

| 필드 | 값 | 화면 |
|---|---|---|
| `id` | `lumi-partial-b2`(루미 1.0), `lumi-partial-1-1`(루미 1.1), `lumi-grid-1-2`(루미 1.2), `lumi-spectral-roi-1-2`(ROI 1.2, 실험), 예전에 올린 모델은 임의 id | |
| `name` | `루미 1.0`, `루미 1.1`, `루미 1.2`, `루미 부분 감광 · ROI 1.2`, 예전 업로드 이름 | 엔진 이름은 이 값을 그대로 써요. 화면에 버전 문자열을 따로 적지 마세요 |
| `format` | `b2`(내장 루미 1.0·1.1·1.2), `roi`, `onnx`·`pt` 등(예전 업로드 확장자) | **`b2`면 판정 엔진, 아니면 실험 모델**이에요(`isLumiEngine`). 장면 설명은 1.0·1.1에만 있어요(§4 규칙 14) |
| `runnable` | `true`/`false` | 분석 버튼 사용 가능 여부 |

### 3.2 `GET /api/config` — 검사 유형, 개인정보 안내

| 필드 | 값 | 화면 |
|---|---|---|
| `explanation_notice` | 문자열 또는 `null` (M7) | 장면 설명이 외부 AI 서비스로 무엇을 보내는지 알리는 문구예요. **값이 있으면 그대로 보여주고, `null`이면 아무것도 표시하지 마세요.** 문구는 루트 MCP 서버가 자기 설정으로 만들어요(`get_pipeline_capabilities`의 `privacy_notice`). 서버에 물어보지 못하면 "설정에 따라 … 외부 AI 서비스(기본: OpenAI)로 전송될 수 있어요"라는 조심스러운 문구가 와요. 파이프라인 미연결이거나 외부 서비스를 쓰지 않는 설정이면 `null`이에요. 웹 서버가 5분 동안 기억하므로 화면에서 따로 다시 물을 필요는 없어요. |
| `hazard_types` | 전체 8종 `["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴", "동적 공간 패턴"]` | |
| `lumi_hazard_types` | `{model_id: [그 엔진이 검사하는 유형]}`. 1.0은 7종(`동적 공간 패턴` 없음), 1.1·1.2는 8종 | 유형 선택 체크박스. **전체 − 이 목록 = "검사하지 않음"** |
| `hazard_display` | `{model_id: {엔진 유형: {"display": [표시 유형], "detail": "구분 말"}}}`(1.0·1.1·1.2). 원본은 루트 `config/hazard_display.json` 한 곳이고 엔진 버전별로 정할 수 있어요. 지금은 `교집합` → `휘도 플래시`·`빠른 장면 전환`, `정적·동적 공간 패턴` → `공간 패턴` | **사용자에게 보이는 유형 이름은 모두 이 표로 바꿔요**(§4 규칙 13). 표에 없는 유형은 이름 그대로 |
| `lumi_analysis_modes` | `true` | 원본만 검사(`detect`) / 보정 검증(`verify`) 선택을 보여줄지. 두 모드 모두 서버 PC에 FFmpeg·ffprobe가 필요해요. 없으면 작업이 `B2 분석에는 FFmpeg와 ffprobe가 필요합니다.`로 실패하니, 작업 오류를 그대로 보여주세요 |

"검사하지 않음"과 "검출 안 됨"은 달라요(V02). 루미 1.0 결과에서 `동적 공간 패턴`을 "위험 없음"이나 "미검출"로 표현하면 안 돼요. 표시 이름으로는 `공간 패턴(움직이는 무늬) 검사하지 않음`이에요(`explainHazardType`).

### 3.3 작업 `GET /api/jobs?video_id=…` (`POST /api/jobs`, `POST /api/jobs/{id}/cancel`도 같은 모양)

기존 필드: `id`, `video_id`, `model_id`, `kind`(`analysis`/`subtitles`), `analysis_mode`(`detect`/`verify`), `hazard_types`(고른 유형, 전체면 없음), `status`(`queued`/`running`/`completed`/`failed`/`cancelled`), `progress`(0~100 또는 `null`), `stage`(루미가 보내는 한글 단계), `estimated_finish_at`, `error`, `result`.

#### `phases` — 두 진행률과 재생 가능 (M6, 서버가 매번 계산)

루미 1.0·1.1 분석 작업에만 있어요. 자막 작업, 루미 1.2 작업, 실험 모델 작업은 `null`이에요.

```json
"phases": {
  "playable": false,
  "lumi": {"mode": "verify", "state": "running", "percent": 70, "stage": "루미 1.1 · 감광 30% 후보 재검사 중"},
  "explanation": {"state": "running", "percent": 40, "stage": "evidence", "error": null}
}
```

| 필드 | 값 | 화면 문구 예 (`job-progress.js`) |
|---|---|---|
| `playable` | `true`: 루미 실행이 끝나 결과가 있어요. 장면 설명이 안 끝났어도 `true`예요 | `재생 가능 · 장면 설명 40%` |
| `lumi.mode` | `verify`: 보정(원본 검사 포함), `detect`: 원본 검사만 | `보정 70%` / `원본 검사 30%`. **`detect` 작업에는 "보정" 진행률을 보이지 마세요** |
| `lumi.state` | `queued`, `running`, `completed`, `failed`, `cancelled` (작업 `status`와 같음) | `보정 대기`, `보정 70%`, `보정 완료` |
| `lumi.percent` | 0~100 정수 또는 `null`(진행 정보 없음. 원격 실행 등) | `null`이면 `보정 중` |
| `lumi.stage` | 루미 진행 단계 한글 그대로. 예: `루미 1.1 · 원본 검사 중`, `루미 1.1 · 감광 30% 후보 재검사 중`, `완료 · 미검출 후보 1개`, `원본 검사 완료 · 위험 구간 2개` | 툴팁 `보정: 루미 1.1 · 감광 30% 후보 재검사 중` |
| `explanation.state` | `waiting`(측정 파일 대기·작업 대기), `queued`, `running`, `completed`, `failed`, `cancelled`, `off`(이 작업에는 장면 설명을 하지 않음: 파이프라인 미연결 등) | `장면 설명 대기`, `장면 설명 40%`, `장면 설명 완료`. **`failed`·`cancelled`·`off`는 모두 `장면 설명 없음`** |
| `explanation.percent` | 0~100 정수 또는 `null` | |
| `explanation.stage` | `queued`, `probe`, `detecting`, `scenes`, `evidence`, `agent`, `warning` 또는 `null` | 툴팁: 영상 확인 / 위험 구간 확인 / 장면 전환 찾기 / 근거 수집 / 근거 보강 / 자막 정리 |
| `explanation.error` | `failed`일 때 한글 사유(예: `장면 설명 서버에 연결하지 못했어요.`) 또는 `null` | 툴팁에만. 오류로 크게 띄우지 마세요(작업은 실패가 아님) |

두 진행률은 서로 기다리지 않아요(W04). 장면 설명이 먼저 끝나도 `playable`은 루미 실행이 끝나야 `true`예요. 반대로 보정이 먼저 끝나면 장면 설명이 진행 중이어도 바로 재생할 수 있어요.

**새로 고침:** `status`가 `queued`/`running`이거나 `explanation.state`가 `waiting`/`queued`/`running`인 작업이 있으면 계속 새로 고쳐 주세요(`jobIsActive`, 지금은 1.5초 간격). 완료된 작업이라도 설명이 끝나면 결과에 장면 설명 자막이 붙어요.

#### 장면 설명 원래 필드 (M3)

`phases.explanation`이 아래 값을 정리한 것이에요. 새 화면에서는 `phases`를 쓰면 돼요.

| 필드 | 값 |
|---|---|
| `pipeline_status` | `null`(시작 안 함), `waiting`, `queued`, `running`, `completed`, `failed`, `cancelled` |
| `pipeline_stage`, `pipeline_progress` | 파이프라인 `get_pipeline_status`의 단계 코드와 0~100 |
| `pipeline_error` | 실패 사유 |
| `pipeline_job_id` | 파이프라인 작업 id (화면에서 쓸 일 없음) |

#### `correction` — 보정 결과 기록 (M5)

루미 1.0·1.1 작업에만 있어요(루미 1.2·실험 모델·M5 이전 작업에는 없음).

```json
"correction": {
  "status": "completed",
  "engine": {"model_id": "lumi-partial-1-1", "name": "lumi-1.1"},
  "verified_strengths": [{"reduction_percent": 30, "filename": "processed.mp4", "corrections": []}],
  "segments": [{"segment_id": "3fa2c1d9e8b7-s001", "status": "verified"}]
}
```

| `status` | 의미 | 화면 문구 예 |
|---|---|---|
| `not_requested` | 원본만 검사(`detect`) | 보정 관련 표시 없음 |
| `running` | 보정·재검사 중 | `보정 70%` (`phases` 사용) |
| `completed` | 재검사를 통과한 보정본이 1개 이상 | `재검사 통과` |
| `no_verified_candidate` | 90%까지 통과한 보정본 없음 | `재검사를 통과한 보정본 없음` (원본 + 건너뛰기로 재생) |
| `failed` / `cancelled` | 실패·취소 | **보정본을 재생하지 말고, 원본으로 자동 전환하지도 마세요** |

- `verified_strengths[]`: `reduction_percent`(0~90), `filename`, `corrections`(`red_chroma`·`temporal`·`pattern` 중 추가 보정). 재생 주소는 `result.verified_strengths[].url`을 쓰세요.
- `segments[]`: 파이프라인 구간(`segment_id`)별 `verified`(보정본 재검사에서 미검출) / `failed`. 장면 설명이 붙은 뒤에만 채워져요. 보정 적용 표시는 `verified`일 때만 해 주세요.

#### `result` — 분석 결과

| 필드 | 값 | 화면 |
|---|---|---|
| `kind` | `video`(보정본 있음), `detection`(원본 검사 또는 통과 후보 없음), `regions`(ROI 실험 모델) | |
| `url`, `verified_strengths[].url` | 보정본 주소 (첫 번째가 최소 감광) | 보정본·비교 보기 |
| `danger_segments[]` | 원본 위험 구간 `{start, end, risk, scene, reason, low_info, segment_id}` (초, `[start, end)`) | 건너뛰기 버튼·타임라인 |
| `processed_danger_segments[]` | 보정본 위험 구간 | 보정본 보기 |
| `risk_curve`, `processed_risk_curve`, `verified_strengths[].risk_curve` | `[[초, 점수 0~100], …]`(최대 1024점) 또는 없음. 루미가 계산한 종합 위험도예요. 1.0·1.1은 50점이 검출 기준이에요 | 위험도 그래프(새 원본 그대로). 판정은 `danger_segments`만 따라요 |
| `danger_segments[].scene` / `.reason` / `.low_info` | 파이프라인이 저장한 자막 사본(장면 설명 줄 / 건너뛴 이유 줄 / 정보 부족 여부). MCP 서버가 꺼졌을 때 서버가 대신 쓰는 값이에요 | **화면이 직접 읽지 말고 `skip-scene` 응답을 쓰세요** |
| `danger_segments[].segment_id` | `<12자리>-s001` 형식 또는 없음 | 화면에서 쓸 일 없음(서버가 찾음) |
| `pipeline_job_id`, `pipeline_engine` | 자막 사본의 출처(`lumi-1.0`/`lumi-1.1`) | 화면에서 쓸 일 없음 |

### 3.4 건너뛴 뒤 자막 `POST /api/jobs/{id}/skip-scene`

요청: `{"view": "original" | "result" | "compare", "start": 초, "end": 초}`. 건너뛴 범위(겹친 구간을 합친 범위)를 보내요.

응답:

```json
{"status": "ready", "scene": "무대 위에서 가수가 노래하고 있어요.", "reason": "화면이 밝아졌다 어두워지는 깜박임이 빠르게 반복돼 건너뛰었어요.", "low_info": false}
```

| `status` | 의미 | 화면 문구 (`danger-skip.js` `skipCaption`) |
|---|---|---|
| `ready` | 저장된 자막이 있음 | 1줄 `scene`, 2줄 `reason`. `reason`이 비면 2줄은 `휘도 플래시 위험으로 건너뜀` |
| `preparing` | 장면 설명이 아직 진행 중 | `설명을 준비하고 있어요` + 2줄 `휘도 플래시 위험으로 건너뜀` |
| `unavailable` | 설명 실패·MCP 꺼짐(사본도 없음)·루미 1.2·실험 모델·다른 엔진 기록 등 | `휘도 플래시 위험으로 건너뜀` (위험 유형만, 최대 3개 + `외`) |

- `low_info: true`면 `scene`이 정보 부족 문장이에요(예: `화면 전체가 섬광으로 덮여 내용을 확인하기 어려운 구간이에요. 직전에는 …, 직후에는 …`). 그대로 보여주면 돼요.
- 요청이 실패하거나 응답이 늦어도 위험 유형만 보여주면 돼요. 서버는 5초 안에 답해요.
- 툴팁: `skipCaptionTitle(model)` → `루미 1.1 분석 결과` / `실험 모델 결과`. 건너뛴 순간의 작업 기준이에요.

### 3.5 엔진 표시 문구 (`engine-label.js`)

| 위치 | 예 |
|---|---|
| 작업 목록 제목 | `루미 1.1 · 보정 검증`, `루미 1.0 · 원본 검사`, 실험 모델 `내 모델 · 실험 모델 결과`, 자막 작업 `자막` |
| 결과 상태 (새 화면에는 없음, `resultStatus`) | `루미 1.0 · 원본 검사 완료 · 동적 공간 패턴 검사하지 않음`, `루미 1.1 · 선택 2유형 · 재검사 통과`, `루미 1.0 · 원본에서 위험 미검출 · 감광 0% · 동적 공간 패턴 검사하지 않음`, 실험 모델 `실험 모델 결과` |
| 결과 상태 툴팁 | `검사한 유형: 휘도 플래시 · …` + `루미 1.0은 동적 공간 패턴 유형을 검사하지 않아요.` / 실험 모델 `판정 권한이 없는 실험 모델의 결과예요. 장면 설명을 만들지 않아요.` |
| 위험 타임라인 | `루미 1.0 원본 위험 구간 3개`, `루미 1.1 보정본 검출 구간 없음` (실험 모델은 접두어 없음) |

### 3.6 챗봇 `POST /api/hazard-chat` (M8)

웹 서버가 루트 MCP 서버의 `ask_hazard_question`에 묻고 답을 그대로 옮겨요. **웹은 OpenAI를 직접 부르지 않아요**(키도 루트 `.env`에만 있어요). 연결 주소는 장면 설명과 같은 `LUMI_PIPELINE_MCP_URL`(같은 PC만)이에요. 판정은 바뀌지 않고, 챗봇은 설명만 해요.

요청 본문:

| 필드 | 값 | 비고 |
|---|---|---|
| `question` | 1~600자(앞뒤 공백 제외) | 넘으면 HTTP 422 |
| `video_id` | 지금 영상 id 또는 `null` | 없는 영상이면 404 |
| `model_id`, `analysis_job_id` | 지금 모델과 **화면에 표시된 결과**의 작업 id(`app.js` `chosenJob`), 표시된 결과가 없으면 `null` | 늘 함께 보내 주세요. 챗봇은 이 결과로만 답하고, 다른 완료 결과를 스스로 고르지 않아요(아래 `no_result`). 답은 **이 작업의 엔진(루미 1.0/1.1/1.2) 기준**이에요. 1.2는 장면 설명이 없어 `type` 범위로 답해요 |
| `at_seconds` | 재생 위치(원본 시각, 초). 위험 타임라인을 눌러 물을 때만 | `video_id` 없이 보내면 422 |
| `view` | `original`, `result`, `compare` | 보정본도 원본 시각을 그대로 써요 |
| `previous_topic` | 앞 답변의 `topic` | 이어지는 질문용 |

서버가 질문 범위를 정해요(`scope`):

| `scope` | 언제 | 루미 MCP에 넘기는 것 |
|---|---|---|
| `segment` | `at_seconds`가 이 작업의 위험 구간 안이고, 그 구간의 장면 설명이 끝남 | 이 작업의 `pipeline_job_id` + 그 구간의 `segment_id`. 구간이 겹치면 질문에 적힌 유형, 없으면 가장 짧은 구간 |
| `video` | "이 영상", "현재 영상", "전체", "몇 개", "검출된", "구간" 같은 이 영상을 묻는 질문(A01)이고 장면 설명이 끝남 | `pipeline_job_id`만. 루미 MCP가 실제 구간 기록으로 세요 |
| `type` | 그 밖(유형 질문, 구간 밖, 장면 설명 없음·진행 중·실패, 루미 1.2) | 아무 id도 넘기지 않아요. 구간 안이면 그 구간의 유형(`hazard_types`)만 |
| `no_result` | 이 영상을 묻는 질문이나 `at_seconds` 질문인데 표시된 결과가 없음(분석 전, 분석 범위가 달라 결과가 안 보임, 실험 모델, 영상 없음) | **루미 MCP·AI를 부르지 않아요.** `text`는 늘 `이 영상의 분석 결과가 선택돼 있지 않아요. 처리 내역에서 결과를 열고 다시 물어봐 주세요.`, `notices`에 이 영상의 완료 결과(예: `루미 1.0 보정 검증 결과(위험 구간 8개)`) 또는 분석 전이라는 안내 |

"이 영상", "현재 영상"은 영상 전체예요. 장면은 "이 장면", "지금 구간", "현재 위치", "여기"처럼 장면 말이 붙을 때만이에요(2026-12-08 리허설: "현재 영상에서 검출된 위험"이 유형 설명으로 빠져 "검출된 위험 유형이 없다"는 답이 나왔어요).

응답(HTTP 200, 실패도 200):

| 필드 | 값 | 화면 (`chat-reply.js`) |
|---|---|---|
| `text` | 답변 본문(줄바꿈 포함) | 그대로 |
| `mode` | `generated`(AI 답변), `fallback`(AI 답변을 못 만들어 근거로만 정리), `retrieved`(근거 카드 답변), `recorded`(기록 그대로, 예: 위험 구간 없음), `clarify`(유형을 되묻거나 결과를 열어 달라고 함), `error` | `fallback`이면 이유 한 줄 |
| `scope` | `segment`, `video`, `type`, `no_result` (오류면 질문 범위 또는 `null`) | 머리글 `루미 1.1 · 이 구간` / `영상 전체` / `위험 유형 설명` / `분석 결과 미선택` |
| `engine` | `루미 1.0`, `루미 1.1`, `루미 1.2` 또는 `null`(영상 없음·실험 모델) | 머리글 |
| `result` | 답이 기댄 분석 결과 `{job_id, analysis_mode, label}` 또는 `null`(유형 설명·결과 없음). `label`은 `원본 검사 결과`, `보정 검증 결과`, 일부 유형만 검사했으면 `…(선택한 N개 유형)` | 머리글 `루미 1.0 · 보정 검증 결과 · 영상 전체` |
| `topic` | 답변의 위험 유형 또는 `null` | 다음 질문의 `previous_topic` |
| `segment` | `{segment_id, start, end, risk}`(초) 또는 `null` | 필요하면 타임라인 강조 |
| `notices[]` | 서버가 붙인 안내 문장. 예: `1.5초 위치에는 루미 1.1이(가) 검출한 위험 구간이 없어요. 검출되지 않았다고 해서 안전이 보장되지는 않아요.`, `루미 1.0은(는) 동적 공간 패턴을(를) 검사하지 않아요. …`, `… 루미 1.2은(는) 장면 설명을 아직 지원하지 않아 위험 유형 설명으로 답했어요.`, 겹친 구간·보정본 화면·장면 설명 없음 안내 | 답변 위에 그대로 |
| `sources[]` | `{title, url}`. 근거 카드·구현 기준·PDF 구절. `url`은 `http(s)` 주소일 때만, 아니면 `null` | "참고 자료". 링크는 새 탭. K-1부터 논문 DOI·PDF 쪽, 웹 문서 URL, 커밋 고정 코드 링크예요(Notion 아님). 구현 기준은 `url`이 `null`이라 제목만 보여요 |
| `unavailable[]` | `{item, reason}`. 근거가 없거나 계산에 실패·시간 초과한 항목(예: `장면 설명: …`, `동적 공간 패턴 구현 기준·근거 카드: 지식 그래프에 아직 등록되지 않아 …`) | "확인하기 어려운 항목" 목록. **값을 채워 넣지 마세요** |
| `generation_error` | AI 답변을 만들지 않았거나 실패한 이유(키 없음, 일일 한도 초과, 55초 초과, 안전 단정 문장 거절, "검출 없음" 단정 거절, 영상 전체 답에 실제 구간 수가 없음 등) 또는 `null`. "검출 없음"은 실제 구간 기록이 0개일 때만 루미 MCP가 기록 그대로(`recorded`) 안전 보증이 아니라는 안내와 함께 말해요. 구간이 1개 이상인 결과로 답할 때는 단서("안전이 보장되지는 않아요")가 붙어도, "탐지되지 않"·"문제없"·"괜찮"처럼 표현을 바꿔도 생성 답변을 쓰지 않아요 | `AI 답변을 만들지 못해 검색한 근거로만 정리했어요 (이유).` |
| `agent_steps[]` | 루미 MCP가 질문 중에 한 일. 예: `{action: "pipeline_evidence", step: "scene", status: "ok"}`, `{action: "search_evidence", card_id, title, new_source_ids}`, `{action: "answer"}` | 지금 화면은 쓰지 않아요(디버그·발표용) |
| `error` | 성공이면 `null`. 실패면 `{code, message}` | 오류 답변. `text`는 `message` + `재생·건너뛰기·자막은 그대로 쓸 수 있어요.` |

`error.code`:

| 코드 | 의미 |
|---|---|
| `not_connected` | `LUMI_PIPELINE_MCP_URL`이 없거나 같은 PC 주소가 아님 |
| `unreachable` | 루미 MCP 서버가 꺼져 있음 |
| `timeout` | 120초 안에 답이 오지 않음(웹 전체 한도. 루미 MCP는 답변 생성을 55초에서 멈추고 근거 답변으로 마무리해요) |
| `server_error` | 루미 MCP가 오류를 돌려줌 또는 응답 형식이 틀림 |
| `mismatch` | 답이 다른 엔진·다른 작업의 기록이라 보여주지 않음 |

새 화면은 HTTP 오류(4xx·5xx)만 `{text: 오류 메시지, mode: "error"}` 답변으로 보여줘요. 위 `error`가 있는 200 응답은 `chat-reply.js`가 오류 답변으로 그려요.

OpenAI 실패·시간 초과·일일 한도 초과·키 없음은 **오류가 아니에요.** 루미 MCP가 검색한 근거로 정리한 답(`fallback` 또는 `retrieved`)과 `generation_error`를 돌려줘요. `/api/config`의 `hazard_chat_configured`가 `false`면 챗봇 입력을 막고 안내만 보여주세요.

### 3.7 삭제 (새 원본)

| 요청 | 응답 | 비고 |
|---|---|---|
| `DELETE /api/videos/{id}` | `{"deleted": true}` | 영상과 그 작업·결과 폴더를 지워요. 장면 설명이 진행 중이면 루미 MCP에 취소를 보내요(M3) |
| `POST /api/videos/bulk-delete` 본문 `["영상 id", …]` | `{"removed": 지운 영상 수}` | 위와 같아요 |
| `POST /api/videos/{id}/history/clear` 본문 `["작업 id", …]` | `{"removed": 지운 작업 수}` | 끝난 작업(`completed`/`failed`/`cancelled`)만 지워요 |

분석·자막 작업이 진행 중이면 409(`진행 중인 분석이나 자막 생성이 끝난 뒤 삭제해 주세요.`)예요. 원본 영상 파일은 웹플레이어가 받은 사본만 지워요.

## 4. 화면이 지켜야 할 규칙

1. **건너뛰기 버튼은 아무것도 기다리지 않아요.** 위험 3초 전부터 루미 원본 검사 결과(`danger_segments`)만으로 동작해요. 장면 설명·MCP·LLM 상태와 상관없어요.
2. **"건너뛰었어요/건너뜀"은 실제로 건너뛰었을 때만 써요.** 버튼을 눌러 목표 시각에 도착한 뒤에만 자막을 띄워요. 그냥 재생해서 지나간 구간이나 보정본을 그대로 본 경우에는 띄우지 않아요.
3. **다른 작업의 자막을 섞지 마세요.** 같은 영상에 루미 1.0·1.1 작업이 함께 있으면, 지금 재생 중인 작업의 구간·자막·보정본만 보여주세요. `skip-scene`은 그 작업 id로 불러요. 다른 결과로 바꾸면 늦게 온 응답은 버려요.
4. **장면 설명이 없어도 정상이에요.** 설명 실패, MCP 꺼짐, 파이프라인 미연결이면 `장면 설명 없음`으로만 표시하고, 재생·보정본·건너뛰기·타임라인은 그대로 동작해야 해요. 오류 알림으로 띄우지 마세요. OpenAI 키 없음·일일 한도 초과·OpenAI 시간 초과(W05)도 같아요. 설명 전체가 실패하면 `phases.explanation.state`가 `failed`, 일부 구간만 실패하면 그 구간의 `skip-scene`이 `unavailable`(위험 유형만)로 와요.
5. **3초 전 경고는 버튼이 맡아요.** 파이프라인의 `warning_line`(유형 템플릿)은 웹 API에 오지 않아요. 경고에 장면 내용을 넣지 마세요(스포일러 방지).
6. **실험 모델 결과는 판정이 아니에요.** `format`이 `b2`가 아니면 `실험 모델 결과`로 표시하고, 장면 설명을 기대하지 마세요(`phases`·`correction` 없음).
7. **원본 위험 프레임을 자동으로 보여주지 마세요**(04 §5). 썸네일·미리보기도 위험 구간을 피하세요.
8. **늦게 끝난 이전 영상·이전 작업의 응답은 버려요**(지금은 `state.version`으로 확인).
9. **개인정보 안내 문구를 화면에서 새로 쓰지 마세요**(06 §2.4). `explanation_notice`를 그대로 보여주세요. 외부 서비스의 데이터 보관 방식을 단정하는 문구(예: "저장하지 않아요")를 덧붙이지 마세요. 우리가 확인한 내용이 아니에요.
10. **챗봇 실패는 챗봇 안에서만 보여주세요**(M8). MCP 꺼짐·시간 초과·한도 초과여도 재생·보정본·건너뛰기·자막은 그대로예요. 챗봇이 답을 기다리는 동안에도 다른 조작을 막지 마세요.
11. **"안전하다"는 말을 화면에서 만들지 마세요**(M8). 위험 구간이 없어도 "안전한 영상", "봐도 돼요" 같은 문구를 덧붙이지 말고 서버의 `notices`·`text`를 그대로 보여주세요. 미검출은 안전 보증이 아니에요.
12. **출처를 숨기지 마세요**(M8). `sources`가 있으면 제목을 모두 보여주고, `url`이 있을 때만 링크로 만드세요. `unavailable`은 빈 값으로 두거나 추측으로 채우지 마세요.
13. **유형 이름은 표시 유형으로만 보여주세요**(2026-12-08). `교집합`이라는 말은 화면에 나오지 않아요(`휘도 플래시 + 빠른 장면 전환`). 정적·동적 공간 패턴은 `공간 패턴` 하나로 보여주고, 한 목록에 같은 표시 유형을 두 번 쓰지 마세요. 판정 결과·작업 요청(`hazard_types`)·챗봇 요청은 엔진 유형 그대로예요. 챗봇 답(`text`·`notices`·`segment.risk`·`sources`·`unavailable`)은 서버가 이미 바꿔서 보내요.
14. **루미 1.2는 판정은 하지만 장면 설명은 아직 없어요**(2026-12-08). 위험 구간·건너뛰기·위험도 그래프는 1.0·1.1과 같게 동작해요. 건너뛴 뒤 자막은 위험 유형만 보여주고(`skip-scene`이 `unavailable`), `phases`·`correction`은 없어요. 챗봇은 서버가 붙인 미지원 안내(`notices`)를 그대로 보여주면 돼요.

## 5. 확인 방법

앱을 띄우지 않고 테스트로 확인할 수 있어요.

```powershell
cd web_player
node tests\test_engine_label.cjs
node tests\test_job_progress.cjs
node tests\test_danger_skip.cjs
node tests\test_chat_reply.cjs
node tests\test_hazard_display.cjs
node tests\test_local_preview.cjs
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_job_progress.py tests\test_correction.py tests\test_skip_scene.py tests\test_explanation_openai.py tests\test_hazard_chat.py
```

서버 쪽 계산은 `server/job_progress.py`(`phases`), `server/pipeline_adapter.py`(`correction_record`, `describe_skip`, `explanation_notice`), `server/contracts.py`(`DangerSegment`, `Correction`), `server/hazard_chat.py`(챗봇 범위·응답 모양)에 있어요.
