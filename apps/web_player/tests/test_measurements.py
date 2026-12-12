"""M2b: the LUMI wrappers save frame measurements, criteria and mask summaries (engine unchanged)."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import types
from types import SimpleNamespace

import numpy as np
import pytest

from core.engine.runner import b2_video
from apps.web_player.backend.contracts import B2_HAZARD_TYPES, B2_VERSIONS, HAZARD_TYPES, PIPELINE_MODELS

COLAB = Path(b2_video.__file__).resolve().parent
ENGINE_IDS = {version: model_id for model_id, version in B2_VERSIONS.items()}


@dataclass(frozen=True)
class FakeViewing:
    profile: str = "laptop"
    diagonal_inch: float | None = None
    viewing_distance_cm: float | None = None
    l_max_cd_m2: float = 200.0
    analysis_max_width: int = 640


@dataclass(frozen=True)
class FakePSE:
    pattern_area_min: float = 0.40
    pattern_min_pairs: int = 6
    pattern_cpd_min: float = 1.0
    pattern_cpd_max: float = 10.0


@dataclass(frozen=True)
class FakeMaskConfig:
    pattern_close_scale: float = 0.5
    pattern_contrast_criterion: str = "itur"


def fake_result(intervals=(("휘도 플래시", 1, 3),), *, frames=6, fps=30.0, core=None, table=None):
    if table is None:
        table = {
            "frame": np.arange(frames),
            "timestamp_ms": np.arange(frames) * 1000 / fps,
            "hazard_labels": np.array(["안전"] * frames, dtype=object),
            "is_dangerous": np.zeros(frames, dtype=bool),
            "lum_step_area": np.zeros(frames, dtype=np.float64),
            "red_step_area": np.zeros(frames, dtype=np.float64),
            "lum_transitions_1s": np.zeros(frames, dtype=np.int64),
            "scene_transitions_1s": np.zeros(frames, dtype=np.int64),
            "red_transitions_1s": np.zeros(frames, dtype=np.int64),
            "pattern_area": np.full(frames, 0.41, dtype=np.float32),
            "pattern_pairs": np.full(frames, 7, dtype=np.int32),
            "pattern_cpd": np.array([3.1] * (frames - 1) + [np.nan], dtype=np.float32),
            "diag_transitions_25pct": np.zeros(frames, dtype=np.int32),
            "risk_calibrated": np.zeros(frames, dtype=np.float64),
        }
    records = [SimpleNamespace(label=label, start_frame=start, end_frame=end, peak_risk_calibrated=0.71,
                               peak_risk_ppr_pct=12.5, peak_risk_nomura=0.25, peak_risk_vfm_weibull=float("nan"))
               for label, start, end in intervals]
    return SimpleNamespace(
        total_frames=frames, fps=fps, intervals=records, frame_metrics_df=table, device="cpu",
        analysis_width=10, analysis_height=4, orig_width=20, orig_height=8,
        packed_hazards=None if core is None else SimpleNamespace(confirmed_core_packed=core),
    )


def options():
    return {"viewing": FakeViewing(), "pse": FakePSE(), "mask_config": FakeMaskConfig(), "device": "cpu"}


def engine_source(tmp_path):
    source = tmp_path / "engine"
    source.mkdir()
    (source / "detector.py").write_bytes(b"AREA = 0.4\n")
    return source


def install_engine(monkeypatch, version, result):
    """Stand in for the engine imports of each version; the wrapper code runs unchanged."""
    calls = []

    def analyze(source, **arguments):
        calls.append(arguments)
        return result

    monkeypatch.delenv("LUMI_B2_DEVICE", raising=False)
    # The 1.1 time axis (260f170) reads frame times and start offsets with ffprobe: constant frames, no offset here.
    monkeypatch.setattr(b2_video, "probe_timeline", lambda source, **options: (result.total_frames, result.fps, None))
    monkeypatch.setattr(b2_video, "source_timing", lambda source: b2_video.MediaTiming(0.0, 0.0, "aac"))
    if version == "1.1":
        monkeypatch.syspath_prepend(str(COLAB))
        from lumi11 import lumi11_masks

        monkeypatch.setattr(lumi11_masks, "load_engine", lambda device: (analyze, options(), HAZARD_TYPES))
        return calls
    torch = types.ModuleType("torch")
    torch.set_num_threads = lambda count: None
    torch.cuda = SimpleNamespace(is_available=lambda: False)
    coreops = types.ModuleType("partial_coreops_1112")
    coreops.B2PartialConfig = lambda: SimpleNamespace(to_mask_config=FakeMaskConfig)
    vdcoreps = types.ModuleType("vdcoreps")
    vdcoreps.ALL_HAZARD_LABELS = B2_HAZARD_TYPES[ENGINE_IDS["1.0"]]
    vdcoreps.PSEConfig, vdcoreps.ViewingConfig, vdcoreps.analyze_video = FakePSE, FakeViewing, analyze
    for name, module in (("torch", torch), ("partial_coreops_1112", coreops), ("vdcoreps", vdcoreps)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "path", list(sys.path))
    return calls


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_original_check_saves_measurements_for_each_engine(monkeypatch, tmp_path, version):
    calls = install_engine(monkeypatch, version, fake_result())
    monkeypatch.setenv("LUMI_SCENE_PREPASS", "1")  # an old setting: the scene prepass was removed in M4
    payload = b2_video.process_b2(tmp_path / "input.mp4", tmp_path / "processed.mp4", version, "detect")

    # The analysis call and its result are unchanged; the measurements are one more file.
    assert not (tmp_path / "original-intervals.json").exists()
    assert [(call["collect_physical_stats"], call["collect_masks"]) for call in calls] == [(False, False)]
    curve = payload.pop("risk_curve")  # the risk graph (260f170): one point per frame of risk_calibrated
    assert curve == [(round(index / 30, 6), 0.0) for index in range(6)]
    assert payload == {"kind": "detection", "verified_strengths": [],
                       "danger_segments": [{"start": 1 / 30, "end": 4 / 30, "risk": "휘도 플래시"}]}
    record = read(tmp_path / b2_video.MEASUREMENTS_FILE)
    model_id = ENGINE_IDS[version]
    assert record["status"] == "completed" and record["format"] == "lumi-measurements/1"
    assert record["engine"]["model_id"] == model_id and record["engine"]["name"] == f"lumi-{version}"
    assert record["engine"]["hazard_types_supported"] == list(B2_HAZARD_TYPES[model_id])
    assert record["hazard_types_checked"] == list(B2_HAZARD_TYPES[model_id])
    assert len(record["engine"]["version"]) == 12
    # Each wrapper's own viewing settings; unset (None) values are left out.
    assert record["engine"]["viewing"] == {
        "1.0": {"profile": "laptop", "diagonal_inch": 15.6, "viewing_distance_cm": 56, "l_max_cd_m2": 200,
                "analysis_max_width": 640},
        "1.1": {"profile": "laptop", "l_max_cd_m2": 200.0, "analysis_max_width": 640},
    }[version]
    assert record["criteria"] == asdict(FakePSE())
    # Every type was checked, so the measured zeros stay zeros.
    assert record["measurements"] == {
        "frame_ms": [0, 33, 67, 100, 133, 167],
        "hazard_labels": ["안전"] * 6, "is_dangerous": [False] * 6,
        "lum_step_area": [0.0] * 6, "red_step_area": [0.0] * 6, "lum_transitions_1s": [0] * 6,
        "scene_transitions_1s": [0] * 6, "red_transitions_1s": [0] * 6,
        "pattern_area": [0.41] * 6, "pattern_pairs": [7] * 6, "pattern_cpd": [3.1] * 5 + [None],
        "diag_transitions_25pct": [0] * 6, "risk_calibrated": [0.0] * 6,
    }
    assert record["unmeasured"] == [] and record["masks"] is None
    assert record["segments"] == [{
        "hazard_type": "휘도 플래시", "start": 1 / 30, "end": 4 / 30, "start_frame": 1, "end_frame": 4,
        "peak_risk": {"calibrated": 0.71, "ppr_pct": 12.5, "nomura": 0.25}, "mask": None,
    }]


LUM = ["lum_step_area", "lum_transitions_1s", "diag_transitions_25pct"]
SCENE = ["scene_transitions_1s"]
RED = ["red_step_area", "red_transitions_1s"]
PATTERN = ["pattern_area", "pattern_pairs", "pattern_cpd"]
FILE_ORDER = ["lum_step_area", "red_step_area", "lum_transitions_1s", "scene_transitions_1s",
              "red_transitions_1s", "pattern_area", "pattern_pairs", "pattern_cpd", "diag_transitions_25pct"]


@pytest.mark.parametrize("version", ["1.0", "1.1"])
@pytest.mark.parametrize(("checked", "unmeasured"), [
    (["휘도 플래시"], RED + PATTERN),
    (["빠른 장면 전환"], RED + PATTERN),
    (["교집합"], RED + PATTERN),
    (["휘도 연장"], SCENE + RED + PATTERN),  # flashes of luminance are counted, scene cuts are not
    (["적색 플래시"], LUM + SCENE + PATTERN),
    (["적색 연장"], LUM + SCENE + PATTERN),
    (["정적 공간 패턴"], LUM + SCENE + RED),
    (["휘도 연장", "적색 플래시"], SCENE + PATTERN),
])
def test_unchecked_types_are_unmeasured_and_checked_zeros_stay(monkeypatch, tmp_path, version, checked, unmeasured):
    install_engine(monkeypatch, version, fake_result())
    payload = b2_video.process_b2(tmp_path / "input.mp4", tmp_path / "processed.mp4", version, "detect", checked)
    assert payload["hazard_types"] == checked
    record = read(tmp_path / b2_video.MEASUREMENTS_FILE)
    assert record["hazard_types_checked"] == checked
    assert record["engine"]["hazard_types_supported"] == list(B2_HAZARD_TYPES[ENGINE_IDS[version]])
    assert record["unmeasured"] == [name for name in FILE_ORDER if name in unmeasured]
    measurements = record["measurements"]
    # The engine skipped these steps and wrote 0; the file says "not measured" instead.
    assert all(measurements[name] == [None] * 6 for name in unmeasured)
    # Columns of checked types keep the engine's values, zeros included.
    for name in FILE_ORDER:
        if name not in unmeasured:
            assert None not in measurements[name][:5] and measurements[name] != [None] * 6
    assert measurements["lum_step_area"] == ([None] * 6 if "lum_step_area" in unmeasured else [0.0] * 6)
    # Judgment and composite risk columns are always computed and stay as they are.
    assert measurements["is_dangerous"] == [False] * 6 and measurements["risk_calibrated"] == [0.0] * 6
    assert measurements["frame_ms"] == [0, 33, 67, 100, 133, 167]


def test_dynamic_pattern_alone_measures_the_pattern_columns(monkeypatch, tmp_path):
    install_engine(monkeypatch, "1.1", fake_result())
    b2_video.process_b2(tmp_path / "input.mp4", tmp_path / "processed.mp4", "1.1", "detect", ["동적 공간 패턴"])
    record = read(tmp_path / b2_video.MEASUREMENTS_FILE)
    assert record["unmeasured"] == ["lum_step_area", "red_step_area", "lum_transitions_1s", "scene_transitions_1s",
                                    "red_transitions_1s", "diag_transitions_25pct"]
    assert record["measurements"]["pattern_pairs"] == [7] * 6


def test_masks_are_summarized_per_segment(tmp_path):
    core = np.zeros((6, 4, 2), dtype=np.uint8)
    mask = np.zeros((4, 10), dtype=bool)
    mask[1:3, 2:6] = True
    core[1] = core[2] = np.packbits(mask, axis=-1)
    core[:, :, 1] |= 0b00111111  # padding bits past the 10-pixel width are not mask pixels
    result = fake_result((("정적 공간 패턴", 0, 3), ("휘도 플래시", 4, 5)), core=core)
    record = b2_video.measurement_record(result, "1.1", options(), engine_source(tmp_path), HAZARD_TYPES, HAZARD_TYPES)
    assert record["masks"] == "confirmed_core"
    assert [segment["mask"] for segment in record["segments"]] == [
        {"frames_with_mask": 2, "area_mean": 0.1, "area_max": 0.2,
         "bbox": {"x": 0.2, "y": 0.25, "width": 0.4, "height": 0.5}},
        {"frames_with_mask": 0, "area_mean": 0.0, "area_max": 0.0, "bbox": None},
    ]


def test_export_failure_is_recorded_without_stopping_the_analysis(monkeypatch, tmp_path):
    broken = fake_result(table={"timestamp_ms": np.arange(6) * 33.3, "risk_calibrated": np.zeros(6),
                                "pattern_area": np.zeros(5)})
    install_engine(monkeypatch, "1.1", broken)
    payload = b2_video.process_b2(tmp_path / "input.mp4", tmp_path / "processed.mp4", "1.1", "detect")
    assert payload["danger_segments"] == [{"start": 1 / 30, "end": 4 / 30, "risk": "휘도 플래시"}]
    record = read(tmp_path / b2_video.MEASUREMENTS_FILE)
    assert record["status"] == "failed" and "pattern_area" in record["error"]
    assert not (tmp_path / (b2_video.MEASUREMENTS_FILE + ".tmp")).exists()

    bad_core = fake_result(core=np.zeros((6, 4, 3), dtype=np.uint8))
    path = tmp_path / "masks.json"
    b2_video.export_measurements(bad_core, path, "1.1", options(), engine_source(tmp_path), HAZARD_TYPES, HAZARD_TYPES)
    assert read(path)["status"] == "failed" and "마스크 크기" in read(path)["error"]


def test_non_increasing_frame_times_are_refused(tmp_path):
    table = {"timestamp_ms": np.array([0, 33, 33, 100, 133, 167.0])}
    path = tmp_path / "times.json"
    b2_video.export_measurements(fake_result(table=table), path, "1.0", options(), engine_source(tmp_path),
                                 HAZARD_TYPES[:-1], HAZARD_TYPES[:-1])
    assert read(path)["status"] == "failed" and "프레임 시각" in read(path)["error"]


def test_engine_version_follows_code_and_settings_but_not_line_endings(tmp_path):
    source = engine_source(tmp_path)
    settings = {"pse": {"pattern_area_min": 0.4}}
    first = b2_video.engine_version(source, settings)
    (source / "detector.py").write_bytes(b"AREA = 0.4\r\n")
    assert b2_video.engine_version(source, settings) == first
    (source / "detector.py").write_bytes(b"AREA = 0.45\n")
    assert b2_video.engine_version(source, settings) != first
    (source / "detector.py").write_bytes(b"AREA = 0.4\n")
    assert b2_video.engine_version(source, {"pse": {"pattern_area_min": 0.5}}) != first


def test_engine_names_match_the_web_models():
    # LUMI 1.2 is not connected to the explanation pipeline, so it writes no measurement file (SOURCE.md).
    assert {version: engine["model_id"] for version, engine in b2_video.ENGINES.items()} == {
        version: model_id for version, model_id in ENGINE_IDS.items() if model_id in PIPELINE_MODELS}
    assert set(b2_video.PATTERN_TYPES) <= set(HAZARD_TYPES)


def test_measurement_file_is_not_served(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from apps.web_player.backend.main import create_app

    for name in ("LUMI_PASSWORD", "LUMI_PUBLIC", "LUMI_B2_PYTHON", "LUMI_B2_REMOTE", "COLAB_API_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(create_app(tmp_path)) as client:
        item = client.post("/api/videos", files={"file": ("clip.mp4", b"test-video", "video/mp4")}).json()
        job = client.post("/api/videos/" + item["id"] + "/subtitles",
                          files={"file": ("clip.srt", b"1\n00:00:01,200 --> 00:00:02,400\nHello\n")}).json()
        (tmp_path / "results" / job["id"] / b2_video.MEASUREMENTS_FILE).write_text("{}", encoding="utf-8")
        assert client.get(f"/api/results/{job['id']}/{b2_video.MEASUREMENTS_FILE}").status_code == 404


ENGINE_PYTHON = os.getenv("LUMI_B2_PYTHON", "")
DRIVER = textwrap.dedent('''
    import json, shutil, sys
    from pathlib import Path
    colab, work, version, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    hazard_types = json.loads(sys.argv[5]) if len(sys.argv) > 5 else None
    sys.path.insert(0, str(colab))
    import cv2
    import numpy as np
    import b2_video

    source, frames, fps = work / "clip.avi", 60, 30.0
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"MJPG"), fps, (320, 180))
    for index in range(frames):  # 1.5 s of full-frame flashes, then 0.5 s of black
        writer.write(np.full((180, 320, 3), 255 if index < 45 and index % 2 else 0, dtype=np.uint8))
    writer.release()
    b2_video.probe_timeline = lambda path, **options: (frames, fps, None)
    b2_video.source_timing = lambda path: b2_video.MediaTiming(0.0, 0.0, "aac")

    class BeforeCandidates(Exception):
        pass

    def stop(*args, **kwargs):
        raise BeforeCandidates

    if mode == "verify":  # no FFmpeg here: stop where the dimming candidates would start
        shutil.which = lambda name: "ffmpeg"
        b2_video.render_candidate = stop
    try:
        payload = b2_video.process_b2(source, work / "processed.mp4", version, mode, hazard_types)
    except BeforeCandidates:
        payload = None
    print(json.dumps(payload, ensure_ascii=False))
''')


needs_engine = pytest.mark.skipif(not Path(ENGINE_PYTHON).is_file(), reason="LUMI_B2_PYTHON(루미 엔진 실행 환경)이 없습니다.")
# Columns the engines always compute: per-frame judgment and composite risk scores.
ALWAYS_COMPUTED = {"hazard_labels", "is_dangerous", "risk_ppr_pct", "risk_calibrated", "risk_nomura",
                   "risk_nomura_scaled", "risk_vfm_weibull"}


def run_real_engine(tmp_path, version, mode, hazard_types=None):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", LUMI_B2_DEVICE="cpu")
    arguments = [ENGINE_PYTHON, str(driver), str(COLAB), str(work), version, mode]
    if hazard_types is not None:
        arguments.append(json.dumps(hazard_types, ensure_ascii=False))
    process = subprocess.run(arguments, capture_output=True, text=True, encoding="utf-8", env=environment, timeout=300)
    assert process.returncode == 0, process.stderr[-2000:]
    record = read(work / b2_video.MEASUREMENTS_FILE)
    assert record["status"] == "completed", record.get("error")
    # Every engine column is either tied to hazard types or always computed (new columns fail here).
    for name in record["measurements"]:
        assert name == "frame_ms" or b2_video.column_types(name) is not None or name in ALWAYS_COMPUTED, name
    return process, record


@pytest.mark.engine
@needs_engine
@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_real_engines_mark_unchecked_types_unmeasured(tmp_path, version):
    _, record = run_real_engine(tmp_path, version, "detect", ["적색 플래시"])
    measurements = record["measurements"]
    assert record["hazard_types_checked"] == ["적색 플래시"] and record["segments"] == []
    assert set(record["unmeasured"]) == {name for name in measurements if name.startswith("pattern_")} | {
        "lum_step_area", "lum_transitions_1s", "diag_transitions_25pct", "scene_transitions_1s"}
    assert all(measurements[name] == [None] * 60 for name in record["unmeasured"])
    # Red was checked: the clip has no red, and the measured zeros are kept as zeros.
    assert measurements["red_step_area"] == [0.0] * 60 and measurements["red_transitions_1s"] == [0] * 60


@pytest.mark.engine
@needs_engine
@pytest.mark.parametrize("mode", ["detect", "verify"])
@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_real_engines_write_measurement_files(tmp_path, version, mode):
    process, record = run_real_engine(tmp_path, version, mode)
    assert record["unmeasured"] == []
    assert record["engine"]["name"] == f"lumi-{version}" and record["engine"]["model_id"] == ENGINE_IDS[version]
    assert record["frames"] == 60 and record["measurements"]["frame_ms"][:3] == [0, 33, 67]
    assert all(len(values) == 60 for values in record["measurements"].values())
    assert {"pattern_area", "pattern_pairs", "pattern_cpd"} <= set(record["measurements"])
    assert record["criteria"]["pattern_min_pairs"] == 6 and record["criteria"]["pattern_area_min"] == 0.4
    # V03: each version keeps its own criteria (1.0 has no dynamic pattern threshold).
    assert ("dynamic_pattern_area_min" in record["criteria"]) is (version == "1.1")
    assert record["segments"], "the flashing clip should give at least one segment"
    if mode == "detect":
        payload = json.loads(process.stdout.strip().splitlines()[-1])
        assert [(s["start"], s["end"], s["hazard_type"]) for s in record["segments"]] == [
            (s["start"], s["end"], s["risk"]) for s in payload["danger_segments"]
        ]
        assert record["masks"] is None
    else:
        assert record["masks"] == "confirmed_core"
        assert all(segment["mask"]["frames_with_mask"] > 0 for segment in record["segments"])


@pytest.mark.engine
@needs_engine
@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_real_engines_run_through_the_shared_lumi_engine(tmp_path, version, monkeypatch):
    """W01 (spec 12 P1): the web backend runs LUMI 1.0 and 1.1 through lumi_engine in the real engine environment."""
    import asyncio

    import imageio_ffmpeg
    from apps.web_player.backend import b2_runtime

    clip = tmp_path / "clip.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=white:s=160x90:r=30:d=2", "-vf", "negate=enable='lt(mod(n,5),2)'",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    monkeypatch.setenv("LUMI_B2_PYTHON", ENGINE_PYTHON)
    monkeypatch.setenv("LUMI_B2_DEVICE", "cpu")
    if not os.getenv("LUMI_B2_FFMPEG_DIR"):
        monkeypatch.setenv("LUMI_B2_FFMPEG_DIR", str(Path(imageio_ffmpeg.get_ffmpeg_exe()).parent))
    model_id = {"1.0": "lumi-partial-b2", "1.1": "lumi-partial-1-1"}[version]
    out = tmp_path / "out"
    out.mkdir()
    result = asyncio.run(b2_runtime.infer(clip, out / "processed.mp4", model_id, analysis_mode="detect"))
    assert result["kind"] == "detection" and isinstance(result["danger_segments"], list)
    record = read(out / b2_video.MEASUREMENTS_FILE)
    assert record["status"] == "completed" and record["engine"]["model_id"] == model_id
    assert record["hazard_types_checked"] == list(B2_HAZARD_TYPES[model_id])
