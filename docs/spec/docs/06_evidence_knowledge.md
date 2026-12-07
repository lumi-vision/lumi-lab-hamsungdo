# 06. 근거 데이터 · 캐시 · 지식 DB · XAI

[← 메인 문서](../README.md) · [이전](05_agent_harness.md) · [다음](07_implementation_validation.md)

## 1. 근거의 종류와 해석 제한

| 근거 | 계약 (`lumi_pipeline/contracts.py`) | 해석 제한 |
|---|---|---|
| 판정 | `DetectedSegment` | 공식 판정. 설명 계층은 바꿀 수 없다 |
| 엔진 정보 | `DetectedSegment.model`(엔진 이름·버전), `model_extra.peak_risk`(1.1 `IntervalRecord`의 위험 지표, 있으면) | 판정한 엔진 버전. 위험 지표는 발작 확률이 아니다. (CNN 출력 `score` 등은 [11] 확장 시에만) |
| 키프레임 | `keyframes_ms`, `keyframe_quality[]`(`ms`, `luma_mean`, `saturated_ratio`, `sharpness`) | 설명용 프레임 선택. 판정과 무관 |
| 정량 측정 | `PatternMeasurement`(`area_pct`, `pairs`, `cpd`, `source`) | 설명 전용. 판정에 반영하지 않는다 |
| XAI (꺼 둠) | `GradcamRegion[]` | CNN 확장 시에만. V2.4에서는 항상 `null` |
| 장면 서술 | `SceneDescription`(`text`, `backend`, `model`, `low_info`) | VLM 추정. 오류 가능 |
| 전후 장면 | `AdjacentScenes`(`prev[]`, `next[]`) | 빈 목록 = 장면 없음, `null` = 수집 실패. 미래 장면이나 인과관계를 추정하지 않는다 |
| 대사 | `transcript` (기본 꺼짐). **[미구현: 이식]** kim-gwanuk `subtitle_mcp/lecture_stt.py`(faster-whisper `large-v3-turbo`, beam 5, VAD, `LUMI_STT_MODEL`, `LUMI_STT_DEVICE`, `LUMI_STT_PYTHON`)를 `tools/transcript.py`에 붙이고 구간 시간으로 잘라 쓴다 | 시간 동기화된 대사만 |
| 문헌·구현 | 지식그래프·근거 카드·PDF 구절 (§4) | 문헌 기준을 장면 측정값처럼 표현하지 않는다 |

- 좌표는 원본 프레임 대비 0~1 비율 `[x, y, width, height]`.
- 수집하지 못한 근거는 `null`, 실패 사유는 `SegmentRecord.errors`. 빈 문자열로 채우지 않는다.
- 측정 대상은 **원본 영상**이다. 보정본 재검사 결과(`processed_danger_segments`)는 보정 상태 계산에만 쓰고 원본 측정과 섞지 않는다.
- 측정값과 기준값은 **판정한 엔진과 같은 버전**의 것만 기준 비교에 쓴다. 다른 엔진으로 잰 값(예: 1.1 판정 구간을 A1 `vdcorefs`로 잰 값)은 `source`를 남기고 기준 비교에서 뺀다.

## 2. 근거별 수집 방법 [현행]

### 2.1 키프레임 선택 `select_keyframes`

섬광 구간에서 VLM이 하얗게 날아간 프레임을 받지 않게 하는 것이 목적이다(`tools/keyframes.py` `choose_keyframes`).

1. 구간과 직전 1초(`baseline_window_ms: 1000`)를 8 fps(`sample_fps`)로 읽어 프레임별 평균 밝기, 포화 비율(밝기 ≥ `saturation_level: 0.95`인 픽셀 비율), 선명도(라플라시안 분산)를 구한다.
2. 포화 비율이 `max_saturated_ratio: 0.6`을 넘는 프레임은 후보에서 뺀다.
3. 후보마다 "직전 평균 밝기와의 차이 순위 + 선명도 순위"의 합으로 정렬한다.
4. 구간을 `count: 3`칸으로 나눠 칸마다 가장 좋은 프레임을 하나씩 골라 시간적으로 퍼지게 한다.
5. 후보가 하나도 없으면(구간 전체가 포화) 가장 덜 포화된 프레임 1장을 고르고 `fallback`으로 표시한다. 이 경우 게이트의 `VLM_LOW_INFO`가 켜질 가능성이 높다.

### 2.2 패턴 측정 `measure_pattern`

