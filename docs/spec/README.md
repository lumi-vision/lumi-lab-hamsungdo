# LUMI V2 · 제작자용 개발 명세

- 문서 버전: **V2.5** (2026-12-07) · **CNN 없는 서비스** (CNN 포함 서비스는 [V3 명세](../LUMI_V3/README.md))
- 대상: LUMI 시스템/설명 기능 제작자 및 모델팀
- 목적: 웹플레이어를 본체로, 기존 탐지·보정 성능을 바꾸지 않으면서 MCP 기반 공통 인터페이스, 시청 지원 자막, 제한형 근거 보강·질의응답을 구현한다.
- 기준 코드
  - **본체(웹플레이어·탐지·보정):** `lumi-vision/lumi-lab-kim-gwanuk` `웹플레이어/` (커밋 `d7b1e87`).
  - **MCP 서버·설명 파이프라인:** `project_LUMI_C` = `lumi-vision/lumi-lab-hamsungdo` 브랜치 `feat/gated-pipeline` (커밋 `251e6f5`).
- **저장소 구조 (2026-12-07 확정):** 작업은 `lumi-vision/lumi-lab-hamsungdo`의 새 브랜치 `feat/lumi-v2`(기준: `feat/gated-pipeline`)에서 한다. 김관욱 웹플레이어(`lumi-lab-kim-gwanuk/웹플레이어/`, 커밋 `d7b1e87`)를 이 브랜치의 `web_player/` 폴더로 가져온다. 이 문서에서 **"kim-gwanuk `X`"는 `web_player/X`**를, **"hamsungdo `X`"는 저장소 루트의 `X`**를 뜻한다(예: kim-gwanuk `server/main.py` → `web_player/server/main.py`, hamsungdo `server/main.py` → `server/main.py`).
- 표시: **[현행]** 구현됨, **[미구현]** V2 목표지만 아직 없음, **[확장]** 선택 과제.

## V2.4 변경 사항 (모델팀 확인 반영)

1. **판정·보정·검증·설명을 모두 규칙 엔진으로 일원화했다.** 루미 1.0과 1.1은 학습된 모델 없이 규칙 기반 + 푸리에 변환(FFT)·Gabor 필터로 동작한다. V2.3의 "정적 공간 패턴은 CNN" 혼합 구조와 그에 딸린 임시 안전 규칙, Grad-CAM, CNN 점수 기반 게이트 트리거를 현재 범위에서 뺐다.
2. **루미 버전을 웹플레이어에서 바꿔 끼울 수 있다는 점을 계약에 넣었다.** `lumi-partial-b2`(루미 1.0, 7종)와 `lumi-partial-1-1`(루미 1.1, 8종). 버전이 바뀌면 위험 유형 목록, 측정 기준값, 시청 조건이 달라지므로 모든 결과·캐시·설명에 엔진 버전을 기록하고, 다른 버전의 값끼리 섞지 않는다([02 §2](docs/02_e2e_contract.md)).
3. **게이트에 `NEAR_CRITERIA`를 추가했다.** 규칙 엔진은 점수 대신 측정값과 기준값을 주므로, 측정값이 기준에 아슬아슬한 구간을 표시한다. 1차 트리거는 `VLM_LOW_INFO` + `NEAR_CRITERIA`.
4. **CNN 포함 서비스는 V3로 분리했다.** V2.x = CNN 없는 서비스, V3.x = CNN 포함 서비스. 로컬 브랜치의 CNN 코드는 지우지 않고 설정으로 꺼 둔다. V2에서 지킬 호환 조건은 [11](docs/11_future_extensions.md), V3 내용은 [`LUMI_V3/`](../LUMI_V3/README.md).
5. V2.3에서 정한 웹플레이어 본체, 정수 ms 내부·초 외부, OpenAI `gpt-4.1-mini`는 그대로다.

## V2.5 추가 사항

1. **외부 공개를 목표로 확정했다.** E2E 실행기를 웹 백엔드와 MCP 서버가 함께 쓰는 공용 모듈(`lumi_engine`)로 분리하고, MCP를 내부(`/mcp`)와 공개(`/mcp/public`) 엔드포인트로 나눈다. 외부 AI도 웹플레이어와 같은 엔진·같은 결과를 받는다([12](docs/12_external_access.md)).
2. **지식그래프를 확장하고 Neo4j를 조회 저장소로 쓴다.** 원본은 git의 JSON/YAML, Neo4j는 원본에서 다시 만들 수 있는 조회용이며 Neo4j 없이도 서비스가 돈다. 외부에는 고정 질의 3개만 공개한다([13](docs/13_knowledge_graph_neo4j.md)).
3. **근거 출처를 Notion에서 논문 원문 PDF로 바꾼다.** Binnie et al.(2002)·Harding & Harding(2010) PDF를 등록해 FLA-2·HAR-2까지 PDF 구절로 연결했다. 남은 것은 JOR-4 구절 추가, 웹 문서·코드 출처 지정, Notion 필드 제거와 링크 함수 교체다([13 §4](docs/13_knowledge_graph_neo4j.md)).

