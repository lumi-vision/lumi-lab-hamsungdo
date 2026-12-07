# 출처

| 항목 | 값 |
| --- | --- |
| 원본 저장소 | `lumi-vision/lumi-lab-kim-gwanuk` (https://github.com/lumi-vision/lumi-lab-kim-gwanuk) |
| 원본 경로 | `웹플레이어/` |
| 커밋 | `d7b1e8783e96f77acc97c384ec9035110a48a298` (2026-12-01, "Add the LUMI web player and analysis pipeline") |
| 가져온 날짜 | 2026-12-07 |
| 가져온 파일 | 73개, 원본과 SHA-256 동일 |

## 가져온 방식

- 위 커밋의 `웹플레이어/` 폴더 내용을 그대로 `web_player/`에 복사했다. 코드는 고치지 않았다.
- 제외 대상(`.git`, 영상·모델 같은 대용량 파일, `.env`)은 이 커밋의 `웹플레이어/`에 없어서 실제로 빠진 파일은 없다. 가장 큰 파일은 `LUMI-preview.html`(97KB)이고, `.env.example`은 값이 모두 비어 있다.
- 이 파일 `SOURCE.md`만 새로 추가했다.

## 원본 폴더 밖 의존성 (가져오지 않음)

웹플레이어는 원본 저장소의 형제 폴더를 직접 참조한다.

- `server/integrations.py`가 `PYTHONPATH`에 `../MCP`, `../RAG`를 넣고 `hazard_mcp.server`를 실행한다.
- 원본의 `MCP/hazard_mcp/`, `RAG/hazard_rag/`는 복사 범위 밖이라 이 저장소에는 없다.
- 그래서 `tests/test_app.py::test_hazard_chat_uses_current_model_and_view_with_real_mcp`는 여기서 실패한다(`No module named 'hazard_mcp'`). 원본 폴더 배치에서는 같은 테스트가 통과한다.

## 테스트 실행

웹플레이어 의존성(`mcp==1.30.0`, `fastapi` 등)이 루트(`mcp==2.3.0`)와 달라서 전용 가상환경을 쓴다. `.venv/`는 `web_player/.gitignore`에 들어 있다.

```powershell
cd web_player
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
node tests\test_local_preview.cjs
```

## 참고

- `colab/` 폴더도 원본 그대로 들어 있다. Colab 연동은 사용자가 요청하기 전까지 쓰지 않는다(루트 `CLAUDE.md`, `TEAM_HANDOFF.md` 7절).
