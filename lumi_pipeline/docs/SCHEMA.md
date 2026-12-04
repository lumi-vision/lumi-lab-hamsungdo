# 파이프라인 데이터 계약

시간은 원본 영상 기준 정수 ms, 구간은 `[start_ms, end_ms)`. 위험 유형은 `server/hazard_subtitles/contracts.py`의 7종 라벨을 쓴다.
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

## SegmentEvidence (근거 수집 결과)

```json
{
  "keyframes_ms": [43100, 46700, 49200],
  "keyframe_quality": [{"ms": 43100, "luma_mean": 0.42, "saturated_ratio": 0.01, "sharpness": 812.5}],
  "measurement": {"area_pct": 41.3, "pairs": 12, "cpd": 3.2, "source": "vendor-vdcorefs"},
  "gradcam": [{"ms": 43100, "bbox": [0.10, 0.20, 0.55, 0.60], "concentration": 0.71}],
  "scene": {"text": "...", "backend": "gemini", "model": "gemini-3.5-flash-lite", "low_info": false},
  "adjacent": {"prev": ["..."], "next": ["..."]},
  "transcript": null
}
```

- 좌표는 원본 프레임 대비 0~1 비율 `[x, y, width, height]`.
- `measurement`는 설명 근거일 뿐 판정에 쓰지 않는다.
- 수집하지 못한 항목은 `null`. 빈 문자열로 채우지 않는다.

## GateDecision

```json
{"uncertain": true, "reasons": ["SCORE_MARGIN"], "config_hash": "<pipeline.yaml sha256 앞 12자>"}
```

사유 코드: `SCORE_MARGIN`, `VLM_LOW_INFO`, `TEMPORAL_FLIP`, `EXPLANATION_MISMATCH`, `OOD`.

## SkipSubtitle

```json
{
  "scene_line": "직전 장면에서 대화하던 여자가 회전하는 원판을 바라보며 쓰러짐",
  "reason_line": "화면 절반 가까이를 덮는 촘촘한 무늬가 있어 건너뛰었어요.",
  "warning_line": "회전하는 원판을 바라보는 여자",
  "source": "pipeline",
  "low_info": false
}
```

- `scene_line`·`reason_line`: 건너뛰기 자막(무슨 일이 있었는지 + 왜 건너뛰었는지).
- `warning_line`: 기존 경고 자막(위험 3초 전 예고, `warning_max_chars` 이내)에 들어갈 장면 설명. 같은 시간대 구간들을 `Hazard`로 묶을 때 이 값을 `DescribedHazard.description`으로 쓴다.
- `source`: `"pipeline"` 또는 `"agent"` (비교 실험 집계용).

## SegmentRecord (구간 캐시 1행)

```json
{
  "media_id": "...",
  "segment": { "...DetectedSegment" : "..." },
  "evidence": { "...SegmentEvidence" : "..." },
  "gate": { "...GateDecision" : "..." },
  "subtitle": { "...SkipSubtitle" : "..." },
  "errors": {"scene": "Gemini 사용 한도에 도달했습니다. 자동 재시도하지 않습니다."},
  "pipeline_version": "gated-v1",
  "created_at": "2026-12-03T07:00:00Z"
}
```

- `errors`: 근거 수집·자막 생성에 실패한 단계(`keyframes`, `measurement`, `gradcam`, `scene`, `adjacent`, `transcript`, `subtitle`)와 사유. 실패한 항목은 `null`로 두고 대체 문구를 넣지 않는다.

캐시 키: `media_id + model.version + config_hash`. 모델이나 설정이 바뀌면 이전 결과를 재사용하지 않는다.
여기서 model.version은 판정 소스 탐지기 버전(CNN 가중치 해시, vendor 엔진 리비전)과 VLM 백엔드·모델·프롬프트 버전을 합친 값이다.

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

## OOD 기준 분포 파일

```json
{"kind": "lumi-ood-reference", "version": 1, "measure": "normalized_entropy(model_extra.class_means)",
 "selection": "label=맞음, source=cnn", "source_csv": "signals.csv", "count": 3, "values": [0.1, 0.2, 0.3]}
```

- `suggest_thresholds --ood-reference <파일>`로 만든다. 서버는 `LUMI_OOD_REFERENCE` 환경변수의 경로에서 읽고,
  `uncertainty_gate.enabled`에 `OOD`가 있을 때만 쓴다. 켜져 있는데 파일이 없으면 시작할 때 멈춘다.
- 이 파일은 yaml 밖에 있으므로, OOD가 켜져 있으면 파일 내용의 해시를 `model_version`에 넣어 캐시 키가 바뀌게 한다.
