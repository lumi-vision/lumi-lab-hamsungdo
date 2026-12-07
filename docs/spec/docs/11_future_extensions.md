# 11. 추후 확장 · CNN 모델 → V3 명세

[← 메인 문서](../README.md)

V2.x는 **CNN 없는 서비스**다. 판정·보정·검증·설명을 모두 루미 규칙 엔진(1.0 또는 1.1)으로 한다. 루미 1.0과 1.1에는 학습된 모델이 없다(모델팀 확인, 2026-12-07).

CNN 같은 학습 모델을 판정 소스로 넣은 서비스는 **V3.x 명세(`LUMI_V3/`)**로 따로 관리한다. V3 착수 조건, 혼합 구조의 안전 규칙, 모델팀 질문, 이전 단계, 테스트는 모두 V3 명세에 있다.

## V2에서 V3를 위해 지켜야 할 것

V2 구현이 V3로 넘어갈 때 다시 짜지 않도록 아래를 유지한다.

1. hamsungdo의 CNN 관련 코드(`detectors/models_8class.py`, `cnn_adapter.py`, `cnn_worker.py`, `tools/gradcam.py`, CNN 게이트 트리거)를 지우지 않는다. V2에서는 `detector_sources`에 `cnn`이 없어서 실행되지 않는다.
2. `DetectedSegment`의 `source`, `score`, `score_max`, `threshold`, `model_extra` 필드를 유지한다.
3. `correction.segments[].status`를 문자열 열거형으로 두고 V3 값(`not_covered`, `rule_verified_only`)을 추가할 수 있게 한다.
4. 엔진 버전 기록(02 §2.1)을 지킨다. V3에서는 CNN 포함 모델이 새 `model_id`로 추가된다.