1. **우선:** 웹 백엔드가 넘긴 `detections.measurements`(판정한 루미 버전이 계산한 프레임 측정 `pattern_area`, `pattern_pairs`, `pattern_cpd` 등)를 구간 단위로 요약한다. 기준값은 `detections.criteria`. 판정과 같은 엔진·같은 버전이라 기준 비교에 쓸 수 있다.
2. **대체 [현행]:** `detections`가 없으면(PySide6 경로) hamsungdo vendor A1 공간 측정(`tools/measure.py`, `tools/pattern_worker.py`, 8 fps)으로 잰다. 이 값의 `source`에 측정 엔진을 남기고, 판정 버전과 다르면 `not_comparable`로 기준 비교에서 뺀다.

판정에는 쓰지 않는다. 엔진 측정에는 무늬 위치가 없고 면적 비율만 있다(위치는 마스크 요약, §2.3).

### 2.3 Grad-CAM `get_gradcam` — 꺼 둠

CNN 판정 구간에만 의미가 있어서 V2.4에서는 실행 대상이 없다. 코드는 유지한다. 위치 설명은 루미 프레임 마스크(`masks.npz`) 요약으로 대신한다 **[미구현: 웹 래퍼가 구간별 마스크 bbox·면적 요약을 `detections`에 추가]**. 마스크는 판정에 쓴 영역 그대로라 Grad-CAM보다 직접적인 근거다.

### 2.4 장면 서술 `analyze_scene`, `get_adjacent_scenes`

- 백엔드: `vlm.backend`. **[현행, M7]** 기본값은 `openai`(`gpt-4.1-mini`, Responses API, 이미지 입력)다. 선택지: `openai` / `qwen_llama`(로컬) / `gemini`(기존, 유지만) / `fake`(테스트). 키프레임 최대 3장(`max_keyframes`), 긴 변 448px(`image_max_side`)로 줄여 **한 번의 호출**에 넣는다. 측정 요약을 함께 전달한다.
- `qwen_llama` **[미구현: 이식]**: 현재 hamsungdo는 "아직 구현하지 않았습니다" 오류를 낸다. kim-gwanuk `server/skip_captions.py` `LocalSceneModel`(llama-server, `LUMI_SCENE_SERVER`, `LUMI_SCENE_MODEL`, `LUMI_SCENE_PROJECTOR`, `LUMI_SCENE_DEVICE`, `LUMI_SCENE_GPU_LAYERS`)을 옮긴다. 응답 형식은 `{"text", "low_info"}`로 맞춘다.
  - 구현(M7): `lumi_pipeline/vlm/openai_backend.py` `OpenAISceneDescriber`. 모델은 `LUMI_OPENAI_MODEL` > `vlm.openai_model`. `vlm.timeout_seconds`(기본 60초), `vlm.image_detail`(기본 `low`). 응답은 엄격한 JSON 스키마로 받고 다시 검증한다. 형식이 어긋나거나, 거절하거나, 시간이 초과되거나, 키가 없거나, 일일 한도(`LUMI_HAZARD_CHAT_DAILY_REQUESTS`)를 넘으면 그 구간의 장면 설명만 실패로 기록한다. 이때 건너뛰기 자막은 만들지 않는다(화면에는 위험 유형만, W05). 정보 부족 자막은 모델이 실제로 보고 `low_info`라고 답한 경우에만 쓴다.
  - 호출 수: 구간마다 장면 설명 1 + 전후 장면 최대 2(`evidence.adjacent_scenes: 1`) + 자막 문장 1 = 최대 4회. 챗봇 질문은 1~2회.
