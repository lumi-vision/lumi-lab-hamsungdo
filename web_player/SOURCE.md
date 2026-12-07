# 출처

| 항목 | 값 |
| --- | --- |
| 원본 저장소 | `lumi-vision/lumi-lab-kim-gwanuk` (https://github.com/lumi-vision/lumi-lab-kim-gwanuk) |
| 원본 경로 | `웹플레이어/` |
| 커밋 | `d7b1e8783e96f77acc97c384ec9035110a48a298` (2026-12-01, "Add the LUMI web player and analysis pipeline") |
| 가져온 날짜 | 2026-12-07 |
| 가져온 파일 | 73개, 원본과 SHA-256 동일 |

## 가져온 방식

- 위 커밋의 `웹플레이어/` 폴더 내용을 그대로 `web_player/`에 복사했다. 가져올 때는 코드를 고치지 않았다. 이후 바꾼 내용은 아래 "변경 내역"에 적는다.
- 제외 대상(`.git`, 영상·모델 같은 대용량 파일, `.env`)은 이 커밋의 `웹플레이어/`에 없어서 실제로 빠진 파일은 없다. 가장 큰 파일은 `LUMI-preview.html`(97KB)이고, `.env.example`은 값이 모두 비어 있다.
- 이 파일 `SOURCE.md`만 새로 추가했다.

## 원본 폴더 밖 의존성 (가져오지 않음)

웹플레이어는 원본 저장소의 형제 폴더를 직접 참조한다.

- `server/integrations.py`가 `PYTHONPATH`에 `../MCP`, `../RAG`를 넣고 `hazard_mcp.server`를 실행한다.
- 원본의 `MCP/hazard_mcp/`, `RAG/hazard_rag/`는 복사 범위 밖이라 이 저장소에는 없다.
- 그래서 `tests/test_app.py::test_hazard_chat_uses_current_model_and_view_with_real_mcp`는 여기서 실패한다(`No module named 'hazard_mcp'`). 원본 폴더 배치에서는 같은 테스트가 통과한다.

## 변경 내역 (원본 `d7b1e87` 대비)

명세 `docs/spec` V2.5의 07 §2 단계별로 적는다.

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

M3에서 `detections`로 옮길 때는 숫자가 아닌 열을 뺀다. 이런 열은 1.0이 2개(`hazard_labels`, `is_dangerous`), 1.1이 3개(`pattern_is_dynamic` 추가)다. 나머지는 `lumi_pipeline.contracts.Detections`로 그대로 검증되는 것을 실제 엔진 출력으로 확인했다(M3에서 테스트로 고정할 예정).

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

## 테스트 실행

웹플레이어 의존성(`mcp==1.30.0`, `fastapi` 등)이 루트(`mcp==2.3.0`)와 달라서 전용 가상환경을 쓴다. `.venv/`는 `web_player/.gitignore`에 들어 있다.

```powershell
cd web_player
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
node tests\test_local_preview.cjs
```

실제 루미 엔진 테스트(`tests/test_measurements.py`의 `test_real_engines_*`)는 `LUMI_B2_PYTHON`에 torch·OpenCV·pandas가 있는 Python을 지정했을 때만 돈다. 합성 영상으로 다음을 실행한다.
- 1.0·1.1을 각각 원본 검사·보정 모드로 실행한다. 보정 모드는 FFmpeg 없이 감광 후보를 만들기 직전에 멈춘다.
- `적색 플래시`만 검사해서 다른 유형의 열이 `null`이 되는지 확인한다.

```powershell
$env:LUMI_B2_PYTHON = "$env:USERPROFILE\lumi-detector-venv\Scripts\python.exe"
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\test_measurements.py
```

## 참고

- `colab/` 폴더도 원본 그대로 들어 있다. Colab 연동은 사용자가 요청하기 전까지 쓰지 않는다(루트 `CLAUDE.md`, `TEAM_HANDOFF.md` 7절).
