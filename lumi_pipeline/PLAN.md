# 게이트형 자막 파이프라인 구현 계획

목표: 영상이 들어오면 **위험 탐지 → 근거 수집 → 불확실 게이트 → 건너뛰기 자막 생성**을 고정 순서로 실행한다.
게이트가 "불확실"로 표시한 구간만 이후 단계(Phase 8)에서 에이전트가 추가 근거를 모은다.
장면 질의응답 Agentic RAG는 파이프라인이 끝난 뒤 같은 Tool 계층 위에 만든다.

```text
1. 영상 입력 (허용 폴더의 로컬 경로)
2. [강제] 탐지: CNN(정적 공간 패턴) + vendor LUMI 엔진(나머지 6종)
3. [고정] 위험 구간마다 근거 수집: 키프레임 선택 · 패턴 측정 · Grad-CAM · VLM 장면 설명 · 앞뒤 장면 캡션 · (선택) 대사
4. [규칙] 불확실 게이트: 사유 코드 부여 (SCORE_MARGIN, VLM_LOW_INFO …)
     ├ 확실 → 5로
     └ 불확실 → (Phase 8) 에이전트가 추가 근거 수집, 예산 제한
5. 자막 생성: 템플릿 + LLM 1회 → 경고 자막(기존 30자) + 건너뛰기 자막(장면 내용 + 이유 한 줄)
6. 결과 저장(구간 캐시) → 플레이어
```

## 폴더 구조(제안)

```text
lumi_pipeline/
  PLAN.md, docs/SCHEMA.md, config/pipeline.yaml
  __init__.py
  config.py            # yaml 로드·검증 (pydantic)
  contracts.py         # SegmentEvidence, GateDecision, PipelineResult
  detectors/
    base.py            # Detector 프로토콜: detect(video) -> list[DetectedSegment]
    models_8class.py   # [제공됨] 노트북에서 옮긴 모델 정의·전처리·체크포인트 로더
    cnn_adapter.py     # 서브프로세스로 cnn_worker 실행
    cnn_worker.py      # 별도 Python에서 실행: 프레임 샘플링·추론·Grad-CAM
    vendor_adapter.py  # 기존 detector.detect_hazards 래핑
    merge.py           # detector_sources 설정에 따라 유형별 결과 합치기
  tools/               # 파이프라인과 에이전트가 함께 쓰는 함수 (= MCP Tool 본체)
    keyframes.py, measure.py, gradcam.py, scene.py, adjacent.py, transcript.py, knowledge.py
  vlm/
    base.py            # SceneDescriber 프로토콜
    openai_backend.py  # OpenAI Responses API (V2.5 M7 기본값)
    gemini_backend.py  # 선택 백엔드. 기존 GeminiCaptioner 재사용
    qwen_llama_backend.py  # kim-gwanuk LocalSceneModel 참고, 선택
  gate.py              # 규칙 기반 불확실 판정
  subtitles.py         # 템플릿 + LLM 1회
  orchestrator.py      # 고정 순서 실행, 캐시, 진행률
  store.py             # SQLite 구간 캐시
  calibration/export_signals.py  # 임계값 조정용 CSV 내보내기
tests/pipeline/…
```

이름과 분할은 기존 코드 스타일에 맞게 조정해도 된다. 단, `tools/`의 함수가 파이프라인과 MCP 양쪽에서 쓰이는 구조는 유지한다.

---

## Phase 0 · 준비

- `git checkout -b feat/gated-pipeline`
- 기존 테스트 기준선 확인: `python -m pytest -q` 결과를 기록 (실패가 있으면 수정하지 말고 사용자에게 알린다).
- `docs/archive/TEAM_HANDOFF.md`, `server/hazard_subtitles/service.py`, `detector_worker.py`, `contracts.py`, `server/main.py`를 읽는다.

완료 기준: 브랜치 생성, 기준선 테스트 결과를 첫 커밋 메시지나 PR 설명에 기록.

## Phase 1 · 계약과 설정

- `docs/SCHEMA.md`의 스키마를 pydantic 모델로 구현 (`extra="forbid"`, 기존 `Contract` 스타일).
- `config/pipeline.yaml` 로더. 잘못된 값은 시작 시 오류. `PyYAML`이 requirements에 없으므로 추가한다(버전 고정 방식은 기존 파일을 따른다).
- 기존 `contracts.Hazard`·`DescribedHazard`·`SubtitleResult`는 수정하지 않는다. 새 결과는 이것들을 포함하거나 변환할 수 있게 만든다.

완료 기준: 스키마 왕복(직렬화→역직렬화) 테스트, 잘못된 구간·라벨 거부 테스트.

## Phase 2 · 탐지기 어댑터

