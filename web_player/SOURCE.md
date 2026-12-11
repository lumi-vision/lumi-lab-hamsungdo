# 출처

| 항목 | 값 |
| --- | --- |
| 원본 저장소 | `lumi-vision/lumi` (https://github.com/lumi-vision/lumi) |
| 원본 경로 | `웹플레이어/` |
| 커밋 | `260f170d66b916633f1df1e352bdd1b66d8964f6` (2026-12-08, "LUMI 웹플레이어 · 2026.12.08") |
| 교체한 날짜 | 2026-12-08 (브랜치 `feat/lumi-v2-ui`) |
| 이전 원본 | `lumi-vision/lumi-lab-kim-gwanuk` `d7b1e8783e96f77acc97c384ec9035110a48a298` `웹플레이어/` (2026-12-07에 커밋 `1959eba`로 가져옴) |

## 새 원본으로 교체 (260f170, 2026-12-08)

3-way 병합으로 바꿨다.
- 기준: 이전 원본 `d7b1e87`. 이 저장소 커밋 `1959eba`의 `web_player/`다.
- 새 쪽: `260f170`의 `웹플레이어/`. 이전 원본보다 97개 파일이 바뀌었다(이름 바뀐 파일 포함).
- 우리 쪽: `feat/lumi-v2` `7d7460d`의 `web_player/`. M2b~M8, K-1, 표시 유형이 들어 있다.

`git merge`(이름 변경 감지 40%)가 대부분을 자동으로 합쳤다. 충돌한 11개 파일은 손으로 풀었다: `LUMI-preview.html`, `SOURCE.md`, `colab/b2_video.py`, `server/b2_runtime.py`, `server/contracts.py`, `server/main.py`, `tests/test_app.py`, `tools/package_project.py`, `web/app.js`, `web/index.html`, `web/styles.css`. `LUMI-preview.html`은 `tools/build_preview.py`로 다시 만들었다.

**새 원본에서 살린 것**
- 새 화면: `web/theme.js`, 아이콘·로고 PNG, 분석 메뉴(`#menu-analyze`, `#analyze-hint`), 영상별 대화, 답변 타이핑 표시, 자산 버전 쿼리(`?v=`).
- 위험도 그래프: `risk_curve`, `processed_risk_curve`, `renderSeekCurve`.
- 삭제 기능: 영상 여러 개 삭제(`POST /api/videos/bulk-delete`), 처리 내역 지우기(`POST /api/videos/{id}/history/clear`).
- DB: 호출마다 연결한다. `Store.close`는 없다.
- 모델 업로드 제거: `POST /api/models`는 405를 돌려준다. `#model-dialog`, `#result-status`는 없다.
- 1.0 엔진 경로가 `colab/lumi10/`으로 바뀌었다. 이전 `colab/b2_source/`와 내용이 같고 `SOURCE.md` 한 줄만 다르다. `colab/onnx/`, `colab/roi/`도 폴더를 옮겼다.
- 1.1 변경: 가변 프레임 시간축(`probe_timeline`의 `boundaries`), PyAV 인코더(`vfr_encoder`), `tests/test_lumi11_temporal.py`. 엔진에서 바뀐 파일은 `lumi11_masks.py`, `residual_correction.py`, `vdcoreps/`의 `mask_ops.py`·`metrics.py`·`pipeline.py`·`temporal.py`·`temporal_mask.py`다. `vdcoreps/spatial_stft.py`와 `config.py`는 이전 원본과 같아서, 루트 근거 카드 LUMI11-1의 줄 번호(890–968)가 이 사본에서도 맞는다.
- 1.2 실행 코드: `colab/lumi12/`, `.venv/lumi12-deps`. 새 원본 그대로 두었다.
- `tools/recheck/`, `tools/check_design_v6.mjs`.

**우리 쪽에서 새 화면 위에 다시 붙인 것**

| 단계 | 붙인 곳 |
| --- | --- |
| M2b 측정 | `colab/b2_video.py` `export_measurements`. 출처 표기는 1.0이 `rockrovks@8f70d41 Partial/B2 (colab/lumi10)`, 1.1이 `lumi@260f170 웹플레이어/colab/lumi11/vdcoreps`다. 측정 파일의 구간 시각은 `intervals(result, boundaries)`로 계산한다. 그래서 1.1 가변 프레임 영상에서도 플레이어의 위험 구간과 같다. |
| M3·M4 파이프라인, 건너뛴 뒤 자막 | `server/pipeline_adapter.py`, `skip-scene`. 장면 사전 처리(`LUMI_SCENE_PREPASS`)는 계속 지운 상태다. `publish_original_intervals`는 1.2 엔진이 `helpers`로 부르기 때문에 이름만 남긴 빈 함수다. |
| M5 엔진 라벨 | 작업 목록 제목(`jobTitle`), 타임라인 접두어(`dangerViewPrefix`). 새 화면에 `#result-status`가 없어 `resultStatus`(engine-label.js)는 화면에서 쓰지 않는다. 함수와 테스트는 남겼다. |
| M6 진행률 | `jobIsActive`, 작업 목록의 진행률 줄. 실패한 작업은 새 화면처럼 오류 문구를 보여 준다. |
| M7 개인정보 안내 | `#ai-notice`. 분석 메뉴의 `#analyze-hint` 아래에 있다. |
| M8 챗봇 | `/api/hazard-chat`이 루트 `ask_hazard_question`을 부른다. `chat-reply.js`의 내용을 새 대화 구조에 그린다. 제목·알림은 먼저 보이고, 답변 문단(`.chat-answer`)만 타이핑으로 나온다. 질문에는 `analysis_job_id`가 함께 간다. |
| 표시 유형 | `web/hazard-display.js`와 `/api/config`의 `hazard_display`. 1.2 표도 들어 있다. |
| 조사 (K-4 보완) | `server/korean.py` `josa`는 루트 `shared/korean.py`와 같은 파일이다(웹플레이어는 따로 설치되는 패키지라 복사본, 두 파일이 같은지 루트 테스트가 확인). `hazard_chat`의 안내 문구가 "루미 1.0은(는)" 대신 받침에 맞는 조사 하나를 쓴다. |

**루미 1.2 (`lumi-grid-1-2`)**
- 실행과 결과 표시(위험 구간, 위험도 그래프)는 새 원본 그대로다.
- 설명 파이프라인에는 연결하지 않았다. `contracts.PIPELINE_MODELS`에는 1.0·1.1만 있다.
- 그래서 건너뛴 뒤 자막은 위험 유형만 보여 준다. 보정 기록(`correction`)과 측정 파일도 없다.
- 챗봇은 영상·구간 질문에 "루미 1.2는 장면 설명을 아직 지원하지 않아 위험 유형 설명으로 답했어요."라고 안내한다(`hazard_chat.missing_explanation`).
- 1.2 실행에는 CUDA(`cupy`)와 `.venv/lumi12-deps`가 필요하다.

**가져오지 않은 것 (목록만 기록)**

APPLE·D&C 선행모델에서 지운 것:
- `colab/reference/`의 8개 파일: `APPLE-LICENSE.md`, `DC-LICENSE`, `README.md`, `apple-kernels.npz`, `apple.py`, `kaya.py`, `kaya_area.py`, `video.py`.
- 테스트: `tests/test_reference_chat.py`, `tests/test_reference_models.py`.
- 서버 경로 `GET /api/reference-papers/{model_id}.pdf`. `../RAG`의 논문 PDF를 읽는 경로였다.
- `colab/b2_video.py`의 `apple`/`dc` 분기와 `web/local.js`의 선행모델 2개.

APPLE·D&C에서 남겨 둔 비활성 코드(선행모델이 모델 목록에 없어서 실행되지 않음):
- `server/contracts.py`의 `APPLE_ID`, `DC_ID`. `REFERENCE_MODELS = {}`로 두었다.
- `server/main.py`의 완료 문구 `reference` 분기.
- `web/app.js`의 모델 설명 문구, 분석 범위 조건, 그래프 제목·임계값, `isSelectableModel`.

새 원본의 `../MCP`·`../RAG` 변경. 이 저장소는 M8부터 이 폴더를 쓰지 않는다. 이전 원본(`d7b1e87`) 대비:
- 바뀜: `MCP/README.md`, `MCP/hazard_mcp/server.py`, `RAG/README.md`, `RAG/hazard_rag/rag_generator.py`.
- 추가: `RAG/hazard_rag/reference_papers.py`, `RAG/hazard_rag/config/reference-apple.json`, `RAG/hazard_rag/config/reference-dc.json`, `RAG/hazard_rag/papers/reference-apple.pdf`, `RAG/hazard_rag/papers/reference-dc.pdf`.
- 그대로: 나머지(`chat.py`, `knowledge.py`, `pdf_rag.py`, `config/hazard_*.json`, `pdf_evidence.json` 등).

그 밖에 가져오지 않은 것:
- `tools/package_project.py`: 새 원본의 `../MCP`·`../RAG` 묶기는 넣지 않고 우리 쪽을 유지했다.
- `README.md`: 이번 단계에서는 README를 고치지 않기로 해서 우리 쪽 그대로다. 새 원본의 README 변경(내용을 크게 줄임)은 반영하지 않았다.

**그 밖의 조정**
- `.env.example`: 새 원본처럼 `LUMI_STT_MODEL`, `LUMI_STT_DEVICE`, `LUMI_STT_PYTHON` 줄이 빠졌다. `subtitle_mcp/lecture_stt.py`는 여전히 이 값을 읽고, 없으면 기본값을 쓴다.
- `colab/requirements.txt`에 `av`(PyAV)가 추가됐다. 1.1로 가변 프레임 영상을 보정 검증할 때만 쓴다.
- `server/main.py`: 새 원본의 영상·처리 내역 삭제 함수(`remove_saved_videos`, `remove_saved_files`)를 `async`로 바꿨다. 지우기 전에 진행 중인 장면 설명을 멈추는 M3 동작(`pipelines.stop`)을 그대로 쓰기 위해서다. 처리 내역 지우기도 같은 경로를 탄다.
- 테스트 조정:
  - `test_app`: 새 화면의 스크립트 순서와 버전 쿼리, `#ai-notice`, `#model-dialog`·`#result-status`가 없는 것, 업로드 405를 확인한다. 모델 목록은 루미 1.0·1.1·1.2뿐이다(선행모델 없음).
  - `test_pipeline_adapter`, `test_correction`: 업로드 모델 대신 1.2로 "파이프라인·보정 기록 없음"을 확인하고, `Store.close` 호출을 뺐다.
  - `test_measurements`: 새 원본이 부르는 `probe_timeline`·`source_timing`(ffprobe)을 대역으로 바꾸고, 결과에 붙는 `risk_curve`를 확인한다. 측정 파일을 쓰는 엔진은 파이프라인에 연결된 1.0·1.1뿐이다.
  - `test_hazard_display`: `/api/config`의 표에 1.2도 있다.
  - 새 원본의 `tests/test_lumi11_temporal.py`는 OpenCV(`cv2`)가 없는 웹 가상환경에서는 건너뛴다.

## 이전 원본(`d7b1e87`)을 가져온 방식

- 위 커밋의 `웹플레이어/` 폴더 내용을 그대로 `web_player/`에 복사했다. 가져올 때는 코드를 고치지 않았다. 이후 바꾼 내용은 아래 "변경 내역"에 적는다.
- 제외 대상(`.git`, 영상·모델 같은 대용량 파일, `.env`)은 이 커밋의 `웹플레이어/`에 없어서 실제로 빠진 파일은 없다. 가장 큰 파일은 `LUMI-preview.html`(97KB)이고, `.env.example`은 값이 모두 비어 있다.
- 이 파일 `SOURCE.md`만 새로 추가했다.

## 원본 폴더 밖 의존성 (가져오지 않음)

웹플레이어는 원본 저장소의 형제 폴더를 직접 참조한다.

- `server/integrations.py`가 `PYTHONPATH`에 `../MCP`, `../RAG`를 넣고 `hazard_mcp.server`를 실행한다.
- 원본의 `MCP/hazard_mcp/`, `RAG/hazard_rag/`는 복사 범위 밖이라 이 저장소에는 없다.
- 그래서 `tests/test_app.py::test_hazard_chat_uses_current_model_and_view_with_real_mcp`는 여기서 실패했다(`No module named 'hazard_mcp'`). 원본 폴더 배치에서는 같은 테스트가 통과한다.
- **M8 이후**: 챗봇은 루트 MCP 서버(`ask_hazard_question`)를 부르고, `../MCP`·`../RAG`는 쓰지도 묶지도 않는다(`integrations.hazard_chat` 삭제, `tools/package_project.py`에서 제외). 위 테스트는 새 연결 테스트로 바꿨다(아래 M8).

## 변경 내역 (원본 `d7b1e87` 대비, 교체 전 기록)

명세 `docs/spec` V2.5의 07 §2 단계별로 적는다. 260f170으로 교체한 뒤에도 아래 변경은 모두 유지된다(위 "새 원본으로 교체"). 다만 경로 `colab/b2_source/`는 지금 `colab/lumi10/`이다.

### M2b 측정 내보내기

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `colab/b2_video.py` | `export_measurements`와 보조 함수(`frame_measurements`, `mask_summaries`, `engine_version`, `measurement_record`, `column_types`)를 추가했다. `process_b2`는 원본 검사 직후 결과 폴더에 `lumi-measurements.json`을 한 번 쓴다. 1.1 분기는 `lumi11_masks.SOURCE`를 함께 가져오고, 1.0 분기는 `engine_source = SOURCE`를 정한다. 유형을 좁히기 전의 지원 유형 목록(`supported`)을 따로 보관한다. | 파이프라인이 엔진을 다시 돌리지 않고 같은 버전의 측정·기준으로 설명하게 하려는 것이다(명세 02 §4, 06 §2.2). 엔진은 `frame_metrics_df`와 `PSEConfig`를 이미 계산하지만 래퍼가 저장하지 않았다. |
| `tests/test_measurements.py` | 새 테스트 | 두 버전 모두 측정 파일이 생기는지, 판정 호출과 결과가 그대로인지 확인한다. 실제 엔진 테스트는 `LUMI_B2_PYTHON`이 있을 때만 돈다. |
| `SOURCE.md` | 이 절 | 변경 기록 |

바꾸지 않은 것:
- 엔진: `b2_source/`, `lumi11/vdcoreps/`, `partial_coreops_1112.py`
- 판정·보정 흐름: `analyze_video` 호출 인자(`collect_physical_stats`, `collect_masks`), 후보 생성·재검사
- 결과 형식: 하위 프로세스의 stdout 결과(`Prediction`)와 `server/` 코드

**저장 위치를 `save_masks`가 아니라 `process_b2`로 정한 이유:** 명세는 `lumi11_masks.save_masks`를 예로 든다. 그런데 `save_masks`는 1.1의 보정(verify) 모드에서만 불린다. 1.0과 원본 검사만(detect) 모드에도 같은 파일이 필요하다. 그래서 두 버전과 두 모드가 모두 지나는 `process_b2`에 한 번만 넣었다. `lumi11_masks.py`는 바꾸지 않았다. 따라서 그 CLI(`python lumi11_masks.py`)의 결과 폴더에는 측정 파일이 생기지 않는다.

**실패 처리:** 측정 저장에 실패해도 탐지·보정 결과는 그대로 나간다. 실패는 파일에 `{"status": "failed", "error": ...}`로 남는다. 파일을 아예 쓰지 못하면 stderr에만 남는다. 웹 결과 API(`/api/results/...`)는 허용 목록 방식이라 이 파일을 내려주지 않는다(테스트로 확인). Colab 워커도 같은 `process_b2`를 쓰므로 워커 출력 폴더에 파일이 생기지만, 웹으로 돌려보내지는 않는다. Colab 연동은 범위 밖이다.

**`lumi-measurements.json` 형식 (`format: lumi-measurements/1`)**

| 필드 | 내용 |
| --- | --- |
| `engine` | `model_id`, `name`(`lumi-1.0`/`lumi-1.1`), `version`(아래 가정 1), `hazard_types_supported`, `viewing`(래퍼의 `ViewingConfig`, 값이 없는 항목은 뺌). 02 §4 `detections.engine` 모양과 같다. |
| `engine_source` | 가져온 엔진의 원본 저장소와 커밋 |
| `hazard_types_checked` | 실제로 검사한 유형. 사용자가 고르지 않았으면 그 버전의 전체 유형 |
| `fps`, `frames`, `analysis_size`, `original_size`, `device` | 분석 조건 |
| `criteria` | 그 버전 `PSEConfig` 전체(1.0은 30개, 1.1은 35개 값) |
| `mask_config` | 그 버전 래퍼가 쓴 마스크 설정 |
| `measurements` | `frame_metrics_df`를 열 단위로 저장한다. `frame_ms`는 엔진 `timestamp_ms`를 정수 ms로 반올림한 값이다. `frame` 열은 목록 순서와 같아서 뺐다. 실수는 소수 6자리로 저장하고, NaN·무한대는 `null`이다. |
| `unmeasured` | 검사하지 않은 유형이라 엔진이 재지 않아 `null`로 바꾼 열(아래 가정 4) |
| `masks` | `"confirmed_core"`, 또는 원본 검사만 모드면 `null` |
| `segments[]` | `hazard_type`, `start`·`end`(초, 기존 `danger_segments`와 같은 계산), `start_frame`·`end_frame`(원본 프레임 번호, 종료 제외), `peak_risk`(`calibrated`, `ppr_pct`, `nomura`, `vfm_weibull`; 유한한 값만), `mask`(`frames_with_mask`, `area_mean`, `area_max`, `bbox` `{x, y, width, height}` 0~1) |

M3에서 `detections`로 옮길 때는 판정 열을 뺀다. 이런 열은 1.0이 2개(`hazard_labels`, `is_dangerous`), 1.1이 3개(`pattern_is_dynamic` 추가)다. 나머지는 `lumi_pipeline.contracts.Detections`로 그대로 검증된다(아래 M3 절, 실제 엔진 테스트로 고정).

**07 §5 모델팀 확인 항목: 답을 받기 전이라 명세대로 가정한 부분**

1. **버전 식별자.** 모델팀이 정한 버전 문자열이 아직 없다. 그래서 `engine.version`에 다음 값의 SHA-256 앞 12자를 쓴다.
   - 엔진 소스: 1.0은 `colab/b2_source/`, 1.1은 `colab/lumi11/vdcoreps/`의 `*.py`. 줄바꿈은 LF로 맞춰서 계산하므로 Windows와 Linux에서 같은 값이 나온다.
   - 실행 설정: `viewing`, `PSEConfig`, `mask_config`

   엔진 코드나 설정이 바뀌면 값이 바뀌어 파이프라인 캐시도 새로 만들어진다. 현재 값은 1.0 `7ff717f7efa5`, 1.1 `34631c2836f5`다. 모델팀이 버전 문자열을 정하면 그 값으로 바꾼다.
2. **측정·기준값 내보내기(래퍼 변경 동의).** 명세의 가정대로 래퍼에서 저장만 추가했다. 엔진 코드와 엔진 호출 인자는 그대로다.
3. **기준값 범위.** 명세 예시는 패턴 기준 5개뿐이다. 하지만 어느 값을 설명에 쓸지는 M5(`NEAR_CRITERIA`)에서 정하므로, 여기서는 `PSEConfig` 전체를 저장한다.
4. **플래시·연장 유형의 측정값 이름과 기준.** 아직 확인하지 못했다. 그래서 `lum_step_area`, `lum_transitions_1s` 같은 열을 엔진 이름 그대로 저장만 하고 해석하지 않는다(R3). "재지 않음"과 "0으로 측정됨"은 구분한다.
   - 엔진은 검사하지 않은 유형의 측정 단계를 건너뛰고 그 자리에 0을 쓴다. 이 0은 측정 결과가 아니다. 그래서 그 열을 `null`로 바꾸고 `unmeasured`에 적는다.
   - 검사한 유형의 열에서 나온 0은 실제 측정값이므로 그대로 둔다.
   - 어떤 유형을 검사해야 열을 재는지는 두 엔진의 `pipeline.py` `check_*` 조건과 두 버전이 같은 `temporal.py`를 따랐다(`b2_video.COLUMN_TYPES`).

   | 열 | 이 중 하나를 검사해야 잰다 |
   | --- | --- |
   | `lum_step_area`, `lum_transitions_1s`, `diag_transitions_25pct` | 휘도 플래시, 빠른 장면 전환, 교집합, 휘도 연장 |
   | `scene_transitions_1s` | 휘도 플래시, 빠른 장면 전환, 교집합 |
   | `red_step_area`, `red_transitions_1s` | 적색 플래시, 적색 연장 |
   | `pattern_*` | 정적 공간 패턴, 동적 공간 패턴(1.0은 정적만 검사 가능) |

   - **바꾸지 않는 열:** 프레임별 판정(`hazard_labels`, `is_dangerous`)과 종합 위험 점수(`risk_*`)는 엔진이 항상 계산하므로 그대로 둔다. 다만 `risk_ppr_pct`, `risk_calibrated`는 검사하지 않은 유형의 입력을 0으로 놓고 계산한 값이다.
   - **같은 열이라도 범위가 달라지는 경우:** `lum_step_area`는 장면 관련 유형(휘도 플래시·빠른 장면 전환·교집합)을 검사할 때만 장면 전환 면적까지 포함한다. 휘도 연장만 검사하면 휘도 변화 면적만 들어간다.
   - **새 열이 생기면:** 엔진이 새 열을 추가하면 실제 엔진 테스트가 실패한다. 그 열을 위 표나 "바꾸지 않는 열" 중 하나로 분류해야 한다.
5. **마스크 요약.** 엔진이 유형별 마스크를 내지 않는다. 그래서 보정 마스크 `confirmed_core`(검사한 모든 유형의 합집합)를 구간별로 요약한다. 같은 시간에 다른 유형 구간이 겹치면 그 영역이 함께 들어간다.
   - 원본 검사만 모드에서는 엔진이 마스크를 만들지 않으므로(`collect_masks=False`) 요약이 없다.
   - 이 인자를 켜지 않은 이유: 1.0은 이 인자에 따라 패턴 검출 함수가 달라지기 때문이다(`inspect_frame_with_mask` / `inspect_frame`). 켜면 판정이 달라질 수 있다.
6. **시간 기준.** 엔진 `timestamp_ms`는 컨테이너 시각이 아니라 `프레임 번호 × 1000 / fps`다(`use_container_timestamps` 기본값 False). 따라서 `frame_ms`와 구간의 `start`·`end`는 같은 시간축에 있다.

### M3 웹 백엔드 MCP 어댑터

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/pipeline_adapter.py` | 새 파일. 측정 파일 → `detections` 변환, MCP 클라이언트(`McpPipeline`), 작업 연결(`PipelineLink`) | 웹 값(초, `model_id`, 웹 작업 id)과 파이프라인 값(정수 ms, `detections`, 파이프라인 `job_id`)을 바꾸는 곳을 한 군데로 모은다(명세 03 §0). |
| `server/main.py` | `PipelineLink`를 만들고 다섯 곳에 연결했다: 로컬 루미 실행 시작(`begin`), 웹 작업 취소·실패(`stop`), 서버 시작(`recover`)·종료(`close`), 영상 삭제(`stop`) | 원본 검사가 끝나는 즉시 파이프라인을 시작하고, 웹 작업과 같은 수명으로 정리한다. |
| `.env.example` | `LUMI_PIPELINE_MCP_URL`, `LUMI_PIPELINE_POLL_SECONDS`, `LUMI_PIPELINE_TIMEOUT` 추가(값 없음·기본값) | 연결 설정 |
| `tests/test_pipeline_adapter.py` | 새 테스트 | 아래 "확인한 것" |

**흐름**

1. 웹 분석 작업이 로컬 루미 1.0·1.1을 실행하면 `pipeline_status`를 `waiting`으로 둔다.
2. 하위 프로세스가 원본 검사 직후 `lumi-measurements.json`을 쓰면(M2b) 그 파일로 `detections`를 만들어 `start_pipeline_analysis`를 부른다. 이때 보정 후보 생성·재검사는 아직 진행 중이라 둘이 함께 돈다.
3. `get_pipeline_status`를 `LUMI_PIPELINE_POLL_SECONDS`(기본 1초)마다 물어 `pipeline_status`·`pipeline_stage`·`pipeline_progress`를 갱신한다.
4. `completed`면 `get_pipeline_result(format="json")`을 `results/<웹 작업>/pipeline-result.json`에 저장한다. 결과 API는 허용 목록 방식이라 이 파일은 아직 내려주지 않는다(M4에서 다룬다).

**웹 작업 기록에 추가한 필드:** `pipeline_status`(`waiting`/`queued`/`running`/`completed`/`failed`/`cancelled`), `pipeline_job_id`, `pipeline_stage`, `pipeline_progress`, `pipeline_error`. 웹 작업의 `status`·`result`는 파이프라인 때문에 바뀌지 않는다.

**분리 원칙(W02, F02).** MCP 서버가 꺼져 있거나, 파이프라인이 실패하거나, 시간이 초과돼도 웹 분석은 그대로 `completed`다. 보정·건너뛰기·타임라인은 그대로 쓰고, `pipeline_status`만 `failed`가 되며 이유가 `pipeline_error`에 남는다.

**해석한 부분**

1. **대상 엔진.** 루미 1.0과 1.1 모두 파이프라인을 시작한다(V01, "모든 단계는 1.0·1.1"). 실험 모델(V05)은 시작하지 않는다.
2. **Colab 실행은 제외.** 원격 실행은 측정 파일을 웹으로 돌려보내지 않아서(M2b 실패 처리 참고) `detections`를 만들 수 없다. Colab 연동은 범위 밖이다.
3. **연결 주소는 같은 PC만.** `LUMI_PIPELINE_MCP_URL`은 `http://` + 루프백 주소(`127.0.0.1`, `localhost`, `::1`)만 받는다(명세 01 §3.1). 그 밖의 값이면 파이프라인을 시작하지 않고 `pipeline_status=failed`로 이유를 남긴다. 값이 비어 있으면 파이프라인 필드를 아예 만들지 않는다(기존 동작 그대로).
4. **`retry_failed: true`.** 웹에서 새로 분석을 요청한 것은 새 요청이므로, 같은 입력의 이전 파이프라인 작업이 실패·취소로 끝났으면 다시 실행한다. 이미 완료된 같은 입력은 파이프라인 캐시를 그대로 쓴다.
5. **취소.** 웹 작업을 취소하거나 영상을 지우면 파이프라인 작업도 취소한다. 단, 파이프라인 작업은 입력 내용으로 캐시되므로 다른 웹 작업이 같은 파이프라인 작업을 아직 따라가고 있으면 취소하지 않는다.
6. **웹 서버 재시작.** 종료할 때는 파이프라인 작업을 취소하지 않는다. 다시 켜면, 완료된 웹 작업의 파이프라인은 이어서 따라가고, 중단된(실패 처리된) 웹 작업의 파이프라인은 `cancelled`로 닫는다.
7. **시간 제한.** 파이프라인 전체는 `LUMI_PIPELINE_TIMEOUT`(기본 1800초), 호출 하나는 30초(결과 받기는 120초)다. 넘으면 `failed`로 두고 파이프라인 작업을 취소한다.
8. **구간 시간 변환.** `start_ms = round(start × 1000)`, `end_ms = round(end × 1000)`(02 §4). 반올림으로 구간이 비지 않도록 `end_ms`는 최소 `start_ms + 1`이다.
9. **측정 열.** 숫자(또는 null) 열만 넘긴다. 판정 열(`hazard_labels`, `is_dangerous`, `pattern_is_dynamic`)은 이름으로 뺀다. 패턴을 검사하지 않으면 `pattern_is_dynamic`이 전부 null이 되어 숫자 열처럼 보이기 때문이다.
10. **마스크 요약은 아직 넘기지 않는다.** M2 `detections` 계약에 마스크 필드가 없다. 측정 파일에는 남아 있다.

**사용자가 할 일:** 루트 MCP 서버(`python -m server.main`, 기본 `http://127.0.0.1:8000/mcp`)를 켜고, 웹플레이어 `.env`에 `LUMI_PIPELINE_MCP_URL=http://127.0.0.1:8000/mcp`를 직접 넣는다. 웹 영상 폴더(기본 `web_player/data/videos`, `LUMI_DATA_DIR`을 바꿨으면 그 아래 `videos`)가 루트 서버의 `LUMI_ALLOWED_DIRS` 안에 있어야 한다.

**확인한 것(`tests/test_pipeline_adapter.py`)**

- 변환: 초 → ms, 판정 열 제외, 짧은 구간이 비지 않음, 쓸 수 없는 측정 파일 거부, 루프백 주소만 허용
- MCP 클라이언트: 테스트용 Streamable HTTP 서버로 구조화 결과·도구 오류·응답 없음 처리
- 웹 작업: 원본 검사 직후 보정 중에 시작, 결과 저장, MCP 서버 꺼짐(W02), 파이프라인 실패(F02), 측정 저장 실패, 취소(공유 작업은 취소 안 함), 시간 초과, 실험 모델·미연결 시 필드 없음, 재시작 시 이어 받기, 영상 삭제, 서버 종료 시 취소 안 함
- 실제 환경(조건부): 루트 MCP 서버를 별도 Python으로 띄워 웹 작업 → 파이프라인 완료 → 결과 저장까지, 실제 루미 1.0·1.1 측정 파일이 루트 `Detections` 계약을 통과하는지

### M4 건너뛴 뒤 자막 교체

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/contracts.py` | `DangerSegment`에 선택 필드 `reason`(60자), `low_info`, `segment_id`(`{media_id 앞 12자}-s{번호}` 형식만)를 추가했다. 기존 `scene`(240자)은 `scene_line`을 담는다. 저장된 자막 검증용 `SavedSubtitle`, 엔진 이름 `B2_ENGINE_NAMES`(`B2_VERSIONS`에서 만듦)를 추가했다. | 명세 04 §2.1 웹 계약. 기존 필드는 그대로라 이전 결과도 읽힌다. |
| `server/pipeline_adapter.py` | `attach_pipeline`(파이프라인 결과의 `segment_id`·저장 자막을 원본 위험 구간에 붙임), `describe_skip`(건너뛴 구간의 저장 자막을 `get_segment_evidence`로 읽음), `engine_segment`·`saved_subtitle`(검증) 추가. 파이프라인 결과 저장(`_save`)과 웹 분석 완료(`explain_result`) 중 늦게 끝나는 쪽이 붙인다. | 명세 04 §2.1, 07 W03·C05 |
| `server/main.py` | `skip-scene`이 `describe_skip`의 결과만 돌려준다. 즉석 장면 설명(`LocalSceneModel`, 대표 프레임 추출, `annotate`/`backfill`), 설정의 `scene_captions_configured`, `original-intervals.json` 정리 코드를 지웠다. | "새 설명을 즉석 생성하지 않는다"(04 §2.1) |
| `server/skip_captions.py` | 요청 모델(`SkipSceneRequest`)과 구간 찾기(`matching_segments`, `interval_groups`)만 남겼다. | 위와 같음 |
| `server/b2_runtime.py`, `colab/b2_video.py` | `LUMI_SCENE_PREPASS` 경로(미리 장면 설명용 `original-intervals.json` 쓰기)를 지웠다. 루미 결과에는 파이프라인 필드(`reason`·`low_info`·`segment_id`)를 넣지 않는다. | 07 §2 M4. 파이프라인 필드는 파이프라인 결과에서만 온다. |
| `.env.example` | `LUMI_SCENE_SERVER`·`LUMI_SCENE_MODEL`·`LUMI_SCENE_PROJECTOR`·`LUMI_SCENE_DEVICE` 항목 삭제 | 쓰는 코드가 없다. |
| `web/danger-skip.js` | 건너뛰기 버튼을 누른 뒤 영상이 실제로 목표 시각에 도착(`seeked`, 0.25초 이내)했을 때만 자막을 띄운다. 위험 유형을 먼저 보여주고, 저장된 설명이 오면 `scene_line` → `reason_line`으로 바꾼다. 그 사이 다른 결과를 열거나 다시 건너뛰면 늦게 온 응답은 버린다. | 04 §2.1 "실제로 건너뛰었을 때만", 버튼은 LLM을 기다리지 않음(04 §1) |
| `web/app.js` | `describeSkip`: 현재 작업·화면으로 `skip-scene`을 부르고, 실패하면 `null`(위험 유형만) | 위와 같음 |
| `LUMI-preview.html` | `tools/build_preview.py`로 다시 만듦 | 위 JS 변경 반영 |
| `tests/test_skip_scene.py`, `tests/test_danger_skip.cjs` | 새 테스트 | 아래 "확인한 것" |
| `tests/test_app.py`, `tests/test_pipeline_adapter.py`, `tests/test_measurements.py` | 지운 즉석 설명·미리 설명 테스트를 새 동작 테스트로 바꿈 | 위와 같음 |

**`LocalSceneModel` 원본.** 지운 로컬 Qwen3-VL(llama.cpp) 장면 설명 코드는 커밋 `1959eba`(원본 `d7b1e87`을 가져온 커밋)의 `web_player/server/skip_captions.py`에 그대로 있다. M9에서 루트 파이프라인의 `qwen_llama` 장면 설명 백엔드로 옮길 때 이 원본을 쓴다(`git show 1959eba:web_player/server/skip_captions.py`).

**`skip-scene` 응답:** `{status, scene, reason, low_info}`

| `status` | 언제 | 플레이어 표시 |
| --- | --- | --- |
| `ready` | 파이프라인 완료, MCP 서버에서 이 작업의 저장 자막을 모두 읽음(서버가 꺼졌거나 응답하지 않으면 같은 작업의 사본, 아래 "M4 보완") | `scene` 다음 줄에 `reason`. `reason`이 비면 위험 유형 |
| `preparing` | 파이프라인이 아직 `waiting`/`queued`/`running` | `설명을 준비하고 있어요` + 위험 유형 |
| `unavailable` | 그 밖의 모든 경우(아래) | 위험 유형만 |

`unavailable`이 되는 경우: 파이프라인 미연결·실패·취소, MCP 서버 꺼짐·응답 없음(5초)인데 쓸 수 있는 사본도 없음, 결과의 `pipeline_job_id`가 작업 기록과 다름, 구간에 `segment_id`가 없음, 받은 기록의 엔진·유형·시간이 구간과 다름, 파이프라인이 자막을 만들지 못함(`subtitle` 없음), 자막이 웹 계약(글자 수 등)에 맞지 않음. 범위를 찾지 못하거나 작업이 없으면 기존처럼 404다. 어떤 경우에도 웹 서버는 장면을 새로 설명하지 않는다(VLM·LLM 호출 없음).

**해석한 부분**

1. **1.0·1.1 섞임 방지.** 같은 영상이라도 1.0·1.1 측정값은 다른 파이프라인 작업이 된다. 그런데 `segment_id`는 영상 내용과 순번으로만 정해져 두 작업에서 같을 수 있다. 그래서 세 가지를 함께 확인한다.
   - `segment_id`는 그 웹 작업의 `pipeline_job_id`로만 조회한다.
   - 붙일 때 결과에 `pipeline_job_id`를 함께 저장하고, 조회 전에 작업 기록과 같은지 본다.
   - 받은 기록의 엔진 이름(`lumi-1.0`/`lumi-1.1`), 유형, 시간(ms)이 구간과 정확히 같은지 본다.
2. **유형 목록은 기존 기준을 쓴다.** 엔진 이름과 버전별 유형은 `B2_VERSIONS`·`B2_HAZARD_TYPES`(웹 계약)에서 가져온다. 새로 적은 유형 목록은 없다.
3. ~~MCP 서버가 꺼지면 저장본이 있어도 위험 유형만.~~ 사용자 결정으로 바뀌었다. 아래 "M4 보완"을 본다.
4. **"준비 중"은 설명이 아니라 상태다.** 파이프라인이 돌고 있으면 MCP를 부르지 않고 바로 `preparing`을 돌려준다. 건너뛰기는 기다리지 않는다.
5. **정보 부족(`low_info`).** 파이프라인이 만든 정보 부족 문장(`scene_line`)을 그대로 보여준다. 근거에 VLM 장면 문장이 있어도 쓰지 않는다. 자막이 없는 구간에서 근거 문장을 대신 쓰지도 않는다.
6. **여러 구간이 겹친 범위.** 플레이어는 겹친 구간을 하나로 건너뛴다. 이때 구간마다 자막을 읽어서 하나라도 실패하면 전체를 `unavailable`로 둔다(일부만 설명하지 않음). 장면은 정보가 충분한 구간의 문장을 최대 2개(` / `로 연결) 쓰고, 모두 정보 부족이면 정보 부족 문장을 쓴다. 이유 문장은 서로 다른 것이 2개 이하일 때만 이어 쓰고, 더 많으면 비워서 위험 유형이 대신 나오게 했다.
7. **"건너뛰었어요"는 실제로 건너뛴 뒤에만.** 파이프라인의 `reason_line`은 모두 "건너뛰었어요"로 끝난다. 그래서 버튼을 누른 것만으로는 띄우지 않고, 영상이 목표 시각에 도착했을 때만 띄운다. 그냥 재생해서 지나간 구간, 다른 곳으로 이동한 경우에는 자막이 없다.
8. **README는 고치지 않았다.** `README.md`의 로컬 장면 모델 설명(`LUMI_SCENE_*`, 82~85행과 183행)은 이제 맞지 않는다. 사용자 요청대로 마이그레이션 마지막 단계에서 고친다.
9. **결과 파일은 여전히 내려주지 않는다.** `pipeline-result.json`은 결과 API 허용 목록에 넣지 않았다. 웹에는 붙인 필드와 `skip-scene` 응답만 나간다.
10. **모델이 직접 넣은 `scene`은 표시하지 않는다.** 실험 모델(V05)이나 이전 결과의 `danger_segments[].scene`은 저장은 되지만 건너뛴 뒤 자막에는 쓰지 않는다. 자막은 파이프라인이 만든 것만 쓴다(판정과 설명의 분리).

**확인한 것(`tests/test_skip_scene.py`, `tests/test_danger_skip.cjs`)**

- C05·W03: 저장된 `scene_line`·`reason_line` 반환, 장면 설명 도구 호출 없음, 파이프라인이 먼저 끝나도 한 번만 붙음
- 실패 상황: 파이프라인 미완료(`preparing`, 2초 안에 응답, MCP 호출 없음), 실패·취소, MCP 서버 꺼짐(가짜 서버와 닫힌 포트의 실제 클라이언트), 미연결, 자막 없음, 계약에 맞지 않는 자막 → 모두 위험 유형만
- `low_info`: 정보 부족 문장을 그대로 쓰고 VLM 문장은 쓰지 않음, 겹친 구간에서는 정보가 있는 장면을 우선
- 1.0·1.1: 같은 영상의 두 작업이 각자의 파이프라인 작업만 조회, 다른 엔진 기록 거부, 결과의 `pipeline_job_id`가 바뀌면 조회하지 않음
- 즉석 설명 제거: `LocalSceneModel`이 없고, `LUMI_SCENE_PREPASS=1`이어도 `original-intervals.json`을 쓰지 않음
- 플레이어(Node): 목표 시각 도착 뒤에만 자막, 위험 유형 → 저장 자막 순서, 준비 중 문구, 실패·`null`·빈 장면이면 위험 유형만, 다른 곳으로 이동·그냥 재생하면 자막 없음, 늦게 온 응답 무시
- 실제 환경(조건부): 루트 MCP 서버로 붙이기 → `ready`, 서버를 끈 뒤 → 사본으로 `ready`(M4 보완)

### M4 보완 (M5 전): MCP 서버가 꺼졌을 때 자막 사본, 경고 자막 템플릿

사용자 요청으로 M4 해석 3을 바꾸고, 파이프라인 경고 자막을 템플릿으로 바꿨다.

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/pipeline_adapter.py` | `NoResponse`(응답 없음), `unreachable`(꺼짐·무응답 판별), `saved_copy`(사본 검증) 추가. `attach_pipeline`이 결과에 엔진 이름 `pipeline_engine`을 함께 남긴다. `describe_skip`은 구간마다 MCP 값을 먼저 쓰고, 그 구간 호출이 꺼짐·무응답으로 실패했을 때만 사본을 쓴다. | MCP가 응답하면 MCP 값이 우선(보강 에이전트가 나중에 고쳤을 수 있음). 꺼졌을 때만 사본. |
| `server/contracts.py` | `DangerSegment` 주석 | 사본의 역할, `warning_line`은 웹에 두지 않음 |
| `tests/test_skip_scene.py`, `tests/test_pipeline_adapter.py` | 사본 테스트 추가, 가짜 MCP에 `silent`(무응답)·`lost`(구간별 연결 끊김) 추가, 실제 서버 테스트를 "끈 뒤 사본" 확인으로 바꿈 | 아래 "확인한 것" |

**사본을 쓰는 조건.** 그 구간의 `get_segment_evidence` 호출이 연결 실패(`httpx` 전송 오류, `ConnectionError`), 응답 없음(5초, `NoResponse`·`TimeoutError`), MCP 연결 끊김(`CONNECTION_CLOSED`)으로 끝났을 때만 쓴다. MCP가 응답했으면 사본을 쓰지 않는다. 오류 응답(구간 없음 등), 다른 엔진의 기록, 자막 없는 기록이 그런 경우이고, 이때는 위험 유형만 보인다. 사본에도 같은 대조 규칙을 적용한다.
- 결과의 `pipeline_job_id`가 작업 기록과 같다(다르면 MCP도 부르지 않음).
- 결과의 `pipeline_engine`이 작업 엔진(`B2_ENGINE_NAMES[model_id]`)과 같다. M4 직후 결과처럼 이 값이 없으면 사본을 쓰지 않는다.
- 구간 유형이 그 엔진의 검사 유형(`B2_HAZARD_TYPES`) 안에 있다.
- 사본은 붙일 때 파이프라인 기록과 시간(ms)·유형이 정확히 맞은 그 구간에만 들어 있다. 건너뛴 범위와 구간을 맞추는 방식(`matching_segments`)도 그대로다.
- 사본이 웹 계약(`SavedSubtitle`)에 맞는다. 비어 있으면(파이프라인이 자막을 못 만듦) 위험 유형만 보인다.

**정한 부분**
1. **겹친 범위는 구간별로 정한다.** 응답한 구간은 MCP 값, 연결이 끊긴 구간은 사본을 쓴다. 어느 쪽이든 하나라도 쓸 수 없으면 전체를 위험 유형만으로 둔다(M4의 "일부만 설명하지 않음" 그대로).
2. **파이프라인 연결 설정이 없으면 사본도 쓰지 않는다.** `LUMI_PIPELINE_MCP_URL`을 비우면 "꺼짐"이 아니라 "연결 안 함"으로 보고 위험 유형만 보인다(M4와 같음).

**파이프라인 경고 자막(루트 `lumi_pipeline`, 같은 커밋).** 위험 3초 전 경고(`warning_line`)는 이제 LLM이 쓰지 않는다. 위험 유형만으로 만드는 템플릿(`subtitles.WARNING_TEMPLATES`, `HAZARD_LABELS` 8종)이라 장면 내용이 들어가지 않는다. 프롬프트는 `gated-subtitle-ko-v2`가 됐고 LLM 응답은 `scene_line`만 담는다. 웹은 `warning_line`을 쓰지 않지만, 테스트 가짜 기록의 값을 템플릿으로 맞췄다. 실제 서버 테스트에서는 템플릿이 나오고 VLM 장면 문장이 경고에 없는지 확인한다. 자세한 규칙은 명세 04 §3과 `lumi_pipeline/docs/SCHEMA.md`에 있다.

**확인한 것**
- MCP 값 우선: 결과 사본과 MCP 값이 다르면(보강으로 다시 씀) MCP 값을 보여준다.
- 서버 꺼짐: 사본으로 `ready`가 되고, MCP 호출은 먼저 시도한다. 이것을 가짜 서버와 닫힌 포트의 실제 클라이언트로 확인했다.
- 무응답: 응답하지 않는 서버에서도 시간 제한 안에 사본을 보여준다. 건너뛰기를 막지 않는다.
- 정보 부족 사본: 정보 부족 문장을 그대로 보여준다.
- 사본 없음: 서버가 꺼졌고 자막도 없으면 위험 유형만 보인다.
- 응답한 서버는 사본으로 덮지 않는다: 구간 없음, 다른 엔진 기록, 자막 없음이면 위험 유형만 보인다.
- 사본 대조: 다른 파이프라인 작업, 다른 엔진, 엔진 이름 없음, 엔진이 검사하지 않는 유형이면 위험 유형만 보인다.
- 겹친 범위: 한 구간은 MCP 값, 연결이 끊긴 다른 구간은 사본으로 합쳐진다.
- `unreachable` 판별: 연결 실패·무응답·연결 끊김은 "꺼짐"이고, 도구 오류·잘못된 인자·형식 오류는 "꺼짐"이 아니다.
- 실제 환경(조건부): 루트 서버에서 `warning_line`이 템플릿이고 경고에 장면 문장이 없다. 서버를 끈 뒤에는 사본으로 같은 자막이 나온다.

### M5: 엔진 버전 표시, `correction` 기록, `NEAR_CRITERIA`

명세 07 §2 M5(04 §2.3, 02 §5, 08 §1.1, V02~V05, G04·G05).

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `web/engine-label.js` (새 파일) | 엔진 이름·실험 모델·"검사하지 않음"을 정하는 순수 함수(`jobTitle`, `resultStatus`, `dangerViewPrefix`, `skipCaptionTitle`, `uncheckedHazardTypes`). `index.html`과 `tools/build_preview.py`에 `app.js` 앞으로 넣었다 | 화면 규칙을 Node로 테스트하려고 DOM 코드와 나눔 |
| `web/app.js` | 작업 목록 제목, 결과 상태(`#result-status`, 툴팁 포함), 위험 타임라인 접두어(이전 `B2 ` → `루미 1.0 `), 건너뛴 뒤 자막 툴팁을 위 함수로 만든다. `lumi-partial-1-1` 하드코딩 제거 | 04 §2.3 |
| `web/danger-skip.js` | `engineTitle` 옵션. 건너뛴 순간의 엔진 이름을 `#skip-caption`의 `title`에 넣고, 자막을 지울 때 함께 지운다 | 늦게 온 설명도 건너뛴 작업의 이름을 단다 |
| `server/main.py` | `/api/config`에 전체 유형 목록 `hazard_types`. 루미 작업의 `correction`을 시작(`running`/`not_requested`)·완료·실패·취소·재시작(진행 중이던 작업 → `failed`) 때 기록 | V02, 02 §5 |
| `server/contracts.py` | `Correction`(·`CorrectionEngine`·`CorrectionStrength`·`CorrectionSegment`) 계약. 통과 후보는 `completed`에만, 구간 상태는 재검사가 끝난 상태에만, `no_verified_candidate`에는 `verified` 구간 없음, 엔진 이름은 모델과 맞아야 함 | 02 §5 |
| `server/pipeline_adapter.py` | `correction_record`. 파이프라인이 분석보다 늦게 끝나 구간 id를 붙일 때 `correction.segments`를 다시 채운다 | 구간은 파이프라인 `segment_id`로 부름 |
| `LUMI-preview.html` | 다시 생성 | |
| 테스트 | `tests/test_engine_label.cjs`(새), `tests/test_correction.py`(새), `tests/test_danger_skip.cjs`(툴팁), `tests/test_app.py`(설정·스크립트) | 아래 "확인한 것" |

**정한 부분**
1. **`correction`은 작업 기록 최상위에 둔다.** 명세 이름은 `PipelineResult.correction`이지만, 분석 결과가 생기기 전(`running`)과 실패·취소 뒤에도 상태가 있어야 해서 결과(`result`) 안이 아니라 `pipeline_status`처럼 작업 기록에 둔다. 루미 1.0·1.1 작업에만 있다.
2. **`segments`는 재검사가 끝났을 때만 채운다.** `completed`·`no_verified_candidate`에서 파이프라인 `segment_id`가 붙은 원본 구간마다 하나씩 둔다. `verified`는 통과 후보가 있고 보정본 위험 구간 중 같은 유형이 그 구간과 겹치지 않을 때만이다. 통과 후보가 없으면 모두 `failed`, 보정본 구간을 읽을 수 없으면 아무 구간도 `verified`가 아니다. 파이프라인이 없으면 비어 있다.
3. **원본만 검사(`detect`)는 작업 상태와 상관없이 `not_requested`다.** 보정을 요청하지 않았으므로 실패·취소도 보정 실패가 아니다.
4. **M5 이전 작업 기록에는 만들지 않는다.** 재시작 때 `correction`이 있던 진행 중 작업만 `failed`로 바꾼다.
5. **루미 엔진 판별은 모델 형식 `b2`로 한다.** 내장 1.0·1.1만 이 형식이고 업로드 모델은 확장자가 형식이 된다. 그 밖의 모델은 모두 `실험 모델 결과`로 표시한다(서버는 M3부터 파이프라인 설명을 실행하지 않음).
6. **"검사하지 않음"은 엔진이 지원하지 않는 유형만이다.** `/api/config`의 `hazard_types`에서 그 엔진의 `lumi_hazard_types`를 뺀다. 사용자가 고르지 않은 유형은 이전처럼 "선택 N유형"과 툴팁으로 나타낸다. 유형 목록이 없는 단독 미리보기에서는 엔진 이름만 보인다.
7. **결과 상태에 엔진 이름이 늘 나온다.** 그래서 전체 유형을 보정 검증한 결과처럼 이전에 상태가 비어 있던 경우에도 `루미 1.1`이 보인다.

**파이프라인 `NEAR_CRITERIA`(루트 `lumi_pipeline`, 같은 커밋).** 규칙 엔진 구간(정적·동적 공간 패턴)의 같은 버전 측정 중앙값이 같은 버전 기준값 근처면 사유 `NEAR_CRITERIA`를 붙이고, `GateDecision.criteria`에 비교 기록(`compared`/`no_measurement`/`no_criteria`/`not_comparable`)을 남긴다. 판정은 바꾸지 않는다. 자막 `reason_line`은 `화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요.`처럼 기준에 가깝다는 사실만 밝히고, `warning_line`은 그대로 유형 템플릿이다. 측정 `source`가 판정 엔진과 다르면 `not_comparable`이고 기준 비교·면적 표현에 쓰지 않는다(V04). 정한 부분:
- 정수 측정(`pattern_pairs`)의 근처는 명세 예("6 → 6~7") 그대로 `기준값 ≤ 값 ≤ 기준값 + 1`이다. 실수 측정은 `±relative_margin`(10%)이다.
- CNN 구간은 대상이 아니다(V3에서 다시 정함). PySide6 경로(A1 엔진 판정 + A1 측정)는 같은 엔진이지만 기준값이 없어 `no_criteria`다.
- 기준 근접 문구가 면적 표현을 대신한다. CNN 프로필도 `NEAR_CRITERIA`를 켠다.
- 보강 에이전트는 `NEAR_CRITERIA`를 해결하지 않고, 다시 쓴 자막에도 기준 근접 문구를 유지한다.
자세한 규칙은 명세 08 §1.1과 `lumi_pipeline/docs/SCHEMA.md` `GateDecision`에 있다.

**Neo4j 원칙(문서만, 구현은 K-5).** 사용자 결정에 따라 명세 13 §3.1·§3.3을 고쳤다. Neo4j는 AuraDB Free(`neo4j+s://`)이고 접속 정보는 `.env`의 `NEO4J_URI`·`NEO4J_USER`·`NEO4J_PASSWORD`다. 3일 동안 쓰지 않으면 정지되므로, 연결할 수 없으면 K-5 테스트(K02, K05)는 건너뛴다. Neo4j에는 PDF 본문을 올리지 않고 구절의 위치(쪽, 절, 짧은 시작·끝 문구)만 넣는다.

**확인한 것**
- 작업 목록: `루미 1.0 · 보정 검증`, `루미 1.1 · 원본 검사`, 실험 모델은 `{이름} · 실험 모델 결과`.
- V02: 1.0 결과 상태가 `루미 1.0 · 원본 검사 완료 · 동적 공간 패턴 검사하지 않음`이고, 감광 0% 결과도 끝에 같은 문구가 붙는다. 어느 문구도 동적 공간 패턴을 "미검출·검출 안 됨·없음"으로 말하지 않는다. `/api/config`의 전체 유형에서 1.0 유형을 빼면 `동적 공간 패턴` 하나다.
- V05: ROI 1.2·업로드 모델 결과는 `실험 모델 결과`이고 타임라인 접두어가 없다. 서버는 `correction`도 파이프라인 필드도 만들지 않는다.
- 1.1 결과에는 "검사하지 않음"이 없고, 유형을 골랐으면 `선택 N유형`과 툴팁 목록이 나온다.
- 툴팁: 건너뛴 순간의 엔진 이름이 붙고, 그 뒤 다른 결과를 골라도 늦게 온 설명은 처음 이름을 유지한다. 다른 결과를 열면 지워진다.
- `correction`: 원본만 검사 → `not_requested`, 진행 중 → `running`, 통과 후보 있음 → `completed`(파일 이름·보정 종류·구간 `verified`), 없음 → `no_verified_candidate`(구간 모두 `failed`), 실패·취소·재시작 → `failed`/`cancelled`. 파이프라인이 먼저 끝나든 나중에 끝나든 같은 기록이 된다. 보정본에 같은 유형이 겹치면 그 구간은 `failed`이고, 다른 유형이나 끝에 닿기만 한 구간은 영향이 없다. 맞지 않는 기록(다른 엔진 이름, 실행 중인데 통과 후보, V2.3 상태 값 등)은 계약이 거부한다.
- 버전 분리: 같은 영상의 1.0·1.1 작업은 각자의 파이프라인 작업만 읽는다(M4 테스트 그대로 통과).

### M6: 보정·장면 설명 진행률 따로 표시

명세 07 §2 M6(04 §2.2, W04). 프론트엔드 개발자가 UI를 개편 중이라 진행률은 서버 API에 넣고 화면에는 최소한만 붙였다. 화면 연동 안내는 `docs/frontend_integration.md`(새 문서)에 있다.

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/job_progress.py` (새 파일) | `job_phases`: 루미 실행(`lumi`)과 장면 설명(`explanation`)의 상태·진행률·단계, 그리고 `playable` | 두 진행률을 따로, 저장 없이 작업 기록에서 계산 |
| `server/main.py` | 작업을 돌려주는 모든 API(`GET /api/jobs`, `POST /api/jobs`, 취소, 자막 가져오기)가 `phases`를 붙인 작업을 돌려준다(`public_job`) | |
| `web/job-progress.js` (새 파일) | 진행 줄 문구(`jobProgressSummary`), 툴팁(`jobProgressTitle`), 새로 고침 조건(`jobIsActive`) | 화면 규칙을 DOM과 분리 |
| `web/app.js` | 작업 목록에 진행 줄 하나 추가, 설명이 진행 중이면 계속 새로 고침 | 최소 연결 |
| `web/index.html`, `tools/build_preview.py`, `LUMI-preview.html` | `job-progress.js` 추가, 미리보기 다시 생성 | |
| `docs/frontend_integration.md` (새 문서) | 원본 대비 화면 코드 변경, 화면이 쓰는 API 필드(건너뛰기 자막, 엔진 표시, `pipeline_status`, 두 진행률, `correction`)와 문구 예 | UI 개편 대비 |
| 테스트 | `tests/test_job_progress.py`(새), `tests/test_job_progress.cjs`(새), `tests/test_app.py`(스크립트) | 아래 "확인한 것" |

**정한 부분**
1. **`phases`는 저장하지 않고 응답할 때 계산한다.** 원래 값(`status`·`progress`·`stage`, `pipeline_*`)이 이미 작업 기록에 있으므로, 둘이 어긋날 일이 없게 했다.
2. **`playable`은 루미 실행이 끝나 결과가 있을 때다.** 보정본이 나오는 시점이 곧 루미 작업 완료이기 때문이다. 통과 후보가 없거나 원본만 검사한 작업도 원본 + 건너뛰기로 재생할 수 있으므로 `true`다.
3. **원본만 검사한 작업은 `lumi.mode: detect`로 구분한다.** 화면은 `원본 검사 30%`로 보이고 "보정"이라는 말을 쓰지 않는다. 진행률은 작업 자체의 진행률이라 지우지 않았다.
4. **장면 설명이 없는 경우를 하나의 문구로 묶는다.** 실패, 취소, MCP 꺼짐(연결 실패), 파이프라인 미연결(`off`)은 모두 `장면 설명 없음`이다. 사유는 툴팁에만 넣는다(작업 실패가 아니므로).
5. **대기 중인 작업의 설명은 실제로 시작될 때만 `waiting`이다.** 파이프라인이 연결돼 있고 로컬 루미 실행일 때만 그렇고, 아니면 처음부터 `off`다.
6. **알 수 없는 단계 코드는 보이지 않는다.** 파이프라인 단계는 `queued`·`probe`·`detecting`·`scenes`·`evidence`·`agent`·`warning`만 그대로 넘기고, 화면이 한글로 바꾼다.

**확인한 것**
- W04 설명이 먼저 끝남: 보정은 `running 50%`이고 설명은 `completed`이며 `playable`은 `false`다. 루미가 끝나면 `true`가 된다.
- W04 보정이 먼저 끝남: 설명이 `running 50%`여도 `playable`은 `true`이고, 보정본 파일이 제공되며, `skip-scene`은 `preparing`이다. 설명이 끝나면 `ready`가 된다.
- 설명 실패, 시작부터 MCP 꺼짐, 진행 중 MCP 꺼짐: 설명은 `failed`(사유 포함)가 되지만 보정은 계속 자기 진행률(`50%`, 단계)을 보고한다. 작업은 완료되고, 재생 가능하며, 보정본이 제공되고, `correction`은 `completed`, 원본 구간은 그대로, `skip-scene`은 위험 유형만 보인다.
- 원본만 검사 + 파이프라인 미연결: `mode: detect`, 설명 `off`, `correction`은 `not_requested`. 취소 응답에도 `phases`가 있다.
- 자막 작업·실험 모델은 `phases`가 `null`이다.
- 화면(Node): `보정 70% · 장면 설명 40%`, `재생 가능 · 장면 설명 40%`, 설명이 없으면 `장면 설명 없음`, 원본만 검사하면 "보정"이라는 말이 없다. 설명이 진행 중인 완료 작업은 계속 새로 고친다. 실패·취소 작업과 `phases`가 없는 작업에는 진행 줄이 없다.

### M7: LLM·VLM을 OpenAI로 교체, 개인정보 안내

명세 07 §2 M7(05 §4.1, 06 §2.4, W05). 장면 설명(VLM), 건너뛰기 자막 문장, 질의응답 답변을 모두 OpenAI `gpt-4.1-mini`(Responses API)로 만든다. OpenAI는 루트 MCP 서버만 부르고, 웹은 그 결과와 안내 문구만 받는다.

루트(설명 파이프라인)

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/hazard_subtitles/openai_client.py` (새 파일) | `OpenAIResponses`(`POST /v1/responses`, 엄격한 JSON 스키마, `store: false`, 응답 크기 상한), 키·모델 읽기(`openai_key`, `openai_model`), 일일 한도 `DailyQuota`(SQLite `openai_usage.sqlite3`, `BEGIN IMMEDIATE`로 여러 연결이 한 카운터를 셈) | 한 곳에서만 호출 |
| `lumi_pipeline/vlm/openai_backend.py` (새 파일) | `OpenAISceneDescriber`: `describe_scene`(키프레임 최대 3장), `caption`(전후 장면 1장), `write_lines`(글만) | `SceneDescriber` 프로토콜 그대로 |
| `lumi_pipeline/vlm/base.py`, `contracts.py`, `config.py`, `config/pipeline.yaml` | `vlm.backend: openai` 기본, `openai_model`, `timeout_seconds`, `image_detail` 추가. `gemini`는 선택지로 남김 | |
| `lumi_pipeline/tools/__init__.py`, `tools/scene.py`, `tools/adjacent.py` | 모델 호출 실패를 `DescriberError`로 구분 | 근거 부족과 호출 실패를 나눔 |
| `lumi_pipeline/orchestrator.py`, `subtitles.py` | 키 없음이면 `KEY_MISSING`으로 설명만 실패. 장면 설명 호출이 실패한 구간은 자막을 만들지 않음(`NO_SCENE_SUBTITLE`). `privacy_notice`, `capabilities()`에 모델·안내·한도·사용량 | W05 |
| `server/hazard_subtitles/rag_generator.py`, `lumi_pipeline/qa.py` | `OpenAIChatGenerator`(인용 검증은 Gemini와 같은 `chat_result`), 파이프라인 질의응답이 같은 모델·같은 카운터를 씀. 실패하면 근거 카드 답변 | 05 §4.1 |
| `server/main.py` | MCP 도구 `get_pipeline_capabilities` 추가(27종) | 웹이 안내 문구를 받음 |
| `.env.example` | `OPENAI_API_KEY`, `LUMI_OPENAI_ENV_FILE`, `LUMI_OPENAI_MODEL`, `LUMI_HAZARD_CHAT_DAILY_REQUESTS`(값 없음) | 웹과 같은 이름 |
| `tests/conftest.py` | 모든 테스트에서 OpenAI 환경변수를 지우고, 가짜 응답을 넣지 않은 요청은 막는다(`BlockedOpenAI`) | 실제 OpenAI 호출 금지 |

웹플레이어

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/pipeline_adapter.py` | `PipelineLink.explanation_notice()`: `get_pipeline_capabilities`의 `privacy_notice`를 3초 안에 받아 5분 기억. 못 받으면 조심스러운 대체 문구(30초 뒤 다시 물음), 파이프라인 미연결이면 `None` | 06 §2.4 |
| `server/main.py` | `GET /api/config`에 `explanation_notice` | 새 데이터는 서버 API에 |
| `web/index.html`, `web/styles.css`, `web/app.js`, `LUMI-preview.html` | "분석 시작" 버튼 아래 안내 한 줄(`#ai-notice`), 값이 없으면 숨김 | 최소 연결 |
| `.env.example` | OpenAI 항목을 빼고 "루트 `.env`에 넣으라"는 안내로 바꿈 | 키는 루트 `.env` 한 곳 |
| `docs/frontend_integration.md` | `explanation_notice` 필드, 규칙 9(안내 문구를 화면에서 새로 쓰지 않음), W05 표시 | UI 개편 대비 |
| 테스트 | `tests/test_explanation_openai.py`(새), `tests/test_pipeline_adapter.py`(가짜 MCP에 `get_pipeline_capabilities`, 실제 MCP 연결에서 `explanation_notice`가 `null`) | 아래 "확인한 것" |

**정한 부분**
1. **OpenAI는 루트 MCP 서버만 부른다.** 그래서 키는 루트 `.env` 한 곳에만 있고, 일일 한도(`LUMI_HAZARD_CHAT_DAILY_REQUESTS`, 기본 30)도 루트 데이터 폴더의 카운터 하나로 장면 설명·전후 장면·자막 문장·챗봇 답변을 함께 센다. 날짜는 UTC 기준이라 한국 시간 오전 9시에 초기화된다. 웹 챗봇이 루트 MCP를 거치게 되는 것은 M8이다. 그때까지 웹 챗봇은 옛 경로(`integrations.hazard_chat` → `hazard_mcp`, 이 저장소에 없음)라 동작하지 않는다.
2. **장면 설명 호출이 실패하면 자막은 위험 유형만.** 키 없음은 파이프라인 전체가 `failed`(`KEY_MISSING`)가 된다. 한도 초과·시간 초과·이상한 응답은 그 구간의 `scene`만 실패로 기록하고 `subtitle`을 만들지 않는다. 정보 부족 자막(`low_info`)은 모델이 실제로 화면을 보고 "확인하기 어렵다"고 답했을 때만 쓴다. 게이트는 원래대로 `VLM_LOW_INFO`를 붙여 불확실로 둔다(안전 쪽).
3. **판정과 `warning_line`은 OpenAI와 무관하다.** 판정·게이트 사유는 루미 엔진 결과에서만 나온다. `warning_line`은 유형 템플릿이고 프롬프트에 넣지 않는다. 응답에 판정 필드를 끼워 넣어도 스키마 검증에서 버린다.
4. **키는 어디에도 찍지 않는다.** 오류 문구는 고정 문장이고 OpenAI 응답 본문도 옮기지 않는다. `repr`에는 모델 이름만 나온다. 잘못된 키·모델 값도 오류 문구에 다시 적지 않는다.
5. **개인정보 안내는 루트 서버가 설정에서 만든다.** 보내는 것만 사실대로 적고("위험 구간과 그 앞뒤 장면의 일부 프레임(축소 이미지)", "질문과 검색한 근거 문장"), OpenAI의 보관·이용 방식은 "LUMI가 확인한 내용이 아닙니다"로 단정하지 않는다. 웹이 서버에 물어보지 못하면 "전송될 수 있어요"로 조심스럽게 쓴다.
6. **`web_player/README.md` 177행**의 옛 안내("영상과 프레임은 전송하지 않습니다")는 README 정리 단계에서 고친다(마이그레이션 마지막 단계에서 README를 고치기로 함).

**확인한 것** (모두 가짜 OpenAI 응답, 실제 호출 없음)
- 요청 모양: 헤더에는 `Authorization`만, 키프레임 3장이 `detail: low` data URL, 엄격한 스키마, `store: false`. 자막 문장 요청에는 이미지·`warning_line`·템플릿이 없다.
- W05 키 없음: 파이프라인은 `KEY_MISSING`으로 실패, 챗봇은 근거 카드 답변. 웹 작업은 완료·재생 가능, 보정 검증 모드도 완료, 설명은 `failed`(사유 포함), `skip-scene`은 위험 유형만.
- 한도 초과(한도 2): 첫 구간은 자막이 있고 둘째 구간은 `scene` 오류 + 자막 없음, 실제로 나간 요청은 정확히 2개, 챗봇은 근거 카드로 돌아간다. 웹에서는 둘째 구간만 위험 유형으로 보인다.
- 시간 초과: 장면 설명만 실패, 판정·경고는 기준과 같다(`VLM_LOW_INFO`만 추가).
- 이상한 응답 11가지(빈 출력, 거절, JSON 아님, 필드 누락·추가, 잘못된 형식, 미완료 상태 등)는 모두 실패로 기록된다.
- 판정을 바꾸려는 응답(금지 표현, 끼워 넣은 판정 필드)에도 판정·게이트 사유(`NEAR_CRITERIA` 포함)는 그대로다.
- 키가 찍히지 않음: 실패 5종에서 로그(DEBUG), 상태, `capabilities`, 결과, 오류, 챗봇 답변, 저장 파일, `repr`에 키가 없다.
- 모델 이름은 `LUMI_OPENAI_MODEL`이 설정 `vlm.openai_model`보다 먼저다. `LUMI_OPENAI_ENV_FILE`도 읽는다(파일이 없으면 경로를 적지 않고 실패).
- 안내 문구: 서버 문구 그대로, 한 번만 묻고 기억, 미연결·외부 전송 없는 백엔드는 `null`, 꺼짐·무응답·이상한 값은 대체 문구, 실패 뒤 30초가 지나면 다시 묻는다.

### M8: 챗봇을 루트 MCP에 연결

명세 07 §2 M8(05 §1·§4, 03 §0, A01). 웹 챗봇이 옛 `hazard_mcp` 대신 루트 MCP 서버의 `ask_hazard_question`을 M3 어댑터와 같은 연결(`LUMI_PIPELINE_MCP_URL`, `McpPipeline`)로 부른다. OpenAI는 M7대로 루트만 부르고, 웹에는 OpenAI 호출 코드가 없다.

루트(설명 파이프라인)

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/main.py` | `ask_hazard_question`: `pipeline_job_id`만 주면 영상 전체 질문(A01), `pipeline_job_id`+`segment_id`면 구간 질문. 유형 설명 질문에 `hazard_types`(선택) 추가. 파이프라인 구간과 기존 장면·유형 지정을 함께 주면 거절 | 웹이 재생 위치를 구간 id로 바꿔 넘김 |
| `lumi_pipeline/qa.py` | 구간 답변의 판정 줄에 엔진 이름·버전(`루미 1.1 규칙 엔진(LUMI)(lumi-1.1@…)`), `pipeline.engine`. `answer_pipeline_video_question`(실제 구간 기록으로 집계, 구간이 없으면 생성 모델 없이 "위험 구간이 없어요" + 안전 보증 아님). 빈 근거 계산은 50초 안에서만(넘으면 확인하기 어려운 항목). `unavailable` 목록 | 엔진 분리, A01, 장애 격리 |
| `server/hazard_subtitles/chat.py` | 안전 질문("안전해?", "봐도 돼?")에는 고정 안내(`SAFETY_NOTE`)를 맨 앞에. 답변 생성 55초 한도. `generation_error`(근거로만 정리한 이유), `unavailable`(지식 그래프에 규칙이 없는 유형은 정의만 쓰고 기준·근거 카드는 "확인하기 어려운 항목"). `동적 공간 패턴` 별칭 | 05 §4, 설계 원칙 6 |
| `server/hazard_subtitles/rag_generator.py` | 지시문에 "안전 보증 금지, 미검출 ≠ 안전" 추가. 생성 답변이 안전을 단정하면(`SAFETY_ASSERTION`) 쓰지 않고 근거 답변으로 | 안전 단정 금지 |

웹플레이어

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `server/hazard_chat.py` (다시 씀) | 질문 범위 정하기(`plan_question`): 재생 위치가 이 작업의 설명된 구간 안이면 `segment`(그 작업의 `pipeline_job_id`+`segment_id`), 영상 전체 질문이면 `video`, 그 밖은 `type`(id 없음, 구간 안이면 그 유형만). 엔진·작업이 다른 답은 버림(`mismatch`). 실패는 모두 `mode: "error"` 답변 | 03 §0, A01, V01 |
| `server/main.py` | `POST /api/hazard-chat`: 이 영상·모델·작업의 완료된 분석을 찾아 `hazard_chat`에 넘김. 전체 120초 한도, 동시 2개. `hazard_chat_configured`는 파이프라인 연결 여부 | 장애 격리 |
| `server/integrations.py` | 옛 `hazard_chat`(`../MCP` 실행) 삭제 | `../MCP`·`../RAG` 사용 안 함 |
| `tools/package_project.py` | `../MCP`·`../RAG` 묶기 삭제 | 같은 이유 |
| `.env.example` | `LUMI_PDF_RAG_DIR` 삭제(루트 `.env`에서 정함), 챗봇도 루트 MCP를 쓴다는 안내 | |
| `web/chat-reply.js` (새 파일), `web/app.js`, `web/index.html`, `web/styles.css`, `LUMI-preview.html` | 답변에 엔진·범위 머리글, 안내, "확인하기 어려운 항목", fallback 사유, "참고 자료"(웹 주소만 링크). 질문에 늘 지금 모델·작업 id | 최소 연결 |
| `docs/frontend_integration.md` | §3.6 챗봇 API(요청, 범위, 응답 필드, 오류 코드), 규칙 10~12 | UI 개편 대비 |

**정한 부분**
1. **재생 위치는 구간 id로만 넘긴다.** 위치가 이 작업의 위험 구간 안이고 그 구간의 장면 설명이 끝났을 때만 `segment_id`를 쓴다. 구간이 겹치면 질문에 적힌 유형, 없으면 가장 짧은 구간을 고르고 다른 유형이 겹쳐 있다고 알린다. 보정본 화면에서 물어도 원본 시각의 원본 구간 기준이다(보정본에만 남은 위험이면 그 유형 설명으로 답하고, "구간 없음"이라 하지 않는다).
2. **답은 그 작업의 엔진 기준이다.** 웹은 그 작업의 `pipeline_engine`이 모델과 같을 때만 파이프라인을 쓰고, 루트 답의 `pipeline.job_id`·`engine`(영상 전체면 `engines` 전부)이 다르면 보여주지 않는다(`mismatch`). 루미 1.0은 `동적 공간 패턴`을 검사하지 않는다는 안내(V02)도 붙인다.
3. **안전하다고 하지 않는다.** 구간 밖 질문에는 "검출되지 않았다고 해서 안전이 보장되지는 않아요"를 붙인다. 안전 질문에는 루트가 고정 안내를 맨 앞에 넣고, 생성 답변이 안전을 단정하면 버리고 근거로만 정리한다(`generation_error`에 이유). 위험 구간이 0개인 영상도 "위험 구간이 없어요" + 같은 안내다.
4. **지어내지 않는다.** 근거 계산 실패·시간 초과, 장면 설명이 없는 구간, 지식 그래프에 아직 규칙이 없는 유형(M8 당시 `동적 공간 패턴`, K-1에서 O08로 채움)은 `unavailable`로 사유와 함께 보낸다. 웹은 받은 것을 그대로 보여준다.
5. **장애는 챗봇 안에만.** MCP 꺼짐(`unreachable`), 미연결·같은 PC가 아닌 주소(`not_connected`), 120초 초과(`timeout`), 도구 오류(`server_error`)는 HTTP 200 오류 답변이고 "재생·건너뛰기·자막은 그대로 쓸 수 있어요"를 붙인다. OpenAI 실패·시간 초과(55초)·한도 초과·키 없음은 오류가 아니라 근거 답변(`fallback`/`retrieved`) + `generation_error`다. 자동 재시도는 하지 않는다.
6. 출처 링크는 루트가 정한 `title`·`url`을 그대로 옮긴다(K-1부터 Notion이 아니라 논문 DOI·PDF 쪽, 웹 문서 URL, 커밋 고정 코드 링크). `http(s)`가 아닌 주소는 링크로 만들지 않는다.

**확인한 것** (가짜 OpenAI·가짜 MCP, 실제 OpenAI 호출 없음)
- 루트 `tests/pipeline/test_pipeline_chat.py`(새, 20개): 1.0·1.1 구간·영상 답변이 자기 엔진 이름·버전만 쓰고 다른 버전 이름이 없음, A01 집계(구간 2개, 유형별 범위), 생성 답변의 안전 단정 거절 → fallback, 구간 0개 영상은 생성 모델을 부르지 않음, 장면 설명 실패·근거 계산 시간 초과 → `unavailable`, 규칙 없는 유형, `hazard_types` 검사, 키 없음·한도 초과·답변 55초 초과 → 근거 답변과 사유.
- 루트 `tests/pipeline/test_pipeline_mcp.py`: 실제 서버에서 구간·영상 질문, 파이프라인 구간과 유형 지정을 섞으면 거절, `hazard_types` 유형 질문.
- 웹 `tests/test_hazard_chat.py`(새, 11개): A01(구간 안 → `segment_id`, 영상 전체 → `pipeline_job_id`만, 구간 밖 → id 없이 유형 질문 + 안전 보증 아님 안내), 1.0·1.1 분리와 다른 엔진·작업·섞인 답 버림, 설명 없는 구간·진행 중·실패·다른 엔진 결과·겹친 구간·보정본 화면·실험 모델, 출처(웹 주소만 링크)·`unavailable`·`generation_error` 그대로 전달, MCP 꺼짐·무응답(시간 초과)·도구 오류·이상한 응답·예외 → 챗봇만 오류이고 재생·건너뛰기·작업 목록은 그대로, 미연결·다른 PC 주소, 600자 제한, 웹 코드에 OpenAI·`hazard_mcp`·`hazard_rag`가 없음.
- 웹 `tests/test_pipeline_adapter.py::test_real_mcp_server_explains_the_lumi_segments`: 실제 루트 MCP 서버(가짜 VLM)에 구간·영상·구간 밖·유형 질문, 서버를 끈 뒤 챗봇만 `unreachable`이고 건너뛰기는 저장 사본으로 동작. 옛 `test_app.py::test_hazard_chat_uses_current_model_and_view_with_real_mcp`(옛 `hazard_mcp`용)는 이 테스트로 바꿨다.
- `node tests/test_chat_reply.cjs`(새, 7개): 머리글, 출처 링크 규칙, 확인하기 어려운 항목, fallback 사유, 안내, 오류, 깨진 응답.

### K-1: 근거 출처를 Notion에서 원문으로 (루트)

명세 13 §4·§5 K-1(완료 조건 K03·K04). 웹플레이어 코드는 바꾸지 않았다. 웹 챗봇은 루트 답의 `sources[]`(`title`, `url`)를 그대로 옮기므로 링크가 자동으로 바뀐다.

| 파일 | 변경 | 이유 |
| --- | --- | --- |
| `config/pdf_evidence.json` | JOR 문서에 JOR-4 구절 추가(PDF 7쪽, 인쇄 17:7, Table 1, 시작·끝 문구만). 기존 `PDF-JOR-1`~`5` 번호를 지키려고 맨 뒤에 넣어 `PDF-JOR-6`. `passage_metadata`에 `PDF-JOR-6` 주제, `topics`에 `O08` | 4.1 |
| `config/hazard_research.json` | 카드마다 `card`(Notion) 대신 `evidence`(출처 유형). pdf 카드 17개는 `{"source_type": "pdf", "document_id", "passage_index": [구절 번호]}`(번호는 `pdf_evidence.json`의 1부터 센 순서, 카드가 여러 구절이면 여러 개). W3C-1은 `web_snapshot`(URL, 조회일 2026-12-08, 절 "Intent · Note (new in WCAG 2.2)"), IRIS-1은 `code`(electronicarts/IRIS `config/appsettings.json` 28–34줄, 커밋 `6b901de` 고정). 규칙 7개의 `url`(모두 Notion) 삭제 | 4.2·4.3 |
| 같은 파일 | 동적 공간 패턴 규칙 `O08`(루미 1.1 전용)과 코드 출처 카드 `LUMI11-1`(kim-gwanuk `d7b1e87`의 `웹플레이어/colab/lumi11/vdcoreps/spatial_stft.py` 890–968줄 움직임 판정, 경계값 `config.py` 176–180줄). O08 출처는 ITU-4(정지·동적 패턴 조항)와 LUMI11-1 | 챗봇이 동적 공간 패턴 기준을 "확인하기 어려운 항목"으로 답하던 문제 |
| `server/hazard_subtitles/research_graph.py` | `ResearchGraph.source_link(card_id)`: pdf는 문서 제목 + PDF 쪽(인쇄 쪽) + DOI(DOI가 없는 ITU는 공식 PDF의 `#page=`), web_snapshot은 URL + 조회일, code는 커밋 고정 링크(`#L시작-L끝`). 출처 유형이 없는 카드는 DOI만 | 4.3·4.4 |
| `server/hazard_subtitles/chat.py`, `video_chat.py` | `card["url"] or card["card"]` → `source_link`. 구현 규칙(O01~O08) 링크는 주소 없이 제목만. `DEFAULT_SOURCE`에 O08 | 4.3 |
| `server/hazard_subtitles/index_pdfs.py` | `ResearchGraph`에 문서 목록 전달, 오류 문구 "노션 근거" → "근거 카드" | |
| `tests/test_research_sources.py` (새, 6개) | K03: 카드마다 출처 유형과 필수 필드, Notion 없음, 구절↔카드 양방향 연결, 모든 카드가 규칙 출처. 출처 유형별 링크. LUMI11-1 줄 범위가 실제 코드(`web_player/colab/lumi11`, d7b1e87 사본)의 움직임 판정·경계값과 맞음. 8개 유형 모두 챗봇 출처에 Notion 없음. K04: 로컬 PDF의 sha256과 구절 경계(색인 코드와 같은 방식, PDF가 없으면 건너뜀) | K03·K04 |
| `tests/test_pdf_rag.py`, `tests/pipeline/test_pipeline_chat.py` | 규칙 8개. 규칙 없는 유형 테스트는 O08을 뺀 그래프로, 동적 공간 패턴 기준 답변 테스트 추가 | |

**정한 부분**
1. **W79-1·W79-2는 이때(K-1) 손대지 않았다**(당시 사용자 지시). 그때는 두 카드에 `evidence`가 없고 옛 `card` 필드가 남아 있어 화면에 DOI만 나갔고, K03 테스트가 두 카드를 예외로 두었다.
   - **2026-12-10 갱신(사용자 결정):** 제외를 풀었다. W79 PDF(`Wilkins-1979.pdf`, Brain 102(1), 스캔본 OCR)를 `pdf_evidence.json`에 등록했다.
     두 카드에 PDF 구절(`evidence`)을 넣고 옛 `card` 필드를 지웠으며, K03 테스트의 예외도 없앴다.
     답변·참고 자료·근거 검색에서 두 카드를 빼던 제외 목록도 지웠다.
   - **2026-12-11:** 사용자가 검증한 정적 공간 패턴 위험 이유 카드(W79-3~11 등)를 더했다. 초안과 검증 기록은 루트 `docs/risk_reason_drafts.md`에 있다.
2. **W3C-1 사본은 아직 저장하지 않았다.** 명세 4.2의 `web_snapshot`은 저장한 사본과 sha256을 요구하지만, 파일 내려받기는 사용자 확인이 필요해 `snapshot`·`sha256`을 `null`로 두었다. 2026-12-08에 페이지를 열어 절 제목과 값(R/(R+G+B) ≥ 0.8, 색도 차 > 0.2)만 확인했다.
3. **IRIS 커밋.** 카드를 만든 시점의 커밋은 기록이 없다. 2026-12-08 기준 `config/appsettings.json`을 마지막으로 바꾼 커밋 `6b901de`에서 값(Max 6, Min 4, ExtendedFailSeconds 4, ExtendedFailWindow 5)을 확인하고 그 커밋에 고정했다. 이전 커밋 `d96978a`도 값은 같다.
4. **동적 공간 패턴 근거.** 문헌 쪽 근거는 ITU-4(움직이는·진동하는 패턴 >25%)다. 움직임 경계값(0.5 Hz·15°/s·8 cd/m²·IoU 0.90)은 루미 1.1 설계값이라 코드 출처(LUMI11-1)로만 보여주고 문헌 값처럼 쓰지 않는다. 움직임 판정 코드에 ITU가 예외로 두는 "한 방향으로 매끄럽게 흐르는 패턴" 구분이 없다는 점을 규칙의 한계에 적었다.
5. **구현 규칙 링크.** O01~O08은 LUMI 자체 규칙이라 원문이 없다. 옛 Notion 링크를 지우고 제목만 보낸다(웹은 `url`이 `null`이면 링크 없이 제목만, PySide6 플레이어는 `https`가 아니면 표시하지 않음).

**PDF 색인 다시 만들기**: `setup-pdf-rag.cmd --pdf <JOR PDF>`(또는 `python -m server.hazard_subtitles.index_pdfs --pdf ...`). 이 PC에서 다시 만든 결과: 구절 18조각, 위험 유형 8개(ITU·FLA·HAR·JOR 4문서. W05·F25는 로컬 PDF가 없어 빠짐). 색인·PDF는 `data/` 아래 로컬 데이터라 커밋하지 않는다.

**확인한 것**: 실제 색인 스모크 테스트(`LUMI_TEST_PDF_RAG_DIR`)에서 "밝기가 번쩍일 때 화면까지 동시에 바뀌면…" 질문은 휘도 플래시(0.8646)와 교집합(0.8630)의 차이가 모호 기준(0.002)보다 작아 유형을 정하지 못한다. 두 유형의 주제 문장과 질문 벡터는 K-1에서 바뀌지 않았으므로 K-1 전부터 있던 문제다(평소 테스트에서는 건너뛰는 테스트).

### 표시 유형 (2026-12-08, 데모 결정)

엔진 판정은 그대로 두고, 사용자에게 보이는 유형 이름만 바꿨다. 변환표는 루트 `config/hazard_display.json` 한 곳이고(엔진 버전별 `engines` 항목으로 덮어쓰기), 루트 챗봇·웹 서버·화면이 모두 이 파일을 읽는다.

| 엔진 유형 | 화면·자막·챗봇 |
| --- | --- |
| 교집합 (엔진: 휘도 플래시 ∩ 빠른 장면 전환, `b_lf & b_st`) | `휘도 플래시` + `빠른 장면 전환`. 문장 안에서는 `휘도 플래시 + 빠른 장면 전환(두 유형이 겹친 구간)` |
| 정적 공간 패턴 / 동적 공간 패턴 | `공간 패턴`. 문장 안에서는 `공간 패턴(정지한 무늬)` / `공간 패턴(움직이는 무늬)` |
| 연장 2종 | 바꾸지 않음(미정) |

| 파일 | 변경 |
| --- | --- |
| 루트 `config/hazard_display.json`, `server/hazard_subtitles/display.py` (새) | 변환표와 함수(`display_types`, `explain_name`, `grouped_types`, `user_text`, `shown_answer`) |
| 루트 `server/main.py` | `ask_hazard_question`의 답에서 보이는 부분(`text`, 출처 제목, `unavailable`)만 바꿔 보냄. `topic`·근거 경로는 엔진 유형 그대로 |
| 루트 `server/hazard_subtitles/chat.py` | "공간 패턴"으로 물으면 정적·동적 둘 다 열어 O07·O08 기준과 근거를 함께. 유형을 되물을 때 표시 유형으로 나열 |
| `server/hazard_display.py` (새), `server/main.py` | 같은 표를 읽어 `/api/config`의 `hazard_display`로 화면에 전달 |
| `server/hazard_chat.py` | 답·안내·구간 유형·출처·확인하기 어려운 항목을 표시 이름으로. "공간 패턴" 질문은 두 유형을 모두 가리킴 |
| `web/hazard-display.js` (새), `web/app.js`, `web/engine-label.js`, `web/index.html`, `tools/build_preview.py`, `LUMI-preview.html` | 위험 구간을 표시 유형별로 나눠 건너뛰기 버튼·자막·타임라인에 같은 이름을 한 번만. 유형 선택 체크박스는 표시 유형 하나에 하나(휘도 플래시·빠른 장면 전환을 고르면 교집합도 함께 검사). 결과 상태의 "검사하지 않음"은 `공간 패턴(움직이는 무늬)` |
| `tests/test_hazard_display.py`·`.cjs` (새), 루트 `tests/test_hazard_display.py` (새), `tests/test_hazard_chat.py` | 표 한 곳, 엔진 버전별 덮어쓰기, 표가 없으면 이름 그대로, 화면·챗봇에 "교집합"이 나오지 않음, 공간 패턴 질문이 정적·동적 기준을 함께 보여줌 |

**정한 부분**
1. **교집합 구간은 두 유형 모두에 넣는다.** 엔진은 교집합 프레임을 휘도 플래시와 빠른 장면 전환 구간에서 각각 뺀다. 그래서 유형 선택에서 둘 중 하나를 고르면 교집합도 함께 검사하고, 구간은 두 표시 유형으로 나눠 보여준다.
2. **`LUMI-preview.html`(서버 없는 미리보기)에는 표가 없어** 엔진 이름이 그대로 보인다. 서버로 연 화면만 표시 이름을 쓴다.
3. **PySide6 플레이어**는 이 서버의 `ask_hazard_question` 답 문장은 표시 이름으로 받지만, 자기 화면의 유형 목록·"그래프 검색 경로"는 바꾸지 않았다.

## 실행 환경

루미 1.0·1.1·1.2 모두 같은 `LUMI_B2_PYTHON`으로 실행한다. 1.2는 CUDA GPU와 CuPy가 필요하다. CuPy는 그 Python에 설치하거나 `web_player/.venv/lumi12-deps`에 넣는다(`server/b2_runtime.py`가 1.2를 실행할 때만 `PYTHONPATH`에 더한다). 1.1로 가변 프레임 영상을 보정 검증하면 같은 Python에 `av`(PyAV)도 필요하다(`colab/requirements.txt`).

루미 분석은 **원본 검사와 보정 검증 모두** FFmpeg·ffprobe가 필요하다(`colab/b2_video.py`의 `probe`가 시작할 때 프레임 시각을 읽는다). 없으면 작업이 `B2 분석에는 FFmpeg와 ffprobe가 필요합니다.`로 실패한다. `winget install Gyan.FFmpeg`로 설치한 뒤, 웹플레이어를 켠 창의 PATH에 없으면 웹 `.env`의 `LUMI_B2_FFMPEG_DIR`에 `ffmpeg.exe`·`ffprobe.exe`가 있는 `bin` 폴더를 넣는다.

## 테스트 실행

웹플레이어 의존성(`mcp==1.30.0`, `fastapi` 등)이 루트(`mcp==2.3.0`)와 달라서 전용 가상환경을 쓴다. `.venv/`는 `web_player/.gitignore`에 들어 있다.

```powershell
cd web_player
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
node tests\test_local_preview.cjs
node tests\test_danger_skip.cjs
node tests\test_engine_label.cjs
node tests\test_job_progress.cjs
node tests\test_chat_reply.cjs
node tests\test_hazard_display.cjs
```

실제 루미 엔진 테스트(`tests/test_measurements.py`의 `test_real_engines_*`)는 `LUMI_B2_PYTHON`에 torch·OpenCV·pandas가 있는 Python을 지정했을 때만 돈다. 합성 영상으로 다음을 실행한다.
- 1.0·1.1을 각각 원본 검사·보정 모드로 실행한다. 테스트는 `ffprobe` 확인을 대역으로 바꿔 FFmpeg 없이 돌고, 보정 모드는 감광 후보를 만들기 직전에 멈춘다. 실제 실행에는 두 모드 모두 FFmpeg가 필요하다(아래 "실행 환경").
- `적색 플래시`만 검사해서 다른 유형의 열이 `null`이 되는지 확인한다.

```powershell
$env:LUMI_B2_PYTHON = "$env:USERPROFILE\lumi-engine-venv\Scripts\python.exe"
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_measurements.py
```

루트 MCP 서버와의 실제 연결 테스트(`tests/test_pipeline_adapter.py`의 `test_real_*`)는 `LUMI_PIPELINE_TEST_PYTHON`에 루트 의존성(`mcp==2.3.0` 등)이 있는 Python을 지정했을 때만 돈다. 장면 설명은 가짜 VLM 설정으로 바꿔서 외부 API를 부르지 않는다. 실제 엔진 측정 파일 검증은 `LUMI_B2_PYTHON`도 있어야 돈다.

```powershell
$env:LUMI_PIPELINE_TEST_PYTHON = "$env:USERPROFILE\lumi-venv\Scripts\python.exe"
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_pipeline_adapter.py
```

## 참고

- 12-11 P1(명세 12 §2.1): `colab/b2_video.py`·`colab/lumi10`·`lumi11`·`lumi12`와 `server/b2_runtime.py`의 실행부를 저장소 최상위 `lumi_engine/`으로 옮겼다(내용 그대로, 출처는 `lumi_engine/SOURCE.md`). 웹은 `server/engine_link.py`로 불러온다.
- `colab/` 폴더의 나머지(워커·노트북·ROI·ONNX)는 원본 그대로 들어 있다. Colab 연동은 사용자가 요청하기 전까지 쓰지 않는다(루트 `CLAUDE.md`, `docs/archive/TEAM_HANDOFF.md` 7절).
