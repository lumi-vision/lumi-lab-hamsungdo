# 13. 지식그래프 · Neo4j · 근거 출처를 논문 원문 PDF로

[← 메인 문서](../README.md) · [06 근거·지식 DB](06_evidence_knowledge.md) · [12 외부 공개](12_external_access.md)

## 1. 현재 지식그래프로 충분한가

**[현행] 규모와 내용** (hamsungdo `config/`, 2026-12-07 확인)

| 파일 | 내용 |
|---|---|
| `hazard_knowledge.json` | 노드 18개(위험 유형 7, 정의 7, 출처 4), 엣지 15개(`HAS_DEFINITION` 7, `SUPPORTED_BY` 8). 출처 4개는 모두 rockrovks A1 코드 파일 |
| `hazard_research.json` | 규칙 7개(O01~O07)와 근거 카드. **모든 카드의 `card` 필드가 Notion 페이지**를 가리킨다 |
| `pdf_evidence.json` | PDF 6편(ITU-R BT.1702-3, Jordan & Vanderheiden 2024, Wilkins et al. 2005, Fisher et al., Binnie et al. 2002, Harding & Harding 2010)과 근거 구절 |

그래프 처리는 JSON을 딕셔너리로 읽어 직접 따라간다. networkx 같은 그래프 라이브러리는 쓰지 않는다(06에 "networkx 현행 유지"라고 쓴 것은 잘못이며 이 문서로 바로잡는다).

**판단:** 위험 유형의 정의와 출처를 보여주는 데는 충분하다. 아래 질문에는 부족하다.

| 질문 | 필요한 것 | 현재 |
|---|---|---|
| "이 구간은 왜 위험해요?" (기준값과 측정값) | 유형 → 규칙 → 기준(문헌) → 파라미터(구현값) | 규칙은 별도 JSON, 파라미터 노드 없음 |
| "1.0과 1.1이 왜 달라요?" | 버전별 파라미터 | 없음 |
| "이 기준은 어느 논문 몇 쪽이에요?" | 근거 카드 → PDF 구절 | 일부 카드만 PDF 구절 연결, 링크는 Notion |
| "화면이 크면요?" | 시청 조건 가정 노드 | 없음 |
| 외부 AI의 구조화된 조회 | 고정된 질의 Tool | 없음 |

## 2. 그래프 스키마 (V2)

```text
(:HazardType)-[:DETECTED_BY]->(:Rule)-[:HAS_CRITERION]->(:Criterion)
(:Criterion)-[:SUPPORTED_BY]->(:Claim)-[:CITES]->(:Passage)-[:IN]->(:Document)
(:Criterion)-[:IMPLEMENTED_AS {provenance}]->(:Parameter)-[:IN_ENGINE]->(:EngineVersion)
(:Parameter)-[:DEFINED_IN]->(:CodeSymbol)
(:Parameter)-[:CHECKED_BY]->(:Metric)
(:Parameter)-[:ASSUMES]->(:Assumption)
(:Criterion)-[:EXPRESSED_BY]->(:Formula)
(:EngineVersion)-[:CHANGED_FROM {diff}]->(:EngineVersion)
(:HazardType)-[:HAS_DEFINITION]->(:Definition)
```

| 노드 | 주요 속성 | 원천 |
|---|---|---|
| `HazardType` | `id`(예: `hazard:static_spatial_pattern`), `label`(한글) | `hazard_knowledge.json` |
| `Rule` | `id`(O01~O07), `method`, `kind` | `hazard_research.json` `rules` |
| `Criterion` | 문헌 원래 기준(예: "명암 쌍 > 5") | 매핑 YAML (수작업) |
| `Claim` | 근거 카드(FLA-2 등): `claim`, `value`, `condition`, `limit` | `hazard_research.json` `sources` |
| `Passage` | 문서 ID, PDF 페이지, 인쇄 페이지, 절, 시작·끝 문구 | `pdf_evidence.json` |
| `Document` | 제목, 파일명, sha256, DOI·공식 URL, 출처 유형(§4) | `pdf_evidence.json` |
| `Parameter` | 이름, 값, 비교 방향, 단위 | 엔진 `PSEConfig` (버전별, `ast`로 자동 추출) |
| `EngineVersion` | `lumi-1.0` / `lumi-1.1`, 기준 커밋 | 02 §2 |
| `CodeSymbol` | 파일, 기호, 커밋 | 자동 추출 |
| `Metric` | `pattern_area`, `pattern_pairs` 등 | 02 §4 |
| `Assumption` | 시청 거리·화면 크기 등 | 엔진 `ViewingConfig` |
| `Formula` | LaTeX, 쉬운 설명, 구현 위치 | 매핑 YAML |

