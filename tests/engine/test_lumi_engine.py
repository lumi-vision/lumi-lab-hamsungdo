"""lumi_engine 공용 모듈(명세 12 §2.1 P1): 모델 목록, 요청 확인, 실행부, EngineResult → Prediction·detections.

실제 엔진 없이 가짜 실행기(같은 인자·같은 출력 형식의 작은 스크립트)로 확인한다. 실제 엔진 회귀(W01)는
웹 테스트의 LUMI_B2_PYTHON 테스트가 맡는다.
"""
import asyncio
import json
from pathlib import Path
import sys
import textwrap

import pytest

from core import engine as lumi_engine
from core.engine import run as engine_run
from core.engine.catalog import check_request

FAKE_RUNNER = textwrap.dedent('''
    import json, sys
    from pathlib import Path
    source, destination, version, mode = sys.argv[1:5]
    hazard_types = json.loads(sys.argv[5]) if len(sys.argv) > 5 else None
    destination = Path(destination)
    print("LUMI_PROGRESS " + json.dumps({"percent": 40, "stage": "원본 검사"}), file=sys.stderr, flush=True)
    if Path(source).name == "broken.mp4":
        print(json.dumps({"error": "영상을 읽지 못했습니다."}))
        sys.exit(1)
    model_id = {"1.0": "lumi-partial-b2", "1.1": "lumi-partial-1-1"}[version]
    checked = hazard_types or ["휘도 플래시"]
    record = {"format": "lumi-measurements/1", "status": "completed",
              "engine": {"model_id": model_id, "name": "lumi-" + version, "viewing": {"profile": "laptop"}},
              "hazard_types_checked": checked,
              "segments": [{"start": 1.0, "end": 2.0004, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.7}}],
              "measurements": {"frame_ms": [0, 33], "pattern_area": [0.41, None], "hazard_labels": [[], []]},
              "criteria": {"pattern_area_min": 0.4}}
    (destination.parent / "lumi-measurements.json").write_text(json.dumps(record), encoding="utf-8")
    payload = {"kind": "detection", "danger_segments": [{"start": 1.0, "end": 2.0004, "risk": "휘도 플래시"}],
               "verified_strengths": [], "hazard_types": hazard_types}
    if mode == "verify":
        destination.write_bytes(b"video")
        payload = {**payload, "kind": "video", "output_path": str(destination), "processed_danger_segments": [],
                   "verified_strengths": [{"reduction_percent": 30, "output_path": str(destination)}]}
    print(json.dumps(payload))
''')


@pytest.fixture
def fake_runner(tmp_path, monkeypatch):
    script = tmp_path / "fake_runner.py"
    script.write_text(FAKE_RUNNER, encoding="utf-8")
    monkeypatch.setattr(engine_run, "RUNNER", script)
    out = tmp_path / "out"
    out.mkdir()
    return out


def run(coroutine):
    return asyncio.run(coroutine)


def test_list_models_has_the_two_rule_engines_and_the_experimental_model_only_on_request():
    assert [model.model_id for model in lumi_engine.list_models()] == ["lumi-partial-b2", "lumi-partial-1-1"]
    every = {model.model_id: model for model in lumi_engine.list_models(include_experimental=True)}
    assert list(every) == ["lumi-partial-b2", "lumi-partial-1-1", "lumi-grid-1-2"]
    assert (every["lumi-partial-b2"].engine, every["lumi-partial-b2"].runner_version) == ("lumi-1.0", "1.0")
    assert "동적 공간 패턴" not in every["lumi-partial-b2"].hazard_types
    assert every["lumi-partial-1-1"].hazard_types == lumi_engine.HAZARD_TYPES
    assert not every["lumi-grid-1-2"].decision_authority


@pytest.mark.parametrize("model_id, mode, types, message", [
    ("unknown", "detect", None, "알 수 없는 루미 모델"),
    ("lumi-partial-1-1", "fast", None, "분석 모드"),
    ("lumi-partial-b2", "detect", ["동적 공간 패턴"], "루미 1.0이 검사하는 위험 유형"),
    ("lumi-partial-1-1", "detect", [], "위험 유형"),
    ("lumi-partial-1-1", "detect", ["휘도 플래시", "휘도 플래시"], "위험 유형"),
])
def test_requests_are_checked_before_the_engine_starts(model_id, mode, types, message):
    with pytest.raises(ValueError, match=message):
        check_request(model_id, mode, types)
    with pytest.raises(ValueError, match=message):  # run_engine never reaches the subprocess
        run(lumi_engine.run_engine("in.mp4", model_id, mode, types, output_path=Path("out.mp4"), python="no-python"))


def test_run_engine_without_an_engine_environment_says_so(monkeypatch):
    monkeypatch.delenv("LUMI_B2_PYTHON", raising=False)
    assert lumi_engine.engine_python() is None and not lumi_engine.available()
    with pytest.raises(lumi_engine.EngineError, match="루미 실행 환경이 아직 연결되지 않았습니다"):
        run(lumi_engine.run_engine("in.mp4", "lumi-partial-1-1", output_path=Path("out.mp4")))


