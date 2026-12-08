# LUMI Player + Scene Caption Agent

> **팀 공유 · 함승도 작업:** 현재 구조·설치·MCP 도구·위험 검출 엔진 출처·구현 한계는
> [TEAM_HANDOFF.md](TEAM_HANDOFF.md)에 정리했습니다. 처음 확인하는 팀원은 이 문서부터 읽어주세요.

> **현재 서비스(웹플레이어, V2.5):** `web_player/`의 웹플레이어가 이 저장소의 루트 MCP 서버(`server.main`, 설명 파이프라인 `lumi_pipeline/`)를 씁니다. 위험 구간의 장면 설명, 건너뛰기 자막 문장, 챗봇 답변은 **OpenAI `gpt-4.1-mini`(Responses API)가 기본**입니다. 키는 루트 `.env`의 `OPENAI_API_KEY`에만 넣고, 하루 요청 한도(`LUMI_HAZARD_CHAT_DAILY_REQUESTS`, 기본 30)는 모든 요청을 함께 셉니다. Gemini는 `lumi_pipeline/config/pipeline.yaml`의 `vlm.backend: gemini`로 고를 수 있는 선택 백엔드입니다. 웹플레이어 변경과 실행 환경은 [web_player/SOURCE.md](web_player/SOURCE.md)에 있습니다.
>
> 아래 내용은 대부분 **옛 PySide6 플레이어** 안내입니다. PySide6 플레이어의 일반 장면 설명, 위험 경고 자막의 장면 설명, 위험 유형 설명 생성, 장면을 골라 묻는 질문(`job_id`·`event_id`)은 아직 Gemini(`LUMI_CAPTION_BACKEND=gemini`)를 씁니다. 장면을 고르지 않은 유형 질문은 웹 챗봇과 같은 설정(OpenAI 기본)을 따릅니다.

플레이어 상단의 **위험 유형 채팅**에서 “적색 플래시는 뭔가요?”처럼 일반 질문을 입력할 수 있습니다.
위험 분석 후에는 **이 장면 질문하기**, `@장면` 자동완성, “1번 장면은 왜 잡혔어?” 중 편한 방식으로 구간을 지정하세요.
장면 태그는 전송 전까지 편집할 수 있고 ×를 누르면 입력한 글은 유지됩니다. 태그만 보내면 기본 검출 이유를 설명합니다.
장면 답변은 저장된 판정창의 측정값과 루미 도서관에서 가져온 구현 기준·근거 카드(`config/hazard_research.json`)를 사용합니다.
자동 분석을 다시 실행하면 이전 결과에도 새 측정 기록을 만들 수 있습니다. AI를 사용할 수 없을 때는 검색된 근거를 표시합니다.

**로컬 위험 경고 자막 기능:** 영상을 열면 GitHub에서 가져온 루미 엔진으로 로컬 위험을 검출하고 대표 이미지로 짧은 설명을 만들고,
위험 시작 3초 전부터 표시합니다. [실행·설정 안내](LOCAL_HAZARD_SUBTITLES.md)를 참고하세요.
MCP는 이 PC의 `http://127.0.0.1:8000/mcp`에서 실행하며 영상 업로드가 필요하지 않습니다.

