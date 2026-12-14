# LUMI V3 모델팀 통합 가이드 (`MODEL_INTEGRATION_V3`)

- **대상:** 모델팀 및 파이프라인 통합 담당자
- **기준 브랜치:** `feat/v3-knowledge-grounding` (기준 커밋 `85cdcf11837d95c064aabcb0216156cb721aa067`)
- **근거 문서:** `LUMI_V3_Knowledge_Layer_Spec_rev1.md`, [`HANDOFF_V3.md`](../HANDOFF_V3.md), [`docs/LUMI_V3_P3_verification.md`](LUMI_V3_P3_verification.md)
- **목적:** 신규 딥러닝 모델(예: RegNetY 정적 공간 패턴 판정)을 지식계층(`Decision.LEARNED` 설명 경로)에 안전하게 연결하는 방법과 계약 경계를 정리한다.

> **핵심 원칙:** 비활성 CNN 실험 자산(`config/pipeline.cnn.yaml`, `cnn_adapter.py`, `cnn_worker.py`, `models_8class.py`, Grad-CAM, `resnet18_trunc6`)은 이번 V3 모델 통합의 계약 근거로 재사용하지 않는다. 확정되지 않은 필드명·값은 본 문서의 플레이스홀더(`<...>`)를 팀 계약 확정값으로 치환해 적용한다.

---

## 1. 지식계층 담당자와 모델팀의 구현 범위 및 책임 구분

| 구분 | 소유 범위 | 상태 |
|---|---|---|
| **지식계층 담당자** | `knowledge/graph/`, `knowledge/rag/`, AuraDB P1 이관, 운영 `evidence.sqlite3`(45청크) 적용, VLM 구조화 관찰(`observe_pattern`), 특징 기반 Graph RAG/PDF RAG, 출처별(`RULE`/`LEARNED`/`UNKNOWN`) 답변·자막 조립 및 테스트 | **완료** (단, 별도 테스트 DB 복원 리허설 미실행) |
| **모델팀 · 통합 담당자** | 신규 딥러닝 모델 로드·추론·프레임 샘플링·구간화, `DetectedSegment` 판정 출처 계약 확정 및 전달, `core/explanation/decision.py` 어댑터 연결, 보정·재검증 연결, 통합 환경 구성 및 R04/QA-01·02 검증 | **인계 대상 (B-2)** |
| **변경 금지 경계** | `core/engine/` 기존 규칙 검출·보정 구현, 웹플레이어/프런트, 공개 MCP 도구 이름·스키마·응답, 기존 3개 가상환경 분리, 평가 지표 기반 자동 신뢰도/신규 점수 게이트 추가 | **유지 필수** |

---

## 2. 신규 모델 판정 전달 인터페이스: `DetectedSegment`

현재 코드의 공통 구간 계약은 `core/explanation/contracts.py:73-106`의 `DetectedSegment`이다. 새 외부 스키마를 만들지 않고 이 기존 계약을 유지한다.

### 2.1 필수·선택 필드 (`core/explanation/contracts.py:68-101`)

| 필드 | 타입 / 제약 | 필수 여부 | 비고 |
|---|---|---|---|
| `segment_id` | `str` (`^[0-9a-f]{12}-s[0-9]{3,}$`) | **필수** | 구간 식별자 (상위 `SegmentRecord.media_id`는 64자리 SHA-256 hex) |
| `start_ms` | `int` (`>= 0`, strict) | **필수** | 원본 영상 기준 구간 시작 시각 (ms, `[start_ms, end_ms)`) |
| `end_ms` | `int` (`> start_ms`, strict) | **필수** | 원본 영상 기준 구간 종료 시각 (ms) |
| `hazard_type` | `HazardType` (`Literal[8종]`) | **필수** | 신규 딥러닝 대체 대상은 `"정적 공간 패턴"` |
| `source` | `DetectorSource` (`Literal["cnn", "vendor"]`) | **필수** | 아래 유효성 검증 규칙 주의 |
| `model` | `ModelInfo(name: Text, version: Text)` | **필수** | 실제 배포 모델 식별자·버전 (빈 문자열 불가) |
| `score`, `score_max`, `threshold` | `float \| None` (`0.0 <= p <= 1.0`) | 조건부 | `source == "vendor"`이면 **모두 `None` 필수**, `source == "cnn"`이면 **모두 non-null 필수** (`score <= score_max`) |
| `extra` (alias `model_extra`) | `dict[str, Any]` (기본 `{}`) | 선택 | **주의:** `Decision.LEARNED` 구간에는 규칙 엔진의 `frame_measurements`를 넣지 않는다(`qa.py:88`, `qa.py:304`가 A1 독립 측정과 구분함). 선택적 양성 프레임 시각 등 메타는 팀 계약 확정 후 전달. |