1. `Detector` 프로토콜과 공통 출력 `DetectedSegment`(SCHEMA.md 참고).
2. `vendor_adapter`: 기존 `detect_hazards`를 감싸 `DetectedSegment`로 변환. 규칙 엔진은 점수가 없으므로 `score=None`, 측정값은 `model_extra.measurements`에 그대로 보관.
3. `cnn_worker` (별도 프로세스, `LUMI_DETECTOR_PYTHON` 재사용):
   - `pipeline.yaml`의 `cnn.sample_fps`로 프레임 샘플링 → 전처리(부록 A) → 클래스별 확률.
   - 프레임 확률을 구간으로 묶기: 대상 클래스 확률 ≥ `threshold`, 최소 지속 `min_duration_ms`, 간격 `merge_gap_ms` 이하 병합.
   - 구간 점수 = 구간 내 대상 클래스 확률의 상위 분위수(기본 중앙값)와 최댓값을 함께 저장.
   - 프레임별 확률 시계열도 저장(시간 불안정 트리거·캘리브레이션에 사용).
4. `merge`: `detector_sources`(기본: 정적 공간 패턴=cnn, 나머지=vendor)에 따라 유형별로 소스를 선택하고 겹치는 구간을 `Hazard` 형식으로 합친다.
5. 모델 로딩·전처리는 `detectors/models_8class.py`를 그대로 쓴다. 단위 테스트는 무작위 초기화한 `ResNet18Truncated6`로 하고, 실제 가중치 테스트는 `LUMI_CNN_WEIGHTS`가 있을 때만 실행한다.
6. 구간 점수는 argmax가 아니라 대상 클래스(정적 공간 패턴)의 softmax 확률로 계산한다(부록 A 주의점 1).

완료 기준: 합성 확률 시계열로 구간 집계 테스트(최소 지속·병합·경계), vendor 결과 변환 테스트, 소스 선택 테스트.

## Phase 3 · 근거 수집 Tool

각 함수는 순수 함수에 가깝게 만들고 입력은 `video_path`(검증된 경로)와 `segment`, 출력은 SCHEMA.md의 `evidence` 하위 필드다.

| Tool 함수 | 내용 | 비고 |
| --- | --- | --- |
| `select_keyframes` | 구간 프레임을 샘플링해 밝기 포화가 아니고 선명한 프레임 K장 선택 | 기준: 직전 1초 평균 밝기와의 차이가 작을수록, 라플라시안 분산이 클수록 우선. 섬광 구간에서 날아간 프레임을 피하는 핵심 |
| `measure_pattern` | 정적 패턴 수치: 면적 비율, 줄무늬 쌍 수, cpd | vendor 엔진의 `frame_metrics_df` 값을 구간 단위로 요약. 판정에 쓰지 않음 |
| `get_gradcam` | CNN 대상 클래스 Grad-CAM, 키프레임별 히트맵 요약(최대 영역 bbox, 집중도) | cnn_worker에서 계산. 원본 특징 맵은 외부로 내보내지 않음 |
| `analyze_scene` | 키프레임 여러 장 + 측정 요약을 VLM에 전달해 장면 내용 설명 | 백엔드는 설정으로 선택(V2.5 M7부터 openai 기본, gemini는 선택지). 프롬프트에 "섬광·패턴이 장면 사건일 수 있음"과 측정 요약을 포함 |
| `get_adjacent_scenes` | 위험 구간 직전·직후 n개 장면의 한 줄 캡션 | `server/scenes.py` 재사용, 장면당 1장만 |
| `get_transcript` | 구간의 대사 | 선택 기능, 기본 꺼짐. faster-whisper 참고 코드 사용 |

완료 기준: 합성 영상(예: 흰색 섬광이 반복되는 테스트 클립)에서 `select_keyframes`가 포화 프레임을 피하는지 테스트. VLM은 가짜 백엔드로 테스트.

## Phase 4 · 불확실 게이트

- 입력: `DetectedSegment` + `evidence`. 출력: `GateDecision{uncertain, reasons[]}`.
- 1차로 켜는 트리거: `SCORE_MARGIN`, `VLM_LOW_INFO`. 나머지(`TEMPORAL_FLIP`, `EXPLANATION_MISMATCH`, `OOD`)는 구현은 하되 `enabled` 목록에 없으면 실행하지 않는다.
- 규칙 엔진(vendor) 단독 구간은 점수가 없으므로 `SCORE_MARGIN` 대상이 아니다.
- 게이트는 판정을 바꾸지 않는다. 결과는 사유 코드 기록과 Phase 8 라우팅에만 쓴다.

완료 기준: 트리거별 경계값 테스트, 설정에서 끈 트리거가 실행되지 않는 테스트.

## Phase 5 · 자막 생성

