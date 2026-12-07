# 파이프라인 데이터 계약

시간은 원본 영상 기준 정수 ms, 구간은 `[start_ms, end_ms)`. 위험 유형은 `server/hazard_subtitles/contracts.py` `HAZARD_LABELS`의 8종 라벨을 쓴다(V2.5 M1에서 `동적 공간 패턴` 추가, 루미 1.1만 검사).
상위 계층(게이트·자막·에이전트)은 **공통 필드만** 읽는다. 모델마다 다른 정보는 `model_extra`에 넣는다.

## DetectedSegment (탐지기 공통 출력)

```json
{
  "segment_id": "<media_id 앞 12자>-s003",
  "start_ms": 42000,
  "end_ms": 51300,
  "hazard_type": "정적 공간 패턴",
  "source": "cnn",
  "model": {"name": "resnet18_trunc6", "version": "<가중치 sha256 앞 12자>"},
  "score": 0.92,
  "score_max": 0.98,
  "threshold": 0.5,
  "model_extra": {
    "class_id": 7,
    "frame_probs": {"fps": 5, "start_ms": 42000, "values": [0.41, 0.88, 0.95]}
  }
}
```

- `source`: `"cnn"` 또는 `"vendor"`.
- vendor 구간은 `score`, `score_max`, `threshold`가 `null`이고 `model_extra.measurements`에 기존 `detector_worker` 측정값을 그대로 둔다.
- 같은 시간대에 여러 유형이 겹치면 유형별로 별도 `DetectedSegment`를 만들고, 표시용 묶음은 기존 `Hazard`(여러 `risk_types`)로 변환한다.

## Detections (start_pipeline_analysis 입력, V2.5 M2)

웹 백엔드가 이미 실행한 루미 1.0/1.1 판정 결과(`docs/spec/docs/02_e2e_contract.md` §4). 주면 vendor 엔진을 다시 돌리지 않는다.

```json
{
  "engine": {
    "model_id": "lumi-partial-1-1",
    "name": "lumi-1.1",
    "version": "d7b1e87",
    "hazard_types_supported": ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴", "동적 공간 패턴"],
    "viewing": {"profile": "laptop", "l_max_cd_m2": 200.0}
  },
  "hazard_types_checked": ["휘도 플래시", "정적 공간 패턴"],
  "segments": [
    {"start_ms": 0, "end_ms": 100, "hazard_type": "정적 공간 패턴"},
    {"start_ms": 12400, "end_ms": 15100, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.71}}
  ],
  "measurements": {"frame_ms": [0, 33, 67], "pattern_area": [0.41, 0.44, 0.45], "pattern_pairs": [6, 9, 9], "pattern_cpd": [3.0, 3.1, 3.1]},
  "criteria": {"pattern_area_min": 0.40, "pattern_min_pairs": 6, "pattern_cpd_min": 1.0, "pattern_cpd_max": 10.0, "dynamic_pattern_area_min": 0.25}
}
```

- 판정 권한이 있는 엔진만 받는다: `lumi-partial-b2` → `lumi-1.0`(7종), `lumi-partial-1-1` → `lumi-1.1`(8종). 실험 모델은 거부한다.
  `hazard_types_supported`는 그 엔진의 유형 목록과 같아야 한다(1.0이 `동적 공간 패턴`을 검사했다고 할 수 없다).
- `hazard_types_checked`는 사용자가 고른 유형(엔진 지원 유형의 부분집합)이고, `segments`는 그 유형만 담는다.
- 구간은 정수 ms `[start_ms, end_ms)`. 초 → ms 변환(`round(초 × 1000)`)은 웹 백엔드 어댑터가 한다.
- `measurements`(선택): 엔진 `frame_metrics_df`. `frame_ms` 오름차순, 열마다 같은 길이, 값이 없는 프레임은 `null`.
  `pattern_area`(0~1)·`pattern_pairs`·`pattern_cpd`는 필수, 엔진이 내보내는 다른 숫자 열은 그대로 보관한다.
