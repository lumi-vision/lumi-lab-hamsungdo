# 위험 유형 설명 RAG

## 저장 위치와 범위

`config/hazard_knowledge.json`에 7가지 위험 유형의 뜻과 출처를 저장합니다.
이 데이터는 **유형 이름의 일반적인 의미**를 설명합니다. 특정 영상 구간이 왜 위험으로 판정됐는지 설명하거나
검출 결과·시각을 바꾸지 않습니다. 설명 출처는 고정 버전의 루미 코드이며, 문구는 그 용어를 쉽게 풀어쓴 요약입니다.

JSON에서 관련 정의·출처를 검색하고, 검색 자료를 Gemini에 실제로 전달해 쉬운 유형 설명을 생성합니다.
검색 대상은 현재 7가지 유형이며 검색 방식은 유형 이름에 따른 그래프 탐색입니다. 임베딩·벡터 DB는 사용하지 않습니다.

## 연결 구조

`HazardType → HAS_DEFINITION → Definition → SUPPORTED_BY → Source`

- `HazardType`: 고유 ID와 루미가 반환하는 유형 이름
- `Definition`: 사람이 확인하고 작성한 쉬운 설명
- `Source`: 문서명, 고정 버전 URL, 버전, 참고 심볼
- `knowledge_version`: 설명 데이터의 버전

예를 들어 `hazard:red_flash`은 `definition:red_flash`에 연결되고, 그 정의는 적색 표현·시간 변화 관련 원본 파일에 연결됩니다.
‘교집합’은 휘도 플래시와 빠른 장면 전환의 겹침을 뜻합니다. 임의의 위험 두 개가 겹친다는 뜻으로 사용하지 않습니다.

## 실제 동작

1. 기존 로컬 루미가 영상에서 위험 구간과 유형을 검출합니다.
2. 기존 Gemini가 대표 이미지의 장면 설명을 작성합니다. 이 요청과 유형 RAG는 역할을 구분합니다.
3. 서버가 검출된 유형 이름으로 JSON의 정의·출처 연결을 따라 검색합니다.
4. 검색한 정의 원문·노드 ID·출처 ID·버전을 Gemini 입력에 포함해 유형 의미 설명을 생성합니다.
5. 유형명·출처 ID·JSON 형식·길이를 검증하고, 검색에서 가져온 실제 출처를 붙입니다. 모델이 새 URL을 만들게 하지 않습니다.
6. 플레이어의 **위험 유형 설명** 영역에서 예고 시작부터 위험 종료 전까지 생성 설명과 출처를 표시합니다.

여러 유형이 겹치면 각 설명을 한 번씩 표시합니다. Seek·영상 변경 시 현재 재생 위치와 영상 식별자에 맞게 갱신합니다.
등록되지 않은 유형은 ‘등록된 설명이 없습니다’, 파일이 없거나 손상된 경우에는 ‘위험 유형 설명 자료를 불러오지 못했습니다’라고 표시합니다.
위험이 검출되지 않은 영상에는 ‘검출된 위험 유형이 없습니다’라고 표시합니다.

처음 보는 유형·자료·모델·프롬프트 조합은 유형당 Gemini 요청 1회가 추가됩니다. RAG 출력은 최대 256토큰·180자이고 추론은 최소 수준입니다.
기존 장면 설명 요청은 최대 128토큰입니다. 두 요청은 서버의 동일 일일 AI 요청 한도를 공유합니다.
같은 유형의 생성 결과는 다른 영상에서도 재사용합니다. 재생·Seek·결과 조회는 모델을 호출하지 않습니다.
캐시 키에는 검색 내용 해시, 지식 버전, 모델, 프롬프트 버전이 포함됩니다. JSON 문구나 출처가 바뀌면 RAG만 새로 생성합니다.
이미 분석된 영상에는 위험 검출·이미지 분석을 반복하지 않고 필요한 RAG 설명만 추가합니다.
현재 플레이어 결과를 갱신하려면 영상을 다시 열어 결과를 받으세요.

화면은 **RAG 생성 설명**과 **참고 정의·미생성/생성 실패**를 구분합니다.
찾은 자료가 없으면 생성하지 않습니다. 한도 초과·잘못된 응답·취소 뒤에는 자동 재시도하지 않으며,
명시적으로 `retry_failed=true`를 요청해야 재시도합니다. 오류 상태를 RAG 생성 성공으로 표시하지 않습니다.

## ChatPromptTemplate과 Gemini 연결

RAG 프롬프트는 `server/hazard_subtitles/rag_generator.py`의 `RAG_PROMPT_TEMPLATE`에서 구성합니다.
LangChain의 `langchain-core==1.8.1`을 직접 의존성으로 사용하며, 전체 `langchain` 패키지나 Gemini용 모델 래퍼·에이전트는 사용하지 않습니다.
`langsmith` 등 `langchain-core`가 요구하는 하위 의존성은 함께 설치됩니다.

```python
RAG_PROMPT_TEMPLATE = ChatPromptTemplate.from_messages([
    ("system", SYSTEM_PROMPT),
    ("human", "{retrieved_payload}"),
])
```

