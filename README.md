# LUMI 장면 설명·위험 구간 안내

hamsungdo의 Windows 플레이어와 MCP 서버 실험입니다.
영상의 장면을 나누고 대표 프레임으로 설명을 만든 뒤, 재생 시점에 맞춰 자막을 보여줍니다.
로컬 위험 검출과 판정 기록·논문 근거를 이용한 장면 질문도 다룹니다.

## 시작하기

Windows 10/11, Python 3.11 이상이 필요합니다.
[설치 안내](SETUP.md#새-pc에-설치)에 따라 환경과 `.env`를 준비한 뒤,
`start-server.cmd`와 `start-player.cmd`를 순서대로 실행하세요.

Gemini 장면 설명은 API 설정이 필요하며 사용량이 발생합니다.
API 없이 확인하는 Mock 모드는 실제 분석과 구분해 표시합니다.

## 문서

- [팀 전달 문서](TEAM_HANDOFF.md)
- [위험 경고 자막](LOCAL_HAZARD_SUBTITLES.md)
- [근거 검색과 답변 생성](HAZARD_TYPE_KNOWLEDGE.md)
- [검증 기록](TEST_RESULTS.md) · [RAG 실행 예시](examples/rag_trace_example.json)

영상 보정 기능은 이 저장소의 구현 범위에 포함하지 않습니다.
[팀 공용 웹플레이어](https://github.com/lumi-vision/lumi)와는 별도의 데스크톱 실험입니다.