- 기존 경고 자막(위험 3초 전 예고, 설명 30자 이하, `build_cues`)은 그대로 유지한다.
- 새 **건너뛰기 자막**: `scene_line`(무슨 일이 있었는지) + `reason_line`(왜 건너뛰었는지 한 줄).
  - `reason_line`은 템플릿으로 만든다. 측정값이 있으면 쉬운 말로 바꾼다(예: 면적 40% 이상 → "화면 절반 가까이를 덮는").
  - `scene_line`은 LLM 1회: 입력은 `analyze_scene` 결과, 앞뒤 장면 캡션, (있으면) 대사. 인물은 이름 대신 "앞 장면에 나온 여자"처럼 앞 장면과 연결해서만 표현.
  - 근거가 부족하거나 VLM이 정보 부족이면: "화면 전체가 섬광으로 덮여 내용을 확인하기 어려운 구간이에요. 직전에는 …, 직후에는 …"
  - "볼 수 있어요" 같은 안전 보장 표현 금지. 보정본이 있으면 "보정된 버전이 있어요"까지만.
- 길이 제한과 금지 표현은 `pipeline.yaml`에서 읽는다.

완료 기준: 템플릿 단위 테스트, 정보 부족 경로 테스트, 금지 표현 필터 테스트.

## Phase 6 · 오케스트레이터와 MCP 등록

- `orchestrator.run(video_path)`: Phase 2→5를 고정 순서로 실행, 단계별 진행률, 취소, 캐시 키 = `media_id + model_version + config_hash`.
- 저장: SQLite 구간 캐시(SCHEMA.md `SegmentRecord`). 기존 `service.py`의 작업 큐·재시작 복구 방식을 따른다.
- `server/main.py`에 도구 추가 (기존 15개는 유지):
  - 작업형: `start_pipeline_analysis`, `get_pipeline_status`, `get_pipeline_result`, `cancel_pipeline_analysis`
  - 근거 조회형(에이전트·외부 클라이언트용): `get_segment_evidence`, `select_keyframes`, `measure_pattern`, `get_gradcam`, `analyze_scene`, `get_adjacent_scenes`
  - 근거 조회형 도구는 캐시를 먼저 읽고, 없을 때만 계산한다.
- 결과를 웹플레이어(kim-gwanuk) `danger_segments` 형식(초 단위 `start`/`end`, `risk`, `scene`)으로도 내보내는 변환 함수 하나를 둔다.
- 플레이어 UI 연동은 최소한으로: 건너뛰기 자막 표시만 추가하고 기존 경고 자막 흐름은 건드리지 않는다.

완료 기준: MCP 통합 테스트(기존 `tests/test_mcp_integration.py` 방식)로 새 도구의 `tools/list` 스키마와 호출 결과 확인.

## Phase 7 · 캘리브레이션 도구

- `calibration/export_signals.py`: 여러 영상의 결과에서 구간별 신호(CNN 점수, 확률 시계열 요약, 밝기 포화 비율, VLM 정보 부족 여부, 생성 자막)를 CSV로 내보낸다. 사람이 `label`(맞음/틀림/애매함) 열을 채운다.
- `calibration/suggest_thresholds.py`: 라벨된 CSV에서 오류가 몰리는 점수 구간과, 후보 임계값별 "불확실 비율"을 출력한다. 값을 자동으로 바꾸지는 않는다.
- CNN 캘리브레이션 확인용으로 신뢰도 구간별 정확도(reliability) 표를 함께 출력한다.

완료 기준: 작은 합성 CSV로 출력 형식 테스트.

## Phase 8 · (파이프라인 완료 후) Agentic RAG

파이프라인이 안정된 뒤 시작한다. 같은 `tools/` 함수를 쓴다.

- 불확실 구간 보강: 게이트 사유 코드별로 시도할 Tool 우선순위를 정하고(예: `VLM_LOW_INFO` → 보정본 프레임, 시간 중앙값 합성 프레임, 앞뒤 장면, 대사), 호출 예산(`agent.max_tool_calls`)을 넘으면 정보 부족 자막으로 마무리.
- 장면 질의응답: 기존 `ask_hazard_question`을 확장. 캐시된 근거 → 지식그래프·근거 카드·PDF RAG 순으로 조회, 부족한 것만 새로 계산.
- 에이전트는 위험 판정을 바꾸는 도구를 갖지 않는다.
- 비교 실험을 위해 `subtitle.source`(pipeline/agent)와 게이트 사유를 결과에 남긴다.

---

## 부록 A · 8클래스 CNN (확인 완료)

출처: 학습 노트북 Google Drive `LUMI 공유 폴더/dl_8class_image_classifier.ipynb`, 평가 결과 `ML/Custom_CNN_model/resnet18_trunc6/eval_metrics_8class.json`