> **`validate_segment` 제약 확인 (`contracts.py:89-101`):** 신규 모델이 `source="vendor"`로 들어올지, `source="cnn"`(또는 확장 `DetectorSource`)으로 들어올지는 **통합 담당자가 결정**해야 한다. `source="cnn"`을 쓸 경우 `score`/`score_max`/`threshold`가 모두 채워져야 하며, `config/pipeline.yaml` 기본 설정의 `uncertainty_gate.enabled`는 `[VLM_LOW_INFO, NEAR_CRITERIA]`만 켜져 있어 점수 기반 게이트는 활성화되지 않는다.

---

## 3. 실제 신규 모델 연결 시 `Decision.LEARNED` 반환 방법

현재 `core/explanation/decision.py:16-24`는 활성 V2.5 규칙 엔진만 `Decision.RULE`로 판별하고 나머지는 모두 `Decision.UNKNOWN`을 반환한다(테스트에서만 `monkeypatch`로 `Decision.LEARNED` 주입).

### 3.1 현재 코드 (`core/explanation/decision.py:16-24`)

```python
def origin(segment) -> Decision:
    # Only active V2.5 contracts are recognized. Tests inject LEARNED at this seam.
    if segment.source == "vendor":
        if any(segment.model.name == model.engine and segment.hazard_type in model.hazard_types
               for model in list_models()):
            return Decision.RULE
        if segment.model.name == VENDOR_ENGINE and segment.model.version == REVISION:
            return Decision.RULE
    return Decision.UNKNOWN
```

### 3.2 모델팀 적용용 연결 코드 예시 (플레이스홀더 치환 후 사용)

아래 예시는 **임의의 필드값을 결정하지 않은 템플릿**이다. 통합 계약이 확정되면 `<...>` 상수를 실제 합의값으로 채워 `core/explanation/decision.py`에 반영한다.

```python
# core/explanation/decision.py — 모델팀 계약 확정 후 <...> 값을 실제 계약으로 치환
from enum import StrEnum

from core.engine.catalog import list_models

from .tools.measure import REVISION, VENDOR_ENGINE

STATIC_PATTERN = "정적 공간 패턴"

# [계약 확정 필요] 신규 배포 모델 식별 조건 (예시 플레이스홀더 — 임의 값 사용 금지)
LEARNED_STATIC_PATTERN_SOURCE = "<CONFIRMED_DETECTOR_SOURCE>"          # 예: 확정된 segment.source 값
LEARNED_STATIC_PATTERN_MODELS = frozenset({"<CONFIRMED_MODEL_NAME>"})  # 예: 확정된 segment.model.name 집합
LEARNED_STATIC_PATTERN_VERSIONS = frozenset()                          # 선택: 특정 버전만 허용할 경우 지정


class Decision(StrEnum):
    RULE = "rule"
    LEARNED = "learned"
    UNKNOWN = "unknown"


def _is_approved_learned_static_pattern(segment) -> bool:
    """팀이 확정한 신규 정적 공간 패턴 딥러닝 모델 계약만 LEARNED로 인정한다."""
    if segment.hazard_type != STATIC_PATTERN:
        return False
    if segment.source != LEARNED_STATIC_PATTERN_SOURCE:
        return False
    if segment.model.name not in LEARNED_STATIC_PATTERN_MODELS:
        return False
    if LEARNED_STATIC_PATTERN_VERSIONS and segment.model.version not in LEARNED_STATIC_PATTERN_VERSIONS:
        return False
    return True


def origin(segment) -> Decision:
    if _is_approved_learned_static_pattern(segment):
        return Decision.LEARNED
    if segment.source == "vendor":
        if any(segment.model.name == model.engine and segment.hazard_type in model.hazard_types
               for model in list_models()):
            return Decision.RULE
        if segment.model.name == VENDOR_ENGINE and segment.model.version == REVISION:
            return Decision.RULE
    return Decision.UNKNOWN
```

