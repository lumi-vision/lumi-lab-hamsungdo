# LUMI MVP 실제 검증 결과

> 최신 변경 검증: **영상 전체·복수 장면 에이전틱 RAG — 2026-12-02** 절입니다. 아래 이전 단계 기록은 당시 구현에 대한 기록입니다.
> 현재 구현 범위와 실행 방법은 `TEAM_HANDOFF.md`에서 확인합니다.

## PDF 색인 재생성과 실제 색인 테스트 — 2026-12-07 (미해결 기록)

FLA(Binnie 2002)·HAR(Harding 2010) PDF를 등록한 뒤(`config/pdf_evidence.json`, 커밋 `0b54d48`) 색인을 다시 만들었다.

- 원문 확인: 두 PDF의 sha256이 `pdf_evidence.json`의 값(`4d6202d3fc48…`, `a0cc6a5d317f…`)과 일치.
- 결과: **구절 10개, 위험 유형 7종 모두 연결.** `PDF-FLA-1-1`·`FLA-2-1`(빠른 장면 전환·교집합), `PDF-HAR-1-1`·`HAR-2-1`(정적 공간 패턴), 기존 `PDF-ITU-1~6`.

실제 색인으로 `tests/test_pdf_rag.py`를 실행한 결과(`LUMI_TEST_PDF_RAG_DIR=data/hazard_subtitles/pdf_rag`): **4 passed, 1 failed.**

- 실패: `test_agent_adds_missing_definition_from_the_real_pdf_index`
  (`tests/test_pdf_rag.py:144`, `assert required not in context["sources"]`).
  이 테스트는 첫 검색 결과에 `PDF-ITU-1-1`이 없고 에이전트가 추가 검색으로 가져오는 흐름을 가정하는데, 첫 검색 결과에 이미 `PDF-ITU-1-1`이 들어 있다.
- **원래 있던 문제다.** FLA·HAR 추가 전 커밋(`251e6f5`)의 `pdf_evidence.json`으로 ITU 구절 6개만 색인해 같은 테스트를 돌려도 똑같이 실패했다. 이번 PDF 추가로 생긴 문제가 아니다.
- 지금은 고치지 않았다. 이 테스트는 `LUMI_TEST_PDF_RAG_DIR`가 없으면 건너뛰므로 기본 `pytest -q` 결과에는 나타나지 않는다.

## 영상 전체·복수 장면 에이전틱 RAG — 2026-12-02

현재 분석 ID를 채팅에 전달하고, Gemini가 질문과 도구 반환값을 보고 `summarize_video`, `read_scenes`, `search_evidence`, `finish` 중 다음 동작을 선택합니다. 각 읽기 전용 도구는 MCP의 `ask_hazard_question` 내부에서 실행합니다. 도구 선택·인자·결과 요약을 채팅에 표시하고, 반환값 전체는 `agent_steps`에 포함합니다.

관련 검사 **63 passed in 28.57s**:

- `tests/test_video_chat.py`, `test_hazard_chat.py`, `test_pdf_rag.py`, `test_rag_generator.py`, `test_rag_flow.py`, `test_mcp_integration.py` 실행.
- 모델 선택은 Gemini HTTP 어댑터의 테스트 응답을 사용했습니다. 전체 집계 결과를 읽은 뒤 장면 비교와 근거 검색으로 이어지는 흐름, 선택한 장면만 조회하는 다른 흐름, 잘못된 인자 수정, 중복 요청 중단, 미조회 출처 거부를 확인했습니다.
- 같은 구간의 중복 유형을 한 번씩 집계하고 공동 최다 유형을 보존합니다. 비교 가능한 측정 기록에만 수치 차이를 계산합니다. 과거 기록에 측정값이 없으면 차이를 생성하지 않습니다.
- offscreen 채팅 UI의 전체 영상 ID 전달·복수 장면 입력·조회 기록 표시와 실제 로컬 MCP HTTP 서버의 도구 스키마·기존 플레이어 흐름을 검증했습니다.
- 설치된 PDF 색인과 로컬 임베딩 모델을 사용하는 실제 검색 검사도 포함합니다.

