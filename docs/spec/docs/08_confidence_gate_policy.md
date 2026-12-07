# 08. 불확실 게이트 운영 정책

[← 메인 문서](../README.md) · [이전](07_implementation_validation.md) · [코드 리뷰 체크리스트](09_confidence_gate_review_checklist.md)

- 적용 범위: Caption Path·보강 에이전트·질의응답의 설명 근거. 탐지 판정에는 영향을 주지 않는다.
- 구현: `lumi_pipeline/gate.py` `UncertaintyGate`. 출력 `GateDecision{uncertain, reasons, config_hash, criteria}`(`criteria`는 `NEAR_CRITERIA`가 켜져 있을 때의 기준 비교 기록, §1.1). 트리거 이름 = 사유 코드. `uncertainty_gate.enabled`에 있는 트리거만 실행한다.
- 실행 흐름은 [04](04_caption_player.md), 에이전트는 [05](05_agent_harness.md), 데이터는 [06](06_evidence_knowledge.md), 테스트는 [07](07_implementation_validation.md).

## 1. 사유 코드별 기준

V2.4 기본 설정: `uncertainty_gate.enabled: [VLM_LOW_INFO, NEAR_CRITERIA]`.

| 사유 코드 | 상태 | 조건 | 설정 |
|---|---|---|---|
| `VLM_LOW_INFO` | **켜짐** [현행] | 장면 설명 없음 / VLM이 `low_info: true` / 설명에 정보 부족 표현 / 선택된 키프레임 평균 포화 비율 ≥ 기준 | `luma_saturated_ratio: 0.9`, `keywords` |
| `NEAR_CRITERIA` | **켜짐** [현행] | 구간을 판정한 엔진 버전의 측정값이 같은 버전 기준값의 근처에 있음(§1.1) | `relative_margin: 0.1` (가설) |
| `SCORE_MARGIN` | 꺼 둠 | CNN 점수 경계. 규칙 엔진 구간에는 점수가 없음 | CNN 확장 시 |
| `TEMPORAL_FLIP` | 꺼 둠 | CNN 프레임 확률 시계열 | CNN 확장 시 |
| `EXPLANATION_MISMATCH` | 꺼 둠 | CNN 판정과 Grad-CAM·측정 불일치. 판정과 측정이 같은 엔진이면 생기지 않음 | CNN 확장 시 |
| `OOD` | 꺼 둠 | CNN 클래스 확률 엔트로피 | CNN 확장 시 |

원칙:

- 여러 지표를 하나의 신뢰도 점수로 합치지 않는다. 사유 코드는 독립적으로 붙는다.
- 게이트는 판정을 바꾸지 않는다. 결과는 사유 기록, 보강 라우팅, 자막 표현에만 쓴다.
- LLM은 게이트를 판정하지 않는다.
- 꺼 둔 트리거 코드는 지우지 않는다. `detector_sources`에 `cnn` 소스가 없으면 실행 대상이 없다.

### 1.1 `NEAR_CRITERIA` [현행]

규칙 엔진은 점수 대신 측정값과 기준값으로 판정한다. 그래서 "판정이 아슬아슬한가"는 측정값이 기준에 얼마나 가까운지로 본다.

- 입력: `detections.measurements`(같은 버전 프레임 측정), `detections.criteria`(같은 버전 `PSEConfig`).
- 1차 적용 유형: `정적 공간 패턴`(면적 vs `pattern_area_min`, 명암 쌍 vs `pattern_min_pairs`), `동적 공간 패턴`(면적 vs `dynamic_pattern_area_min`, 1.1만).
- 구간 대표값: 구간 프레임 측정의 중앙값.
- 조건: 대표값이 기준값의 ±`relative_margin`(가설 10%) 안. 예: 면적 기준 40% → 36~44%, 명암 쌍 기준 6 → 6~7(정수는 기준값 + 1까지).
- 플래시·연장 유형: 엔진이 해당 측정값(전이 횟수, 밝기 변화량 등)을 내보내는 것이 확인되면 같은 방식으로 넓힌다(02 §6).
- 측정값이 없거나 다른 엔진으로 잰 값이면 이 트리거를 판정하지 않는다(미확보로 기록).
- 효과: 자막과 답변에서 기준에 가깝다는 사실을 밝힌다(`화면의 약 40%로 기준에 가까운 무늬`). 판정은 그대로이며 "위험하지 않을 수도 있다"는 식으로 판정을 약화하지 않는다.
- `pipeline.yaml` 예:

