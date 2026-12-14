# LUMI V3 지식계층 인수인계 문서 (`HANDOFF_V3`)

- **작성일:** 2026-12-15
- **작업 브랜치 / 기준 커밋:** `feat/v3-knowledge-grounding` @ 기준 `85cdcf11837d95c064aabcb0216156cb721aa067` (로컬 커밋: P1~P3 `67e4109`, P4.0 문서 `635f2b6`, P4.1 `6355df3`, Cypher 수정 `4d05c75`, 단계 A·커밋 전 검증 `dccc7cc`)
- **작업 트리 경로:** `C:/Users/lg/.codex/worktrees/lumi-v3-knowledge/lumi-lab-hamsungdo`
- **Python 환경:** `C:/Users/lg/lumi-venv/Scripts/python.exe` (루트), 기존 `lumi-engine-venv` (CPU 워커), 기존 웹 전용 `.venv` (웹 백엔드)
- **최우선 구현 명세:** `LUMI_V3_Knowledge_Layer_Spec_rev1.md` (과거 초안 및 비활성 CNN 실험 코드를 대체)

---

## 1. 현재 상태 요약

| 단계 | 상태 | 핵심 내용 |
|---|---|---|
| P0~P3 구현 및 오프라인 검증 | **로컬 커밋 완료 (`67e4109`)** | Neo4j 단일화(P1), 독립 측정·VLM 구조화 관찰·특징 Graph RAG·내부 SQLite 저장(P2/P2.1), 출처별 답변/자막·문헌 인용·장애 격리(P3) |
| P4.0 최종 검토 및 인수인계 | **로컬 커밋 완료 (`635f2b6`)** | [P4.0 검토 보고서](file:///C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_P4_0_review.md), [P4.0 답변 부록](file:///C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_P4_0_answers.md), 본 문서 작성 완료 |
| P4.1 P1 이관 도구 및 실 AuraDB 직접 이관 | **완료 (`6355df3`·`4d05c75`·`dccc7cc`)** | Aura 콘솔 스냅샷·로컬 JSON 백업(`712e4236…`) 확보 후 단계 A(V2.5 337/583, `25be5580…`) 및 단계 B(P1 338/583, 18제약, `aab65601…`) 단일 트랜잭션 반영·2회차 쓰기 0건·`kg_sync --p1 --check` 일치·JSON 파일 차단 상태 실 AuraDB 조회 통과. 단, **별도 테스트 DB에서의 실제 복원 리허설은 미검증** |
| 운영 PDF 색인 교체 / 실 모델 연결 / 유료 API 검증 | **미실행 (배포 차단)** | B-2(신규 모델 계약), B-3(운영 PDF 색인), B-4(실 VLM/생성 API)는 별도 승인 대기 상태 |

- **오프라인 검증 결과 (P3 기준, P3 이후 코드 변경 없음):**
  - `pytest` **697건 통과 / 기존 실패 1건** (`tests/knowledge/test_pdf_rag.py::test_local_model_all_topics_and_scene_evidence`, 기존 교집합 주제 모호성 이슈로 V3 회귀 아님)
  - 웹 표시 JavaScript **8건 통과**
  - `git diff --check` 통과, `docs/LUMI_V3_P3.patch` 역방향 검사 통과(SHA-256 `230ed737…05cd`), TODO/충돌/비밀정보 유출 없음.
- **비활성 CNN 코드 제외 확인:** `config/pipeline.cnn.yaml`, 기존 `cnn_adapter.py`, `cnn_worker.py`, `models_8class.py`, Grad-CAM 및 `resnet18_trunc6` 계약은 신규 V3 경로에서 참조·전용하지 않았다. 기존 자막 테스트의 `resnet18_trunc6` 의존 입력도 활성 규칙 엔진 계약으로 정정했다.

---

## 2. 변경 파일 목록 및 공유 파일 경계

현재 작업 트리에는 **수정 28개(+1059/−193), 신규 코드 6개, 신규 테스트 5개, 문서 3개(`docs/LUMI_V3_P3_verification.md`, `docs/LUMI_V3_P3.patch`, `HANDOFF_V3.md`)**가 미커밋 상태로 보존되어 있다.

### 2.1 단계별 변경 파일

| 영역 | 수정 파일 (28개) | 신규 파일 (11개, 문서 제외) |
|---|---|---|
| **P1 지식그래프·RAG·동기화** | `knowledge/graph/graph.py`, `hazard_knowledge.py`, `neo4j_backend.py`, `research_graph.py`, `knowledge/rag/pdf_rag.py`, `scripts/knowledge/kg_sync.py` | `knowledge/graph/migration.py` |
| **P2/P2.1 관찰·측정·VLM·저장** | `core/explanation/contracts.py`, `orchestrator.py`, `store.py`, `tools/measure.py`, `tools/scene.py`, `vlm/base.py`, `vlm/openai_backend.py`, `vlm/gemini_backend.py`, `vlm/qwen_llama_backend.py`, `hazard_subtitles/rag.py`, `hazard_subtitles/video_chat.py` | `knowledge/graph/features.py`, `core/explanation/tools/pattern_observation.py`, `core/explanation/hazard_subtitles/pattern_evidence.py` |
| **P3 답변·출처·자막** | `core/explanation/qa.py`, `subtitles.py`, `hazard_subtitles/chat.py` | `core/explanation/decision.py`, `core/explanation/hazard_subtitles/grounding.py` |
| **테스트** | `tests/conftest.py`, `tests/explanation/test_pipeline_orchestrator.py`, `test_pipeline_subtitles.py`, `tests/knowledge/test_hazard_knowledge.py`, `test_kg_neo4j.py`, `test_kg_queries.py`, `test_pdf_rag.py`, `test_rag_flow.py` | `tests/knowledge/test_p1_grounding.py`, `test_p2_pattern_evidence.py`, `test_p21_pdf_observation.py`, `tests/explanation/test_pattern_observation_store.py`, `test_p3_answers.py` |

### 2.2 통합 시 조율이 필요한 공유 파일
- `core/explanation/contracts.py`: `SegmentEvidence.pattern_observation` 추가(`exclude=True`, 외부 직렬화 제외).
- `core/explanation/store.py`: SQLite `segments.record` 저장·갱신 시에만 내부 `pattern_observation` 직렬화(DDL 불변).
- `core/explanation/orchestrator.py`: 정적 패턴 장면 분석의 구조화 관찰 호출, 작업 키에 `observation=pattern-observation-ko-v1` 반영, `internal_segment_record()` 추가.
- `core/explanation/qa.py`, `core/explanation/hazard_subtitles/chat.py`, `core/explanation/subtitles.py`: 판정 출처(`decision.origin`) 분기, 특징·문헌 근거 조립, 독립 측정의 자막 사유 제외.
- **미변경 경계:** 공개 MCP 스키마/도구, 웹플레이어, `core/engine/` 탐지·보정 구현, 게이트 정책, 보강 에이전트, `config/pipeline.yaml`.

---

## 3. JSON 런타임 의존성 전환 요약

| 기존 경로 / 자산 | V3 전환 상태 | 런타임 파일 접근 | 비고 |
|---|---|---|---|
| `knowledge/graph/graph.py` (`load_knowledge_graph`) | Neo4j 기본·단일 백엔드, `LUMI_KG_BACKEND=json` 오류 처리 | **제거** | `MemoryGraph`는 DB 조회 투영 및 오프라인 테스트 전용 |
| `knowledge/graph/hazard_knowledge.py` (`load_graph`, `explain_types`) | Neo4j 조회 기반 정의·출처 반환 | **제거** | 기존 반환 구조 유지 |
| `knowledge/graph/research_graph.py` (`load_research_graph`) | Neo4j 기반 규칙·카드·문서·구절 조회 | **제거** | `walk_rules`, `answer_sources`, `passage_paths` 호환 유지 |
| `knowledge/rag/pdf_rag.py` (`retrieve`) | Neo4j 승인 카드·구절 메타 + 기존 SQLite 본문/임베딩 | **지식 JSON 제거** | `evidence.sqlite3` 유지, ITU 사전 필터 및 허용 구절 제한 추가 |
| `knowledge/sources/{kg_snapshot.json,kg_mapping.yaml,hazard_knowledge.json,hazard_research.json,pdf_evidence.json}` | **오프라인 원본 보존** (물리 삭제 안 함) | **차단 검증 완료** | 오프라인 빌드(`kg_build.py`), 시드(`p1_seed`), 정합성 검증 전용 |
| `hazard_display.json` 및 파이프라인 SQLite/설정 | **유지** | 허용 | UI 표시 계약 및 서비스 기록 자산(제거 비대상) |

---

## 4. 특징 매핑·질의 및 검증 경계

- **정성 관찰 특징 어휘 (`knowledge/graph/features.py`):** `repetition`, `pattern_spacing`, `luminance_contrast`, `pattern_orientation_shape` (정량 `pattern_area`, `spatial_frequency`, `exposure_duration`은 측정/시간 근거에서만 연결).
- **프롬프트 버전:** 활성 장면 `gated-scene-ko-v2`, 구조화 관찰 `pattern-observation-ko-v1`, 자막 `gated-subtitle-ko-v2`.
- **실행 구분:**
  - **실제 실행:** 로컬 SQLite 저장·재시작 복원, 합성 줄무늬 영상 CPU 워커 실측(94.27%, 1쌍, 1.332 cpd), 승인 원본 8종 기반 45청크 격리 PDF 색인 검색, MCP 도구·웹 응답 함수·JS 표시 검사.
  - **모의 실행:** 신규 딥러닝 판정 출처(`Decision.LEARNED` 주입), VLM 관찰·생성 응답 및 장애 주입, 메모리 그래프·모의 Neo4j 드라이버.
  - **주의(문서 라벨):** 명세 §8.3의 `CASE C/D`와 P3·P4.0 보고서의 `CASE C/D` 라벨이 서로 반대이나 네 조합 모두 검증되었다.

---

## 5. 배포 차단 결함 및 통합 담당자 확인 사항

### 5.1 배포 차단 결함 현황 (B-1 반영 완료 / 3건 잔여)
1. **B-1 실 Neo4j(AuraDB) P1 이관 — 반영 및 읽기 검증 완료 (복원 리허설 제한 명시):** Aura 콘솔 스냅샷 및 로컬 JSON 백업(`auradb_backup_2026-12-15.json`, SHA-256 `712e4236…`) 확보 후 단계 A(`v25_reconcile.py`: 337노드·583관계, `25be5580…`) 및 단계 B(`p1_migrate.py`: 338노드·583관계·18제약, `aab65601…`)를 삭제 0건·단일 트랜잭션으로 적용하고 2회차 쓰기 0건·`kg_sync --p1 --check` 0건 차이·지식 JSON/YAML 런타임 차단 상태 실 AuraDB 조회를 통과했다. 단, **별도 테스트 DB에서의 실제 복원 리허설은 미검증** 제한이 남아 있다.
2. **B-2 신규 딥러닝 판정 출처 계약 미확정:** `core/explanation/decision.py`의 `origin()`은 현재 활성 V2.5 규칙 엔진만 `RULE`로 인식하고 나머지는 `UNKNOWN`으로 처리한다. `LEARNED` 운영 분기 어댑터 연결이 필요하다.
3. **B-3 운영 PDF 색인 미교체:** 운영 `data/hazard_subtitles/pdf_rag/evidence.sqlite3` (`a551d33a…`)에 `PDF-W79-14-1`이 누락되어 있다. 격리 재구축본(`eb7bf567…`) 검증 후 교체가 필요하다.
4. **B-4 실제 유료 VLM/생성 API 미검증:** `OBSERVATION_SCHEMA` strict JSON 수용 및 무패턴 환각 억제(V04)가 실 API에서 미검증 상태다.

### 5.2 비차단 개선 관찰 사항
- `orchestrator.py:611-616`에서 `origin(segment)` 구분 없이 `STATIC_PATTERN` 전체가 `observe_pattern_scene()`을 타므로, B-2 계약 확정 시 규칙 기반 정적 패턴의 기존 `analyze_scene()` 유지 여부를 결정한다.
- `subtitles.py:241-248`에서 `LEARNED` 자막은 `scene.text`를 길이 검사 후 초과 시 `low_info=True`로 강등할 수 있어 실 VLM 길이 확인 후 개선을 검토한다.
- K06 부정문-ID 모순 자동 필터링, Q05·Q06 전용 테스트, 기존 실패 테스트 1건(`test_local_model_all_topics_and_scene_evidence`), 웹 브라우저 E2E 및 운영 전환 시 기존 명세(`13_knowledge_graph_neo4j.md` 등) 갱신.

### 5.3 통합 담당자 확인 필요 항목 (명세 §11)
- 신규 RegNetY 판정 구간을 과거 규칙 기반 정적 패턴과 구분하는 실제 필드/값 계약 (`decision.py` 어댑터 입력).
- 원본 `media_id`, `segment_id`, `[start_ms, end_ms)` 시간축 전달 및 기존 A1 패턴 측정 워커 환경 유지 여부.
- 선택: 실제 양성 프레임 시각 제공 여부(미제공 시 기존 키프레임 선택 유지).
- 운영 Neo4j AuraDB 인스턴스·읽기 전용 계정·스냅샷 복원 절차 및 `NEO4J_URI`, `NEO4J_USERNAME`(또는 `NEO4J_USER`), `NEO4J_PASSWORD`, `NEO4J_DATABASE` 배포 설정(비밀 정보 커밋·로그 금지).

---

## 6. 안전한 로컬 커밋 제안 및 후속 실행 순서

### 6.1 로컬 커밋 대상 / 제외 대상
- **포함 권장:** 수정 28개 파일 + 신규 코드 6개 + 신규 테스트 5개 + `HANDOFF_V3.md` (검증 기록 보존 시 `docs/LUMI_V3_P3_verification.md` 선택 포함). 공유 파일 변경이 단계 간 중첩되므로 **코드·테스트 단일 체크포인트 커밋 + 문서 커밋**으로 나누는 것이 가장 안전하다.
- **제외 권장:** `docs/LUMI_V3_P3.patch` (Git 이력 중복 임시 파일, 외부 `outputs/` 보관), `.env`, `data/*`, 외부 `Documents/Codex/...` 산출물.

### 6.2 후속 필수 실행 순서 (단계별 승인 필요)
1. ~~로컬 체크포인트 커밋~~ (**완료:** `67e4109`, `635f2b6`, `6355df3`, `4d05c75`, `dccc7cc` — 원격 `push` 보류).
2. ~~Neo4j P1 이관 (B-1)~~ (**AuraDB 직접 반영·검증 완료:** `aab65601…`, 338노드·583관계·18제약 / 단, 별도 테스트 DB 복원 리허설 미실행).
3. **운영 PDF 색인 교체 (B-3):** 운영 색인(`a551d33a…`) 백업 → 격리 색인(`eb7bf567…`, 45청크·`PDF-W79-14-1`·`rules: []`·ITU 범위) 대조 후 교체 및 문헌 테스트 검증.
4. **신규 모델 출처 계약 연결 (B-2):** `decision.py` 어댑터 구현, `orchestrator.py`·`subtitles.py` 연동 점검 및 R04 재검증.
5. **최소 유료 API 검증 (B-4):** 사전 비용 상한 승인 후 합성 영상 3건(점멸·반복 패턴·무패턴) 대상 **총 7회 이내**(VLM 관찰 3 + 규칙 자막 1 + 문헌/인용 생성 ≤3, 재시도 별도 승인).
6. **앱 운영 전환 및 문서 정리:** 구형 `LUMI_KG_BACKEND=json` 제거, 기존 명세 문서(`13_knowledge_graph_neo4j.md` 등) 갱신, 필요 시 읽기 전용 Aura 계정 분리 확인. 이상 시 기존 앱 릴리스 및 Aura 스냅샷/로컬 백업(`712e4236…`)으로 복구.