저장된 실제 영상 기록을 읽는 별도 오프라인 검증에서는 휘도 플래시 2구간(0–2.6초, 7.633–9.033초)을 집계했습니다. 저장된 판정창끼리의 차이는 전이 횟수 0회, 최소 변화 면적 +16.7609%p, 최대 간격 -166.67ms였습니다. 문헌 검색에서 `휘도 플래시 → O01 → ITU-2 → PDF-ITU-3-1` 및 Jordan PDF 문단 경로를 반환했습니다. 이 수치는 전체 구간의 최대 위험도나 개인 위험률을 뜻하지 않습니다.

실제 Gemini 생성 검증은 이 실행 환경에서 연결 실패/응답 시간 초과로 완료하지 못했습니다. 따라서 위 모델 선택·생성 테스트의 통과를 실제 Gemini 답변 품질 검증으로 해석하면 안 됩니다. 서버·플레이어를 재시작한 뒤 실제 연결 환경에서 확인할 질문:

> 이 영상에서 가장 많이 검출된 위험 유형을 찾아서, 처음과 마지막 장면의 측정값을 비교하고 왜 검출됐는지 문헌 근거도 알려줘.

최초 MCP 검사에서는 격리 환경의 임시 폴더 경로가 하위 프로세스에 전달되어 파일 저장에 실패했습니다. 명시적인 검증용 임시 경로로 재실행한 위 63개 검사는 모두 통과했습니다. 검증에는 기존 분석 DB의 복사본을 사용했고 새 위험 분석이나 이미지 업로드는 실행하지 않았습니다.

## 팀 공유 스냅샷 — 2026-11-29

대상 저장소는 **lumi-vision/lumi-lab-hamsungdo**다.
일반 장면 설명 Agent와 현재 폴더의 위험 자막·유형 RAG·장면 질문·PDF 검색 구현을 포함한다.
외부 LUMI 엔진의 출처·고정 버전과 로컬 연결 범위는 `vendor/lumi/SOURCE.md`와 `TEAM_HANDOFF.md`에 구분했다.

### 실제 전체 테스트 결과

**202 passed, 2 skipped in 52.42s**.

- Windows / 메인 Python 3.13.14 / PySide6 6.12.0 / MCP SDK 2.3.0 / langchain-core 1.8.1
- 별도 검출 Python 3.14.6 / PyTorch 2.13.0+cpu / OpenCV 5.0.0 / NumPy 2.4.6 / pandas 3.0.3
- 실제 FFmpeg 합성 영상, 고정 버전 위험 엔진 프로세스, 로컬 MCP HTTP, UI·타임라인,
  측정값·RAG·장면 질문·서버 시작 확인을 포함한 현재 테스트 모음 실행
- Gemini API 키는 테스트 프로세스에서 비워 두었다. 이번 공유 검증에서 실제 AI 호출·사용자 영상 업로드는 수행하지 않았다.
- 기본 UI 검증은 offscreen 모드다. 이번 작업에서 별도 네이티브 창 전체 수동 검사를 반복한 것은 아니다.

건너뛴 항목:

1. `tests/test_local_hazard_service.py` 심볼릭 링크 검증: Windows 계정에 링크 생성 권한이 없음.
2. `tests/test_pdf_rag.py::test_local_model_all_topics_and_scene_evidence`: 선택 실행 변수
   `LUMI_TEST_PDF_RAG_DIR` 미지정. PDF 명세·색인 미설치 시 대체 경로 검증은 실행됨.

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:QT_QPA_PLATFORM = "offscreen"
$env:GEMINI_API_KEY = ""
$env:GOOGLE_API_KEY = ""
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -B -m pytest --basetemp "<검증용 폴더>" -p no:cacheprovider -q
```

팀 문서·설정 예제·제외 규칙을 정리했으며 애플리케이션 분석 로직은 이번 업로드 작업에서 변경하지 않았다.
이 테스트 통과가 실제 AI 설명 품질·위험 검출 정확도나 의료적 안전성을 입증하는 것은 아니다.

## ChatPromptTemplate 적용 (2026-11-18)

- `langchain-core==1.8.1`을 설치하고 RAG 지시문·검색 자료를 `ChatPromptTemplate.format_messages`로 구성합니다.
- 생성 메시지를 기존 Gemini `systemInstruction`·`contents` 필드에 넣고 기존 HTTP 호출 경로를 사용합니다.
- 템플릿 전환 전의 실제 요청 기록과 새 요청 본문이 동일함을 검증했습니다. 프롬프트 버전·캐시 키를 유지합니다.
- 검색 원문 안의 JSON 중괄호·템플릿처럼 보이는 문자열이 그대로 사용자 자료에 남고 시스템 지시로 이동하지 않는지 검증했습니다.
- 전체 자동 검사 **196 passed, 1 skipped in 45.83s**. 제외 1건은 Windows 심볼릭 링크 생성 권한입니다.
- 패키지 의존성 검사 `pip check` 통과. 이번 변경 검증에 실제 Gemini API 추가 호출은 없습니다.

## 위험 유형 설명 RAG (2026-11-18)

- JSON 그래프에서 유형 정의·출처를 검색하고, 실제 Gemini 입력에 검색 원문과 출처 ID를 전달합니다.
- 모델 출력의 유형명·길이·구조·인용 출처 ID를 검증합니다. 개별 구간 판정 원인은 생성하지 않습니다.
- 검색 자료·실제 요청 본문·검증된 답변·상태를 `rag_traces/<기록ID>.json`에 남깁니다. API 키·영상 경로·이미지는 유형 RAG 기록에 포함하지 않습니다.
- 실제 로컬 MCP에서 `적색 플래시` 설명을 생성했습니다. 최초 새 요청 **1회**, 반복 새 요청 **0회**, 같은 기록 ID 재사용을 확인했습니다. 예시는 `tests/fixtures/rag_trace_example.json`입니다.
- 다른 영상에서도 같은 유형·자료·모델·프롬프트의 생성 결과를 재사용합니다. 자료 변경 시 해당 RAG 캐시가 갱신됩니다.
- 기존 완료 영상의 위험 검출·이미지 분석을 반복하지 않고 필요한 RAG만 생성하는 경로를 검증했습니다.
- 플레이어의 생성 상태·출처·검색 원문·기록 표시와 Seek·토글 시 추가 호출이 없는 동작을 검증했습니다.
- 자동 테스트 전체 **194 passed, 1 skipped in 37.28s**. Windows 심볼릭 링크 생성 권한이 필요한 항목 1개는 건너뛰었습니다.
- 마지막 캐시 응답 표시 수정 후 RAG 흐름·실제 HTTP MCP 통합 검사 **16 passed in 10.19s**.
- 자동 테스트는 가짜 생성 응답을 사용합니다. 위 실제 Gemini 1회 검증은 별도로 실행했습니다.
- 자유로운 생성 문구 전체의 의미적 충실성을 자동으로 증명하는 단계는 포함하지 않습니다.

사용 방법과 범위는 `HAZARD_TYPE_KNOWLEDGE.md`를 참고하세요.

## JSON 위험 유형 지식그래프 프로토타입 (2026-11-18)

- `config/hazard_knowledge.json`에 7종 유형·쉬운 설명·고정 버전 출처를 저장했습니다.
- 실제 연결은 `HazardType → HAS_DEFINITION → Definition → SUPPORTED_BY → Source`입니다.
- 개별 구간의 판정 원인을 생성하지 않고 `scope=type_meaning`의 유형 의미만 제공합니다.
- 기존 자막 결과에 설명을 추가하며, 완료된 캐시에서도 최신 JSON을 다시 조회합니다. 자막·검출 시각은 변경하지 않습니다.
- 플레이어는 현재 예고·위험 구간의 유형을 별도 영역에 표시합니다. 겹침·Seek·영상 변경·미등록·빈 결과·이전 응답 형식을 검증했습니다.
- JSON이 없거나 손상됐을 때 자막을 깨뜨리지 않고 설명 자료를 불러올 수 없다는 안내를 반환합니다.
- 새 MCP 도구 `get_hazard_type_explanations`를 실제 로컬 HTTP에서 검증했습니다.
- 전체 **149 passed, 1 skipped in 48.02s**. 건너뛴 항목은 Windows 심볼릭 링크 생성 권한입니다.
- 유형 설명 기능과 이번 검증에는 실제 Gemini/임베딩 API 호출이 없습니다.

구조·수정 방법은 `HAZARD_TYPE_KNOWLEDGE.md`를 참고하세요.

## 실제 GitHub 루미 자동 검출 연결 (2026-11-17)

- 원본 저장소 `lumi-vision/lumi-lab-rockrovks`의 `Fullscreen/A1/vdcorefs`를 버전 `8f70d413b7cece00bf310158c836dff6dc46359f`로 내려받았습니다.
- 별도 `lumi-detector-venv` 환경의 PyTorch 2.13.0 CPU와 OpenCV 5.0.0.93으로 실제 엔진을 실행합니다.
- 영상 선택 후 로컬 위험 검출→대표 이미지→짧은 장면 설명→3초 전 경고가 자동으로 이어집니다. 기본 UI에 JSON 선택은 없습니다.
- 실제 `델마.mp4` 194프레임 분석 및 실제 MCP 경로 실행 완료: 검출 위험 0개, 자막 0개.
- 합성 정지 영상은 위험 0개, 합성 전체 화면 깜박임 영상은 원본 엔진의 `교집합` 유형으로 검출했습니다.
- 기존 2.5 Flash-Lite는 실제 API에서 신규 사용자 이용 불가(404)를 반환했습니다. 제공업체가 안내한 3.5 Flash-Lite로 변경했습니다.
- 합성 검은 이미지 1장에 대한 실제 3.5 Flash-Lite 설명 응답을 확인했습니다. 추론 수준 minimal·출력 상한 128토큰입니다.
- 자동 테스트 전체 **129 passed, 1 skipped in 36.63s**. 건너뛴 항목은 Windows 심볼릭 링크 생성 권한입니다.
- 실제 실행 서버에서 `ready=true`, `auto_detection=true`, `detector_device=cpu`, `model=gemini-3.5-flash-lite`를 확인했습니다.

아래 JSON 입력 단계의 검증 기록은 이전 구현에 대한 기록입니다.

## 로컬 MCP 위험 경고 자막 (2026-11-17)

전체 테스트: **122 passed, 1 skipped in 34.86s**.
건너뛴 1건은 현재 Windows 계정의 심볼릭 링크 생성 권한이 없어 실행하지 못한 경로 이탈 테스트입니다.
일반 허용 폴더·확장자·원본 파일 변경 검사는 통과했습니다.

- 실제 합성 MP4에서 대표 JPEG를 추출하고 픽셀·크기·영상 메타데이터를 확인했습니다.
- 위험 시각 보존, 3초 전 카운트다운, 겹침, 종료 시각 제외, JSON/SRT, 캐시·재시작·한도·취소를 확인했습니다.
- 실제 Streamable HTTP MCP에서 새 위험 자막 도구 검색·스키마·작업·결과 조회를 확인했습니다.
- 플레이어 JSON 선택·현재 영상 식별·다른 영상 결과 차단·Seek·종료 시 서버 작업 취소를 확인했습니다.
- 기존 장면 설명·영상 재생 테스트도 통과했습니다.

현재 로컬 MCP는 **http://127.0.0.1:8000/mcp**에서 실행하고 연결을 확인했습니다.
위험 자막 설정 준비 상태는 `ready: true`, 모델은 `gemini-2.5-flash-lite`,
일일 설명 요청 사용 횟수는 **0**이었습니다. 모델은 추론 예산 0·최대 출력 128토큰으로 설정합니다.
서버는 영상을 업로드하거나 삭제하지 않고 로컬 원본을 직접 읽습니다.

자동 테스트는 가짜 Gemini 응답을 사용했습니다. **실제 Gemini API 호출은 없으며 실제 설명 품질·계정 권한은 미검증**입니다.
사용자가 확인한 결제 미연결 Free Tier 프로젝트를 사용하는 설정이며, API 키만으로 결제 상태를 검증하지는 못합니다.
루미 검출 결과는 현재 JSON으로 불러옵니다. 검출 모델 실행을 플레이어에 직접 연결한 단계는 아닙니다.

명령: `python -B -m pytest -q -p no:cacheprovider`

검증일: **2026-11-16 (Asia/Seoul)**

## 환경

| 항목 | 실제 사용 버전 |
| --- | --- |
| 운영체제 | Windows, win32 / x64 |
| Python | 3.13.14 |
| MCP Python SDK | 2.3.0 |
| PySide6 / Qt | 6.12.0 |
| Pydantic | 2.14.3 |
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 |
| imageio-ffmpeg | 0.8.1 |
| 번들 FFmpeg | 9.0.2 |

공식 PyPI 버전과 설치된 `Client`, `MCPServer`, `list_tools`, `run`,
`streamable_http_app`의 실제 시그니처를 확인했습니다.
시스템 FFmpeg·FFprobe가 없는 환경에서 번들 FFmpeg로 전처리를 검증했습니다.

## 최종 결과

전체 테스트: **45 passed in 19.00s**, 실패·건너뜀 없음.

| 테스트 파일 | 통과 수 | 검증 내용 |
| --- | ---: | --- |
| `tests/test_jobs.py` | 18 | 상태 변화, 캐시·파일 변경·옵션·버전 분리, 경로 정책, 취소 경쟁 상태, 재시작, 오류 저장, 캐시 복구, SQLite 연결 종료 |
| `tests/test_media.py` | 7 | 실제 MP4 메타데이터·JPEG 추출, 한 프레임 영상, FPS 누락, 지속 디코딩 오류, 프로세스 취소·시간 초과 |
| `tests/test_schemas.py` | 7 | 자막 범위·정렬·JSON, 영상 식별자, 알 수 없는 옵션 거부 |
| `tests/test_timeline.py` | 2 | 경계·공백·Seek·다른 영상 차단, 밀리초 시간 표시 |
| `tests/test_player.py` | 8 | 실제 Qt 재생·일시정지·정지·Seek·시간, 볼륨, 자막 토글, 영상 변경, 서버 오류와 작업 스레드 종료 |
| `tests/test_mcp_integration.py` | 3 | 실제 HTTP 도구·스키마·캐시·취소, 연결 실패, 데스크톱에서 서버까지 전체 흐름 |

전체 실행에는 다음 명령 형식을 사용했습니다. 임시 가상환경과 테스트 출력 경로는
자동화 환경의 쓰기 가능한 짧은 경로로 지정했습니다.

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:QT_QPA_PLATFORM = "offscreen"
& "$env:TEMP\lumi-venv\Scripts\python.exe" -B -m pytest --basetemp "<검증용 폴더>" -p no:cacheprovider -q
```

