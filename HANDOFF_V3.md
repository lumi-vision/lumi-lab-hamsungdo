# LUMI V3 지식계층 최종 인수인계 문서 (`HANDOFF_V3`)

- **작성일:** 2026-12-15
- **작업 브랜치 / 기준 커밋:** `feat/v3-knowledge-grounding` @ 기준 `85cdcf11837d95c064aabcb0216156cb721aa067`
- **로컬 커밋 이력 (원격 `push` 보류):**
  - `67e4109` — P1~P3 지식계층 코드·테스트 체크포인트 (39개 파일)
  - `635f2b6` — P4.0 `HANDOFF_V3.md` 및 P3 검증 보고서
  - `6355df3` — P4.1 P1 전용 Neo4j 안전 이관 도구 및 오프라인 테스트
  - `4d05c75` — `p1_migrate.py` `PATCH_NODE_PROPS` Cypher 중괄호 수정
  - `dccc7cc` — 단계 A 제한적 V2.5 기준선 반영 스크립트(`v25_reconcile.py`) 및 커밋 전 트랜잭션 검증
  - `579991b` — 실 AuraDB 단계 A·B 완료 반영 (본 문서 최종 갱신 직전)
- **작업 트리 경로:** `C:/Users/lg/.codex/worktrees/lumi-v3-knowledge/lumi-lab-hamsungdo`
- **최우선 구현 명세:** `LUMI_V3_Knowledge_Layer_Spec_rev1.md` (과거 초안 및 비활성 CNN 실험 코드를 대체)

---

## 1. 최종 완료 상태 요약 (지식계층 담당 범위 마감)

| 항목 | 상태 | 검증 요약 |
|---|---|---|
| **P0~P3 구현·오프라인 검증** | **완료 (`67e4109`)** | Neo4j 단일화(P1), 독립 측정·VLM 구조화 관찰·특징 Graph RAG·내부 SQLite 저장(P2/P2.1), 출처별 답변/자막·문헌 인용·장애 격리(P3). pytest 697통과·기존 실패 1, JS 8통과. |
| **B-1 실 AuraDB 이관 및 조회** | **완료 (`dccc7cc`)** | Aura 콘솔 스냅샷·로컬 JSON 백업(`712e4236…`) 확보 후 단계 A(V2.5 337/583, `25be5580…`) → 단계 B(P1 338/583·18제약, `aab65601…`) 삭제 0건·단일 트랜잭션 반영. 2회차 쓰기 0건, `kg_sync --p1 --check` 0건 차이, 지식 JSON/YAML 5개 파일 런타임 차단 상태에서 실 AuraDB 전체 조회 일치. |
| **B-3 운영 PDF 색인 교체** | **완료** | 기존 운영 색인(`a551d33a…`, 44청크) 백업 후 P2.1 45청크 색인(`eb7bf567…`)을 실 서비스 경로(`C:/Users/lg/project_LUMI_C/data/hazard_subtitles/pdf_rag/evidence.sqlite3`)에 원자적 적용. `PDF-W79-14-1` 특징 경로 조회 및 일반 규칙 `rules: []` 제외, ITU 1·3 허용/2 제외 확인. |
| **B-4 실 VLM·챗봇 API 품질 검증** | **완료** | 활성 `gpt-4.1-mini` + 실 AuraDB + 적용 운영 PDF 색인으로 합성 영상 3건 검증(누적 6/7회, 자동 재시도 0회, 심각 오류 0건, 지식 JSON 런타임 접근 0회). 결과 저장: `LUMI_V3_live_api_eval_2026-12-15.json`. |
| **B-2 신규 딥러닝 모델 통합** | **통합 담당 인계** | 신규 모델 판정 출처 계약 미확정으로 미연결(테스트용 모의 `Decision.LEARNED`로만 검증; 실제 모델 연동 아님). |

> **명시적 제한 사항:** 로컬 Docker 미가동으로 **별도 테스트 DB에서의 실제 스냅샷·백업 복원 리허설은 미실행** 상태다(백업 파일 생성 및 SHA-256/`state_hash` 구조 무결성만 검증).

---

