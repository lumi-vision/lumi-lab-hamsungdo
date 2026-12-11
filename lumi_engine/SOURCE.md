# lumi_engine 출처

명세 12 §2.1 P1(2026-12-11): 웹플레이어 안에 있던 루미 실행부와 엔진 코드를 이 저장소 최상위 패키지로 옮겼다.
위치는 사용자가 정했다(이 저장소 안 최상위 `lumi_engine/`). 모델팀(kim-gwanuk)과의 최종 위치는 나중에 정한다.

| 경로 | 옮기기 전 | 원본 | 기준 커밋 | 변경 |
| --- | --- | --- | --- | --- |
| `runner/lumi10/` | `web_player/colab/lumi10/` | `lumi-vision/lumi-lab-rockrovks` `Partial/B2` | `8f70d413b7cece00bf310158c836dff6dc46359f` | 없음(엔진 코드) |
| `runner/lumi11/` | `web_player/colab/lumi11/` | `lumi-vision/lumi` `웹플레이어/colab/lumi11/` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 없음(엔진 코드) |
| `runner/lumi12/` | `web_player/colab/lumi12/` | `lumi-vision/lumi` `웹플레이어/colab/lumi12/` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 없음(엔진 코드) |
| `runner/b2_video.py` | `web_player/colab/b2_video.py` | `lumi-vision/lumi` `웹플레이어/colab/b2_video.py` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 옮기기 전 변경은 `web_player/SOURCE.md`(M2b 측정 등). 옮길 때 내용은 그대로 |
| `run.py` | `web_player/server/b2_runtime.py`의 실행부 | 같은 저장소 `웹플레이어/server/b2_runtime.py` | `260f170d66b916633f1df1e352bdd1b66d8964f6` | 하위 프로세스 실행·진행 알림·보정본 확인을 옮김. 웹 `Prediction` 검증은 웹에 남김 |

- 엔진 코드의 기준 커밋은 그대로다: 이 저장소에서 `git mv`로만 옮겼고 파일 내용은 바꾸지 않았다.
- 엔진 실행 환경은 `LUMI_B2_PYTHON`이다(사용자 PC: `lumi-engine-venv`, Anaconda와 분리. `docs/post_demo_backlog.md` 12).
- Colab 워커(`web_player/colab/worker.py`)와 ROI·ONNX 실행기는 웹플레이어에 그대로 두었다. Colab 연동은 사용자가 요청할 때까지 쓰지 않는다.

## 두 가상환경이 같은 lumi_engine을 쓰는 방법

- 루트 가상환경(MCP 서버·PySide6)은 저장소 루트에서 실행하므로 `import lumi_engine`이 그대로 된다.
- 웹 가상환경은 `web_player/server/engine_link.py`가 `lumi_engine` 폴더 하나만 이름으로 불러온다.
  저장소 루트를 `sys.path`에 넣지 않는다: 루트와 웹플레이어에 같은 이름의 `server` 패키지가 있어 충돌한다.
  다른 위치에 두면 `LUMI_ENGINE_DIR`로 폴더를 준다.
