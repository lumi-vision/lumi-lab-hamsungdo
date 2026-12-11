# apps/web_player 출처

| 항목 | 값 |
| --- | --- |
| 원본 저장소 | `lumi-vision/lumi` (https://github.com/lumi-vision/lumi) |
| 원본 경로 | `웹플레이어/` |
| 기준 커밋 | `260f170d66b916633f1df1e352bdd1b66d8964f6` (2026-12-08) |
| 이전 원본 | `lumi-vision/lumi-lab-kim-gwanuk` `d7b1e8783e96f77acc97c384ec9035110a48a298` `웹플레이어/` |

## 제출본의 위치

| 원본 | 제출본 |
| --- | --- |
| `웹플레이어/server/` | `apps/web_player/backend/` (패키지 `apps.web_player.backend`) |
| `웹플레이어/web/` | `apps/web_player/web/` |
| `웹플레이어/subtitle_mcp/` | `apps/web_player/subtitle_mcp/` |
| `웹플레이어/colab/worker.py`, `onnx/`, `roi/`, 노트북 | `apps/web_player/colab/` (선택 기능, 원격 GPU 워커) |
| `웹플레이어/colab/b2_video.py`, `lumi10/`, `lumi11/`, `lumi12/` | `core/engine/runner/` (출처는 `core/engine/SOURCE.md`) |
| `웹플레이어/tools/check_local_port.py` | `scripts/run/check_local_port.py` |

제출본에 넣지 않은 원본 파일: 서버 없는 미리보기(`LUMI-preview.html`)와 생성 도구, 소스 ZIP 도구, AWS 컨테이너 배포 파일
(`Dockerfile`, `compose.yaml`, `deploy/`), 원본 README와 테스트. 원본의 형제 폴더(`MCP/hazard_mcp`, `RAG/hazard_rag`)는
가져오지 않았다. 챗봇은 이 저장소의 MCP 서버(`ask_hazard_question`)를 부른다.

## 원본 대비 주요 변경

- 루미 실행부를 공용 엔진 패키지(`core/engine`)로 분리하고 `backend/engine_link.py`로 불러온다. 판정 결과는 웹과 MCP 서버가
  같은 엔진 결과 캐시를 쓴다.
- 원본 검사 직후 측정 기록으로 설명 파이프라인 입력(`detections`)을 만들어 MCP 서버에 보낸다(`backend/pipeline_adapter.py`).
  설명이 실패해도 판정·재생·건너뛰기는 그대로 동작한다.
- 건너뛴 뒤 자막은 설명 파이프라인이 저장한 자막만 쓴다(`backend/skip_captions.py`).
- 엔진 버전 표시, 보정 기록(`correction`), 처리 단계별 진행률(`backend/job_progress.py`)을 API에 추가했다.
- 장면 설명·자막 문장·챗봇 답변의 LLM 호출은 MCP 서버만 한다. 웹 `.env`에는 OpenAI 키를 두지 않는다.
- 사용자에게 보이는 위험 유형 이름은 `config/hazard_display.json` 한 곳에서 읽는다(`backend/hazard_display.py`).
