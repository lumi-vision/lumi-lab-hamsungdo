# 07. 이전 계획 · 구현 현황 · 검증

[← 메인 문서](../README.md) · [이전](06_evidence_knowledge.md) · [다음](08_confidence_gate_policy.md) · [체크리스트](09_confidence_gate_review_checklist.md) · [추후 과제](10_future_research.md) · [추후 확장](11_future_extensions.md)

## 1. 구현 현황

| 저장소 | 상태 |
|---|---|
| kim-gwanuk `웹플레이어/` (`d7b1e87`) | 웹 UI, 작업 큐, 업로드·인증, 루미 1.0/1.1 탐지·보정, 건너뛰기 버튼·자막, 위험 타임라인, 챗봇(옛 MCP 계약), 자막 MCP(STT), Colab 워커 |
| hamsungdo `feat/gated-pipeline` (`251e6f5`) | MCP 서버(26 Tool), 파이프라인 Phase 0~8(탐지 어댑터·근거·게이트·자막·오케스트레이터·캘리브레이션·보강 에이전트·구간 질의응답), PySide6 플레이어 |

## 2. 이전 단계 (kim-gwanuk 웹플레이어를 본체로)

각 단계가 끝날 때마다 기존 웹플레이어 기능(분석·보정·건너뛰기·타임라인·챗봇)의 회귀를 먼저 확인한다(W01).

| 단계 | 작업 | 저장소 | 완료 조건 |
|---|---|---|---|
| **M1** 8종 확장 + 규칙 엔진 일원화 | `HazardType`·`risk_types`를 8종으로, `detector_sources` 8종 모두 `vendor`(정적 공간 패턴 `cnn` → `vendor`), 지식그래프 노드 추가, CNN 트리거를 `enabled`에서 제거 | hamsungdo | 계약·지식그래프 테스트 통과, CNN 워커가 실행되지 않음 |
| **M2** 탐지 결과 입력 | `start_pipeline_analysis`에 `detections`(엔진 버전·구간·측정·기준) 추가, `vendor_adapter`가 입력 구간 사용, 측정은 `detections.measurements` 우선, 캐시 키에 포함, `LUMI_ALLOWED_DIRS`에 웹 `data/` | hamsungdo | 같은 입력으로 vendor 엔진이 다시 돌지 않음, V01 |
| **M2b** 측정 내보내기 | 웹 래퍼(`lumi11_masks.save_masks`, 1.0 경로)가 `frame_metrics_df`와 `PSEConfig` 기준값, 구간별 마스크 요약을 저장 | kim-gwanuk (엔진 변경 없음) | 1.0·1.1 모두 측정 파일 생성 |
| **M3** 웹 백엔드 MCP 어댑터 | 루미 1.1 원본 검사 직후 `start_pipeline_analysis` 호출, 상태 폴링, 결과 저장(`pipeline_job_id`), 초↔ms 변환, 취소 연동, MCP 실패 격리 | kim-gwanuk | W02, F02 |
| **M4** 건너뛴 뒤 자막 교체 | `DangerSegment`에 `reason`·`low_info`·`segment_id` 추가, `skip-scene`이 `get_segment_evidence`를 읽음, 즉석 설명 생성 제거, `LUMI_SCENE_PREPASS` 경로 제거 | kim-gwanuk | C05, W03 |
| **M5** 버전 표시·`NEAR_CRITERIA` | 엔진 버전 표시와 버전 분리(04 §2.3), `NEAR_CRITERIA` 트리거와 자막 표현(08 §1.1), `correction` 기록 | 양쪽 | V02~V05, G04 |
| **M6** 진행 단계 | 보정·장면 설명 진행률 따로 표시 | kim-gwanuk | W04 |
| **M7** LLM·VLM 교체 | OpenAI 생성기(`gpt-4.1-mini`) 추가·기본값, `vlm.backend: openai`, 개인정보 안내 문구 변경 | hamsungdo, kim-gwanuk | W05 |
| **M8** 챗봇 연결 | `hazard_chat`이 루트 MCP `ask_hazard_question`을 `pipeline_job_id`·`segment_id`로 호출(영상 전체 질문은 `pipeline_job_id`만), 구간 밖·파이프라인 없음이면 유형 설명 질문. 옛 `hazard_mcp` 경로 제거 | kim-gwanuk, hamsungdo | A01 |
| **M9** 이식 → **완료(12-11)** | `LocalSceneModel` → `qwen_llama`(`vlm/qwen_llama_backend.py`, 기본은 openai 그대로), `lecture_stt` → `tools/transcript.py`(faster-whisper, `evidence.transcript` 기본 false, `requirements-optional.txt`) | hamsungdo | 선택 백엔드 테스트(가짜 모델, `tests/pipeline/test_pipeline_m9.py`) |