## 1. 핵심 원칙

**안전에 필요한 작업은 코드로 강제하고, 설명에 필요한 작업은 선택적으로 수행한다.**

1. 탐지·보정은 사용자가 고른 루미 버전(1.0 또는 1.1) 한 번 실행으로 끝낸다. 위험 판정은 그 버전의 규칙 엔진 결과뿐이다.
2. Fast Path(탐지·보정·건너뛰기 버튼·재생)와 설명(Caption/Agent Path)을 분리한다. 설명의 실패·지연이 재생과 건너뛰기를 막지 않는다.
3. 건너뛰기 버튼(위험 3초 전부터)은 LLM 없이 판정 결과만으로 동작한다.
4. 근거 수집 → 게이트(사유 코드) → 불확실 구간만 보강 에이전트. 사용자 질문은 질의응답의 독립 진입점이다.
5. 파이프라인·보강 에이전트·질의응답은 같은 근거 함수와 같은 구간 캐시를 쓴다.
6. 측정값·장면 서술·문헌은 설명 근거일 뿐 판정에 반영하지 않는다. 측정값과 기준값은 **판정한 엔진과 같은 버전**의 것만 쓴다.
7. 건너뛰기 자막은 장면 내용(`scene_line`)과 건너뛴 이유(`reason_line`)를 함께 전달한다.
8. 확인되지 않은 것을 확인된 것처럼 말하지 않는다.

## 2. 전체 구조

```mermaid
flowchart TD
    U["브라우저 web/ (모델 선택·건너뛰기·자막·타임라인·비교·챗봇)"] <-->|"웹 API (초)"| W["웹 백엔드 FastAPI"]
    W -->|"model_id: lumi-partial-b2 (1.0) / lumi-partial-1-1 (1.1)"| E["루미 규칙 엔진 (FFT·Gabor): 구간 · 마스크 · 프레임 측정 · 보정 후보 · 재검사"]
    E -->|"danger_segments · frame metrics · verified_strengths"| W
    W -->|"MCP 127.0.0.1/mcp (ms) · detections + engine 버전"| M["LUMI MCP 서버 (hamsungdo)"]
    M --> R["근거 수집 → 게이트 (VLM_LOW_INFO · NEAR_CRITERIA) → 건너뛰기 자막"]
    R -->|"uncertain"| A["SegmentAgent (정책형, 예산 6)"]
    R --> D[("구간 캐시 (엔진 버전 포함)")]
    A --> D
    W -->|"챗봇"| Q["ask_hazard_question → qa.py → 지식그래프(버전별 기준) · PDF RAG → gpt-4.1-mini"]
    Q --> D
```


## 2.1 모듈 구성

| 계층 | 모듈 | 위치 | 다른 모듈과의 인터페이스 |
|---|---|---|---|
| 표현 | 브라우저 UI | kim-gwanuk `web/` | 웹 API(초 단위) |
| 서비스·제어 | 웹 백엔드 (업로드·작업 큐·인증·**MCP 어댑터**) | kim-gwanuk `server/main.py` | 웹 API ↔ E2E 실행 함수 ↔ MCP 클라이언트 |
| **E2E (탐지·보정)** | 루미 엔진 실행기 (1.0 / 1.1) | kim-gwanuk `server/b2_runtime.py`, `colab/b2_video.py`, `colab/lumi11/` | `process_b2(version, analysis_mode, hazard_types)` → `danger_segments`·마스크·측정·`verified_strengths` (별도 프로세스) |
| **MCP 서버 (공통 인터페이스)** | 작업형·근거 조회형·보강·질의응답 Tool | hamsungdo `server/main.py` | Streamable HTTP `127.0.0.1/mcp`, ms 단위 계약 |
| 설명 | 파이프라인 (근거 수집·게이트·자막·보강·질의응답) | hamsungdo `lumi_pipeline/` | 근거 함수 `tools/` (파이프라인·에이전트·질의응답 공용) |
| 지식·데이터 | 구간 캐시, 지식그래프, 근거 카드, PDF RAG | hamsungdo `lumi_pipeline/store.py`, `config/*.json`, `server/hazard_subtitles/pdf_rag.py` | 캐시 키 = 영상 해시 + 엔진 버전 + 설정 해시 |
| 외부 AI | OpenAI `gpt-4.1-mini` | — | 텍스트·이미지 생성 (판정 권한 없음) |