```yaml
uncertainty_gate:
  enabled: [VLM_LOW_INFO, NEAR_CRITERIA]
  NEAR_CRITERIA:
    relative_margin: 0.1
    types: [정적 공간 패턴, 동적 공간 패턴]
```

`ReasonCode` 리터럴과 `agent.priorities`(`NEAR_CRITERIA: [measure_pattern]`)에 추가했다. CNN 프로필(`pipeline.cnn.yaml`)도 `NEAR_CRITERIA`를 켠다(목록은 통째로 바뀌므로 함께 적는다).

구현(V2.5 M5, `lumi_pipeline/gate.py` `criteria_comparison`):

- 대상: 규칙 엔진(`source: vendor`) 구간 중 `types`에 있는 유형만. CNN 구간은 대상이 아니다(CNN 확장 시 [11](11_future_extensions.md)).
- 측정: `model_extra.frame_measurements`(구간의 `detections.measurements` 창), 기준: `model_extra.criteria`(`detections.criteria`). 프레임 값 중 `null`이 아닌 값의 중앙값을 대표값으로 쓴다.
- 조건: 실수 측정은 `|대표값 − 기준값| ≤ relative_margin × |기준값|`, 정수 측정(`pattern_pairs`)은 `기준값 ≤ 대표값 ≤ 기준값 + 1`.
- 기록: `GateDecision.criteria{status, checks[]{measure, criterion, value, threshold, near}}`. `status`는 `compared`(비교함) / `no_measurement`(측정 없음) / `no_criteria`(기준값 없음) / `not_comparable`(판정 엔진과 다른 엔진의 측정). 비교하지 못한 구간에는 `NEAR_CRITERIA`를 붙이지 않는다.
- 같은 엔진: `detections` 구간은 측정 `source`가 `"{model.name}@{model.version}"`(예: `lumi-1.1@<커밋>`)이어야 한다. A1 `measure_pattern`(`vendor-vdcorefs@<리비전>`)은 판정도 A1 vendor 엔진인 PySide6 경로에서만 같은 엔진이고, 그 경로에는 기준값이 없어 `no_criteria`다. 그 밖에는 `not_comparable`이며 기준 비교·자막 면적 표현에 쓰지 않는다(V04).
- 자막: `reason_line`만 바뀐다. `{측정 표현} 기준에 가까운 {무늬}가 있어 건너뛰었어요.` 예: `화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요.`, `명암 7쌍으로 …`, 동적 공간 패턴은 `움직이는 반복 무늬`. 판정을 약화하는 표현은 넣지 않는다. `warning_line`은 숫자 없는 유형 템플릿 그대로다.
- 보강 에이전트: 해결 개념이 없으므로 보강 후에도 `NEAR_CRITERIA`가 남고, 다시 쓴 자막도 기준 근접 문구를 유지한다.
- 질의응답 근거 줄: `기준 비교 · {엔진}의 같은 버전 측정과 기준값: 면적 중앙값 41.0%(기준값 40.0%, 기준에 가까움) … 기준에 가까워도 판정은 바뀌지 않으며 경고를 유지합니다.`

## 2. 필수 검증 정책

### 2.1 VLM 과신·환각 방지

[현행]

- 프롬프트 규칙: 화면이 날아가거나 흐려서 확인하기 어려우면 지어내지 말고 `low_info: true`로 무엇을 확인하기 어려운지 쓴다. 응답은 `{"text", "low_info"}` JSON만.
- VLM 자가 신뢰도 수치는 받지 않는다.
- `low_info`이거나 정보 부족 표현이 있으면 근거가 확보되지 않은 것으로 본다. 형식이 맞다고 사실이라는 뜻은 아니다.
- 키프레임은 포화 프레임을 피해 서로 다른 시점 3장을 고른다([06 §2.1](06_evidence_knowledge.md)).

[확장] 다중 프레임 일관성 (R8)

현재는 키프레임 3장을 한 번에 넣고 설명 하나를 받는다. 이 방식은 모델이 프레임 간 차이를 스스로 합쳐 버려서 일관성을 검사할 수 없다. 검사하려면:

1. VLM 응답 형식을 프레임별 관찰로 바꾼다: `{"frames": [{"ms", "subjects": [], "setting", "action", "low_info"}], "text", "low_info"}`. 호출은 한 번으로 유지한다(프레임별 개별 호출은 비용이 3배).
2. 코드가 프레임 간 `subjects`·`setting`의 겹침을 정규화 토큰 기준으로 계산한다.
3. 장면 경계(`server/scenes.py`)를 넘는 프레임 쌍은 비교에서 뺀다. 실제 장면 변화는 모순이 아니다.
4. 겹침이 기준보다 낮으면 `VLM_LOW_INFO`가 아니라 새 사유 코드(`VLM_INCONSISTENT`)로 붙인다.
5. 단일 프레임(`fallback` 키프레임)은 일관성 평가 대상이 아니며 일관성이 높다고 기록하지 않는다.
일관성은 사실성의 필요조건일 뿐 충분조건이 아니다.

