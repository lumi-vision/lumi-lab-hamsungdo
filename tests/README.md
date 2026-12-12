# LUMI 테스트

테스트는 **실행하는 가상환경 기준으로 폴더를 나눈다.** 루트 환경과 웹 환경은 MCP SDK 버전이 달라(루트 `mcp==2.3.0`,
웹 `mcp==1.30.0`) 한 환경에서 모두 돌릴 수 없다. 단위·통합 구분은 폴더가 아니라 pytest marker로 한다.

| 위치 | 실행 환경 | 내용 |
| --- | --- | --- |
| `tests/engine/` | 루트 환경(`%USERPROFILE%\lumi-venv`) | 엔진 결과 계약, 엔진 결과 캐시, 엔진 작업 잠금, 실행부 |
| `tests/explanation/` | 루트 환경 | 설명 파이프라인, 근거 수집·보강 에이전트, 게이트 정책, 건너뛰기 자막 문장, 장면·영상 전체 질의응답, 검출기 |
| `tests/knowledge/` | 루트 환경 | 지식그래프 구축·조회(json·가짜 Neo4j), 연구 근거 카드, PDF RAG와 PDF 없을 때 대체 응답 |
| `tests/mcp/` | 루트 환경 | MCP 서버·Tool, 내부 `/mcp`·공개 `/mcp/public` 접근 제한, 작업 관리 |
| `tests/shared/` | 루트 환경 | 공통 규격·미디어·장면, 건너뛰기 자막 결과 해석, 환경변수 양식 비밀값 검사, preflight |
| `tests/fixtures/` | - | 배포 가능한 가짜 데이터(`rag_trace_example.json`) |
| `apps/web_player/tests/*.py` | 웹 환경(`apps\web_player\.venv`) | 웹 백엔드 API, 엔진 연결, 보정 재검사, 건너뛰기, 챗봇 중계, 진행률 |
| `apps/web_player/tests/*.cjs` | Node.js | 화면 JS(위험 구간 표시, 건너뛰기, 챗봇 답변, 진행률, 엔진 이름, 로컬 미리보기 모드) |

엔진 환경(`%USERPROFILE%\lumi-engine-venv`)에서 직접 도는 테스트는 없다. 엔진이 필요한 테스트는 루트·웹 테스트가
엔진 환경의 Python을 **하위 프로세스**로 부른다(`LUMI_B2_PYTHON`).

## 1. 테스트 의존성 설치

설치(`setup.cmd`)를 마친 뒤 저장소 루트에서 한 번 실행한다. 서비스 의존성에 pytest만 더한다.

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
```

```powershell
& "apps\web_player\.venv\Scripts\python.exe" -m pip install -r apps\web_player\requirements-dev.txt
```

화면 JS 테스트는 Node.js만 있으면 된다(npm 패키지 없음, Node 24에서 확인).

## 2. 실행

전체 기본 테스트(루트 → 웹 → JS 차례, 하나라도 실패하면 종료 코드 1):

```powershell
scripts\run\run-tests.cmd
```

추가 인자는 두 pytest에 그대로 넘어간다(예: `scripts\run\run-tests.cmd -m "not integration"`).

따로 실행할 때(저장소 루트에서):

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q
```

```powershell
& "apps\web_player\.venv\Scripts\python.exe" -m pytest -q apps\web_player\tests
```

```powershell
Get-ChildItem apps\web_player\tests\*.cjs | ForEach-Object { node $_.FullName; if ($LASTEXITCODE) { "실패: $($_.Name)" } }
```

pytest 설정: 루트는 `pyproject.toml`(`asyncio_mode = "auto"`, `testpaths = ["tests"]`), 웹은 `apps/web_player/pytest.ini`.
둘 다 `--strict-markers`라 등록하지 않은 marker는 오류가 된다. 실행 중인 LUMI 서버(8000·8765)는 끄고 돌리기를 권한다
(테스트 서버는 빈 임의 포트를 쓴다).

## 3. marker

기본 실행에는 모든 테스트가 포함된다. marker가 붙은 테스트는 필요한 환경이 없으면 **사유와 함께 건너뛴다**(통과로 세지 않는다).

| marker | 뜻 | 필요한 것 |
| --- | --- | --- |
| `integration` | 서버를 실제로 띄우거나(Streamable HTTP, stdio) 여러 계층을 함께 거친다 | 없음(기본 실행에서 돈다). 일부는 아래 환경변수 |
| `engine` | 실제 루미 엔진·검출 환경(별도 Python 프로세스) | `LUMI_B2_PYTHON` 또는 `lumi-engine-venv`, CNN은 `LUMI_DETECTOR_PYTHON` |
| `openai` | 실제 유료 생성 API(현재는 선택 백엔드 Gemini 1개. 실제 OpenAI를 부르는 테스트는 없다) | `LUMI_TEST_GEMINI=1`, `GEMINI_API_KEY` |
| `neo4j` | 실제 Neo4j AuraDB 읽기 확인(쓰기 없음) | `LUMI_NEO4J_LIVE_TESTS=1`, 루트 `.env`의 `NEO4J_*` |
| `pdf` | 팀에서 받은 PDF 원문·색인 | `LUMI_TEST_PDF_DIR`, `LUMI_TEST_PDF_RAG_DIR` |
| `gpu` | GPU(루미 1.2 CUDA) | 현재 해당 테스트 없음(자리만 등록) |

고르기: `-m engine`(엔진만), `-m "engine or integration"`, `-m "not integration"`(빠른 단위 테스트만).