## 2. 실행 환경 및 필수 설정

- **Python / 도구 환경:**
  - 루트 서비스·테스트: `C:/Users/lg/lumi-venv/Scripts/python.exe` (Python 3.13, `neo4j 6.4.1`)
  - 패턴 측정 CPU 워커: 기존 `lumi-engine-venv` (`vendor-vdcorefs@8f70d413b7ce`)
  - 웹 백엔드: 기존 웹 전용 `.venv`
  - 미디어 추출: `ffmpeg` (`PATH` 등록 확인)
- **실제 서비스 PDF 색인 경로:**
  - 기본 경로: `<PROJECT_ROOT>/data/hazard_subtitles/pdf_rag/evidence.sqlite3` (`pdf_rag.index_directory(service_directory)` 기준; `LUMI_PDF_RAG_DIR`로 재정의 가능)
  - 현재 교체 완료 경로: `C:/Users/lg/project_LUMI_C/data/hazard_subtitles/pdf_rag/evidence.sqlite3` (SHA-256 `eb7bf567ee1f6596050c79694923640a5b319714e852b8268771f3d3e051bcc9`, 45청크·8문서)
- **필수 `.env` 키 (값은 커밋·출력 금지, 루트 `.env`에서만 로드):**
  - Neo4j: `NEO4J_URI`, `NEO4J_USERNAME`(또는 `NEO4J_USER`), `NEO4J_PASSWORD`, `NEO4J_DATABASE`
  - OpenAI: `OPENAI_API_KEY`, 선택 `LUMI_OPENAI_MODEL`(미설정 시 `config/pipeline.yaml` 기본 `gpt-4.1-mini`), 선택 `LUMI_HAZARD_CHAT_DAILY_REQUESTS`(기본 30)
  - 구형 설정 정리: 운영 전환 시 `LUMI_KG_BACKEND=json`이 남아 있으면 오류가 발생하므로 제거한다.
- **Git 외부 백업 위치 (`C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/backups/`):**
  - AuraDB 이관 전 전체 JSON: `auradb_backup_2026-12-15.json` (SHA-256 `712e42366299cddb63e81bc22a19edca4f396111896568f0658264982441ef22`) + Aura 콘솔 스냅샷
  - PDF 색인 교체 전 백업: `evidence_backup_2026-12-15.sqlite3` (SHA-256 `a551d33ac1647b838bcaac4b33f7ca9a142088adcad98431de80534dcb0b5538`)

---

## 3. JSON 런타임 의존성 전환 및 비활성 CNN 제외 확인

- **런타임 JSON 제거 완료:** `knowledge/graph/{graph,hazard_knowledge,research_graph}.py` 및 `knowledge/rag/pdf_rag.py`는 Neo4j + SQLite(`evidence.sqlite3`)만 사용한다. 지식 원본 5개 파일(`kg_snapshot.json`, `kg_mapping.yaml`, `hazard_knowledge.json`, `hazard_research.json`, `pdf_evidence.json`)은 오프라인 빌드·검증용으로 보존하되 런타임 접근이 차단됨을 실 AuraDB 조회에서 확인했다. `hazard_display.json`과 파이프라인 SQLite는 유지한다.
- **비활성 CNN 코드 제외 확인:** `config/pipeline.cnn.yaml`, 기존 `cnn_adapter.py`, `cnn_worker.py`, `models_8class.py`, Grad-CAM, `resnet18_trunc6` 계약은 신규 V3 경로에서 참조·전용하지 않았다.

---

## 4. 신규 모델 연결 시 통합 담당자 수정 파일 및 계약 (B-2)

### 4.1 통합 담당자가 확정할 계약 (명세 §11)
1. **판정 출처 식별 계약:** 신규 딥러닝 모델(예: RegNetY)이 검출한 `정적 공간 패턴` 구간을 과거 규칙 기반 정적 패턴과 정확히 구분할 `DetectedSegment` 필드·값(`source`, `model.name`, `model.version` 등). 유형명만으로 추론 금지.
2. **원본 시간축·식별자 전달:** 원본 `media_id`, `segment_id`, `[start_ms, end_ms)`(ms 단위) 및 기존 A1 패턴 측정 워커(`lumi-engine-venv`) 유지 여부.
3. **선택 사항:** 실제 양성 프레임 시각 제공 여부(미제공 시 기존 키프레임 선택 유지), 최종 배포 체크포인트·클래스·구간화 계약.