`IMPLEMENTED_AS.provenance`: `standard_as_is` / `standard_interpreted` / `lumi_design`.

## 3. 저장과 조회: JSON이 원본, Neo4j는 조회용 [현행: K-2~K-6]

```mermaid
flowchart LR
    J["원본: config/*.json + kg_mapping.yaml + 엔진 PSEConfig (git으로 관리)"] -->|"kg_build.py (검증·병합)"| G["그래프 스냅샷 kg_snapshot.json"]
    G -->|"kg_sync.py (MERGE, 멱등)"| N[("Neo4j")]
    G --> R1["KnowledgeGraph 인터페이스: json 백엔드 (기본)"]
    N --> R2["KnowledgeGraph 인터페이스: neo4j 백엔드 (선택)"]
    R1 --> T["kg_trace · kg_compare_versions · kg_get_sources"]
    R2 --> T
```

원칙:

- **원본은 git의 JSON/YAML이다.** 리뷰·테스트·버전 기록이 쉽다. Neo4j는 원본에서 언제든 다시 만들 수 있는 조회 저장소다. Neo4j에서 직접 고친 내용은 원본에 반영되지 않으므로 Neo4j에서 쓰기 작업을 하지 않는다.
- **서비스는 Neo4j 없이도 돈다.** `LUMI_KG_BACKEND=json`(기본)이면 스냅샷 파일로 조회하고, `neo4j`이면 Neo4j로 조회한다. 두 백엔드는 같은 질의 함수 3개를 같은 결과로 돌려준다(테스트로 확인).
- **외부에는 고정 질의만 공개한다.** 원시 Cypher를 받는 Tool은 만들지 않는다(주입·과부하 방지).

### 3.1 Neo4j 최소 구성

- 설치: 로컬 설치는 하지 않는다. **Neo4j AuraDB Free**(클라우드)를 쓴다(2026-12-07 사용자 결정).
- 연결 설정: `.env`의 `NEO4J_URI`(`neo4j+s://<인스턴스>.databases.neo4j.io` 형식), `NEO4J_USER`, `NEO4J_PASSWORD`를 읽고, `LUMI_KG_BACKEND=neo4j`일 때만 쓴다. 접속 정보는 `.env`에만 두고 커밋하지 않는다(`.env.example`에는 값 없이 이름만).
- AuraDB Free는 3일 동안 쓰지 않으면 자동으로 정지된다. 그래서 연결할 수 없을 때 Neo4j 테스트(K02, K05)는 **실패가 아니라 건너뜀**으로 처리한다. 접속 정보가 없을 때도 건너뛴다. 서비스는 `json` 백엔드로 계속 돈다.
- **Neo4j에 PDF 본문을 올리지 않는다.** `Passage` 노드에는 위치 정보(문서 ID, PDF 쪽·인쇄 쪽, 절, 짧은 시작·끝 문구)만 넣는다. 원문은 로컬 PDF에만 있다.
- Python 의존성: 공식 `neo4j` 드라이버 하나.
- 제약 조건(동기화 시 먼저 생성): 노드 종류별 `id` 고유 제약.

```cypher
CREATE CONSTRAINT hazard_id IF NOT EXISTS FOR (n:HazardType) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT parameter_id IF NOT EXISTS FOR (n:Parameter) REQUIRE n.id IS UNIQUE;
// Rule, Criterion, Claim, Passage, Document, EngineVersion, CodeSymbol, Metric, Assumption, Formula도 같은 방식
```

- 동기화(`kg_sync.py`): 스냅샷의 노드·엣지를 `MERGE`로 넣는다. 여러 번 실행해도 결과가 같다. 스냅샷에 없는 노드는 지운다(원본과 일치 유지).

### 3.2 고정 질의 3개

| 함수 / MCP Tool | 입력 | 출력 |
|---|---|---|
| `kg_trace(hazard_type, engine)` | 한글 유형, `lumi-1.0`/`lumi-1.1` | 규칙 → 기준 → 그 버전의 파라미터 → 근거 구절(문서·페이지) → 출처 유형·가정 |
| `kg_compare_versions(hazard_type, a, b)` | 유형, 두 버전 | 기준별 파라미터 값 차이, 한쪽에만 있는 유형 |
| `kg_get_sources(criterion_id 또는 claim_id)` | ID | 문서, PDF 페이지, 인쇄 페이지, 절, 짧은 시작 문구, DOI·공식 URL |