- **모델 정의와 전처리는 `lumi_pipeline/detectors/models_8class.py`에 노트북에서 옮겨 두었다.** 파라미터 수 158,024개가 노트북 값과 일치하는 것을 확인했다. 구조를 수정하지 않는다.
- 가중치: `ML/Custom_CNN_model/resnet18_trunc6/best_8class.pt`. 커밋하지 않고 `LUMI_CNN_WEIGHTS`로 경로 지정.
- 체크포인트 형식: `torch.save(dict)`. 키는 `model_name`, `num_classes`, `class_names`, `class_columns`, `image_size`, `pad_value`, `dropout`, `model_state_dict`, `val_summary` 등. `load_checkpoint`는 `weights_only=True`에 numpy 스칼라만 허용해서 로드한다(임의 객체는 거부되는 것 확인).
- 구조: torchvision `resnet18(weights=None)`의 `conv1+bn1+relu+maxpool` → `layer1`(BasicBlock×2) → avgpool → Dropout(0.2) → Linear(64→8). 384 입력에서 `layer1` 출력은 64×96×96. **Grad-CAM 대상 층은 `layer1`.**
- 입력: **단일 RGB 이미지 한 장**. BGR→RGB 변환, 종횡비 유지 레터박스 384×384(축소 INTER_AREA, 확대 INTER_LINEAR, 회색 128 패딩), `/255`만 하고 **평균·표준편차 정규화 없음**. 출력은 8개 logit → softmax.
- 클래스 순서: 0 안전, 1 휘도 플래시, 2 교집합, 3 빠른 장면 전환, 4 적색 플래시, 5 휘도 연장, 6 적색 연장, 7 정적 공간 패턴.
- 테스트 결과: accuracy 0.927, balanced accuracy 0.887, macro F1 0.804, macro ROC-AUC 0.992. 클래스별 F1: 정적 공간 패턴 0.969(표본 5,267), 적색 플래시 0.917, 휘도 플래시 0.893, 교집합 0.819, 빠른 장면 전환 0.764, 적색 연장 0.750, 안전 0.673, 휘도 연장 0.645.

### 파이프라인 설계에 반영할 주의점 (노트북에서 확인)

1. **라벨이 단일 정답이다.** 한 프레임에 위험이 여럿이면 전체 빈도가 가장 적은 클래스를 정답으로 줬다. 정적 공간 패턴은 가장 흔한 클래스라서, 섬광 같은 다른 위험과 겹친 프레임에서는 정답이 다른 클래스로 갔다. 그래서 **argmax가 아니라 클래스 7의 softmax 확률**을 구간 점수로 쓰고, 다른 유형과 겹치는 구간에서는 이 확률이 낮게 나올 수 있다는 점을 캘리브레이션 때 따로 확인한다.
2. **데이터 분할이 영상 단위가 아니라 이미지 단위다.** 같은 영상의 인접 프레임이 학습과 테스트에 함께 들어갔을 수 있어서, 위 테스트 점수는 처음 보는 영상에서의 성능보다 높게 나왔을 가능성이 있다. Phase 7 캘리브레이션은 **학습에 쓰지 않은 영상**으로 하고, OOD 트리거의 우선순위를 높게 둔다.
3. **공간 축소가 4배에 그친다.** 노트북 설명에 따르면 이 모델은 화면 전체의 넓은 주기 패턴보다 국소 패턴·색상 특징에 주로 반응한다. vendor 측정값(면적·줄무늬 쌍)과 Grad-CAM 영역을 비교하는 `EXPLANATION_MISMATCH` 트리거가 이 약점을 보완하는 역할을 한다.
4. 시간형 유형(플래시·연장)도 단일 프레임으로 학습했다. 기본 설정처럼 이 유형들은 vendor 엔진을 판정 소스로 유지한다.

다른 후보(참고): 같은 노트북의 `MiniResNet6`, `SimpleCNN6`(Drive 같은 폴더에 가중치 있음), `dl_8class_transfer_learning.ipynb`와 `ML/CNN_Transfer_Learning`의 전이학습 모델, `lumi-lab-rockrovks`의 이진 `StaticPatternCNN`. 교체가 필요하면 노트북에서 정의를 옮겨 `MODEL_BUILDERS`에 추가한다.

## 부록 B · 하지 않을 것

- 규칙 기반 정적 패턴 판정을 CNN과 함께 판정에 쓰는 하이브리드 탐지 (측정값은 설명 근거로만 사용)
- 영상 전체 지식그래프, 얼굴 클러스터링, 영상 전체 STT
- LLM이 위험 여부를 판단하거나 바꾸는 경로
- 원본 영상 업로드, Colab 연동(사용자 요청 전까지)