추가 Windows 네이티브 창 검증:
**`test_desktop_full_workflow_over_http` 1 passed in 7.25s**.
이것은 위 45개 중 한 시나리오를 Windows 화면 모드에서 재실행한 결과입니다.

1. 별도 Python 프로세스로 실제 MCP HTTP 서버를 실행했습니다.
2. FFmpeg로 12초 테스트 영상을 생성하고 플레이어에서 열었습니다.
3. 연결 상태와 영상 길이·식별자를 확인했습니다.
4. 재생 버튼을 클릭하고 시간 진행 및 **유효한 디코딩 영상 프레임 수신**을 확인했습니다.
5. 일시정지 후 분석 버튼을 클릭해 서버에서 Mock 자막 3개를 받았습니다.
6. 6.5초 Seek에서 구간 2, 1초 Seek에서 구간 1이 선택되는지 확인했습니다.
7. 자막 OFF/ON과 볼륨 35%를 확인하고 정지·작업 스레드 종료까지 검증했습니다.

Windows 네이티브 화면의 한글, 버튼, 자막, 진행률과 레이아웃을 확인했습니다.
`QWidget.grab()`은 네이티브 영상 표면을 포함하지 않아 저장된 창 이미지에서 영상 부분이
검게 나올 수 있습니다. 영상 디코딩 여부는 QVideoSink의 유효 프레임으로 별도 확인했습니다.