**MCP Tool [현행: K-6, 2026-12-11]** `server/kg_tools.py`가 세 함수를 내부 `/mcp`와 공개 `/mcp/public`에 같은 Tool로 등록한다. 고정 질의만 부르고 읽기 전용이다(원시 Cypher Tool 없음). 결과는 위 함수 결과 그대로(파라미터의 `provenance`, 근거 카드의 `role` 포함)에 다음을 붙인다.

- `kg_trace`의 `risk_reasons`: 그 유형의 위험 이유 중 확정 근거 카드가 있는 것만(카드가 0장인 이유는 내지 않는다).
- 공개 응답 규칙(12 §3): `decision_authority`, `engine_version`(지식그래프에 기록된 엔진 이름@기준 커밋), `notice`.

json 백엔드와 neo4j 백엔드(가짜 드라이버로 동기화한 그래프)의 Tool 결과가 같은지 `tests/test_kg_tools.py`가 확인한다.

```cypher
// kg_trace: 정적 공간 패턴, 루미 1.1
MATCH (h:HazardType {label: $hazard})-[:DETECTED_BY]->(r:Rule)-[:HAS_CRITERION]->(c:Criterion)
OPTIONAL MATCH (c)-[i:IMPLEMENTED_AS]->(p:Parameter)-[:IN_ENGINE]->(:EngineVersion {id: $engine})
OPTIONAL MATCH (c)-[:SUPPORTED_BY]->(cl:Claim)-[:CITES]->(ps:Passage)-[:IN]->(d:Document)
RETURN r.id, c.text, p.name, p.value, p.op, i.provenance, cl.id, d.title, ps.pdf_page, ps.section
```

```cypher
// kg_compare_versions
MATCH (c:Criterion)<-[:HAS_CRITERION]-(:Rule)<-[:DETECTED_BY]-(:HazardType {label: $hazard})
OPTIONAL MATCH (c)-[:IMPLEMENTED_AS]->(pa:Parameter)-[:IN_ENGINE]->(:EngineVersion {id: $a})
OPTIONAL MATCH (c)-[:IMPLEMENTED_AS]->(pb:Parameter)-[:IN_ENGINE]->(:EngineVersion {id: $b})
RETURN c.text, pa.name, pa.value, pb.value
```

질의응답(`qa.py`)과 건너뛰기 자막의 기준 설명은 이 함수들을 쓴다. Neo4j Browser·Bloom은 발표·검토용 시각화로 쓴다.

### 3.3 검증 테스트

| ID | 테스트 |
|---|---|
| K01 | 그래프 파라미터 값 = 엔진 `PSEConfig` 값 (1.0·1.1 각각). 엔진이 바뀌고 그래프가 그대로면 실패 |
| K02 | json 백엔드와 neo4j 백엔드의 고정 질의 결과가 같음 (AuraDB에 접속할 수 있을 때만 실행, 접속 정보가 없거나 정지 상태면 건너뜀) |
| K03 | 모든 `Claim`이 §4 규칙의 출처에 연결됨, Notion URL 없음 |
| K04 | 모든 PDF `Document`의 sha256이 실제 파일과 일치, 구절 시작·끝 문구가 해당 페이지에 있음 |
| K05 | `kg_sync.py`를 두 번 실행해도 노드·엣지 수가 같음 (K02와 같이 접속할 수 없으면 건너뜀). `Passage`에 본문 필드가 없음 |

## 4. 근거 출처를 Notion에서 논문 원문 PDF로 [현행: K-1]

### 4.1 현황 (2026-12-07 갱신)

**[현행]** K-1 완료: 모든 카드의 `card`(Notion) 필드를 지웠고, JOR-4 구절을 등록했으며, W3C·IRIS는 출처 유형(`web_snapshot`·`code`)으로 지정했고, 링크는 출처 유형별 함수로 만든다(`tests/test_research_sources.py`). 아래 표는 그 전의 할 일 목록이다.

| 상태 | 카드 | 할 일 |
|---|---|---|
| PDF 구절 연결됨 | ITU-1·2·3·4·5·7, JOR-1·2·3·5·6, W05-1·2, F25-1, **FLA-2, HAR-2** | `card`(Notion) 제거, 원문 링크로 표시 |
| PDF는 있고 구절이 없음 | JOR-4 (Jordan & Vanderheiden 2024, Table 1, p. 17:7) | `pdf_evidence.json`에 구절 추가 (로컬 JOR PDF로 경계 확인) |
| 논문이 아님 | W3C-1 (WCAG 2.2 Understanding SC 2.3.1, 웹 문서), IRIS-1 (EA IRIS 설정, 코드) | §4.2의 출처 유형으로 |