`SYSTEM_PROMPT`에는 설명 범위·길이·출처 사용 규칙을 둡니다.
`retrieved_payload`에는 이번에 검색한 유형 정의와 출처를 JSON 문자열로 넣습니다.
템플릿의 `format_messages(retrieved_payload=...)`는 이 두 메시지를 만드는 로컬 작업이며, 그 자체로 AI를 호출하지 않습니다.
이 경로에서는 `invoke`나 실행 체인을 사용하지 않고 필요한 메시지만 구성합니다.

| 단계 | 담당 코드·항목 | 역할 |
| --- | --- | --- |
| 검색 | `HazardRag._retrieve` | JSON 그래프에서 유형 정의와 출처를 가져옵니다. |
| 프롬프트 구성 | `RAG_PROMPT_TEMPLATE` | 시스템 지시와 검색 자료를 메시지로 만듭니다. |
| Gemini 요청 변환 | `build_request` | 시스템 메시지를 `systemInstruction`에, 사용자 메시지를 `contents`에 담습니다. |
| 실제 모델 호출 | `GeminiRagGenerator.generate` | 완성된 요청을 HTTP로 Gemini API에 전달합니다. |
| 응답 검증·저장 | `validate_generation`, `HazardRag` | 응답 형식과 출처 ID를 확인하고 결과·기록을 저장합니다. |

따라서 `ChatPromptTemplate`은 **프롬프트를 만드는 도구**, `systemInstruction`은 **Gemini 요청에서 시스템 지시를 담는 필드**입니다.
템플릿으로 만든 시스템 메시지가 해당 필드로 들어가므로 둘을 함께 사용합니다.
MCP는 플레이어가 서버 기능을 호출하는 연결을 담당하고, 프롬프트 구성과 Gemini 호출은 서버 내부에서 수행합니다.

이번 변경은 기존과 동일한 Gemini 요청 본문을 템플릿으로 구성하도록 정리한 것입니다.
프롬프트 문구·모델·출력 토큰 상한·캐시 키는 유지하며, 템플릿 도입 때문에 기존 성공 캐시를 다시 생성하지 않습니다.
템플릿 사용 자체로 모델 호출이 추가되지는 않습니다. 대표 이미지의 장면 설명 프롬프트는 기존 구현을 유지합니다.

## 검색·생성 기록 확인

플레이어에서 **검색 원문·기록 보기**를 켜면 원문 정의, 출처 ID, 지식 버전, 생성 모델, 기록 ID를 확인할 수 있습니다.
상세 기록은 `LUMI_DATA_DIR/hazard_subtitles/rag_traces/<기록ID>.json`에 저장합니다.
같은 위치의 `rag.sqlite3`가 생성 결과 캐시를 관리합니다.
기록에는 검색 자료(`retrieval`), 실제 전송 본문(`request`), 검증된 모델 응답(`output`), 상태·오류가 들어 있습니다.
API 키·영상 파일 경로·이미지는 유형 RAG 입력과 기록에 넣지 않습니다.

실제 무료 프로젝트로 생성하고 반복 조회한 예시는 `tests/fixtures/rag_trace_example.json`입니다.
`verification.first_new_requests=1`, `repeat_new_requests=0`과 같은 기록 ID 재사용을 확인했습니다.
모델의 생성 문구가 원문 정의와 같을 수도 있습니다. RAG 여부는 문구 차이가 아니라 실제 검색 자료의 전달·생성 과정으로 확인합니다.

현재 검증은 출력 구조·유형명·출처 ID와 일부 범위 제한을 검사합니다.
자유로운 표현의 모든 의미가 원문에 충실한지 자동으로 증명하지는 못하므로, 자료·답변 품질은 별도 평가가 필요합니다.

## 문구 수정

설명을 바꾸려면 대응하는 `Definition` 노드의 `text`를 수정하고 `knowledge_version`을 갱신합니다.
출처나 버전이 달라지면 해당 `Source` 정보도 함께 수정합니다. 노드 ID와 관계의 대상은 서로 일치해야 합니다.
임계값·개별 구간 판정 원인·의료적 보장 문구는 이 프로토타입의 설명에 넣지 않습니다.

## MCP 조회

`get_hazard_type_explanations(risk_types=["적색 플래시"])`로 독립 조회할 수 있습니다.
인수를 생략하면 등록된 7개 유형을, 빈 배열을 전달하면 빈 설명 목록을 반환합니다.
반환값에는 `scope="type_meaning"`, `knowledge_version`, `explanations`가 들어 있습니다.
이 도구는 검색 원문을 확인하는 조회 전용 도구입니다.
`generate_hazard_type_explanations(risk_types=["적색 플래시"], retry_failed=false)`는 실제 RAG 생성·캐시 재사용을 수행합니다.
`get_hazard_rag_trace(trace_id)`로 해당 요청의 검색·입력·출력 기록을 받습니다.
기존 `get_hazard_subtitle_result`는 준비된 RAG 설명과 `generation_status`, `trace_id`를 포함합니다. 이 조회 자체는 모델을 호출하지 않습니다.