## 4. 선택 테스트 켜는 법

환경변수는 테스트를 실행하는 창에서만 설정한다. 값(키·경로)은 커밋하지 않는다.

| 환경변수 | 켜지는 테스트 | 비용 |
| --- | --- | --- |
| `LUMI_B2_PYTHON` = 엔진 환경 `python.exe` | 웹 실제 엔진 측정·시간축 보정·파이프라인 계약(`test_measurements`, `test_lumi11_temporal`, `test_pipeline_adapter`). 루트 `test_kg_values`는 비워도 `lumi-engine-venv`를 쓴다 | 없음(CPU) |
| `LUMI_DETECTOR_PYTHON` = torch·torchvision·cv2가 있는 Python | CNN 검출기·Grad-CAM, CNN을 쓰는 실제 MCP 파이프라인(엔진 환경에는 torchvision이 없어 기본은 건너뜀) | 없음(CPU) |
| `LUMI_CNN_WEIGHTS` = `best_8class.pt` 경로 | 실제 가중치 CNN(가중치는 저장소에 없다) | 없음 |
| `LUMI_PIPELINE_TEST_PYTHON` = 루트 환경 `python.exe` | 웹 테스트가 실제 루트 MCP 서버를 띄워 설명 파이프라인을 확인(VLM은 가짜) | 없음 |
| `LUMI_TEST_GEMINI=1` + `GEMINI_API_KEY` | 실제 Gemini 장면 설명 1회 | **유료 API 호출** |
| `LUMI_NEO4J_LIVE_TESTS=1` + `NEO4J_*` | AuraDB 그래프가 스냅샷과 같은지(읽기만) | 클라우드 DB 접속 |
| `LUMI_TEST_PDF_DIR` = PDF 폴더, `LUMI_TEST_PDF_RAG_DIR` = 색인 폴더 | PDF 버전·구절 범위, 실제 PDF 색인 검색 | 없음 |

예(로컬 엔진·통합 테스트, 모두 무료):

```powershell
$env:LUMI_B2_PYTHON = "$env:USERPROFILE\lumi-engine-venv\Scripts\python.exe"
$env:LUMI_PIPELINE_TEST_PYTHON = "$env:USERPROFILE\lumi-venv\Scripts\python.exe"
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q -m "engine or integration"
& "apps\web_player\.venv\Scripts\python.exe" -m pytest -q apps\web_player\tests -m "engine or integration"
```

## 5. 실제 API 호출·비용

- 기본 실행은 **실제 OpenAI·Gemini·Neo4j를 부르지 않고 비용이 들지 않는다.** 루트 `tests/conftest.py`가 키 관련
  환경변수를 지우고, 가짜 전송 계층을 넘기지 않은 OpenAI 요청을 네트워크로 나가기 전에 막는다(테스트 실패로 멈춤).
  웹은 OpenAI를 직접 부르지 않는다(`test_the_web_never_calls_openai_or_the_old_mcp`).
- 비용이 드는 테스트는 위 표의 환경변수를 직접 켰을 때만 돈다.

## 6. 테스트 데이터

- 영상은 저장소에 없다. 테스트가 FFmpeg `lavfi`로 짧은 합성 영상(색·깜빡임·줄무늬)을 임시 폴더(한글 경로 포함)에 만든다.
  FFmpeg는 `imageio-ffmpeg`에 들어 있다. ffprobe가 필요한 일부 테스트는 PATH나 `LUMI_B2_FFMPEG_DIR`에 없으면 건너뛴다.
- 실행 중 데이터(엔진 결과 캐시·작업 잠금, 영상 식별값 기록)는 테스트용 임시 폴더에 둔다. 저장소 `data/`를 건드리지 않는다.
- `tests/fixtures/`에는 가짜 또는 배포 가능한 데이터만 둔다. PDF 원문·색인 DB·가중치·실제 `.env`는 넣지 않는다.

## 7. 기본 실행에서 건너뛰는 테스트

| 테스트 | 건너뛰는 조건 |
| --- | --- |
| `explanation/test_local_hazard_service.py` 기호 링크 1개 | Windows 계정이 기호 링크를 만들 수 없음 |
| CNN 검출기·Grad-CAM·CNN 파이프라인 7개(`engine`) | `LUMI_DETECTOR_PYTHON`에 torchvision이 있는 Python이 없음 |
| 실제 Gemini 1개(`openai`) | `LUMI_TEST_GEMINI` 없음 |
| 실제 Neo4j 2개(`neo4j`) | `LUMI_NEO4J_LIVE_TESTS` 없음 |
| PDF 4개(`pdf`) | PDF 원문·색인 없음 |
| 웹 실제 엔진 13개(`engine`) | `LUMI_B2_PYTHON` 없음 |
| 웹 실제 루트 MCP 서버 1개(`integration`) | `LUMI_PIPELINE_TEST_PYTHON` 없음 |

## 8. 이력

이 테스트는 디렉터리 재구성 전 개발 커밋 `80b63c0`의 테스트를 지금 구조로 옮긴 것이다. 검증 의도와 assertion은 그대로 두고
import·경로만 바꿨다. 삭제된 PySide6 플레이어 화면 전용 테스트는 옮기지 않았고, 그 안의 서비스 동작(HTTP 전체 분석 흐름,
영상 전체·여러 장면 질의, 공개 Tool 12개 확인)은 지금 인터페이스(MCP 클라이언트·Tool) 대상으로 옮겼다.
결과 기록: [docs/evaluation/validation_status.md](../docs/evaluation/validation_status.md).
