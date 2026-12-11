# 01. 아키텍처 및 안전 경계

[← 메인 문서](../README.md) · [다음: 탐지·보정 경계 및 데이터 계약](../specifications/02_e2e_contract.md)

## 1. 구성 요소와 책임

| 구성 요소 | 코드 | 책임 | 하지 않는 일 |
|---|---|---|---|
| 브라우저 | `apps/web_player/web/` | 모델(루미 버전) 선택, 재생, 원본/보정본/비교, 건너뛰기 버튼, 자막, 위험 타임라인, 진행 표시, 챗봇 | MCP 직접 호출, 판정 |
| 웹 백엔드 | `apps/web_player/backend/` (FastAPI, `main.py`·`pipeline_adapter.py`) | 업로드·작업 큐·인증, 루미 실행, **MCP 어댑터**(초↔ms, ID·버전 연결) | 설명 생성 로직 보유 |
| 탐지·보정 경계 | `core/engine/` (`run.py` → 엔진 환경의 `runner/b2_video.py` `process_b2(version=…)`), 웹 어댑터 `apps/web_player/backend/b2_runtime.py` | 고른 버전으로 원본 검사 → 구간·마스크·프레임 측정 → 감광 후보 0~90% → 같은 버전으로 재검사 → 검증 통과 최소 감광본 | 설명, LLM 호출 |
| LUMI MCP 서버 | `apps/mcp_server/` (`main.py` 내부 `/mcp`, `public.py` 공개 `/mcp/public`) | 파이프라인·근거·보강·질의응답 Tool | 판정 변경, 재생 제어 |
| 설명 파이프라인 | `core/explanation/` | 근거 수집, 게이트, 건너뛰기 자막, 보강, 질의응답 | 보정, 루미 재실행 |
| 지식 계층 | `knowledge/graph/`, `knowledge/rag/`, `knowledge/sources/` | 지식그래프 구축·조회(json 기본, Neo4j 선택), PDF 색인·검색, 근거 카드·관계 원본 | 판정 변경 |

루미 1.0과 1.1에는 학습된 모델이 없다. 규칙 기반 판정과 푸리에 변환(FFT)·Gabor 필터 계산이며, `torch`는 이 계산을 GPU에서 빠르게 하는 용도로만 쓴다.

## 2. 흐름

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant W as 웹 백엔드
    participant E as 루미 규칙 엔진 (1.0 또는 1.1)
    participant M as LUMI MCP / 파이프라인
    B->>W: POST /api/jobs (video_id, model_id, hazard_types)
    W->>E: 원본 검사 (고른 버전)
    E-->>W: 구간(초) · 마스크 · 프레임 측정
    W-->>B: 타임라인 · 건너뛰기 버튼 준비
    par 보정
        W->>E: 감광 후보 · 같은 버전으로 재검사
        E-->>W: verified_strengths
    and 설명 (비동기)
        W->>M: start_pipeline_analysis(video_path, detections{engine, segments, measurements})
        M->>M: 근거 수집 → 게이트 → 자막 (→ 보강)
        M-->>W: PipelineResult
    end
    B->>W: 건너뛰기 → skip-scene
    W->>M: get_segment_evidence
    W-->>B: scene_line + reason_line
    B->>W: 챗봇 (at_seconds, view)
    W->>M: ask_hazard_question(question, pipeline_job_id, segment_id)
    W-->>B: 답변 + 참고 자료
```

보정과 설명이 병렬이라 설명이 늦어도 보정본 준비와 건너뛰기를 막지 않는다.

## 3. 안전 경계

- **판정 권한:** 위험 판정은 사용자가 고른 루미 버전의 규칙 엔진 결과뿐이다. 판정, 보정 마스크, 보정 검증이 같은 엔진·같은 버전이므로 서로 어긋나지 않는다. 측정·VLM·RAG·에이전트·게이트는 판정을 바꾸지 않는다.
- **버전 일관성:** 한 분석 작업의 판정·측정·기준값·보정·설명은 모두 같은 엔진 버전이어야 한다. 다른 버전의 기준값으로 설명하거나, 1.0 결과와 1.1 결과를 한 화면에 섞지 않는다. 사용자가 버전을 바꾸면 새 분석 작업으로 취급한다([02 §2](../specifications/02_e2e_contract.md)).
- **재생 준비:** 검증을 통과한 보정본(`verified_strengths`)만 보정본으로 재생한다(현행). 실패·미완료 시 원본으로 자동 전환하지 않는다.
- **설명 격리:** MCP 서버·파이프라인·OpenAI가 실패해도 분석, 보정본, 건너뛰기, 타임라인은 동작한다. 자막은 위험 유형만 표시한다.
- **사용자 표현:** 미검출은 안전 보증이 아니다. "검증된 보정본", "건너뛰었어요"는 실제 상태가 확인될 때만 쓴다.

### 3.1 실행 권한 경계

| 겹 | 방식 | 보장하는 것 |
|---|---|---|
| 네트워크 | MCP 서버는 루프백 전용. 웹 백엔드만 같은 PC·컨테이너에서 접속 | 브라우저와 외부는 MCP를 호출할 수 없다 |
| 웹 백엔드 | 정해진 어댑터 함수로만 MCP에 전달. 공개 배포 시 암호 필수 | 사용자가 임의 Tool을 호출할 수 없다 |
| 에이전트 툴박스 | `SegmentAgent`는 `AgentTool` 목록의 도구만 실행 | 보강 에이전트가 탐지를 다시 돌리거나 판정을 쓸 수 없다 |

**[필수] 외부 공개:** 엔드포인트를 `/mcp`(내부)와 `/mcp/public`(외부 AI)로 나누고, 외부 AI도 같은 루미 엔진을 쓰게 한다([12](../specifications/12_external_access.md)).

## 4. 유지·변경 범위

- 유지: 원본 웹 UI, 작업 큐, 업로드·인증, 루미 1.0/1.1 실행과 보정, 루미 1.2(실험 모델), ROI 1.2, Colab 워커(선택), 이전에 올린 실험 모델(판정 권한 없음). MCP 서버의 기존 Tool과 파이프라인 계약.
- 교체: 웹 `skip_captions.py`의 장면 설명 생성 → 파이프라인 `SkipSubtitle`. 웹 `hazard_chat.py`의 옛 MCP 호출 → 새 `ask_hazard_question`.
- 이식: `LocalSceneModel` → `core/explanation/vlm/qwen_llama_backend.py`(선택), `lecture_stt` → `core/explanation/tools/transcript.py`(선택).
- 꺼 둠(코드 유지): CNN 어댑터(`core/explanation/detectors/cnn_adapter.py`, `cnn_worker.py`, `models_8class.py`), `get_gradcam`, CNN 점수 기반 게이트 트리거(`config/pipeline.cnn.yaml` 프로필로만 켠다). 가중치 파일은 제출본에 없다.
- 제출본에서 뺌: 개발용 PySide6 데스크톱 플레이어. 내장 A1 코어(`vendor/lumi/vdcorefs`)는 내부 `/mcp`의 개발용 탐지 경로(`model_id="a1-dev"`)와 패턴 측정 워커(`core/explanation/tools/pattern_worker.py`)가 쓰므로 남긴다.