- **개인정보 안내 변경 [현행, M7]:** `openai` 백엔드는 위험 구간 키프레임(축소 이미지)을 OpenAI로 보낸다. kim-gwanuk 챗봇 안내("영상과 프레임은 전송하지 않습니다")를 `장면 설명을 위해 위험 구간의 일부 프레임(축소 이미지)을 OpenAI로 보냅니다. 영상 파일 전체는 보내지 않습니다.`로 바꾸고, 로컬 Qwen을 쓰면 전송하지 않는다고 안내한다.
  - 구현(M7): 문구는 루트 MCP 서버가 설정에서 만든다(`orchestrator.privacy_notice`, `get_pipeline_capabilities`의 `privacy_notice`). 실제 문구: "장면 설명을 위해 위험 구간과 그 앞뒤 장면의 일부 프레임(축소 이미지)을 OpenAI로 보냅니다. 영상 파일 전체는 보내지 않습니다. 챗봇 답변을 만들 때는 질문과 검색한 근거 문장을 OpenAI로 보냅니다. 보낸 내용을 OpenAI가 어떻게 보관·이용하는지는 OpenAI의 정책을 따르며, LUMI가 확인한 내용이 아닙니다." (`adjacent_scenes: 0`이면 "위험 구간"만). 받는 쪽의 보관 정책은 우리가 확인하지 않았으므로 단정하지 않는다.
  - 웹은 `GET /api/config`의 `explanation_notice`로 받아 "분석 시작" 버튼 아래에 그대로 보여준다. MCP 서버에 물어보지 못하면 "설정에 따라 … 외부 AI 서비스(기본: OpenAI)로 전송될 수 있어요"를 보여주고, 파이프라인 미연결이면 보여주지 않는다.
  - **[미구현, M9]** 로컬 Qwen 안내 문구는 `qwen_llama`를 옮길 때 함께 넣는다. 지금 `fake`·`qwen_llama`는 `null`이다.
  - **[README 단계]** `web_player/README.md` 177행의 옛 안내("영상과 프레임은 전송하지 않습니다")는 README 정리 단계에서 고친다.
- 응답 형식: `{"text": "...", "low_info": false}`. 프롬프트에 "화면이 날아가거나 흐려서 확인하기 어려우면 지어내지 말고 `low_info`를 true로" 규칙이 있다. VLM 자가 신뢰도 수치는 받지 않는다.
- 전후 장면: `server/scenes.py`의 장면 경계로 앞뒤 장면을 찾고 장면당 1장만 설명한다.
- 다중 프레임 일관성 검사는 [확장]이다([08 §2.1](08_confidence_gate_policy.md)).

## 3. 공통 캐시 [현행]

| 캐시 | 키 | 무효화 |
|---|---|---|
| 파이프라인 결과·구간 기록 | `media_id + model.version + config_hash` | 영상·가중치·`pipeline.yaml` 변경 |
| 근거 조회형 Tool | 구간 기록 안의 필드 | 같은 키의 구간 기록을 공유 |
| PDF 인덱스 | `INDEX_VERSION`(`pdf-e5-v2:` + 모델 리비전) | 임베딩 모델 변경 |
| 유형 설명 RAG | 기존 `HazardRag` 키 | 지식 파일 변경 |

- 부분 실패: 성공한 근거만 저장하고 실패는 `errors`로 구분한다. 실패를 정상 근거처럼 쓰지 않는다.
- [확장] 정보 부족(`low_info`)이거나 일부만 성공한 구간 기록은 재조회 시 비어 있는 근거만 다시 계산할 수 있게 한다(현재는 근거 조회형 Tool이 `null` 필드만 계산하는 방식으로 일부 지원).
- 캐시 장애가 판정 기록을 덮어쓰지 않게 한다. 영상·모델이 바뀌면 오래된 결과가 화면에 나오지 않게 한다.

## 4. 지식 검색과 지식그래프

### 4.1 현행 자원

| 파일 | 내용 |
|---|---|
| `config/hazard_knowledge.json` | 위험 유형 7개, 정의, 출처 노드와 `HAS_DEFINITION` 등 엣지 (`knowledge_version: lumi-hazard-types-v1`) |
| `config/hazard_research.json` | 규칙 O01~O07(방법, 기준값, 한계, 근거 구절 ID, `kind`: 혼합 / LUMI 자체 설계 / 도구 참고·자체 구현), 연구 근거 카드(`sources`, 현재 `card`가 Notion 링크 → PDF로 이전, [13 §4](13_knowledge_graph_neo4j.md)) |
| `config/pdf_evidence.json` | ITU 등 PDF 근거 구절(ID, 페이지, 시작·끝 문구, sha256 검증) |
| `server/hazard_subtitles/pdf_rag.py` | e5 임베딩(ONNX) 벡터 검색, 라벨·그래프로 범위 제한 |
| 엔진 설정 `PSEConfig` | 버전별 임계값 상수와 유도 근거 주석. 1.0: rockrovks `Partial/B2` `vdcoreps/config.py`, 1.1: kim-gwanuk `colab/lumi11/vdcoreps/config.py` (예: `pattern_min_pairs: int = 6  # > 5 light-dark pairs -> >= 6 pairs`, 1.1 `dynamic_pattern_area_min: 0.25`). hamsungdo `vendor/lumi/vdcorefs`는 A1 코어로 PySide6 호환용 |

**Reranker는 현재 없다.**

### 4.2 검색 경로를 둘로 나눈다