M1·M2는 hamsungdo만 바꾸고 기존 PySide6 플레이어와 호환된다. M2b부터 웹플레이어 쪽이 바뀐다. 모든 단계는 루미 1.0과 1.1 두 버전으로 확인한다.

## 3. 남은 작업 (이전 이후)

| 순위 | 작업 | 관련 |
|---|---|---|
| R2 | 게이트·에이전트 공통 로그 | 08 §4 |
| R3 | `NEAR_CRITERIA`를 플래시·연장 유형으로 넓히기 (엔진 측정값 이름·기준 확인 후) | 08 §1.1 |
| R7 | 추적 지식그래프 + 코드 값 불일치 테스트 (루미 1.1 `vdcoreps` 설정 기준으로) | 06 §4.3 |
| — | CNN 모델 확장 | [11](11_future_extensions.md) |
| R0 | **[필수] 외부 공개:** E2E 공용 모듈·엔진 결과 캐시 공유·MCP 탐지 Tool·`/mcp/public` 분리·공개 응답 규칙 (단계 P1~P5) → **완료(12-11)**: P1 `9dd1d33`, P2 `f25e56b`, P3 `6fe1df5`, P4·P5 `f021a78`. MCP 보정본은 전용 폴더 `data/lumi-corrected/`, 공개 결과에 유형 표시 이름 `display` | [12](12_external_access.md) |
| K | **[필수] 지식그래프:** Notion → PDF 이전(K-1, 먼저), 스키마·버전별 파라미터·고정 질의·Neo4j(K-2~K-6) → **K-1~K-6 완료(12-11, K-6 `d9e0b49`)**. 남은 것: 유형별 위험 이유(기전) 근거 확정(백로그 18) 뒤 Neo4j 재동기화 | [13](13_knowledge_graph_neo4j.md) |
| R1 | [확장] 파이프라인 구간 처리의 재생 위치 우선순위 (웹플레이어에서는 건너뛰기·타임라인이 루미 1.1 결과로 먼저 동작하므로 긴 영상에서만 필요) | 04 §4 |
| R8 | [확장] VLM 다중 프레임 일관성 | 08 §2.1 |
| R9 | [확장] 자유 검색 Reranker | 06 §4.2 |
| R10 | [확장] 구조화 오류 코드, single-flight, 엔드포인트 분리 | 03 §2.2·§3, 01 §3.1 |
| R11 | [확장] LLM 도구 선택 에이전트 | 05 §3 |

## 4. 수용 테스트

### 4.1 웹플레이어·통합