def test_a_detect_run_gives_the_web_prediction_and_the_pipeline_detections(fake_runner):
    seen = []
    result = run(lumi_engine.run_engine(
        fake_runner / "in.mp4", "lumi-partial-1-1", "detect", ["휘도 플래시"], lambda *event: seen.append(event),
        output_path=fake_runner / "processed.mp4", python=sys.executable,
    ))
    assert seen == [(40, "원본 검사")]
    assert (result.model_id, result.analysis_mode, result.output_dir, result.cached) == (
        "lumi-partial-1-1", "detect", fake_runner, False)
    assert result.danger_segments == [{"start": 1.0, "end": 2.0004, "risk": "휘도 플래시"}]
    assert result.prediction()["kind"] == "detection" and result.verified_strengths == []
    assert result.engine["viewing"] == {"profile": "laptop"}
    detections = result.detections()
    assert detections["segments"] == [
        {"start_ms": 1000, "end_ms": 2000, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.7}}]
    # numbers only: judgment columns never pass as measurements
    assert detections["measurements"] == {"frame_ms": [0, 33], "pattern_area": [0.41, None]}
    assert detections == lumi_engine.detections_from_measurements(result.measurements, "lumi-partial-1-1")


def test_a_verify_run_checks_the_corrected_video_is_where_the_runner_said(fake_runner):
    result = run(lumi_engine.run_engine(fake_runner / "in.mp4", "lumi-partial-b2", "verify",
                                        output_path=fake_runner / "processed.mp4", python=sys.executable))
    assert result.prediction()["kind"] == "video"
    assert [choice["reduction_percent"] for choice in result.verified_strengths] == [30]


def test_runner_failures_and_scope_mismatches_are_engine_errors(fake_runner, monkeypatch):
    with pytest.raises(lumi_engine.EngineError, match="영상을 읽지 못했습니다"):
        run(lumi_engine.run_engine(fake_runner / "broken.mp4", "lumi-partial-1-1",
                                   output_path=fake_runner / "processed.mp4", python=sys.executable))

    async def other_scope(*arguments, **options):
        return {"kind": "detection", "danger_segments": [], "hazard_types": ["적색 플래시"]}

    monkeypatch.setattr(engine_run, "run_runner", other_scope)
    with pytest.raises(lumi_engine.EngineError, match="범위가 일치하지 않아요"):
        run(lumi_engine.run_engine("in.mp4", "lumi-partial-1-1", "detect", ["휘도 플래시"],
                                   output_path=fake_runner / "processed.mp4", python="python"))

    async def missing_file(*arguments, **options):
        return {"kind": "video", "verified_strengths": [{"reduction_percent": 0,
                                                         "output_path": str(fake_runner / "processed.mp4")}]}

    monkeypatch.setattr(engine_run, "run_runner", missing_file)
    with pytest.raises(lumi_engine.EngineError, match="감광 후보 파일"):
        run(lumi_engine.run_engine("in.mp4", "lumi-partial-1-1", "verify",
                                   output_path=fake_runner / "processed.mp4", python="python"))


def test_a_run_without_measurements_cannot_feed_the_pipeline(fake_runner, monkeypatch):
    async def no_measurements(*arguments, **options):
        return {"kind": "detection", "danger_segments": []}

    monkeypatch.setattr(engine_run, "run_runner", no_measurements)
    result = run(lumi_engine.run_engine("in.mp4", "lumi-grid-1-2", output_path=fake_runner / "processed.mp4",
                                        python="python"))
    assert result.measurements is None and result.engine == {"model_id": "lumi-grid-1-2", "name": "lumi-1.2"}
    with pytest.raises(lumi_engine.EngineResultError, match="측정을 저장하지 못해"):
        result.detections()


def test_the_engine_code_moved_unchanged_and_the_package_stays_light():
    package = Path(lumi_engine.__file__).parent
    for folder in ("lumi10/vdcoreps", "lumi11/vdcoreps", "lumi12"):
        assert (package / "runner" / folder).is_dir(), folder
    assert engine_run.RUNNER == package / "runner" / "b2_video.py"
    source = (package / "SOURCE.md").read_text(encoding="utf-8")
    for commit in ("8f70d413b7cece00bf310158c836dff6dc46359f", "260f170d66b916633f1df1e352bdd1b66d8964f6"):
        assert commit in source
    # The shared package itself imports nothing outside the standard library (the engine runs elsewhere).
    for path in package.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        # 릴리스 구조: 옛 server(앱 계층)는 apps·core.explanation·knowledge로 나뉘었다. 엔진은 그 어느 것도 부르지 않는다.
        for heavy in ("import numpy", "import torch", "import cv2", "import pandas", "from apps", "import apps",
                      "from core.explanation", "from knowledge", "from shared"):
            assert heavy not in text, (path.name, heavy)