- `criteria`(선택): 같은 버전 `PSEConfig` 기준값. `viewing`: 시청 조건. `peak_risk`: 1.1 위험 지표(발작 확률이 아님).
- 변환 결과: `DetectedSegment(source="vendor", model={name: "lumi-1.1", version})`. 구간마다 `model_extra`에
  `frame_measurements`(그 구간 `[start_ms, end_ms)` 안의 프레임만), `criteria`, `viewing`, `peak_risk`가 들어간다.
- 정적 공간 패턴 측정은 `frame_measurements`가 있으면 그 값만 쓰고(`measurement.source` = `lumi-1.1@<version>`),
  없을 때만 hamsungdo A1 엔진으로 잰다(`vendor-vdcorefs@<커밋>`). 측정을 받았는데 구간에 값이 없으면 다른 엔진으로
  대신 재지 않고 `errors.measurement`에 남긴다.
- 캐시 키: 모델 버전의 vendor 부분이 `lumi-1.1@<version>;detections=<입력 해시 12자>`가 된다. 입력 해시는
  엔진·검사 유형·구간·측정·기준 전체를 정렬해서 계산하므로, 같은 입력이면 같은 작업(캐시), 버전이 다르면 다른 작업이다.

## SegmentEvidence (근거 수집 결과)

```json
{
  "keyframes_ms": [43100, 46700, 49200],
  "keyframe_quality": [{"ms": 43100, "luma_mean": 0.42, "saturated_ratio": 0.01, "sharpness": 812.5}],
  "measurement": {"area_pct": 41.3, "pairs": 12, "cpd": 3.2, "source": "vendor-vdcorefs"},
  "gradcam": [{"ms": 43100, "bbox": [0.10, 0.20, 0.55, 0.60], "concentration": 0.71}],
  "scene": {"text": "...", "backend": "openai", "model": "gpt-4.1-mini", "low_info": false},
  "adjacent": {"prev": ["..."], "next": ["..."]},
  "transcript": null
}
```

- 좌표는 원본 프레임 대비 0~1 비율 `[x, y, width, height]`.
- `measurement`는 설명 근거일 뿐 판정에 쓰지 않는다.
- 수집하지 못한 항목은 `null`. 빈 문자열로 채우지 않는다.

## GateDecision

```json
{"uncertain": true, "reasons": ["NEAR_CRITERIA"], "config_hash": "<pipeline.yaml sha256 앞 12자>",
 "criteria": {"status": "compared", "checks": [
   {"measure": "pattern_area", "criterion": "pattern_area_min", "value": 0.41, "threshold": 0.4, "near": true},
   {"measure": "pattern_pairs", "criterion": "pattern_min_pairs", "value": 12, "threshold": 6, "near": false}]}}
```

사유 코드: `SCORE_MARGIN`, `VLM_LOW_INFO`, `TEMPORAL_FLIP`, `EXPLANATION_MISMATCH`, `OOD`, `NEAR_CRITERIA`.
V2.5 기본 설정(`config/pipeline.yaml`)에서는 `VLM_LOW_INFO`와 `NEAR_CRITERIA`가 켜져 있다(`docs/spec/docs/08_confidence_gate_policy.md` §1).

`criteria`는 `NEAR_CRITERIA`가 켜져 있을 때 규칙 엔진 구간 중 `NEAR_CRITERIA.types`(정적·동적 공간 패턴)에만 생기고,
그 밖에는 `null`이다. 판정은 바꾸지 않는다.
- 대표값: 구간 `frame_measurements` 중 `null`이 아닌 값의 중앙값. 기준값: `model_extra.criteria`(같은 버전 `PSEConfig`).
  정적 공간 패턴은 `pattern_area`↔`pattern_area_min`, `pattern_pairs`↔`pattern_min_pairs`, 동적 공간 패턴은
  `pattern_area`↔`dynamic_pattern_area_min`(1.1만).
- `near`: 실수는 `|대표값 − 기준값| ≤ relative_margin × |기준값|`, 정수(`pattern_pairs`)는 `기준값 ≤ 대표값 ≤ 기준값 + 1`.
  `near`인 측정이 하나라도 있으면 사유에 `NEAR_CRITERIA`가 붙는다.
- `status`: `compared`(측정과 기준을 하나 이상 비교, `checks`가 비지 않음) / `no_measurement` / `no_criteria` /
  `not_comparable`(측정 `source`가 판정 엔진 `"{model.name}@{model.version}"`과 다름. 기준 비교와 자막 면적 표현에 쓰지 않음).