| ID | 테스트 | 기대 결과 |
|---|---|---|
| W01 | 이전 단계마다 기존 기능 회귀 | 업로드, 루미 1.0/1.1 분석, 보정본·비교 재생, 건너뛰기 버튼, 타임라인, 취소가 이전과 같음 |
| W02 | MCP 서버를 끈 채 분석 | 보정본·건너뛰기·타임라인 정상, 자막은 위험 유형만, 작업은 실패하지 않음 |
| W03 | 건너뛰기 후 `skip-scene` | 저장된 `scene_line`·`reason_line` 반환, 파이프라인 미완료면 "준비 중" + 유형, 즉석 VLM 호출 없음 |
| W04 | 보정과 설명이 다른 속도로 진행 | 두 진행률이 따로 표시, 보정본 준비 시 재생 가능 |
| W05 | OpenAI 키 없음 | 챗봇은 근거 카드 답변, 장면 설명은 "설명 준비 실패", 판정·보정 영향 없음. M7: 한도 초과·시간 초과·이상한 응답도 같다. 일부 구간만 실패하면 그 구간의 건너뛰기 자막은 위험 유형만 (`tests/pipeline/test_pipeline_openai.py`, `web_player/tests/test_explanation_openai.py`) |
| W06 | 초↔ms 변환 경계 | 웹 구간 `[start, end)`와 파이프라인 구간이 같은 프레임 범위, 반올림으로 구간이 비지 않음 |
| W07 | 검사 유형 일부만 선택 | 선택하지 않은 유형은 파이프라인 입력·자막에 없음, 캐시 키가 다름 |

### 4.2 엔진 버전

| ID | 테스트 | 기대 결과 |
|---|---|---|
| V01 | 같은 영상을 1.0과 1.1로 각각 분석 | 작업·캐시 키·구간 기록이 분리됨, `DetectedSegment.model.name`이 각각 `lumi-1.0` / `lumi-1.1` |
| V02 | 1.0 작업 결과 화면 | `동적 공간 패턴`이 "검사하지 않음"으로 표시, "검출 안 됨"으로 설명하지 않음 |
| V03 | 1.1 판정 구간을 설명 | 기준값이 1.1 `PSEConfig` 값, 1.0 값이 섞이지 않음 |
| V04 | `detections.measurements` 없이 A1 `measure_pattern`으로 측정 | 측정 `source`에 엔진 기록, `not_comparable`, 기준 비교·자막에 쓰지 않음 |
| V05 | 실험 모델(ROI 1.2·업로드 모델)로 분석 | 파이프라인 설명을 실행하지 않거나 "실험 모델 결과"로 표시 |

### 4.3 기능·게이트 테스트 (V2.2에서 유지)

웹플레이어에서는 F04의 "경고 표시"를 "건너뛰기 버튼 표시"로 읽는다. R1 관련 항목(F02의 '탐지 직후 공개', C04, P01)은 웹플레이어 구조에서 W02·W04로 대체한다.

| ID | 테스트 | 기대 결과 |
|---|---|---|
| F01 | 같은 영상·가중치·설정으로 변경 전후 비교 | `DetectedSegment`(유형·`start_ms`·`end_ms`·`source`)가 합의한 허용 범위 안에서 동일 |
| F02 | VLM·LLM·에이전트·PDF RAG 강제 실패 | 기본 경고 유지(R1 이후: 탐지 직후 공개), 재생 영향 없음 |
| F03 | 탐지 실패 또는 (보정 도입 후) 미준비 구간 seek | 재생 보류·안내, 원본 자동 전환 없음 |
| F04 | 3초 전 경고와 위험 구간 안으로 seek | `warning_start_ms`부터 표시, 구간 안 seek 시 즉시 표시 |
| F05 | 영상 교체 중 이전 작업 완료 | 이전 결과가 새 영상에 섞이지 않음 (`media_id`, `generation`) |
| F06 | 보정 미적용·실제 건너뛰기 없음 | "보정 적용"·"건너뛰었어요" 허위 표기 없음 |
| T01 | 허용 폴더 밖 경로, 잘못된 `segment_id` | 서버 거부(`ToolError`), 판정 데이터 불변 |
| T02 | 같은 구간 근거 동시 요청 | 중복 계산 방지 (R10 이후) |
| T03 | VLM 성공, 측정 실패 | `evidence.scene` 저장, `errors.measurement` 기록, 자막에 면적·기준 표현 없음 |
| C01 | 게이트 `uncertain = false` 구간 | 에이전트 호출 없이 `source = pipeline` 자막 |
| C02 | `VLM_LOW_INFO` 구간 + `agent.enabled` | 에이전트 보강 → `resolved`면 `source = agent` 자막 |
| C03 | 보강 실패·예산 소진 | 정보 부족 자막(`low_info = true`) 또는 파이프라인 자막 유지, 무한 반복 없음 |
| C04 | 재생 위치 변경 | 현재·다음 구간 우선 처리 (R1 이후) |
| C05 | 실제 건너뛰기 발생 | `scene_line` + `reason_line` 제공, 또는 정보 부족 명시 |
| A01 | 영상 전체 질문과 구간 질문 | 범위에 맞는 근거로 답, 출처 포함, 전체 집계는 실제 `segments` 기준 |
| A02 | 에이전트가 예산(`agent.max_tool_calls` = 6)을 넘어 도구를 시도 | 7번째 시도 전 중단, `exhausted = true`, 시도 수 ≤ 6 기록 |
| A03 | 영상 속 텍스트·PDF에 지시문 포함 | 권한·예산·판정 정책 유지 |
| E01 | VLM 서술이 판정과 다름 ("무늬가 보이지 않음") | 판정 불변, 자막은 판정 기준, 서술은 장면 내용에만 사용 |
| E02 | 지원하지 않는 근거 요청 (V2.4의 Grad-CAM 등) | 예산 없이 건너뜀, 재생 영향 없음 |
| E03 | 가중치·`pipeline.yaml`·PDF 인덱스 변경 | 새 캐시 키 사용 |
| P01 | 설명 작업 고부하 | 설명 연기, 재생 지연 측정 (R1 이후) |
| K01 | 추적 그래프 파라미터 값 ≠ 코드 값 | 테스트 실패 (R7 이후) |
| G01~G10 | 게이트 정책 | [08](08_confidence_gate_policy.md), [09](09_confidence_gate_review_checklist.md) |