`pip check`: **No broken requirements found.**

## 검증 중 발견하고 수정한 문제

- FFmpeg 코덱의 `0x...` 식별자를 해상도로 오인하던 파서를 수정했습니다.
- 한 프레임·저 FPS 영상에서 마지막 프레임 이후로 Seek해 이미지가 생성되지 않는 경우를 처리했습니다.
- FFmpeg 9의 JPEG 픽셀 형식을 명시하고, 디코딩 실패 재시도를 제한하며 마지막 오류를 보존했습니다.
- 취소 직후 늦은 DB 쓰기가 완료 상태로 덮어쓰는 경쟁 상태를 차단했습니다.
- 작업이 실행되기 전 취소되면 메모리 중복 요청 항목이 남는 문제를 수정했습니다.
- 같은 파일 경로의 영상이 교체된 경우 이전 디코더 영상에 새 자막이 붙지 않도록 했습니다.
- 손상된 캐시, 삭제된 프레임과 JSON 내보내기를 복구하도록 했습니다.
- SQLite 연결을 명시적으로 닫고, 서버 연결 실패와 도구 입력 거절을 구분했습니다.
- 네이티브 Qt 테스트에서 `QTest.qWait`가 Python 작업 스레드를 굶기는 경우가 있어 테스트의 대기 루프에서
  이벤트 처리 후 Python 실행권을 명시적으로 양보했습니다. 수정 후 네이티브 시나리오가 통과했습니다.

