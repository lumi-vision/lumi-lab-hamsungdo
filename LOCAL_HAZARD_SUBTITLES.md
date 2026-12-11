# 로컬 MCP 위험 경고 자막

> 이 문서는 **옛 PySide6 플레이어**의 위험 경고 자막 안내입니다. PySide6 위험 자막의 장면 설명은 아직 Gemini를 씁니다. 웹플레이어 서비스(`web_player/`)의 장면 설명·건너뛰기 자막 문장·챗봇 답변은 루트 MCP 설명 파이프라인이 OpenAI `gpt-4.1-mini`(기본)로 만들며, Gemini는 선택 백엔드(`vlm.backend: gemini`)입니다.

MCP 서버와 플레이어를 같은 PC에서 실행합니다. 기본 주소는 `http://127.0.0.1:8000/mcp`입니다.
원본 영상 업로드나 원격 서버 배포가 필요하지 않습니다.

## 사용 순서

1. `start-server.cmd`로 로컬 MCP 서버를 실행합니다.
2. `start-player.cmd`로 플레이어를 열고 MCP 연결을 확인합니다.
3. `media` 폴더의 원본 영상을 엽니다. 다른 폴더를 쓰려면 `.env`의 `LUMI_ALLOWED_DIRS`에 추가하세요.
4. 영상 식별이 끝나면 **로컬 루미 위험 검출이 자동 실행**됩니다. JSON 선택은 필요하지 않습니다.
5. 완료 후 재생하면 위험 시작 3초 전부터 유형·남은 시간·장면 설명이 표시됩니다.
6. **위험 유형 설명** 영역에 검색 자료를 근거로 RAG가 생성한 유형 설명과 출처가 표시됩니다.
   **검색 원문·기록 보기**에서 검색 정의와 생성 기록 ID를 확인할 수 있습니다.

유형 설명은 [JSON 지식그래프](config/hazard_knowledge.json) 검색 후 모델 생성까지 수행합니다.
새로운 유형·자료 조합에는 별도 API 요청 1회가 발생하고 이후 재사용합니다.
특정 구간의 판정 이유는 설명하지 않습니다. [RAG 안내](HAZARD_TYPE_KNOWLEDGE.md)를 참고하세요.

원본 엔진은 `vendor/lumi/vdcorefs`에 내려받았고 출처와 고정 버전은 `vendor/lumi/SOURCE.md`에 기록했습니다.
옛 위험 자막 기능 전용 안내입니다. 검출은 루미 엔진 환경(`LUMI_B2_PYTHON`, 기본 `lumi-engine-venv`, PyTorch CPU)에서 실행합니다. 다른 환경을 쓸 때만 `LUMI_DETECTOR_PYTHON`을 넣습니다.
**루미 분석 · 위험 자막**을 눌러도 동일한 자동 검출 흐름을 실행합니다.
아래 JSON은 외부 검출 결과를 MCP로 직접 넘길 때만 사용하는 고급 입력 형식입니다.

```json
[
  {"start_ms":20000,"end_ms":24000,"risk_types":["적색 플래시"]}
]
```

`{"hazards":[...]}` 형식도 지원합니다. 모든 시각은 원본 기준 정수 밀리초이고,
위험 구간은 시작 포함·종료 제외입니다. 잘라낸 클립에 원본 시각을 넣으면 안 됩니다.
가능하면 해당 영상의 `media_id`를 JSON에 함께 넣어 다른 영상 결과와 혼동하지 않게 하세요.
여러 위험 유형은 `risk_types` 배열에 함께 넣습니다.

지원 유형: 휘도 플래시, 교집합, 빠른 장면 전환, 적색 플래시, 휘도 연장, 적색 연장, 정적 공간 패턴.

## Gemini 무료 한도로 시험하기 (PySide6 위험 자막)

PySide6 위험 자막의 Gemini 기본 모델은 `gemini-3.5-flash-lite`, 추론 수준 최소, 최대 출력 128토큰입니다.
이 계정에서 구형 2.5 Flash-Lite 호출은 신규 사용자 사용 불가(404)를 반환해 현재 지원 모델로 변경했습니다.
위험 구간 중앙의 대표 이미지 한 장(최대 640×360)으로 공백 포함 30자 이내 장면 설명을 만듭니다.
같은 결과는 재사용하고 실패·429 응답은 자동 재시도하지 않습니다.

Gemini Pro 앱 구독과 API 사용은 별개입니다. 추가 비용 없는 시험에는
[AI Studio](https://aistudio.google.com/api-keys)의 **결제가 연결되지 않은 Free Tier 프로젝트** 키를 사용하세요.
키는 개인 `.env`에만 저장하고 채팅이나 GitHub에 올리지 않습니다.

```dotenv
LUMI_GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=본인_Free_Tier_프로젝트의_키
LUMI_GEMINI_FREE_PROJECT_CONFIRMED=false
LUMI_DAILY_CAPTION_REQUESTS=20
```

프로젝트가 Free Tier이고 결제 미연결임을 확인한 뒤 `LUMI_GEMINI_FREE_PROJECT_CONFIRMED=true`로 바꾸고 서버를 재시작하세요.
확인 전에는 위험 자막의 실제 모델 호출이 비활성화됩니다. 키만으로 결제 상태를 확인할 수 없으므로,
이 서버 설정이 유료 프로젝트 키의 과금까지 방지하지는 못합니다.
일일 제한은 서버의 추가 제한이며 Google의 실제 무료 한도와 다를 수 있습니다.

원본 영상과 위험 시각은 로컬에서 처리합니다. 외부 Gemini로 나가는 입력은 대표 JPEG와 위험 유형입니다.
한 장의 정지 이미지로 이동·깜박임을 추측하지 않도록 요청하며, 위험 유형·시각은 루미의 결과를 유지합니다.

## 표시와 저장

20~24초에 발생하는 위험은 17초부터 3→2→1초 뒤로 예고하고 20~24초에는 현재로 표시합니다.
영상 시작 3초 안의 위험은 0초부터 가능한 만큼 예고합니다. 여러 위험이 겹치면 여러 줄로 표시합니다.
재생 위치를 기준으로 조회하므로 일시정지·앞뒤 이동 후에도 같은 시간 규칙을 적용합니다.

MCP 도구는 다음과 같습니다.

- `get_hazard_subtitle_capabilities`
- `start_hazard_subtitle_analysis(video_path, hazards, retry_failed=false)`
- `get_hazard_subtitle_status(job_id)`
- `get_hazard_subtitle_result(job_id, format="json")` — `srt`도 지원
- `cancel_hazard_subtitle_analysis(job_id)`

작업 상태·설명 캐시·요청 횟수는 `LUMI_DATA_DIR` 아래에 저장합니다. 원본 영상은 서버가 삭제하지 않습니다.
OneDrive에서 저장 오류가 나면 `LUMI_DATA_DIR=${LOCALAPPDATA}/LUMI/data`를 사용하세요.
이미 전송된 외부 요청의 처리까지 취소할 수는 없습니다.

실제 모델 응답의 품질과 루미 검출 정확도는 실제 영상으로 별도 확인해야 합니다.
자동 테스트는 합성 영상과 가짜 모델 응답을 사용하므로 유료 API를 호출하지 않습니다.