**위험 유형 설명 RAG (PySide6 플레이어):** [JSON 지식그래프](config/hazard_knowledge.json)에서 정의·출처를 검색해 Gemini에 전달하고,
생성 설명과 출처를 플레이어에 표시합니다. 최초 유형 생성에 API 요청이 발생하고 이후 캐시를 사용합니다.
[검색·생성 기록과 수정 방법](HAZARD_TYPE_KNOWLEDGE.md), [실제 RAG 검증 기록](examples/rag_trace_example.json)을 참고하세요.
RAG 프롬프트는 `langchain-core`의 `ChatPromptTemplate`으로 구성하고, 완성된 메시지를 Gemini API 요청으로 변환해 직접 호출합니다.
템플릿은 로컬에서 메시지를 만들며 AI를 호출하지 않습니다. 기존 요청 내용과 캐시는 유지합니다.
[프롬프트 구성·API 호출 역할 설명](HAZARD_TYPE_KNOWLEDGE.md#chatprompttemplate과-gemini-연결)에서 코드 흐름을 확인할 수 있습니다.

Windows용 PySide6 플레이어와 독립 실행되는 Streamable HTTP MCP 서버입니다.
**실제 장면 전환 감지 → 장면별 프레임 추출 → Gemini 설명 → 타임라인 검증 → 자막 표시**를 수행합니다.
명시적인 Mock 테스트 모드도 유지하며, 실제 AI 오류를 Mock 문구로 대체하지 않습니다.

## 빠른 시작

이 PC에는 사용자 홈의 `lumi-venv` 가상환경을 설치했습니다.
프로젝트 폴더에서 `start-server.cmd`를 실행하고, 서버 창을 유지한 채 `start-player.cmd`를 실행합니다.
이미 서버와 플레이어가 열려 있다면 중복 실행하지 않습니다.

1. 상단에 **MCP 연결됨**을 확인합니다.
2. 분석 패널에서 **gemini**와 모델 이름을 확인합니다. 키 미설정이면 분석 버튼만 비활성화됩니다.
3. 프로젝트의 `media` 폴더에 영상을 복사한 뒤 **영상 열기**로 선택합니다.
4. **장면 전환 감지**를 켜고 **장면 설명 분석 · AI**를 누릅니다.
5. 완료 후 재생하거나 Seek하면 해당 구간의 실제 AI 설명이 표시됩니다.

장면의 최대 길이는 기본 **3초**, 분석 프레임 한도는 기본 **120장**입니다.
장면 전환이 먼저 발생하면 해당 시점에서 구간을 나눕니다.
아주 짧은 컷은 기본 0.5초 간격으로 병합합니다. 전환 감지를 꺼도 실제 AI 모드에서는 최대 구간 길이로 나눕니다.
프레임 한도를 넘는 영상은 뒷부분을 생략하지 않고 오류로 알립니다.
긴 영상은 한도를 늘리거나 최대 구간 길이를 늘려 분석합니다. UI에서 최대 2,000장까지 설정할 수 있습니다.

**Gemini 분석은 외부 API 사용량이 발생합니다.** 대표 JPEG와 설명 요청만 전송하며 원본 영상·로컬 경로는 전송하지 않습니다.
자막은 실제 모델 응답이지만 항상 정확하다는 뜻은 아닙니다.
현재는 구간당 대표 정지 이미지 한 장을 사용하므로, 이미지에 보이지 않는 움직임·대사·사건을 추측하지 않게 요청합니다.

## 새 PC에 설치

Windows 10/11, Python 3.11 이상이 필요합니다. 검증 버전은 Python 3.13.14, PySide6 6.12.0, MCP SDK 2.3.0입니다.
PowerShell을 열고 README가 있는 프로젝트 폴더에서 실행합니다.

```powershell
python -m venv "$env:USERPROFILE\lumi-venv"
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pip install -r requirements.txt
Copy-Item .env.example .env
```

이미 `.env`가 있으면 복사 명령은 생략합니다.
깊은 폴더 안에 가상환경을 만들면 PySide6 설치가 Windows 경로 길이 제한에 걸릴 수 있어 짧은 경로를 사용합니다.
가상환경 활성화나 PowerShell 실행 정책 변경은 필요하지 않습니다.
FFmpeg가 PATH에 없으면 `imageio-ffmpeg`에 포함된 실행 파일을 사용합니다.
FFprobe가 있으면 JSON 메타데이터를 사용하고, 없으면 FFmpeg로 길이·해상도·FPS를 조회합니다.

## Gemini 설정 (PySide6 플레이어)

웹플레이어 서비스에는 필요하지 않습니다. 웹플레이어의 OpenAI 키는 루트 `.env`의 `OPENAI_API_KEY`입니다.

[Google AI Studio](https://aistudio.google.com/api-keys)에서 발급한 API 키를 **PC의 `.env`에만** 입력합니다.
키를 채팅에 보내거나 저장소에 커밋하지 않습니다. `.env`는 Git에서 제외합니다.

```dotenv
LUMI_CAPTION_BACKEND=gemini
LUMI_GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=여기에_본인_API_키
LUMI_MODEL_VERSION=
LUMI_AI_TIMEOUT=60
LUMI_SCENE_DETECTION=true
```

`LUMI_MODEL_VERSION`은 Gemini 모드에서 비워 둡니다.
실제 모델·API 주소·프롬프트 버전으로 Provider 버전과 캐시 식별자를 계산합니다.
기본 모델은 계정에서 실제 사용을 확인한 경량 모델 `gemini-3.5-flash-lite`입니다.
계정의 이용 가능 모델이 다르면 `LUMI_GEMINI_MODEL`을 변경합니다.
환경변수가 이미 설정되어 있으면 `.env`보다 우선합니다. 설정 후 서버와 플레이어를 재시작합니다.

키가 없으면 서버와 영상 재생은 동작하지만 **Gemini 준비 안 됨**으로 표시됩니다.
인증 실패·할당량 초과·모델 오류·잘못된 JSON 응답은 분석 실패로 표시하며, Mock 자막을 대신 생성하지 않습니다.

실제 API를 별도로 확인하려면 다음 명령을 실행합니다.
사용자 영상 대신 3초짜리 빨강/파랑 합성 영상만 생성·분석하며 **API 사용량이 발생합니다**.

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m server.verify_ai --live
```

## 실행과 연결 확인

첫 번째 PowerShell:

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m server.main
```

두 번째 PowerShell:

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m player.main
```

실제 MCP 연결 확인:

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m player.check_connection
```

기본 MCP 주소는 **http://127.0.0.1:8000/mcp**입니다.
이 주소는 웹 페이지가 아닙니다. 브라우저 GET 대신 플레이어나 연결 확인 CLI를 사용합니다.
CLI의 `connected: true`는 MCP 연결 성공이며, `capabilities.ready`가 AI 설정 준비 상태입니다.
서버 종료는 서버 터미널의 Ctrl+C, 플레이어 종료는 창 닫기입니다.
서버 연결이 끊겨도 영상 재생은 계속 사용할 수 있습니다.

## 영상 폴더와 저장 위치

```dotenv
LUMI_MCP_URL=http://127.0.0.1:8000/mcp
LUMI_HOST=127.0.0.1
LUMI_PORT=8000
LUMI_ALLOWED_DIRS=media;D:/Videos
LUMI_DATA_DIR=${LOCALAPPDATA}/LUMI/data
LUMI_MAX_CONCURRENT_JOBS=2
LUMI_FFMPEG=
LUMI_FFPROBE=
```

영상은 허용 폴더 안에 있어야 분석할 수 있습니다. 여러 폴더는 세미콜론으로 구분합니다.
다른 폴더의 영상도 재생할 수 있지만 분석은 거부합니다.
경로를 정규화하고, 실제 파일·확장자·허용 폴더 및 심볼릭 링크 이탈을 검사합니다.
폴더 설정의 상대 경로는 프로젝트 폴더 기준입니다.
이 PC는 OneDrive 프로젝트 폴더에 SQLite 파일 생성이 실패하여 로컬 앱 데이터 폴더를 사용합니다.
`${LOCALAPPDATA}`는 python-dotenv가 사용자 로컬 앱 데이터 경로로 확장합니다.

```text
LUMI/data/
├── lumi.sqlite3       # 원본 식별자, 작업 상태·단계, 옵션, 모델, 결과, UTC 생성/수정 시각
├── results/<key>.json # 완료 결과 내보내기
├── frames/<key>/     # 장면별 JPEG
└── verification/     # --live 실행 시 생성되는 합성 검증 자료
```

캐시에는 정규화된 경로·파일 크기·나노초 수정 시각, 기능, 옵션, 모델/프롬프트/엔드포인트/외부 MCP 설정과
파이프라인 버전을 반영합니다. 키 값 자체는 캐시나 결과에 넣지 않습니다.
완료된 작업만 재사용하며, 손상된 결과·사라진 프레임은 재분석하고 JSON 내보내기는 SQLite로 복구합니다.
Mock 결과와 실제 Gemini 결과는 분리됩니다.
전체 파일 내용 해시는 계산하지 않으므로 크기·수정 시각까지 보존한 변경은 구분하지 못합니다.

## Agent와 다른 MCP 연결

`server/agent.py`의 `AnalysisAgent`는 다음 이름 있는 도구를 계획·실행하고 결과를 검증합니다.

| 단계 | 도구 |
| --- | --- |
| 메타데이터 | `local::probe_video` |
| 장면 감지 | `local::detect_scenes` |
| 프레임 추출 | `local::extract_scene_frames` |
| 장면 설명 | `gemini::describe_frames` 또는 설정한 외부 MCP 도구 |
| 검증 | `local::validate_captions` |

일반 장면 설명의 `AnalysisAgent`는 **설정된 경로에 따라 실행하는 Agent**입니다. 위험 장면 채팅은 아래의 에이전틱 RAG 조회 루프를 사용합니다.
LLM이 임의의 외부 도구를 선택·실행하는 범용 자율 에이전트는 아닙니다.
외부 MCP의 도구 설명이나 이미지 안의 문구가 도구 실행 권한을 바꾸지 못합니다.
플레이어는 모델 구현을 모르며 동일한 `start_analysis → get_job_status → get_analysis_result` 계약을 사용합니다.

외부 MCP를 등록하려면 `config/mcp_servers.example.json`을 `config/mcp_servers.json`으로 복사하고 편집합니다.

```json
{
  "servers": [
    {
      "name": "vision",
      "url": "http://127.0.0.1:8100/mcp",
      "allowed_tools": ["describe_frames"],
      "timeout_seconds": 60,
      "bearer_token_env": null
    }
  ]
}
```

`.env`에서 등록 파일을 지정합니다.

```dotenv
LUMI_MCP_SERVERS_FILE=config/mcp_servers.json
```

여러 서버를 배열에 추가할 수 있습니다. 도구는 `vision::describe_frames`처럼 구분합니다.
각 서버의 검색 실패는 다른 서버와 구분해서 보고합니다.
원격 연결은 HTTPS를 사용하며 HTTP는 loopback에서만 허용합니다.
토큰이 필요하면 값 대신 토큰을 보관한 환경변수 이름을 `bearer_token_env`에 지정합니다.

등록만으로 Gemini 경로를 바꾸지는 않습니다.
장면 설명을 실제 외부 MCP로 보내려면 다음과 같이 명시적으로 경로를 선택합니다.

```dotenv
LUMI_CAPTION_BACKEND=mcp:vision:describe_frames
LUMI_REMOTE_MODEL_VERSION=내_원격모델_버전
LUMI_MODEL_VERSION=
```

`allowed_tools`에 없는 도구는 실행하지 않습니다.
원격 모델이나 프롬프트가 바뀌면 `LUMI_REMOTE_MODEL_VERSION`도 바꿔 캐시를 분리합니다.
기존의 임의 MCP가 자동으로 영상 설명 도구가 되는 것은 아닙니다.
현재 외부 설명 도구는 다음 계약을 구현해야 합니다. 다른 계약은 별도 어댑터를 추가합니다.

입력:
```json
{
  "frames": [
    {
      "scene_index": 0,
      "start_ms": 0,
      "end_ms": 1520,
      "timestamp_ms": 760,
      "mime_type": "image/jpeg",
      "image_base64": "..."
    }
  ],
  "language": "ko"
}
```

출력:
```json
{"captions":[{"scene_index":0,"text":"화면에 보이는 장면 설명"}]}
```

한 번에 최대 6장씩 전송하고, 모든 장면 ID의 응답을 확인합니다.
원격 도구는 설명만 반환하며 타임스탬프는 로컬 원본 구간으로 부여합니다.
실행한 단계와 도구는 결과의 `agent_trace`에 저장합니다.
추후 PSE 도구 등의 단계는 이 오케스트레이터와 공통 결과 계약에 추가할 수 있으며 현재 지원 기능으로 선언하지 않습니다.

## MCP 도구와 데이터 계약

공식 MCP SDK **2.3.0**의 `MCPServer`와 `Client`를 사용하며 stdio는 사용하지 않습니다.
입력·출력 JSON Schema는 실제 `tools/list` 응답으로 조회할 수 있습니다.

| 도구 | 역할 |
| --- | --- |
| `get_capabilities` | 지원 기능, 모델, Provider, 준비 상태, 설정 오류 |
| `list_agent_tools` | 로컬 실행 계획과 외부 MCP 도구·오류 검색 |
| `start_analysis(video_path, feature, options)` | 즉시 job_id·media_id·상태 반환 |
| `get_job_status(job_id)` | queued/running/completed/failed/cancelled, 진행률 0~100, 단계·오류 |
| `get_analysis_result(job_id)` | 자막·장면·메타데이터·프레임·실행 이력 |
| `cancel_analysis(job_id)` | 대기·실행 중 작업 취소 |

`options`: `scene_detection`, `scene_threshold`(기본 0.30), `min_scene_ms`(기본 500),
`max_scene_ms`(기본 3000), `max_frames`(기본 120, 최대 2000), `extract_frames`, `segment_ms`.
이전 클라이언트 호환을 위해 명시적으로 생성한 `AnalysisOptions()`는 전환 감지가 꺼져 있습니다.
현재 UI는 명시적으로 켜서 전달하고, 옵션을 생략한 서버 요청은 `LUMI_SCENE_DETECTION` 설정을 따릅니다.
`segment_ms`는 기존 Mock 균등 자막 모드에 사용합니다.

모든 시간은 정수 ms입니다. 자막은 `start_ms <= 재생 위치 < end_ms`에 표시합니다.
음수·겹침·영상 길이 초과·장면 시간축과 다른 AI 결과는 거부합니다.
완료 후 자막은 메모리에 보관하여 재생 시 서버에 반복 요청하지 않습니다.
영상 식별자와 UI 세대 번호로 다른 영상의 결과 표시를 차단합니다.

네트워크와 파일 식별은 전용 Qt 작업 스레드, FFmpeg는 취소 가능한 비동기 자식 프로세스에서 실행합니다.
분석 취소 시 실행 중인 로컬 처리와 API 대기도 취소합니다.
이미 전송된 외부 요청의 서버측 처리·사용량까지 되돌릴 수는 없습니다.

## Mock 모드

API 없이 통신과 UI만 시험할 때 명시적으로 선택합니다.

```dotenv
LUMI_CAPTION_BACKEND=mock
LUMI_MODEL_VERSION=mock-v1
```

서버와 플레이어를 재시작하면 버튼과 모든 생성 자막에 Mock 테스트임을 표시합니다.
실제 Gemini 모드에는 이 표시를 붙이지 않습니다.

## 구조와 확장 지점

```text
프로젝트 LUMI/
├── player/
│   ├── main.py, ui.py       # Qt 재생, 장면 설정, 준비 상태, 자막
│   ├── mcp_client.py        # 공통 MCP 계약
│   ├── check_connection.py  # 실제 MCP 연결 확인
│   └── timeline.py
├── server/
│   ├── main.py             # MCP 도구
│   ├── jobs.py             # 비동기 작업, SQLite, 캐시
│   ├── agent.py            # 계획·라우팅·실행·검증
│   ├── mcp_registry.py      # 외부 MCP 등록·검색·설명 어댑터
│   ├── media.py, scenes.py  # 메타데이터, 실제 전환 감지, 프레임
│   ├── verify_ai.py         # 명시적 실제 API 검증
│   └── features/
│       ├── scene_caption.py # Provider 인터페이스와 Mock
│       └── vlm.py           # Gemini REST
├── shared/                 # schemas.py, config.py, media_identity.py
├── config/                 # 외부 MCP 등록 예시
├── media/                  # 기본 영상 허용 폴더
├── tests/
├── start-server.cmd, start-player.cmd
├── requirements.txt, pyproject.toml, .env.example
└── README.md, TEST_RESULTS.md
```

새 모델은 `SceneCaptionProvider.generate(metadata, frames, options)`를 구현하고 `create_provider`에 등록합니다.
Colab은 로컬 경로를 읽을 수 없으므로 프레임 전달·인증을 구현한 MCP 서버와 설명 계약 어댑터를 연결합니다.
다른 분석 유형은 `shared/schemas.py`와 Agent 계획·도구 어댑터·유형별 UI를 함께 확장합니다.

현재 위험 검출은 `vendor/lumi`의 고정 버전 LUMI 엔진을 로컬 어댑터로 호출합니다.
위험 경고 자막·유형 RAG·장면 질문은 추가 구현되었으며 [팀 공유 문서](TEAM_HANDOFF.md)에 현재 범위를 정리했습니다.
위험 영역 탐지, 영상 보정, Colab 서버, 범용 LLM 자율 도구 선택은 구현하지 않았습니다.
영상 위 네이티브 오버레이는 백엔드별 안정성 문제로 영상 바로 아래 전용 자막 영역을 사용합니다.
컷 검출은 FFmpeg의 시각 변화 점수이므로 의미 기반 장면 구분이나 모든 페이드·전환을 보장하지 않습니다.
대표 프레임의 시각은 추출 요청 시각이며, VFR의 정확한 디코딩 PTS 보존은 후속 단계입니다.

## 검증

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q
```

자동 테스트는 합성 영상·가짜 API 응답과 실제 로컬 MCP 서버를 사용하므로 유료 Gemini를 호출하지 않습니다.
장면 컷 시각과 프레임 색상, 실제 Qt 재생·Seek·자막, Gemini 요청·오류·JSON,
다중 MCP 검색·권한·실제 HTTP 호출, 캐시·취소·재시작을 검증합니다.
실제 Gemini 검증은 별도의 `server.verify_ai --live`입니다.
최종 결과는 `TEST_RESULTS.md`에 기록합니다.

## 장면 채팅의 지식그래프 기반 PDF 검색

8개 출력 유형(동적 공간 패턴은 루미 1.1만)의 장면 질문에 **위험 유형 → 구현 기준 → 근거 카드 → PDF 문단**을 따라 원문을 검색합니다. 교집합은 휘도 플래시와 빠른 장면 전환의 두 기준으로 탐색을 확장합니다. 장면을 선택하면 검출 유형에서 시작합니다. 자유 질문에서는 유형 이름이나 다국어 E5-small 임베딩으로 시작 유형을 찾습니다. 그래프를 통해 도달한 문단을 SQLite에 보관한 벡터와 코사인 유사도로 정렬합니다.

채팅 답변 아래 **그래프 검색 경로**에서 기준·카드·문단 ID와 원문 페이지를 확인할 수 있습니다. 예를 들어 교집합 질문의 빠른 장면 전환 근거는 `교집합 → O02 → O03 → ITU-7 → PDF-ITU-4-1`로 표시됩니다. `config/hazard_research.json`의 기준 간 연결이나 기준에서 근거 카드로 이어지는 연결은 질문 시점에 읽습니다. PDF 문단을 다른 근거 카드에 연결하려면 색인을 다시 만듭니다.

**PySide6 플레이어의 영상 전체·여러 장면 에이전틱 RAG**에서는 현재 영상의 분석 ID를 매 질문에 전달합니다. Gemini가 질문과 각 조회 결과를 보고 다음 도구를 선택합니다. 로컬 MCP 서버의 `ask_hazard_question` 안에서 다음 읽기 전용 도구를 실행합니다.

- `summarize_video`는 저장된 모든 검출 구간을 유형별로 집계하고 첫·마지막 번호를 반환합니다. 복수 유형 구간은 각 유형에 한 번씩 셉니다. 같은 최다 건수의 유형도 모두 반환합니다.
- `read_scenes`는 지정 번호 또는 특정 유형의 첫·마지막 구간을 조회합니다. 채널·관계·간격 계산 방식이 같고 판정창이 하나씩 저장된 두 장면의 전이 횟수·최소 면적·간격 차이를 코드로 계산합니다.
- `search_evidence`는 위험 유형 → 기준 → 근거 카드 → PDF 문단을 탐색합니다. 모델이 관련 카드 ID를 지정해 빠진 정의나 조건을 추가로 찾을 수 있습니다.

예를 들어 “이 영상에서 가장 많이 검출된 유형을 찾고 그 유형의 첫·마지막 구간을 비교해 줘. 둘 다 같은 유형으로 잡힌 기준도 알려줘”라고 질문하세요. 또는 “1번 장면과 2번 장면을 비교해 줘”라고 입력할 수 있습니다. 장면 선택 버튼과 @장면 자동완성도 함께 사용할 수 있습니다. 일반적인 유형 설명도 같은 채팅에서 물어볼 수 있습니다.

답변 아래 **에이전트 조회 기록**에는 실제 도구 이름, 입력값, 결과 요약, 답변 종료가 표시됩니다. 도구별 원본 반환값은 MCP 응답의 `agent_steps`에 포함됩니다. 도구를 고르는 모델 호출과 마지막 답변 생성은 같은 Gemini 모델 및 기존 일일 한도를 공유합니다. 질문당 모델 호출은 최대 6회, 전체 조회 시간은 최대 95초입니다. 모델이나 사용 한도를 이용할 수 없으면 조회한 실제 기록을 표시합니다. 새 위험 분석은 실행하지 않으며, 저장되지 않은 측정값은 확인할 수 없다고 안내합니다.

처음 설치하는 PC에서는 기존 가상환경에 현재 `requirements.txt`를 설치한 뒤 `setup-pdf-rag.cmd`를 실행하세요. 최초 구성 시 고정 버전 모델과 ITU-R BT.1702-3 PDF를 다운로드하고 파일 해시를 검증합니다. 이후 유사도 검색은 CPU에서 오프라인으로 실행됩니다. 선택한 원문을 보내는 답변 생성은 웹플레이어 챗봇이면 OpenAI(기본), PySide6 플레이어의 장면 질문이면 Gemini 설정을 따릅니다.

Jordan & Vanderheiden, Wilkins, Fisher의 등록된 PDF 판본은 다음처럼 추가할 수 있습니다. `--pdf`를 반복할 수 있고, 재실행할 때 이미 등록한 원문도 함께 색인합니다.

```powershell
.\setup-pdf-rag.cmd --pdf "C:\papers\3694790.pdf"
```

기본 색인 폴더는 `LUMI_DATA_DIR/hazard_subtitles/pdf_rag`입니다. 별도 폴더를 쓰려면 로컬 `.env`의 `LUMI_PDF_RAG_DIR`를 지정하세요. 각 문단의 PDF 페이지·인쇄 쪽·절·근거 코드와 판본 정보는 `config/pdf_evidence.json`에서 관리합니다. 실제 PDF·모델·색인은 로컬 데이터입니다.

채팅에서 “빨간빛이 화면 한구석에서 잠깐 번쩍여도 걸려?”를 입력하면 면적 관련 원문과 페이지를 확인할 수 있습니다. `[장면 1]`을 붙이면 저장된 검출 수치도 함께 조회합니다. 근거 카드 링크는 출처 유형별로 만듭니다. 논문·표준 PDF는 문서 제목·쪽·DOI(ITU는 공식 PDF의 해당 쪽), 웹 문서(W3C)는 URL과 조회일, 코드(EA IRIS 설정, 루미 1.1 코드)는 커밋 고정 링크입니다. PDF 색인이나 모델을 사용할 수 없을 때도 등록된 유형 질문에는 카드로 답하고 사용한 검색 방식을 표시합니다.

## 문제 해결

- **MCP 미연결**: 서버 터미널을 확인하고 `서버 연결`을 누릅니다.
- **OpenAI 키 미설정(웹플레이어)**: 루트 `.env`의 `OPENAI_API_KEY`를 넣고 루트 MCP 서버를 다시 켭니다. 키가 없어도 분석·건너뛰기·재생은 되고 장면 설명만 없음으로 표시됩니다.
- **Gemini 키 미설정(PySide6 플레이어)**: `.env`에 키를 저장한 후 서버와 플레이어를 재시작합니다.
- **인증·할당량 오류**: 키·모델 권한·API 할당량을 확인합니다. 자동으로 Mock으로 전환하지 않습니다.
- **outside LUMI_ALLOWED_DIRS**: 영상 폴더를 허용 목록에 추가하거나 `media` 안의 복사본을 다시 엽니다.
- **프레임 한도 초과**: 분석 프레임 한도 또는 최대 구간 길이를 늘립니다. 영상 후반부를 생략하지 않습니다.
- **SQLite 생성 실패**: `LUMI_DATA_DIR=${LOCALAPPDATA}/LUMI/data`를 사용합니다.
- **포트 사용 중**: 이미 서버가 실행 중이면 중복 실행하지 않습니다.
- **코덱 오류**: 일반 MP4로 먼저 확인합니다. 모든 코덱·컨테이너·GPU 조합을 검증한 것은 아닙니다.

## 공식 API 자료

- [MCP Python SDK](https://pypi.org/project/mcp/)
- [OpenAI Responses API](https://platform.openai.com/docs/api-reference/responses) (웹플레이어 기본)
- 아래 Gemini 자료는 PySide6 플레이어와 선택 백엔드용입니다.
- [Gemini 이미지 입력](https://ai.google.dev/gemini-api/docs/generate-content/image-understanding)
- [Gemini 구조화 출력](https://ai.google.dev/gemini-api/docs/generate-content/structured-output)
- [Gemini 모델 목록](https://ai.google.dev/gemini-api/docs/models)