**[현행, 2026-12-07]** `config/pdf_evidence.json`에 두 문서를 추가했다(색인 코드와 같은 방식으로 구절 경계 검증 완료).

| 문서 ID | 문헌 | 파일명 / sha256 앞 12자 | 구절 |
|---|---|---|---|
| `FLA` | Binnie et al. (2002), SMPTE Journal, doi:10.5594/J15330 | `Binnie-2002.pdf` / `4d6202d3fc48` | PDF 6쪽 방송 영상 계측 방법, PDF 7쪽 Table 2(알람 수)와 해석 → FLA-2. 원고본이라 인쇄 쪽 표기 없음 |
| `HAR` | Harding & Harding (2010), Applied Ergonomics 41:504–508, doi:10.1016/j.apergo.2008.08.005 | `Harding-2010.pdf` / `a0cc6a5d317f` | 인쇄 505쪽 §4.2 Pattern stimuli(1–10 cpd, 최대 2–4 cpd), 인쇄 507쪽 Fig. 3 설명(2–3 cpd) → HAR-2 |

### 4.2 출처 유형

| `source_type` | 대상 | 필수 필드 |
|---|---|---|
| `pdf` | 논문·표준 문서 | `document_id`, `pdf_page`, `printed_page`, `section`, 시작·끝 문구, 파일 sha256, DOI 또는 공식 URL |
| `web_snapshot` | W3C 등 웹 문서 | URL, 조회 날짜, 저장한 사본(PDF 인쇄본 또는 HTML)과 sha256, 절 제목 |
| `code` | 도구 설정·코드 | 저장소, 파일 경로, **커밋 고정 링크**, 줄 범위 |

### 4.3 데이터 변경

- `hazard_research.json` `sources[]`: `card` 필드를 지우고 `evidence`를 추가한다: `{"source_type": "pdf", "document_id": "JOR", "passage_index": 20}` 처럼 `pdf_evidence.json`의 구절을 가리킨다. `location`(사람이 읽는 위치 설명)은 유지한다.
- `pdf_evidence.json` `documents[]`: 새 문서는 기존 형식대로 구절(PDF 페이지, 인쇄 페이지, 절, 카드 ID, 시작 문구, 끝 문구)을 넣고, `index_pdfs.py --pdf <파일>`로 색인을 다시 만든다(FLA·HAR 추가 완료).
- 코드: `server/hazard_subtitles/chat.py`·`video_chat.py`의 `card["url"] or card["card"]`를 출처 유형별 링크 생성 함수로 바꾼다(`pdf`: 문서 제목 + 페이지 + DOI, `web_snapshot`: URL + 조회일, `code`: 커밋 고정 링크).

### 4.4 원문 링크 (서비스 테스트 단계)

- 화면과 답변에서 원문을 바로 확인할 수 있게 링크를 건다: PDF 출처는 해당 PDF 페이지(또는 DOI), 웹 문서는 URL과 조회일, 코드는 커밋 고정 링크. 테스트 단계에서 이 방식으로 운영한다(지도교수 확인).
- 정식 공개 전에 문서별 라이선스(특히 유료 학술지 PDF의 재배포 가능 여부)를 다시 확인한다.
- 원문 구절을 길게 인용하지 않는다. 시작·끝 문구는 위치를 찾는 용도다.

## 5. 단계

| 단계 | 작업 | 완료 조건 |
|---|---|---|
| K-1 | Notion → PDF 이전: (완료) FLA·HAR 등록 / JOR-4 구절 추가, W3C·IRIS 출처 유형 지정, `card` 제거, 링크 함수 교체, PDF 색인 재생성 | K03, K04 |
| K-2 | 매핑 YAML(기준·파라미터·출처 유형·수식·가정) 작성, `kg_build.py`로 스냅샷 생성 | 스냅샷 검증 통과 |
| K-3 | 버전별 파라미터 자동 추출(1.0·1.1 `PSEConfig`) | K01 |
| K-4 | `KnowledgeGraph` 인터페이스 + json 백엔드 + 고정 질의 3개, `qa.py` 연결 | 질의응답이 버전별 기준으로 답함 |
| K-5 | Neo4j 백엔드 + `kg_sync.py` | K02, K05 |
| K-6 | 공개 MCP Tool(`kg_trace`, `kg_compare_versions`, `kg_get_sources`) | 12 §2.2 |

K-1은 Neo4j와 상관없이 먼저 할 수 있고, 질의응답이 Notion 대신 논문 원문을 근거로 보여주게 된다.

K-1~K-6 완료(K-6: 2026-12-11).