### 2.2 판정–근거 불일치: 임의 수정 금지

V2.4에서는 판정·측정·보정 검증이 모두 같은 엔진·같은 버전이라 판정과 측정의 불일치가 구조적으로 생기지 않는다. 남는 경우는 다음 둘이다.

1. **다른 엔진으로 잰 측정:** `detections.measurements`가 없어서 hamsungdo `measure_pattern`(A1 코어)으로 잰 값이 판정과 다를 때. `not_comparable`로 기록하고 기준 비교·자막에 쓰지 않는다.
2. **장면 서술과 판정의 불일치:** VLM이 "무늬가 보이지 않는다"고 서술해도 판정을 바꾸지 않는다. 자막은 판정을 기준으로 쓰고, 서술은 장면 내용에만 쓴다.

CNN을 다시 도입하면 V2.3의 `criteria_below`·`not_comparable` 규칙을 되살린다([11](11_future_extensions.md)).

### 2.3 검색 실패 시 억지 생성 차단

- 경로 질의(유형 → 규칙 → 파라미터 → 구절)에서 엣지가 없으면 문헌 근거 미확보다. 그 주장은 생략한다.
- 자유 검색은 Reranker가 없는 동안 후보로만 쓴다. 수치·기준은 경로 질의로 확인된 것만 말한다.
- [확장] Reranker(다국어 cross-encoder)를 도입하면 모델 ID·버전·점수를 기록하고, 최상위 후보가 기준 미만이면 문헌 근거 미확보로 처리한다. 점수가 없는데 지어내지 않는다.

## 3. 설정과 운영

| 항목 | 정책 |
|---|---|
| 설정 분리 | 게이트·자막·에이전트 값은 모두 `lumi_pipeline/config/pipeline.yaml`. 코드에 숫자를 넣지 않는다 |
| 버전 | 파일 sha256 앞 12자가 `config_hash`로 `GateDecision`과 캐시 키에 들어간다. 값을 바꾸면 결과가 새로 계산된다. `pipeline_version: gated-v1` |
| 공식 판정 값과의 분리 | 엔진 `PSEConfig`는 판정 쪽(모델팀 소관), `uncertainty_gate.*`는 설명 쪽. `NEAR_CRITERIA`는 엔진 기준값을 읽기만 한다 |
| 초기값 | 현재 값은 시작 가설이다. 튜닝은 `calibration/`의 도구로 하되 체계적 튜닝 실험은 [10 추후 과제](10_future_research.md) |
| 보강 | 사유 코드별 `agent.priorities` 도구만 시도. 전체 재분석 금지 |
| 예산 | `agent.max_tool_calls: 6`, 실제로 시도한 도구만 셈 |
| 폴백 | 예산 소진·미지원·실패 시 확보된 근거만으로 자막. 정보 부족이면 `low_info` 자막. 기본 경고와 재생은 유지 |

## 4. 로깅 [미구현 · R2]

현재는 `GateDecision`, `AgentRun`, `errors`가 구간 기록에 저장된다. 게이트 평가마다 아래를 한 줄 로그(JSON Lines)로도 남긴다.

```json
{"event": "gate", "job_id": "…", "segment_id": "…", "media_id_prefix": "3fa2c1d9e8b7",
 "engine": "lumi-1.1", "hazard_type": "정적 공간 패턴", "measure": {"area_pct": 41.0, "criteria_pct": 40.0}, "reasons": ["NEAR_CRITERIA"],
 "agent": {"ran": true, "tool_calls": 2, "exhausted": false, "resolved": []},
 "subtitle_source": "agent", "low_info": false, "config_hash": "…", "latency_ms": 840}
```

파일 경로·원본 영상 내용·API 키는 기록하지 않는다.

## 5. 정보 부족·부분 결과의 캐시

- 성공한 근거는 저장하고, 실패는 `errors`로 구분한다. 실패나 `low_info` 설명을 정상 근거처럼 다시 쓰지 않는다.
- 재조회 시 비어 있는 근거만 다시 계산한다. 다시 해도 안 되는 항목(예: 지원하지 않는 근거)은 반복 호출하지 않는다.
- `config_hash`·가중치·인덱스가 바뀌면 새 캐시 키를 쓴다.
- 탐지 판정 기록은 설명 캐시 상태와 독립적이다.
