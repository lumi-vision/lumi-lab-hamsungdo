# 02. 탐지·보정 경계 및 데이터 계약

[← 메인 문서](../README.md) · [이전](../architecture/01_architecture.md) · [다음](03_mcp_tools.md)

## 1. 탐지·보정 경계

경계는 웹 백엔드가 실행하는 루미 규칙 엔진 **한 번**이다(`core/engine/run.py` → `core/engine/runner/b2_video.py` `process_b2(version=…)`, 별도 프로세스 `LUMI_B2_PYTHON`. 원본은 kim-gwanuk `server/b2_runtime.py`·`colab/b2_video.py`). 학습된 모델은 없다.

| 모드 | 동작 | 결과 |
|---|---|---|
| `detect` | 원본 검사만 | `kind: detection`, `danger_segments`, `verified_strengths: []` |
| `verify` (기본) | 원본 검사 → 마스크 안 선형 RGB 감광 후보 0·10·…·90% → 후보마다 **같은 버전·같은 설정**으로 재검사 → 선택 유형이 모두 미검출인 후보 보관 | `kind: video`, `danger_segments`, `verified_strengths[]`, `processed_danger_segments` |

파이프라인은 이 결과를 입력으로 받고 엔진을 다시 돌리지 않는다. 판정·보정 마스크·보정 검증이 같은 엔진이므로 정합 문제가 없다.

## 2. 엔진 버전

웹플레이어는 분석할 때 모델(엔진 버전)을 고른다(`apps/web_player/backend/contracts.py`).

| `model_id` | 이름 | 엔진 | 위험 유형 | 시청 조건(웹 실행 설정) |
|---|---|---|---|---|
| `lumi-partial-b2` | 루미 1.0 | rockrovks `Partial/B2` (`vdcoreps`, 커밋 `8f70d41`) | 7종 (`B2_HAZARD_TYPES`) | `laptop`, 15.6인치, 56 cm, 200 cd/m², 분석 폭 640 |
| `lumi-partial-1-1` | 루미 1.1 | kim-gwanuk `colab/lumi11/vdcoreps` | 8종 (`동적 공간 패턴` 추가) | `laptop`, 200 cd/m² (나머지는 엔진 기본값) |

그 밖의 모델(ROI 1.2 `lumi-spectral-roi-1-2`, 업로드한 ONNX·사용자 `predict`)은 판정 권한이 없는 실험용이다. 이 모델로 분석한 작업은 파이프라인 설명을 실행하지 않거나, 실행하더라도 "실험 모델 결과"로 표시한다.

### 2.1 버전 규칙

1. **모든 기록에 엔진 버전을 남긴다:** 웹 작업의 `model_id`, 파이프라인 입력 `detections.engine`, `DetectedSegment.model`(`name`: `lumi-1.0` / `lumi-1.1`, `version`: 엔진 기준 커밋), 캐시 키.
2. **기준값은 버전별이다:** 설명에서 "기준 6쌍 이상", "면적 40% 초과"처럼 기준을 말할 때는 그 구간을 판정한 버전의 설정값을 쓴다. 지식그래프의 파라미터 노드도 버전별로 둔다([06 §4](06_evidence_knowledge.md)).
3. **유형 목록은 버전별이다:** 1.0 결과에는 `동적 공간 패턴`이 없다. 이걸 "검출 안 됨"으로 설명하지 않고 "1.0은 이 유형을 검사하지 않음"으로 설명한다.
4. **섞지 않는다:** 한 작업의 판정·측정·기준·보정·자막은 같은 버전이다. 사용자가 같은 영상을 다른 버전으로 분석하면 별도 작업·별도 캐시다.
5. **시청 조건도 기록한다:** cpd(시야각당 주기) 같은 측정은 화면 크기·시청 거리 가정에 따라 달라진다. 설명에서 이 가정을 밝힐 수 있게 `detections.engine.viewing`에 남긴다.

## 3. 위험 유형

계약은 8종의 합집합을 쓴다: `휘도 플래시`, `교집합`, `빠른 장면 전환`, `적색 플래시`, `휘도 연장`, `적색 연장`, `정적 공간 패턴`, `동적 공간 패턴`. 판정 소스는 모두 `vendor`(규칙 엔진)다.

**[미구현]** hamsungdo 8종 확장: `HazardType`, `risk_types`(`max_length=7` → 8), `pipeline.yaml` `detector_sources`(8종 모두 `vendor`), 지식그래프 노드 `hazard:dynamic_spatial_pattern`.

## 4. 파이프라인 입력: `detections` [미구현]

```json
{
  "video_path": "C:/…/웹플레이어/data/videos/<file>.mp4",
  "retry_failed": false,
  "detections": {
    "engine": {
      "model_id": "lumi-partial-1-1",
      "name": "lumi-1.1",
      "version": "<엔진 기준 커밋 또는 버전>",
      "hazard_types_supported": ["…8종"],
      "viewing": {"profile": "laptop", "l_max_cd_m2": 200.0}
    },
    "hazard_types_checked": ["휘도 플래시", "…사용자가 고른 유형"],
    "segments": [{"start_ms": 12400, "end_ms": 15100, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.71}}],
    "measurements": {"frame_ms": [0, 33, 67], "pattern_area": [0.41, 0.44, 0.45], "pattern_pairs": [6, 9, 9], "pattern_cpd": [3.0, 3.1, 3.1]},
    "criteria": {"pattern_area_min": 0.40, "pattern_min_pairs": 6, "pattern_cpd_min": 1.0, "pattern_cpd_max": 10.0, "dynamic_pattern_area_min": 0.25}
  }
}
```