- **안전 규칙:**
  1. `segment.hazard_type == "정적 공간 패턴"`만으로 `Decision.LEARNED`를 반환하지 않는다(과거 `lumi-1.0`/`lumi-1.1` 규칙 기반 정적 패턴과 혼동 방지).
  2. 구형 `resnet18_trunc6` 등 비활성 실험 모델 이름은 `LEARNED_STATIC_PATTERN_MODELS`에 넣지 않는다.
  3. 판정 출처가 불명확하면 `Decision.UNKNOWN`으로 유지한다(검출 사실과 일반 연구만 반환, 규칙 기준 추측 금지).

---

## 4. 수정·검토 대상 파일, 함수명, 코드 위치 및 호출 흐름

| 파일 | 핵심 함수 / 위치 | 현재 동작 | 모델 통합 시 확인·수정 사항 |
|---|---|---|---|
| `core/explanation/decision.py` | `origin(segment)` (`16–24행`) | 활성 규칙 엔진만 `RULE`, 그 외 `UNKNOWN` | **필수 수정:** 확정된 신규 모델 계약을 `Decision.LEARNED`로 분기 |
| `core/explanation/contracts.py` | `DetectedSegment.validate_segment()` (`89–101행`), `SegmentEvidence.pattern_observation` (`180행`) | `source`별 점수 검증, 내부 관찰 필드(`exclude=True`) 보관 | `DetectorSource` 값 유지 여부 확인(새 외부 필드 추가 금지) |
| `core/explanation/orchestrator.py` | `PipelineOrchestrator._evidence_step()` (`608–617행`), `model_version()` (`293–299행`), `internal_segment_record()` (`632–637행`) | `STATIC_PATTERN` + `observe_pattern` 지원 시 `observe_pattern_scene()` 호출 | **검토 필요:** 규칙 기반 `STATIC_PATTERN`의 기존 `analyze_scene()` 유지 여부 결정. 양성 프레임 시각 제공 시 `keyframes` 단계 연동 검토(선택). |
| `core/explanation/tools/measure.py` | `measure_pattern()`, `engine_measurement()` (`77–93행`), `same_engine()` (`60–70행`) | `frame_measurements` 없으면 A1 CPU 워커(`vendor-vdcorefs@8f70d413b7ce`)로 독립 측정 | 신규 모델 구간에 `frame_measurements`를 넣지 않아야 A1 독립 측정 경로가 정상 작동함 |
| `core/explanation/subtitles.py` | `usable_measurement()` (`125–131행`), `reason_line()` (`154–166행`), `generate_subtitle()` (`235–252행`) | `LEARNED`에서 면적 사유 제외(`정적 공간 패턴 유형이 검출되어 건너뛰었어요.`), `scene.text`를 `scene_line_max_chars`(80자)로 직접 검사 | **검토 필요:** 실영상 VLM 관찰문이 80자를 초과하면 `SubtitleError`로 잡혀 `low_info=True`로 강등될 수 있음 |
| `core/explanation/qa.py` | `answer_pipeline_question()` (`421행`), `segment_answer()` (`345행`), `chat_backend()` (`266행`), `origin` 분기 (`80·85·88·304·339·361·467·536행`) | 내부 저장 관찰 복원 + A1 독립 측정 + 특징 Graph RAG/PDF RAG + 출처별 응답 조립 | 공유 파일 — 수정 불필요가 원칙이며, 실제 모델 레코드로 혼합 영상·재시작·캐시(R04) 검증 |
| `core/explanation/hazard_subtitles/chat.py`, `grounding.py`, `pattern_evidence.py` | 질문 의도 분류, 특징→위험이유→카드→구절 조립, 직접 인용, 장애 대체 | Neo4j + `evidence.sqlite3` 기반 근거 조립 | 공유 파일 — 수정 불필요, 통합 회귀 확인 |