- 자막은 `reason_line`에서 기준에 가깝다는 사실만 밝힌다(`화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요.`).
  `warning_line`은 바뀌지 않는다.

`SCORE_MARGIN`, `TEMPORAL_FLIP`, `EXPLANATION_MISMATCH`, `OOD`는 CNN 구간 전용이라, 그 기준값·보강 도구 순서·`cnn`·`evidence.gradcam` 설정과 함께 CNN 확장 프로필
`config/pipeline.cnn.yaml`(V3)에만 있다. 프로필은 기본 설정 위에 덮어써서 읽고(`load_config(profiles=[...])`,
매핑은 키별로 합치고 목록·값은 바꿈), `config_hash`는 기본 설정과 프로필을 함께 해시한다.

## SkipSubtitle

```json
{
  "scene_line": "직전 장면에서 대화하던 여자가 회전하는 원판을 바라보며 쓰러짐",
  "reason_line": "화면 절반 가까이를 덮는 촘촘한 무늬가 있어 건너뛰었어요.",
  "warning_line": "규칙적인 반복 무늬가 나와요",
  "source": "pipeline",
  "low_info": false
}
```

- `scene_line`·`reason_line`: 건너뛰기 자막(무슨 일이 있었는지 + 왜 건너뛰었는지). LLM은 `scene_line`만 쓴다(프롬프트 `gated-subtitle-ko-v2`).
- `warning_line`: 기존 경고 자막(위험 3초 전 예고, `warning_max_chars` 이내)의 설명. **위험 유형만으로 만드는 템플릿**(`subtitles.WARNING_TEMPLATES`, 기준 목록 `HAZARD_LABELS` 8종)이고 장면 내용을 담지 않는다. 위험보다 먼저 나오므로 장면을 미리 알려 주지 않기 위해서다. 정보 부족·보강 에이전트 자막이어도 같은 유형이면 같은 문구다. 같은 시간대 구간들을 `Hazard`로 묶을 때는 묶음의 첫 유형(`HAZARD_LABELS` 순서)의 템플릿을 `DescribedHazard.description`으로 쓴다. 구간 자막 생성에 실패해도 경고 문구는 그대로 나간다.
- `source`: `"pipeline"` 또는 `"agent"` (비교 실험 집계용). 에이전트가 새 근거를 하나 이상 얻어 자막을 다시 썼을 때만 `"agent"`.

## SegmentRecord (구간 캐시 1행)

```json
{
  "media_id": "...",
  "segment": { "...DetectedSegment" : "..." },
  "evidence": { "...SegmentEvidence" : "..." },
  "gate": { "...GateDecision" : "..." },
  "subtitle": { "...SkipSubtitle" : "..." },
  "errors": {"adjacent": "오늘의 OpenAI 요청 한도(30회)에 도달했습니다. 자동 재시도하지 않습니다."},
  "agent": null,
  "pipeline_version": "gated-v1",
  "created_at": "2026-12-03T07:00:00Z"
}
```

- `errors`: 근거 수집·자막 생성에 실패한 단계(`keyframes`, `measurement`, `gradcam`, `scene`, `adjacent`, `transcript`, `subtitle`)와 사유. 실패한 항목은 `null`로 두고 대체 문구를 넣지 않는다. 장면 설명(`scene`)이 모델 호출 실패(키 없음, 한도 초과, 시간 초과, 이상한 응답)로 비면 `subtitle`도 `null`이고 `errors.subtitle`에 이유가 남는다. 이때 화면은 위험 유형만 보여준다(M7, W05).

- `agent`: 불확실 구간을 에이전트가 보강했을 때만 채운다(아래 AgentRun). 보강하지 않은 구간은 `null`.

캐시 키: `media_id + model.version + config_hash`. 모델이나 설정이 바뀌면 이전 결과를 재사용하지 않는다.
여기서 model.version은 판정 소스 탐지기 버전(CNN 가중치 해시, vendor 엔진 리비전)과 VLM 백엔드·모델·프롬프트 버전을 합친 값이다.

## AgentRun (불확실 구간 보강 결과, Phase 8)