## 실행 환경에서의 제한과 해결

- OneDrive 프로젝트 폴더에 가상환경과 실행 결과를 쓰려는 일부 자동화 프로세스가 파일 생성에 실패했습니다.
  소스는 프로젝트에 유지하고 검증용 환경·데이터는 쓰기 가능한 임시/검증 폴더로 지정했습니다.
- 깊은 경로에 설치한 PySide6는 Windows 경로 길이 제한으로 실패해 짧은 경로에 다시 설치했습니다.
  README도 짧은 가상환경 경로를 안내합니다.
- 이 자동화 샌드박스는 Windows asyncio의 loopback 소켓 생성에서 대기할 수 있어,
  로컬 소켓·FFmpeg·Qt 검증은 허용된 호스트 실행으로 수행했습니다.
  일반 사용자가 프로그램을 관리자 권한으로 실행해야 한다는 뜻은 아닙니다.
- 기본 전체 테스트는 offscreen이며 폰트 렌더링이 제한되어, 시각 검토는 별도 네이티브 Windows 모드에서 했습니다.

## 검증 범위의 한계

테스트 영상은 짧은 합성 MPEG-4 MP4입니다. 모든 코덱·긴 영상·손상 파일·GPU 드라이버 조합을
전수 검증하지 않았습니다. 실제 VLM·Colab·PSE·영상 보정은 구현 또는 검증 대상이 아닙니다.
대표 프레임은 균등 샘플이며 의미 기반 장면 검출은 없습니다.

테스트용 서버와 창은 검증 종료 시 닫았습니다. 사용자 영상·인증 정보·외부 AI 서비스는 사용하지 않았습니다.

## 실제 사용자 실행 연결 수정 — 2026-11-16

사용자 연결 실패 보고 후 확인한 결과, 8000번 서버가 실행되지 않았고 README의
`%USERPROFILE%\lumi-venv`도 설치되지 않은 상태였습니다. 기본 OneDrive `data` 경로에서는
`sqlite3.OperationalError: unable to open database file`로 실제 서버 기동이 실패했습니다.
앞선 임시 경로 테스트 결과만으로 사용자 실행 준비까지 완료된 것은 아니었습니다.

수정 및 실제 확인 결과:

- README와 동일한 사용자 홈 가상환경에 의존성을 설치했습니다.
- 이 PC의 `.env` 저장 경로를 `${LOCALAPPDATA}/LUMI/data`로 지정해 SQLite 생성·서버 초기화를 확인했습니다.
- 해당 환경에서 전체 테스트를 다시 실행해 **45 passed in 17.79s**를 확인했습니다.
- 실제 `http://127.0.0.1:8000/mcp`에서 `player.check_connection`을 두 번 실행했습니다.
  `connected: true`, 도구 5개, `scene_caption`, `mock-v1` 응답을 확인했습니다.
- 플레이어를 실제 실행하고 Windows 접근성 트리에서 상단 `MCP 연결됨`과
  하단 `MCP 연결됨 · mock-v1`을 확인했습니다.
- `start-server.cmd`, `start-player.cmd` 실행 파일과 MCP 연결 확인 CLI를 추가했습니다.

이 연결 확인 이후에는 **실제 사용자 서버와 플레이어를 실행 상태로 유지**했습니다.
브라우저의 `/mcp`는 웹 화면이 아니라 MCP 프로토콜 주소이므로 플레이어나 연결 확인 CLI로 확인합니다.

## Gemini Scene Caption Agent v2 — 2026-11-16

