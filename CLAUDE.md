# LUMI · 게이트형 파이프라인 작업 안내 (Claude Code용)

이 저장소(lumi-vision/lumi-lab-hamsungdo)는 PySide6 플레이어와 Streamable HTTP MCP 서버(:8000/mcp)로 구성된다.
이번 작업은 **새 폴더 `lumi_pipeline/`에 "게이트형 자막 파이프라인"을 만들고, 이후 장면 질의응답용 Agentic RAG를 붙이는 것**이다.
작업 순서·완료 기준은 `lumi_pipeline/PLAN.md`, 데이터 계약은 `lumi_pipeline/docs/SCHEMA.md`, 임계값은 `lumi_pipeline/config/pipeline.yaml`에 있다.
먼저 `README.md`와 명세(`docs/spec/`)를 읽고 기존 구조를 파악한 뒤 시작한다. 옛 작업 공유 문서는 `docs/archive/`에 있다.

## 브랜치

- 작업 브랜치: `feat/gated-pipeline` (main에서 분기). main에 직접 커밋하지 않는다.
- 단계(Phase)마다 커밋을 나누고, 커밋 전에 `python -m pytest -q`가 통과해야 한다.

## 설계 원칙 (반드시 지킬 것)

1. **판정과 설명의 분리.** 위험 여부는 탐지기(CNN, vendor LUMI 엔진)만 정한다. VLM·LLM·에이전트는 판정을 바꾸지 않고 근거 수집과 설명만 한다.
2. **같은 Tool 계층 공유.** 고정 파이프라인과 에이전트는 같은 함수(= MCP Tool)를 호출한다. 차이는 "호출 순서를 코드가 정하느냐, 에이전트가 정하느냐"뿐이다. 엔진을 우회해 직접 부르는 경로를 만들지 않는다.
3. **필수 분석은 코드로 강제.** 탐지 → 근거 수집 → 게이트 판정은 고정 순서로 항상 실행한다. 에이전트는 게이트가 "불확실"로 표시한 구간과 사용자 질문에서만 쓴다.
4. **불확실 판정은 규칙으로.** 게이트 트리거와 임계값은 `config/pipeline.yaml`에서 읽는다. 코드에 숫자를 하드코딩하지 않는다.
5. **모델 교체 가능성.** 상위 계층은 공통 필드(`hazard_type`, `score`, `threshold`, `model`)만 사용한다. 모델 전용 정보는 `model_extra`에 둔다.
6. **안전 쪽 기본값.** 애매하면 경고를 유지한다. 근거가 부족하면 지어내지 말고 "확인하기 어려운 구간"이라고 안내한다.

## 기존 코드 재사용 (새로 만들지 말 것)

| 필요한 것 | 기존 위치 |
| --- | --- |
| 규칙 기반 위험 검출(정적 공간 패턴 외 6종), 구간별 측정값 | `server/hazard_subtitles/detector.py`, `detector_worker.py`, `vendor/lumi/vdcorefs` |
| 정적 패턴 측정값(`pattern_area`, `pattern_pairs`, `pattern_cpd`) | vendor 엔진의 `frame_metrics_df` (`detector_worker.interval_evidence` 참고) |
| 위험 구간 계약·자막 큐·SRT | `server/hazard_subtitles/contracts.py` (`Hazard`, `build_cues`, `to_srt`) |
| 프레임 추출 | `server/hazard_subtitles/media.py` `extract_jpeg` |
| 장면 전환 감지 | `server/scenes.py` `detect_scenes` |
| 장면 설명·자막 문장·챗봇 답변 (기본: OpenAI `gpt-4.1-mini`, V2.5 M7) | `lumi_pipeline/vlm/openai_backend.py`, `server/hazard_subtitles/openai_client.py`, `rag_generator.py` `OpenAIChatGenerator` |
| Gemini 이미지 설명 (선택 백엔드, 옛 PySide6 위험 자막) | `server/hazard_subtitles/gemini.py` `GeminiCaptioner` |
| 유형 지식그래프·근거 카드·PDF RAG | `server/hazard_subtitles/knowledge.py`, `rag.py`, `pdf_rag.py`, `config/*.json` |
| 작업 큐·캐시·SQLite 패턴 | `server/hazard_subtitles/service.py` `LocalSubtitleService` |
| MCP 도구 등록 | `server/main.py` `create_server` |

참고용 외부 코드(복사 시 출처 기록):
- 로컬 Qwen3-VL(llama.cpp) 장면 설명: `lumi-vision/lumi-lab-kim-gwanuk` `웹플레이어/server/skip_captions.py` `LocalSceneModel`
- faster-whisper STT: 같은 저장소 `웹플레이어/subtitle_mcp/lecture_stt.py`
- 웹플레이어 위험 구간 형식(`danger_segments`: 초 단위 start/end, risk, scene): 같은 저장소 `웹플레이어/server/contracts.py`

## 기존 규칙 유지

- 모든 시간은 원본 영상 기준 정수 ms, 구간은 시작 포함·종료 제외.
- 원본 영상은 복사·업로드·삭제하지 않는다. 외부 API에는 선택된 JPEG와 텍스트만 보낸다.
- 허용 폴더(`LUMI_ALLOWED_DIRS`) 밖 파일은 읽지 않는다.
- AI 실패를 Mock 문구로 대체하지 않는다. 실패는 실패로 기록한다.
- 위험 유형 라벨은 `contracts.Hazard`의 7종을 그대로 쓴다. CNN의 `안전` 클래스는 구간을 만들지 않는다.
- `.env`, API 키, 모델 가중치(`.pt`), 데이터 캐시는 커밋하지 않는다. 가중치 경로는 `LUMI_CNN_WEIGHTS` 환경변수로 받는다.
- 검출 엔진은 별도 Python 프로세스(`LUMI_DETECTOR_PYTHON`)에서 실행한다. CNN 추론도 같은 방식으로 분리한다(메인 GUI 환경에 torch를 넣지 않는다).
- Colab 연동은 사용자가 명시적으로 요청할 때까지 구현하지 않는다(TEAM_HANDOFF 7절).

## 8클래스 CNN

- 모델 정의·전처리·체크포인트 로더는 `lumi_pipeline/detectors/models_8class.py`에 있다(학습 노트북 `dl_8class_image_classifier.ipynb`에서 옮김). 구조를 바꾸지 않는다.
- 입력은 단일 RGB 프레임, 레터박스 384, `/255`만 적용(정규화 없음). Grad-CAM 층은 `layer1`.
- 라벨 방식·데이터 분할에서 오는 주의점은 PLAN.md 부록 A를 먼저 읽는다.
- 정적 공간 패턴 외 유형도 CNN으로 판정할지는 사용자 결정 사항이다. 기본값은 정적 공간 패턴만 CNN.

## 검증 명령

```powershell
& "$env:USERPROFILE\lumi-venv\Scripts\python.exe" -m pytest -q
```

새 기능에는 테스트를 함께 추가한다. 실제 모델·API 없이 돌아가는 단위 테스트(더미 탐지기, 가짜 VLM)를 기본으로 하고, 실제 모델 테스트는 환경변수가 있을 때만 실행되게 `skipif`로 표시한다.
