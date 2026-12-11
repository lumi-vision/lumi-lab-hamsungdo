# core/engine 출처

웹 백엔드와 MCP 서버가 함께 쓰는 루미 판정·보정 엔진 패키지다(명세 12 §2.1). 엔진 코드는 원본에서 내용 그대로 가져왔고,
제출본 정리 때 위치만 `lumi_engine/` → `core/engine/`으로 옮겼다.

| 경로 | 원본 | 기준 커밋 | 변경 |
| --- | --- | --- | --- |
| `runner/lumi10/` | `lumi-vision/lumi-lab-rockrovks` `Partial/B2` | `8f70d413b7cece00bf310158c836dff6dc46359f` | 없음(엔진 코드) |
| `runner/lumi11/` | `lumi-vision/lumi` `웹플레이어/colab/lumi11/` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 없음(엔진 코드) |
| `runner/lumi12/` | `lumi-vision/lumi` `웹플레이어/colab/lumi12/` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 없음(엔진 코드, 실험 모델) |
| `runner/b2_video.py` | `lumi-vision/lumi` `웹플레이어/colab/b2_video.py` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 측정 기록(`lumi-measurements.json`) 내보내기 추가 |
| `run.py` | 같은 저장소 `웹플레이어/server/b2_runtime.py`의 실행부 | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 하위 프로세스 실행·진행 알림·보정본 확인을 공용 모듈로 분리 |
| `cache.py`, `lock.py`, `digest.py`, `catalog.py`, `result.py` | 이 저장소에서 작성 | - | 엔진 결과 캐시·작업 잠금·영상 해시·모델 목록·결과 계약 |

## 실행 방식

- 엔진 코드(`runner/`)는 엔진 환경(`LUMI_B2_PYTHON`, 예: `lumi-engine-venv`)의 별도 프로세스에서 `runner/b2_video.py`로 실행한다.
  웹·MCP 환경은 엔진 코드를 import하지 않는다(torch·OpenMP 분리).
- 이 패키지의 최상위 모듈(`*.py`)은 표준 라이브러리만 쓴다. 그래서 웹 환경(`apps/web_player/.venv`)과 루트 환경
  (`lumi-venv`)이 같은 패키지를 불러와 같은 엔진·같은 버전·같은 결과를 쓴다. 저장소의 다른 패키지(`shared` 등)도
  import하지 않으며, 저장소 루트는 이 파일 위치(`core/engine`의 두 단계 위)로 계산한다.
- 엔진 결과 캐시·작업 잠금의 기본 위치는 `data/web_player/engine-cache`(`LUMI_ENGINE_CACHE_DIR`로 변경)이고,
  웹 백엔드의 기본 캐시와 같은 곳이라 두 서버가 결과를 공유한다.
- 루미 1.2 실행 의존성(CuPy 등)은 `LUMI_B2_PYTHON`에 설치하거나 `apps/web_player/.venv/lumi12-deps`(`LUMI12_DEPS`로 변경)에 둔다.