사용자가 외부 프레임 전송과 Gemini API 연결을 선택하고 PC의 `.env`에 API 키를 설정한 뒤 검증했습니다.
키 값은 출력하거나 결과·캐시에 저장하지 않았습니다.

### 자동 테스트

**101 passed in 29.70s**, 실패·건너뜀 없음.
자동 테스트는 실제 Google API를 호출하지 않습니다.

- 기존 재생·자막·캐시·취소·경로·HTTP 통합 검증
- 실제 합성 컷 영상의 장면 전환 시각과 장면별 JPEG 색상 검증
- 최대 구간 길이·최소 컷 간격·프레임 예산·한 프레임 영상·취소 검증
- Gemini 이미지 요청·구조화 JSON·장면 ID·잘못된 응답·인증/한도/시간 초과·취소·비밀값 보호
- 실제 외부 MCP HTTP 서버 호출, 도구 이름 충돌 분리·허용 목록·스키마·페이지 검색·장애 격리
- 130개 장면의 외부 MCP 배치 전송과 누락 없는 로컬 타임라인 매핑
- Agent의 실제 FFmpeg → Gemini 테스트 전송 → 결과·실행 이력·캐시 전체 흐름
- 키 미설정 시 Mock으로 바꾸지 않는 동작과 영상 재생을 유지하는 UI

### 실제 Gemini API 검증

`server.verify_ai --live`를 실행했습니다. 사용자 영상은 전송하지 않았습니다.
빨강/파랑 합성 MP4의 두 대표 프레임으로 **실제 Gemini API**를 호출했습니다.

| 항목 | 결과 |
| --- | --- |
| 모델 | `gemini-4-hydrogen` |
| 실제 API 결과 | `live_gemini: true`, `is_mock: false` |
| 장면 1 | 0~1520ms, 붉은색 단색 화면으로 설명 |
| 장면 2 | 1520~3040ms, 파란색 단색 화면으로 설명 |
| 실행 도구 | `local::probe_video` → `local::detect_scenes` → `local::extract_scene_frames` → `gemini::describe_frames` → `local::validate_captions` |

전환 시각은 실제 인코딩된 프레임 타임라인의 1520ms입니다.
Provider는 모델에게 시간을 만들게 하지 않고, 반환된 장면 ID의 설명을 원본 구간에 연결했습니다.
이 합성 영상 검증은 실제 모델 연결을 확인하며, 일반 영상 설명의 정확도를 전수 평가한 것은 아닙니다.

### 실제 운영 서버

기존 LUMI 서버임을 포트 소유 프로세스에서 확인한 뒤 새 버전으로 재시작했습니다.
`http://127.0.0.1:8000/mcp`에서 다음 응답을 실제로 확인했습니다.

- `connected: true`, `provider: gemini`, `ready: true`, `caption_backend: gemini`
- 기존 5개 도구 및 새 `list_agent_tools` 도구, 총 6개
- `lumi-scene-caption-v2` Agent 실행 계획과 Gemini 설명 경로
- 아직 실제 외부 MCP 서버를 등록하지 않아 `external_tools: []`

새 Windows 플레이어에서 `MCP 연결됨`, `장면 설명 분석 · AI`, 최대 구간 3초와 프레임 한도 120을
확인했습니다. 사용자가 직접 선택·분석한 영상에서도 **분석 완료·자막 6개**와 실제 Gemini 설명 표시를
Windows UI에서 확인했습니다. 이 확인 중 사용자 재생이나 분석 버튼을 대신 조작하지 않았습니다.

외부 MCP 연결 기능은 실제 로컬 HTTP 테스트 서버로 검증했으며, 사용자의 별도 MCP 서버에 연결했다고
주장하지 않습니다. 설정 파일과 명시적 경로를 통해 추가할 수 있습니다.

### 구현 범위

현재 Agent는 명시적 설정에 따라 실행하는 오케스트레이터입니다.
범용 LLM 자율 도구 선택, PSE·보정·Colab 서버는 포함하지 않습니다.
장면별 정지 이미지 한 장을 분석하므로, 움직임·소리·대사까지 이해하는 전체 영상 분석과는 범위가 다릅니다.
컷 검출에는 FFmpeg 시각 변화 점수를 사용하며 페이드·의미 변화 감지가 완전하다고 보장하지 않습니다.