### 호출 흐름 요약
1. **분석·저장:** `PipelineOrchestrator` → `select_keyframes` → `measure_pattern` (A1 CPU 워커 독립 측정) → `observe_pattern_scene` (VLM 구조화 관찰 `text`, `low_info`, `confirmed_feature_ids`) → `stored_scene_evidence` → `generate_subtitle` → `PipelineStore.complete` (`segments.record` JSON 내부 저장, 공개 직렬화 제외).
2. **질의응답:** `qa.answer_pipeline_question` → `internal_segment_record` → `decision.origin(segment)` → `restore_pattern_observation` + A1 측정 확인 → `collect_pattern_evidence` → `Neo4jKnowledgeGraph.feature_evidence` → `pdf_rag.retrieve_feature_passages` / `retrieve` → `grounding` 검증·조립 → `OpenAIChatGenerator` 인용 순서 선택 → 기존 응답 스키마 반환.

---

## 5. 신규 모델 판정 이후 설명 계층 아키텍처

```mermaid
flowchart TD
    A["신규 정적 공간 패턴 모델 (통합 담당)"] --> B["DetectedSegment (기존 외부 계약)"]
    B --> C{"decision.origin(segment)"}
    C -->|Decision.RULE| D["기존 규칙 기준 + 동일 버전 측정 비교 (7종 + 과거 정적 패턴)"]
    C -->|Decision.UNKNOWN| U["검출 사실 + 일반 연구만 (기준·원인 추측 금지)"]
    C -->|Decision.LEARNED| E["실제 판정 기록 유지 (내부 원인 불가 명시)"]

    E --> F["독립 측정: measure_pattern (A1 CPU 워커, vendor-vdcorefs)"]
    E --> G["VLM 장면 관찰: observe_pattern_scene (text, low_info, confirmed_feature_ids)"]
    F --> H["확인된 시각적 특징 식별 (정량: pattern_area, spatial_frequency / 정성: 4종 허용 ID)"]
    G --> H

    H --> I["실 AuraDB (Neo4j 단일 런타임): VisualFeature -> RiskReason -> Claim -> Passage -> Document"]
    D --> I
    I --> J["운영 PDF RAG (evidence.sqlite3, 45청크): 허용 카드·구절 범위 내 본문 검색"]
    J --> K["grounding.py + qa.py: 역할(support/reference/caveat)·조건·한계 검증 및 답변 조립"]
    G --> L["subtitles.py: SkipSubtitle (독립 측정 면적을 검출 사유로 사용 금지)"]
    K --> M["기존 챗봇 응답 (sources, evidence_paths, unavailable 유지)"]
```

- **근거 상태별 자동 분기 (CASE A~D):** 측정 성공/실패 × VLM 관찰 확인/미확인 조합에 따라 답변과 출처가 자동 조정된다. 측정 실패나 `pairs == 0`을 `0%`/`0 cpd`/안전으로 치환하지 않는다.
- **내부 관찰 저장:** `confirmed_feature_ids`는 `PipelineStore`의 기존 `segments.record` JSON에 내부 필드로만 저장(`exclude=True`)되어 서버 재시작 후에도 추가 VLM 호출 없이 복원된다.

---

## 6. 운영 환경 설정 (Neo4j, PDF 색인, 가상환경 및 워커)

### 6.1 Neo4j 접속 설정 (런타임 단일 지식 원천)
- 루트 `.env`에서만 접속 정보를 읽는다(값 커밋·로그 출력 금지):
  - `NEO4J_URI`, `NEO4J_USERNAME`(또는 `NEO4J_USER`), `NEO4J_PASSWORD`, `NEO4J_DATABASE`
- 런타임 `LUMI_KG_BACKEND=json`은 지원 중단되어 오류를 발생시킨다. 운영 설정에서 제거한다.
- 현재 AuraDB 상태: **338노드 · 583관계 · 18제약**, `source_digest` `45c158688256616548769b63475052b184740a8851eb6ec47c931d17e6c37d60`, 최종 `state_hash` `aab656018a52f5fe744470a888d682038a6f045045095c29fb082428a9d19b66`.
- 읽기 전용 정합성 확인 명령:
  ```powershell
  & 'C:/Users/lg/lumi-venv/Scripts/python.exe' -B scripts/knowledge/kg_sync.py --p1 --check
  ```
- **주의:** 기존 `scripts/knowledge/kg_sync.py`의 쓰기 경로(삭제 포함)는 사용하지 않는다. 이관 점검은 `scripts/knowledge/p1_migrate.py --inspect-db`를 사용한다.