- `vendor_adapter`는 엔진을 돌리지 않고 `segments`를 `DetectedSegment(source="vendor")`로 바꾼다. `detections`가 없으면 현행대로 vendor 엔진을 돌린다(내부 개발용 `a1-dev` 경로).
- `measurements`: 루미가 이미 계산하는 프레임 측정(`frame_metrics_df`)이다. 1.1 기준 `pattern_area`, `pattern_pairs` 등이 있다. **[현행]** 실행기(`core/engine/runner/b2_video.py`)가 원본 검사 직후 측정 기록(`lumi-measurements.json`)을 내보낸다(엔진 변경 아님). 1.0도 같은 방식으로 내보낸다.
- `criteria`: 그 버전의 `PSEConfig` 기준값. 설명과 `NEAR_CRITERIA` 게이트가 쓴다. 1.1 예: 정적 패턴 면적 > 40%, 동적 패턴 면적 > 25%, 명암 쌍 ≥ 6, 1~10 cpd.
- 시간 변환: 웹 백엔드가 `round(초 × 1000)`. 파이프라인 안은 정수 ms, `[start_ms, end_ms)`.
- 캐시 키에 `detections` 해시(엔진 버전·검사 유형 포함)를 넣는다.
- 웹 업로드 폴더를 `LUMI_ALLOWED_DIRS`에 추가한다.

hamsungdo의 현행 `measure_pattern`(`tools/pattern_worker.py`)은 A1 `vdcorefs`로 측정한다. `detections.measurements`가 있으면 그것을 쓰고, 없을 때만 `measure_pattern`을 쓰되 `source`에 측정 엔진을 남긴다. 판정 버전과 측정 엔진이 다르면 그 측정은 기준 비교에 쓰지 않는다(`not_comparable`).

## 5. 보정 결과 `PipelineResult.correction` [현행, M5]

웹 백엔드가 루미 결과를 파이프라인 결과와 합칠 때 채운다. 웹은 이 기록을 작업 기록의 `correction`에 둔다(`apps/web_player/backend/contracts.py` `Correction`, `pipeline_adapter.correction_record`). 분석 결과가 생기기 전(`running`)과 실패·취소 뒤에도 상태가 있어야 하기 때문이다. 루미 1.0·1.1 작업에만 있고 실험 모델 작업에는 없다.

```json
{
  "correction": {
    "status": "completed",
    "engine": {"model_id": "lumi-partial-1-1", "name": "lumi-1.1"},
    "verified_strengths": [{"reduction_percent": 30, "filename": "strength-30.mp4", "corrections": []}],
    "segments": [{"segment_id": "3fa2c1d9e8b7-s003", "status": "verified"}]
  }
}
```

| `correction.status` | 의미 |
|---|---|
| `not_requested` | `analysis_mode: detect` |
| `running` | 재검사 중 |
| `completed` | 검증 통과 후보 1개 이상 |
| `no_verified_candidate` | 90%까지 통과 후보 없음 |
| `failed` / `cancelled` | 보정본 재생 금지, 원본 자동 전환 금지 |

- `verified_strengths[].filename`: 웹 결과의 검증 통과 후보 파일 이름(웹 주소의 마지막 부분). `corrections`가 없으면 `[]`.
- `segments[]`는 재검사가 끝난 상태(`completed`, `no_verified_candidate`)에서만, 파이프라인 `segment_id`가 붙은 원본 위험 구간마다 하나씩 둔다. 파이프라인이 분석보다 늦게 끝나면 붙는 순간 다시 채운다. 파이프라인이 없으면 비어 있다.
- 엔진을 다시 돌리지 않고 웹 결과만 읽는다.

`segments[].status`: `verified`(재검사에서 미검출) / `failed`. `verified`는 `completed`이고, 보정본의 위험 구간(`processed_danger_segments`) 중 같은 유형이 그 구간 `start, end)`과 겹치지 않을 때만이다. 통과 후보가 없으면 모든 구간이 `failed`다. 보정본 구간을 읽을 수 없으면 아무 구간도 `verified`로 두지 않는다. 판정과 검증이 같은 엔진이므로 V2.3의 `not_covered`, `rule_verified_only`는 쓰지 않는다(CNN 확장 시 [11 (개발 브랜치 문서)에서 다시 도입).

## 6. 모델팀 확인 항목

| 항목 | 현황 |
|---|---|
| 루미 1.0/1.1 탐지·보정 진입점 | [현행] `process_b2` |
| 버전 식별자(커밋·버전 문자열) | 확인 필요 |
| 프레임 측정(`frame_metrics_df`)·기준값(`PSEConfig`) 내보내기 | 엔진은 이미 계산함. 래퍼에서 저장만 추가(엔진 변경 아님) |
| 1.1에서 플래시·연장 유형의 측정값 이름과 기준 | 확인 필요(`NEAR_CRITERIA`를 패턴 외 유형으로 넓힐 때) |
| CNN 도입 계획 | 현재 없음. 11 (개발 브랜치 문서) |
