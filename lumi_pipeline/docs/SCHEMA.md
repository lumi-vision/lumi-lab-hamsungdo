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
  "pipeline_version": "gated-v1",
  "created_at": "2026-12-03T07:00:00Z"
}
```

캐시 키: `media_id + model.version + config_hash`. 모델이나 설정이 바뀌면 이전 결과를 재사용하지 않는다.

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