### 6.2 운영 PDF 색인 (`evidence.sqlite3`) 구축·적용
- **실제 서비스 경로:** `<PROJECT_ROOT>/data/hazard_subtitles/pdf_rag/evidence.sqlite3` (환경 변수 `LUMI_PDF_RAG_DIR`로 재정의 가능).
- **현재 적용 완료본:** `C:/Users/lg/project_LUMI_C/data/hazard_subtitles/pdf_rag/evidence.sqlite3` — **45청크 · 8문서**, SHA-256 `eb7bf567ee1f6596050c79694923640a5b319714e852b8268771f3d3e051bcc9` (`PDF-W79-14-1` 포함, 일반 검색 `rules: []` 유지).
- **재구축 방법 (승인 PDF 원본 확보 시 별도 격리 폴더에서 실행 후 대조·원자적 교체):**
  ```powershell
  & 'C:/Users/lg/lumi-venv/Scripts/python.exe' -B -m knowledge.rag.index_pdfs --out <격리_출력_폴더>
  # 또는 저장소 스크립트: scripts\knowledge\index-pdfs.cmd
  ```
- 교체 전 기존 `evidence.sqlite3` 백업 및 8개 문서·45청크·`PDF-W79-14-1` `rules: []`·ITU 구절 범위 대조가 필수다.

### 6.3 기존 가상환경 및 패턴 측정 워커 실행 조건
- **기존 3개 가상환경을 통합하지 않고 그대로 유지한다:**
  1. 루트 서비스·설명·지식계층: `C:/Users/lg/lumi-venv/Scripts/python.exe` (Python 3.13, `neo4j 6.4.1`)
  2. 패턴 측정 CPU 워커(`core.explanation.tools.pattern_worker`): 기존 `lumi-engine-venv` (`run_detector_worker` 호출, 측정 출처 `vendor-vdcorefs@8f70d413b7ce`, 타임아웃 `600s`)
  3. 웹플레이어 백엔드: `apps/web_player/.venv/Scripts/python.exe` (또는 제출본의 웹 `.venv`)
- **미디어·API 설정:** `ffmpeg` `PATH` 필요, 루트 `.env`에 `OPENAI_API_KEY`(기본 모델 `config/pipeline.yaml` `gpt-4.1-mini`, 선택 `LUMI_OPENAI_MODEL`, `LUMI_HAZARD_CHAT_DAILY_REQUESTS`).

---

## 7. 모델 통합 이후 실행할 테스트 명령어 및 성공 조건

### 7.1 지식계층·설명·출처 오프라인 회귀 테스트
```powershell
& 'C:/Users/lg/lumi-venv/Scripts/python.exe' -B -m pytest -q -p no:cacheprovider --basetemp <임시경로> `
  -m "not neo4j and not pdf and not engine and not gpu and not openai" `
  tests/knowledge/test_p1_grounding.py `
  tests/knowledge/test_p1_migration.py `
  tests/knowledge/test_v25_reconcile.py `
  tests/knowledge/test_p2_pattern_evidence.py `
  tests/knowledge/test_p21_pdf_observation.py `
  tests/explanation/test_pattern_observation_store.py `
  tests/explanation/test_p3_answers.py `
  tests/explanation/test_pipeline_subtitles.py `
  tests/explanation/test_pipeline_orchestrator.py `
  tests/explanation/test_pipeline_chat.py `
  tests/mcp/test_public_mcp.py
```

### 7.2 통합 후 필수 추가 검증 항목 (R04, QA-01·02 및 실엔진)