| ID | 게이트 테스트 | 기대 결과 |
|---|---|---|
| G01 | 근거 종류별 지표 입력 | 엔진 정보·키프레임 품질·측정·VLM `low_info`가 따로 기록되고 단일 점수로 합쳐지지 않음, 판정 불변 |
| G02 | VLM 단일 프레임·상충 관찰 (R8 이후) | 단일 프레임으로 일관성 high 금지, 같은 대상만 비교 |
| G03 | Reranker 기준 미달 (R9 이후) | 답변 근거에서 제외, 미확보 기록 |
| G04 | VLM이 `low_info = true` 또는 정보 부족 표현 | `VLM_LOW_INFO`, 정보 부족 자막, 지어낸 장면 없음 |
| G05 | 같은 버전 측정이 기준 근처 / 다른 엔진 측정 | `NEAR_CRITERIA` 부여 / `not_comparable`, 판정 불변, 판정을 약화하는 표현 없음 |
| G06 | 사유 코드 하나만 있는 구간 | 그 사유의 `priorities` 도구만 시도, 전체 재분석 없음 |
| G07 | 예산 소진 | 7번째 시도 전 중단, 정보 부족 자막, 재생 영향 없음 |
| G08 | `pipeline.yaml` 값 변경 | `config_hash` 변경 → 새 캐시 키, 공식 판정 임계값과 분리 |
| G09 | 통과·불확실·보강 이벤트 (R2 이후) | 사유 코드·시도 도구·호출 수·종료 상태·`config_hash` 기록 |
| G10 | 정보 부족·부분 성공 구간 재조회 | 정상 근거처럼 재사용하지 않음, 빈 근거만 재계산 |

회귀 허용 오차는 엔진 비결정성과 코덱 차이를 고려해 합의한다. 위험 영상 원본 시청을 테스트에서 요구하지 않는다.

### 4.4 추후 (CNN 확장 시)

| ID | 테스트 |
|---|---|
| X01 | (CNN 확장 시) 보정–판정 정합 테스트: [11 §4](11_future_extensions.md) |

## 5. 모델팀과 합의할 사항

루미 1.0/1.1 버전 식별자, 프레임 측정·기준값 내보내기(래퍼 변경 동의), 플래시·연장 유형의 측정값 이름과 기준, CNN 도입 계획이 생기면 [11 §3](11_future_extensions.md).