| 경로 | 쓰는 곳 | 방법 | Reranker |
|---|---|---|---|
| 경로 질의 (결정적) | 건너뛰기 자막, 구간 질문의 "왜 위험한가" | 유형 → 규칙 → 파라미터 → 근거 구절을 그래프 엣지로 따라감 | 필요 없음. 엣지가 있으면 근거, 없으면 미확보 |
| 자유 검색 | 자유 질문 | 엔티티 연결 → 1~2단계 이웃 → 연결된 구절 ID로 범위를 좁혀 `pdf_rag.retrieve` | [확장] 다국어 cross-encoder (질문은 한국어, ITU 문헌은 영어). 점수 기준 미달 구절은 답변 근거에서 뺀다 |

Reranker를 도입하지 않은 동안에는 자유 검색 결과를 "후보"로만 표시하고, 수치·기준을 말할 때는 경로 질의로 확인된 근거만 쓴다.

### 4.3 추적 지식그래프: 논문 → 기준 → 코드 → 측정값 (스키마·Neo4j는 [13](13_knowledge_graph_neo4j.md))

```text
(Document: ITU-R BT.1702-3) ─CONTAINS→ (Passage: ITU-1, p.5)
   (Passage) ─SUPPORTS→ (Criterion: 명암 쌍 > 5)
      (Criterion) ─IMPLEMENTED_AS {provenance}→ (Parameter: pattern_min_pairs = 6, ≥)
         (Parameter) ─DEFINED_IN→ (CodeSymbol: <버전>/vdcoreps/config.py)
         (Parameter) ─IN_ENGINE→ (EngineVersion: lumi-1.0 / lumi-1.1)
         (Parameter) ─CHECKED_BY→ (Metric: pattern_pairs)  ←MEASURES─ (PatternMeasurement.pairs)
(HazardType: 정적 공간 패턴) ─DETECTED_BY→ (Rule: O07) ─HAS_PARAMETER→ (Parameter)
(EngineVersion: lumi-1.1) ─CHANGED_FROM {diff}→ (EngineVersion: lumi-1.0)   ※ 버전 간 파라미터 차이
```

- 노드: `Document`, `Passage`, `Claim`(근거 카드), `HazardType`, `Rule`, `Criterion`(문헌 원래 기준), `Parameter`(구현값·비교 방향·단위), `Formula`(LaTeX, 쉬운 설명, 구현 위치), `Assumption`(예: cpd 계산의 시청 거리 = 화면 높이 × 3), `CodeSymbol`, `Metric`, `Model`.
- `IMPLEMENTED_AS` 엣지의 `provenance`: `standard_as_is`(면적 > 25%처럼 그대로), `standard_interpreted`(초당 3회 초과 → 1초에 교대 전이 7개 이상), `lumi_design`(빠른 장면 전환 면적 80% 등). 규칙 단위 `kind`를 파라미터 단위로 내린 것이다. 설명에서 "문헌 기준은 5쌍 초과, LUMI는 정수 판정을 위해 6쌍 이상으로 구현"처럼 문헌과 구현을 구분하는 데 쓴다.
- 만드는 방법: 기존 JSON 변환(자동) + `config.py`를 `ast`로 읽어 `Parameter`·`CodeSymbol` 생성(자동) + 파라미터 약 25개의 연결·출처 유형 매핑 YAML(수작업, LLM은 후보 제안만).
- **불일치 테스트:** 그래프에 적힌 파라미터 값과 실제 코드 값을 pytest로 비교한다. 엔진이 바뀌고 그래프가 안 바뀌면 실패한다.
- **버전별 파라미터:** 같은 기준(`Criterion`)에 대해 버전마다 `Parameter` 노드를 따로 두고 `IN_ENGINE`으로 연결한다. 질의응답은 구간을 판정한 버전의 노드만 따라간다. 버전 비교 질문은 두 노드를 비교해 답한다(05 §6).
- **불일치 테스트도 버전별:** 1.0·1.1 설정 파일을 각각 읽어 그래프 값과 비교한다.
- 저장: 원본은 JSON/YAML(git), 조회는 스냅샷 파일 또는 Neo4j. 현행 코드는 그래프 라이브러리 없이 JSON을 직접 따라간다. 자세한 구성은 [13](13_knowledge_graph_neo4j.md).
- 근거 카드 ID(`hazard_research.json` `sources`)와 그래프의 코드 출처 노드는 서로 다른 것이므로 노드 종류를 구분한다.

**확인 필요:** PDF 표 검색 정확도(수치·단위·적용 조건을 함께 인덱싱하는지), 버전별 엔진 식별자.