| 검증 항목 | 확인 내용 및 성공 조건 |
|---|---|
| **`decision.origin` 어댑터 단위 테스트** | 신규 RegNetY `DetectedSegment` → `Decision.LEARNED`, 기존 `lumi-1.0`/`lumi-1.1`/A1 정적 패턴 → `Decision.RULE`, 구형 `resnet18_trunc6` 및 미지 모델 → `Decision.UNKNOWN`. |
| **R04 (실제 V3 통합·캐시·혼합 영상)** | 신규 모델이 생성한 구간이 SQLite 저장·서버 재시작 후에도 `pattern_observation`·A1 독립 측정과 일치해 복원될 것. 동일 영상에 규칙 7종 + 신규 정적 패턴이 섞였을 때 구간별 출처가 분리되고 공통 판정 기준을 조립하지 않을 것. 프롬프트/모델 버전 변경 시 이전 캐시를 오사용하지 않을 것. |
| **실제 A1 CPU 워커 측정 연동 (`@pytest.mark.engine`)** | `LUMI_TEST_P3_STRIPES=<합성줄무늬.mp4>`로 `tests/explanation/test_p3_answers.py::test_local_worker_measurement_after_restart` 통과(`area_pct`, `pairs`, `cpd` 실측 및 `vendor-vdcorefs@8f70d413b7ce` 기록). |
| **실 AuraDB + 운영 PDF 색인 대조** | `kg_sync.py --p1 --check` 종료 코드 0 + 지식 원본 5개 파일 런타임 차단 상태에서 8종 `kg_trace`, `feature_evidence`, `PDF-W79-14-1` 특징 경로 및 `rules: []` 일반 제외 통과. |
| **QA-01·02 (보정 영상 판정·회귀)** | **지식계층 작업에서 미수정 영역.** 통합 담당자가 보정/재검증 경로를 연결한 뒤 원본 대비 보정본 검출·재생·설명 회귀를 별도 검증해야 하며, 전달받지 않은 보정본 판정을 설명 계층이 추정하지 않는지 확인. |
| **웹 백엔드·JS 표시 회귀** | 웹 전용 `.venv`에서 `test_hazard_chat.py`, `test_engine_names_match_the_web_models` 및 Node `test_chat_reply.cjs`(8건) 통과. |

---

## 8. 확정된 인터페이스 vs 모델팀이 추가로 확정해야 할 계약

| 구분 | 항목 | 세부 내용 |
|---|---|---|
| **확정 완료 (지식계층 고정)** | 외부 계약·저장 스키마 | `DetectedSegment`, `SegmentRecord`, `PipelineResult`, 공개 MCP 도구 이름·응답, SQLite DDL 유지 (`pattern_observation`은 내부 직렬화 전용) |
| **확정 완료 (지식계층 고정)** | 설명 출처 분기 (`Decision`) | `RULE` / `LEARNED` / `UNKNOWN` 3분기 및 CASE A~D·장애·혼합 영상 정책 |
| **확정 완료 (지식계층 고정)** | VLM 관찰·정성 특징 어휘 | `pattern-observation-ko-v1`, 허용 ID 4종(`repetition`, `pattern_spacing`, `luminance_contrast`, `pattern_orientation_shape`), 자유문 정규식 추론 금지 |
| **확정 완료 (지식계층 고정)** | Neo4j · PDF RAG 저장소 | 실 AuraDB P1(338/583, `aab65601…`) + 운영 `evidence.sqlite3`(45청크, `eb7bf567…`) |
| **모델팀 확정 필요 (B-2)** | 판정 출처 식별값 | 신규 RegNetY 구간의 정확한 `source`, `model.name`, `model.version` 값 |
| **모델팀 확정 필요 (B-2)** | 추론·구간화·체크포인트 | 최종 배포 체크포인트, 출력 클래스, 구간화·임계값 정책 (평가 자료의 `regnet_y_1_6gf_b2b3_candA`·`0.56`은 배포 계약으로 가정하지 않음) |
| **모델팀 확정 필요 (B-2)** | `orchestrator.py`·`subtitles.py` 정책 | 규칙 기반 `STATIC_PATTERN`의 `analyze_scene()` 유지 여부, 80자 초과 `LEARNED` 자막 처리 정책 |
| **모델팀 확정 필요 (선택)** | 양성 프레임 시각 전달 | 키프레임에 양성 프레임 1장 이상 포함을 원할 경우 원본 ms 시각 전달 필드 계약(미제공 시 기존 균등 선택 유지) |

---

## 9. 기존 7개 규칙 기반 위험 유형 및 보정·재생 경로 유지 조건