```json
{
  "actions": [
    {"reason": "SCORE_MARGIN", "tool": "measure_pattern", "status": "skipped", "detail": "정적 패턴 측정이 이미 있음"},
    {"reason": "VLM_LOW_INFO", "tool": "corrected_frames", "status": "ok", "detail": "밝기 보정 키프레임 2장 · 설명 확보: 무대 위에서…"}
  ],
  "tool_calls": 1,
  "budget": 6,
  "exhausted": false,
  "resolved": ["VLM_LOW_INFO"],
  "scene": { "...SceneDescription (보강 이미지로 받은 설명)" : "..." },
  "adjacent": null,
  "transcript": null,
  "pipeline_subtitle": { "...보강 전 SkipSubtitle (source=pipeline)" : "..." },
  "error": null
}
```

- 게이트가 불확실로 표시한 구간에서만 돈다. `segment`(판정)와 `gate`(사유)는 바꾸지 않는다. 에이전트에는 판정을 바꾸는 도구가 없다.
- 도구 순서: `pipeline.yaml`의 `agent.priorities`(사유 코드별 목록)를 게이트 사유 순서대로 따른다. 같은 도구는 한 번만 시도한다.
- 도구(`tool`): `corrected_frames`(밝기·대비를 CLAHE로 보정한 키프레임. 영상 보정본이 아직 없어 프레임 단위로 대신함),
  `median_composite`(구간 프레임의 화소별 시간 중앙값 1장. 짧은 섬광이 지워짐), `adjacent_scenes`, `transcript`,
  `measure_pattern`, `get_gradcam`. 모두 파이프라인과 같은 `tools/` 함수를 쓴다.
- `status`: `ok`(성공), `failed`(실패, 사유는 `detail`), `skipped`(이미 근거가 있거나 해당 없음). `skipped`는 예산을 쓰지 않는다.
- `tool_calls` = 건너뛰지 않은 시도 수 ≤ `budget`(`agent.max_tool_calls`). 다음 시도가 예산을 넘으면 `exhausted: true`로 멈춘다.
- `resolved`: 보강 이미지로 받은 설명이 정보 부족이 아니면 `VLM_LOW_INFO`가 들어가고 남은 도구를 멈춘다.
  나머지 사유(점수·시계열·설명 불일치·OOD)는 판정 쪽 불확실이라 해결 개념이 없고 부족한 근거만 채운다.
- 자막: 새 근거를 하나 이상 얻었으면 다시 쓴다(`source: "agent"`). `VLM_LOW_INFO`가 풀리지 않았으면 정보 부족 자막으로 마무리한다.
  자막 생성이 실패하면 `error`에 사유를 남기고 `SegmentRecord.subtitle`은 파이프라인 자막을 그대로 둔다.
- 비어 있던 `measurement`·`gradcam`을 채우면 `SegmentRecord.evidence`에 넣고 해당 `errors` 항목을 지운다.
  `scene`·`adjacent`·`transcript`는 파이프라인 근거를 덮어쓰지 않고 `AgentRun`에만 둔다.
- 실행 시점: `agent.enabled: true`면 파이프라인 작업 안에서 자동으로(진행 단계 `agent`), 아니면
  `reinforce_uncertain_segment(job_id, segment_id)` MCP 도구로 요청할 때만. 이미 보강한 구간은 저장된 결과를 돌려주며,
  보강 후 경고 자막(`warning`)도 같은 트랜잭션으로 다시 만든다.

## 장면 질의응답 (Phase 8)

`ask_hazard_question`에 `pipeline_job_id`와 `segment_id`를 함께 주면 게이트형 파이프라인 구간에 대해 답한다
(기존 `job_id`·`event_id`와 함께 쓸 수 없다).

1. 저장된 구간 기록을 읽는다.
2. 질문에 필요한데 비어 있는 근거만 근거 조회형 도구로 계산한다: 장면 설명은 늘, 정적 패턴 측정은 정적 공간 패턴 구간,
   Grad-CAM은 CNN 구간, 앞뒤 장면은 질문에 앞·뒤·전후 같은 말이 있을 때만. 계산한 근거는 구간 기록에 저장된다.