### 4.2 신규 모델 연결 시 수정·검토 대상 파일
| 파일 | 통합 시 수행할 작업 |
|---|---|
| `core/explanation/decision.py` | **필수 수정.** `origin(segment)`에 확정된 신규 모델 판정 출처 어댑터를 추가해 `Decision.LEARNED`를 반환하도록 연결(현재는 활성 V2.5 규칙 엔진만 `RULE`, 그 외는 모두 `UNKNOWN`). |
| `core/explanation/orchestrator.py` | **연동 검토 (611–616행).** 현재 `STATIC_PATTERN` 전체가 `observe_pattern_scene()`을 호출한다. 계약 확정 시 규칙 기반 정적 패턴의 기존 `analyze_scene()` 유지 여부를 결정하고, 선택적으로 양성 프레임 시각을 전달한다. |
| `core/explanation/subtitles.py` | **연동 검토 (241–248행).** `Decision.LEARNED`에서 `scene.text`를 바로 `scene_line`으로 검사하며 `scene_line_max_chars` 초과 시 `low_info=True`로 강등된다. 실제 영상 VLM 출력 길이에 맞춰 유지/축약 여부를 검토한다. |
| `core/explanation/qa.py`, `core/explanation/hazard_subtitles/chat.py` | **공유 답변 회귀 확인.** 실제 신규 모델 구간 저장·재시작 재조회, 혼합 출처 영상, 미측정·미관찰 사례 및 캐시 일치(R04) 검증. |
| `core/explanation/contracts.py`, `store.py` | 내부 관찰 저장 경계(`SegmentEvidence.pattern_observation`, `exclude=True`, SQLite DDL 불변) 유지 확인. |

---

## 5. 기존 QA-01·02 및 미해결·비차단 항목

- **QA-01·02 (보정 영상 판정·회귀):** 지식계층 범위에서 수정하지 않았다. 전달받지 않은 보정본 판정을 추측하지 않으며, 통합 담당자의 보정/재검증 연결 시 별도 확인이 필요하다.
- **기존 실패 테스트 1건 (V3 회귀 아님):** `tests/knowledge/test_pdf_rag.py::test_local_model_all_topics_and_scene_evidence` (기존 교집합 주제 모호성으로 `None` 반환; 후속 단언 미도달).
- **비차단 후속 개선 항목:**
  1. `orchestrator.py:611-616` 규칙 기반 정적 패턴의 VLM 관찰 분기 및 `subtitles.py:241-248` `LEARNED` 긴 장면 설명의 `low_info=True` 강등 완화 검토.
  2. K06 부정문-ID 모순 자동 기각 런타임 필터 보강 및 명세 §10 Q05·Q06 전용 자동 테스트 추가.
  3. 실제 웹 브라우저 E2E 시험, 웹 백엔드 FastAPI OpenTelemetry 폐기 예정 경고 1건 정리.
  4. 운영 앱 전환 시 구형 문서(`docs/specifications/13_knowledge_graph_neo4j.md` 등)의 JSON 기본 백엔드 설명 갱신(명세 §12 #6) 및 AuraDB 앱용 읽기 전용 계정 분리 확인.
  5. 가능 시점(Docker 또는 별도 Aura 인스턴스 확보 시) 백업·스냅샷 실제 복원 리허설 수행.

---

## 6. 관련 산출물 위치 (Git 외부 보관)
- P4.0 검토 보고서: `C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_P4_0_review.md`
- P4.0 답변 부록: `C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_P4_0_answers.md`
- 실 AuraDB 이관 계획: `C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_Aura_V25_to_P1_plan.md`
- 실 API 3건 평가 전문: `C:/Users/lg/Documents/Codex/2026-12-14/lumi-v3-knowledge-layer-spec-rev1/outputs/LUMI_V3_live_api_eval_2026-12-15.json`