**[결정: 외부 공개 → R0 필수] E2E를 MCP에서도 쓰게 하기:** 현재 설계에서 E2E는 웹 백엔드가 직접 실행하고, MCP 서버는 설명 계층만 제공한다. 그래서 다른 AI가 MCP로 LUMI를 쓰면 설명 Tool은 쓸 수 있지만 루미 1.0/1.1 탐지·보정은 실행할 수 없다. 게다가 `start_pipeline_analysis`를 `detections` 없이 부르면 hamsungdo에 내장된 A1 코어가 돌아서 웹의 1.0/1.1과 결과가 다를 수 있다. 외부 공개가 목표이므로 E2E 실행기를 공용 모듈로 만들고 MCP 서버도 같은 실행기를 쓰게 한다([12](docs/12_external_access.md)).

## 3. 하위 명세

| 문서 | 내용 |
|---|---|
| [00. 이름 대응표](docs/00_naming_map.md) | 웹·MCP 이름 대응, 엔진 버전 ID, 유형 ID |
| [01. 아키텍처 및 안전 경계](docs/01_architecture.md) | 구성 요소, 흐름, 판정 권한, 버전 일관성 |
| [02. 탐지·보정 경계 및 데이터 계약](docs/02_e2e_contract.md) | 버전별 유형·측정·기준, `detections` 입력, 보정 상태 |
| [03. MCP Tool 명세](docs/03_mcp_tools.md) | 현행 Tool, 웹 백엔드 어댑터 |
| [04. 웹플레이어 연동](docs/04_caption_player.md) | 건너뛰기·자막·진행 단계·버전 표시 |
| [05. 보강 에이전트 및 질의응답](docs/05_agent_harness.md) | 에이전트 역할(규칙 엔진 기준), 챗봇 |
| [06. 근거·캐시·지식 DB](docs/06_evidence_knowledge.md) | 측정, 키프레임, VLM, STT, 버전별 지식그래프 |
| [07. 이전 계획·검증](docs/07_implementation_validation.md) | 단계, 남은 작업, 수용 테스트 |
| [08. 게이트 운영 정책](docs/08_confidence_gate_policy.md) | `VLM_LOW_INFO`, `NEAR_CRITERIA`, 꺼 둔 CNN 트리거 |
| [09. 게이트 코드 리뷰 체크리스트](docs/09_confidence_gate_review_checklist.md) | 리뷰 항목 |
| [10. 추후 과제: 연구·실험](docs/10_future_research.md) | 현재 범위 밖 |
| [11. CNN 확장 → V3 명세](docs/11_future_extensions.md) | V3로 넘어갈 때 지킬 호환 조건 |
| [12. 외부 공개](docs/12_external_access.md) | E2E 공용 모듈, 공개 MCP 엔드포인트, 공개 응답 규칙 |
| [13. 지식그래프·Neo4j·PDF 출처](docs/13_knowledge_graph_neo4j.md) | 그래프 스키마, Neo4j 구성, 고정 질의, Notion → PDF 이전 |

## 4. 이번 범위에서 하지 않는 것

- 판정 기준 변경, 보정 알고리즘 변경, CNN 등 학습 모델 도입([V3](../LUMI_V3/README.md)).
- LLM이 위험 여부·재생 허용을 판정하거나 보정을 수정하는 기능.
- 기존 MCP Tool·웹 API의 삭제·재정의, 웹플레이어 전면 재작성.
- 연구 질문 검증과 비교 실험([10](docs/10_future_research.md)).

## 5. 제작자에게

웹 쪽은 kim-gwanuk `웹플레이어/server/contracts.py`, MCP 쪽은 hamsungdo `lumi_pipeline/contracts.py`가 기준이다. [07 §2](docs/07_implementation_validation.md)의 순서대로 진행하고, 단계마다 루미 1.0과 1.1 **두 버전 모두**로 기존 분석·보정·건너뛰기가 회귀하지 않는지 확인한다. 설명 기능을 추가하더라도 광과민성 발작 예방을 보장한다고 표현하지 않는다.