1. **7개 규칙 기반 위험 유형 무변경:** `휘도 플래시`, `교집합`, `빠른 장면 전환`, `적색 플래시`, `휘도 연장`, `적색 연장`, `동적 공간 패턴`은 모두 `source="vendor"` + 활성 엔진(`lumi-1.0`/`lumi-1.1`)의 `Decision.RULE` 경로를 그대로 사용한다.
2. **과거 규칙 기반 정적 패턴 보존:** `lumi-1.0`/`lumi-1.1`이 판정한 과거 `정적 공간 패턴` 기록도 `Decision.RULE`로 남아 해당 버전의 기준값·프레임 측정을 계속 비교한다.
3. **보정·재생 및 게이트 격리:**
   - `config/pipeline.yaml`의 `agent.enabled: false` 및 `uncertainty_gate.enabled: [VLM_LOW_INFO, NEAR_CRITERIA]`를 유지한다. `NEAR_CRITERIA`는 동일 버전 규칙 엔진 측정에만 적용되며 딥러닝 구간에 기존 수치 경계를 적용하지 않는다.
   - Neo4j·VLM·생성 API 장애가 발생해도 위험 판정·보정·재생 파이프라인은 중단되지 않으며, 챗봇은 확인된 판정·장면·측정 기록과 구분된 오류 안내만 반환한다(JSON fallback 없음).

---

## 10. 실제 API 검증 결과 및 미검증 사항

### 10.1 실제 API 검증 결과 (2026-12-15 완료)
- **환경:** OpenAI `gpt-4.1-mini` + 실 AuraDB + 적용된 운영 `evidence.sqlite3`(45청크) + 지식 JSON 5개 런타임 차단. 누적 **6회 / 7회 상한**(본 평가 5회, 자동 재시도 0회, 전부 HTTP 200 `completed`, 심각 오류 0건).
- **합성 영상 3건 결과 (전문: `outputs/LUMI_V3_live_api_eval_2026-12-15.json`):**
  1. **반복 무늬 명확 (세로 흑백 줄무늬, 모의 `LEARNED`):** VLM이 4종 정성 특징(`repetition`, `pattern_spacing`, `luminance_contrast`, `pattern_orientation_shape`)을 정확히 식별하고 A1 실측(`81.25%`, `1쌍`, `2.331 cpd`)과 연구 근거·한계(`W79-3/4/5/7/8/9/10/11`, `F05-1`, `F25-4/5`, `HAR-2`)를 연결(`mode: generated`).
  2. **반복 무늬 미확인 (단색 파랑, 모의 `LEARNED`):** VLM이 `confirmed_feature_ids: []`로 허위 특징을 생성하지 않았고, A1 측정 `pairs=0`을 `0%`/`0 cpd`로 오해하지 않으며 일반 연구(`W79-3`)로 안전하게 축소(`mode: retrieved`).
  3. **단색 점멸 (흑백 5Hz, 규칙 `lumi-1.1`):** VLM이 물체 환각 없이 단색 밝기 변화만 서술(QA-03), 챗봇이 `ITU-R BT.1702-3 PDF 5쪽(인쇄 3)`의 `PDF-ITU-1-1`·`PDF-ITU-3-1` 원문을 인용하고 적색 전용 `PDF-ITU-2-1`을 제외(`mode: generated`).

### 10.2 미검증 사항 (통합·운영 전환 시 확인 필요)
1. **신규 딥러닝 모델 실연동 (B-2 / R04):** 위 실 API 평가는 테스트용 모의 `Decision.LEARNED`를 사용했으며, 실제 RegNetY 추론 출력·구간화·보정 연결(QA-01·02)은 미검증이다.
2. **별도 테스트 DB 실제 복원 리허설:** 로컬 Docker 미가동으로 Aura 콘솔 스냅샷 및 로컬 JSON 백업(`712e4236…`)의 실제 복원 리허설은 미실행 상태다(백업 파일 무결성만 검증).
3. **실사용자 복합 영상 VLM·자막 품질:** 합성 영상 3건만 검증했으며, 배경·인물이 복잡한 실영상에서의 `scene.text` 길이(80자 초과 시 `low_info` 강등 가능성)와 `V02`(장면은 보이나 무늬만 불명확) 품질은 통합 후 실영상 샘플로 확인해야 한다.
4. **기타 미실행 항목:** 실제 웹 브라우저 E2E 시험, 기존 실패 1건(`test_local_model_all_topics_and_scene_evidence`), 구형 문서(`docs/specifications/13_knowledge_graph_neo4j.md` 등)의 JSON 기본 백엔드 설명 갱신, AuraDB 앱용 읽기 전용 계정 분리 검증.