3. 기록을 관찰 문장(판정·측정·Grad-CAM·장면 설명·게이트 사유·보강 결과·자막·확인하기 어려운 항목)으로 바꿔
   기존 지식그래프·근거 카드·PDF RAG 답변에 넘긴다. LLM 답변 생성이 설정돼 있으면 이 문장만 사실로 쓴다.

응답은 기존 형식(`text`, `mode`, `topic`, `sources`, `evidence_paths`, `agent_steps`)에 다음을 더한다.

```json
{"pipeline": {"job_id": "...", "segment_id": "...", "hazard_type": "정적 공간 패턴", "source": "cnn",
              "uncertain": true, "reasons": ["SCORE_MARGIN"], "reinforced": false, "subtitle_source": "pipeline",
              "missing": {"adjacent": "장면 경계를 찾지 못했습니다."}}}
```

- `agent_steps` 앞쪽에 `{"action": "pipeline_evidence", "step": "scene", "status": "ok"}`처럼 새로 계산한 근거가 기록된다.
- 계산에 실패한 근거는 지어내지 않고 `missing`과 본문의 "확인하기 어려운 항목"에 사유를 적는다.
- 보강 에이전트는 질문 중에 자동으로 돌리지 않는다(응답 시간 한도). 보강한 구간이면 그 결과를 함께 쓴다.

## PipelineResult

기존 `SubtitleResult`(경고 자막)와 함께 반환한다.

```json
{
  "media_id": "...",
  "warning": { "...기존 SubtitleResult" : "..." },
  "segments": [ { "...SegmentRecord" : "..." } ],
  "uncertain_ratio": 0.15
}
```

## 웹플레이어 내보내기 (kim-gwanuk 형식)

```json
{"start": 42.0, "end": 51.3, "risk": "정적 공간 패턴", "scene": "<scene_line 240자 이내>"}
```

- 구간(SegmentRecord)마다 한 항목. `start`/`end`는 정수 ms를 1000으로 나눈 초.
- 자막 생성에 실패한 구간도 빠뜨리지 않고 `scene`에 "장면 설명을 만들지 못했어요"를 적는다.
- `get_pipeline_result(job_id, format="danger_segments")`가 `{"media_id", "format", "danger_segments": [...]}`로 돌려준다.
- 이 형식은 이 문서 기준이며, kim-gwanuk 저장소의 `웹플레이어/server/contracts.py`와 직접 대조하지는 못했다.

## 캘리브레이션 신호 CSV (Phase 7)

`python -m lumi_pipeline.calibration.export_signals`가 구간마다 한 행을 쓴다(UTF-8 BOM). 열 순서는
`export_signals.SIGNAL_COLUMNS`. 신호는 `gate.py`와 같은 함수로 계산하고, 값이 없으면 빈 칸(0으로 채우지 않음),
참/거짓은 `1`/`0`이다. 사람이 `label`에 `맞음`/`틀림`/`애매함` 중 하나를 채우고 `note`에 메모를 남긴다.
학습에 쓰지 않은 영상만 라벨링한다(PLAN 부록 A 주의점 2).

`python -m lumi_pipeline.calibration.suggest_thresholds <csv>`는 검토표만 출력하고 `pipeline.yaml`은 바꾸지 않는다.
CNN 트리거(SCORE_MARGIN·TEMPORAL_FLIP·OOD) 표는 `--profile lumi_pipeline/config/pipeline.cnn.yaml`을 줄 때만 만든다.

## OOD 기준 분포 파일

```json
{"kind": "lumi-ood-reference", "version": 1, "measure": "normalized_entropy(model_extra.class_means)",
 "selection": "label=맞음, source=cnn", "source_csv": "signals.csv", "count": 3, "values": [0.1, 0.2, 0.3]}
```

- `suggest_thresholds --ood-reference <파일>`로 만든다. 서버는 `LUMI_OOD_REFERENCE` 환경변수의 경로에서 읽고,
  `uncertainty_gate.enabled`에 `OOD`가 있을 때만 쓴다. 켜져 있는데 파일이 없으면 시작할 때 멈춘다.
- 이 파일은 yaml 밖에 있으므로, OOD가 켜져 있으면 파일 내용의 해시를 `model_version`에 넣어 캐시 키가 바뀌게 한다.
