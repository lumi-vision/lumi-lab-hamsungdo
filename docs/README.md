# LUMI V2.5 기술 명세

제출본의 기술 설계 자료다. 명세 안의 **[현행]**은 구현된 내용, **[미구현]**·**[목표]**·확장 표기는 구현 완료를 뜻하지 않는다.
개발 계획, QA 체크리스트, 이전 버전 자료는 개발 브랜치에 보관하며 제출본에는 넣지 않는다.

| 문서 | 내용 |
| --- | --- |
| [시스템 아키텍처](architecture/01_architecture.md) · [Mermaid 구조도](architecture/architecture.mmd) | 구성 요소의 책임, 흐름, 안전 경계 |
| [00 명칭 대응표](specifications/00_naming_map.md) | 원본 저장소 경로 ↔ 제출본 경로, 웹 ↔ MCP 계약 이름 |
| [02 데이터 계약](specifications/02_e2e_contract.md) | 판정 경계, `detections`, `correction` |
| [03 MCP Tool 명세](specifications/03_mcp_tools.md) | 내부·공개 MCP Tool |
| [04 플레이어 및 자막](specifications/04_caption_player.md) | 건너뛰기 자막, 진행 표시, 엔진 표시 |
| [웹플레이어 API 명세](specifications/web_player_api.md) | 웹 API 필드와 화면 규칙 |
| [05 에이전트 실행 정책](specifications/05_agent_harness.md) | 보강 에이전트, 질의응답, 도구 호출 예산 |
| [06 근거 및 지식 설계](specifications/06_evidence_knowledge.md) | 근거 수집, VLM, 지식 출처 |
| [08 불확실성 게이트 정책](specifications/08_confidence_gate_policy.md) | 게이트 사유 코드와 임계값 |
| [파이프라인 데이터 계약](specifications/pipeline_schema.md) | 설명 파이프라인 JSON 계약 |
| [12 외부 접근 정책](specifications/12_external_access.md) | 공용 엔진 모듈, 엔진 캐시 공유, `/mcp` · `/mcp/public` |
| [13 지식그래프](specifications/13_knowledge_graph_neo4j.md) | 지식그래프 구축·조회, Neo4j 동기화 |
| [검증 현황](evaluation/validation_status.md) | 제출본 정리 후 확인한 항목과 미검증 항목 |
| [출처와 라이선스 확인 대상](references/sources_and_licenses.md) | 연구 문헌의 재배포·인용 조건 확인 목록 |
