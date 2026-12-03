import asyncio
import functools
import hashlib
import os
import subprocess

import pytest

from lumi_pipeline.config import load_config
from lumi_pipeline.contracts import DetectedSegment
from lumi_pipeline.detectors.base import Detector, DetectorError
from lumi_pipeline.detectors.cnn_adapter import (
    CnnDetector, FrameProbabilities, group_frames, segments_from_probabilities, summarize,
)
from lumi_pipeline.detectors.merge import merge_detections, to_hazards
from lumi_pipeline.detectors.vendor_adapter import VendorDetector, segments_from_vendor
from server.hazard_subtitles.contracts import Hazard
from server.hazard_subtitles.detector import REVISION, detector_python
from server.media import resolve_ffmpeg
from shared.config import PROJECT_ROOT

MEDIA = "0123456789abcdef" * 4
PREFIX = MEDIA[:12]
CLASSES = ("안전", "휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴")


def group(values, *, fps=5, threshold=0.5, min_duration_ms=500, merge_gap_ms=300, end_ms=None):
    step = round(1000 / fps)
    times = [i * step for i in range(len(values))]
    return group_frames(times, values, threshold=threshold, min_duration_ms=min_duration_ms,
                        merge_gap_ms=merge_gap_ms, frame_ms=step, end_ms=end_ms or len(values) * step)


def rows(static_probs, flash=None):
    """정적 공간 패턴 확률(p7)과 선택적 휘도 플래시 확률(p1)로 softmax 행을 만든다. 나머지는 안전."""
    result = []
    for i, p7 in enumerate(static_probs):
        p1 = flash[i] if flash else 0.0
        result.append((round(1 - p7 - p1, 6), p1, 0.0, 0.0, 0.0, 0.0, 0.0, p7))
    return result


def frames_of(static_probs, flash=None, *, fps=5.0, version="bf807e4aca47"):
    step = round(1000 / fps)
    payload = {"model": {"name": "resnet18_trunc6", "version": version}, "class_names": list(CLASSES),
               "sample_fps": fps, "duration_ms": len(static_probs) * step, "device": "cpu",
               "times_ms": [i * step for i in range(len(static_probs))],
               "probs": [list(r) for r in rows(static_probs, flash)]}
    return FrameProbabilities.from_worker(payload, CLASSES), payload


# --- 구간 집계 -----------------------------------------------------------------------------------

def test_groups_consecutive_frames_above_threshold():
    assert group([0.1, 0.2, 0.9, 0.9, 0.9, 0.2, 0.1]) == [(400, 1000, 2, 5)]
    assert group([0.1] * 10) == [] and group([]) == []


def test_threshold_is_inclusive():
    assert group([0.5, 0.5, 0.5, 0.49]) == [(0, 600, 0, 3)]


def test_min_duration_boundary():
    # 10fps(100ms 간격): 5프레임 = 500ms는 남고 4프레임 = 400ms는 버린다.
    assert group([0, 1, 1, 1, 1, 1, 0], fps=10) == [(100, 600, 1, 6)]
    assert group([0, 1, 1, 1, 1, 0, 0], fps=10) == []


def test_merge_gap_boundary_and_merge_before_min_duration():
    two_runs_one_gap = [1, 1, 0, 1, 1]                  # 각 400ms, 간격 200ms
    assert group(two_runs_one_gap) == [(0, 1000, 0, 5)]
    assert group(two_runs_one_gap, merge_gap_ms=200) == [(0, 1000, 0, 5)]   # 간격 = 기준 → 병합
    assert group(two_runs_one_gap, merge_gap_ms=199) == []                  # 병합 안 되면 둘 다 짧아서 버림
    assert group([1, 1, 1, 0, 0, 1, 1, 1]) == [(0, 600, 0, 3), (1000, 1600, 5, 8)]  # 간격 400ms > 300ms


def test_end_is_clipped_to_video_duration():
    assert group([0, 0, 1, 1, 1], end_ms=950) == [(400, 950, 2, 5)]


def test_summaries():
    assert summarize([0.2, 0.9, 0.6], "median") == 0.6
    assert summarize([0.2, 0.4, 0.6, 0.8], "median") == pytest.approx(0.5)
    assert summarize([0.2, 0.4, 0.6, 0.8], "p75") == pytest.approx(0.65)
    assert summarize([0.2, 0.4, 0.6], "mean") == pytest.approx(0.4)
    with pytest.raises(ValueError):
        summarize([], "median")


def test_cnn_segments_use_target_class_probability_not_argmax():
    config = load_config()
    config = config.model_copy(update={"cnn": config.cnn.model_copy(update={"threshold": 0.4})})
    static = [0.1, 0.45, 0.45, 0.45, 0.9, 0.1]
    flash = [0.0, 0.50, 0.50, 0.50, 0.0, 0.0]       # 1~3번 프레임의 argmax는 휘도 플래시
    frames, _ = frames_of(static, flash)
    [segment] = segments_from_probabilities(MEDIA, frames, config)
    assert (segment.start_ms, segment.end_ms, segment.hazard_type) == (200, 1000, "정적 공간 패턴")
    assert segment.source == "cnn" and segment.segment_id == f"{PREFIX}-s001"
    assert segment.score == pytest.approx(0.45) and segment.score_max == pytest.approx(0.9)
    assert segment.threshold == 0.4
    assert segment.extra["class_id"] == 7
    assert segment.extra["frame_probs"] == {"fps": 5.0, "start_ms": 200, "values": [0.45, 0.45, 0.45, 0.9]}
    assert segment.extra["frame_times_ms"] == [200, 400, 600, 800]
    assert segment.extra["class_means"]["휘도 플래시"] == pytest.approx(0.375)


def test_merged_gap_frames_count_toward_segment_score():
    frames, _ = frames_of([0.9, 0.9, 0.2, 0.9, 0.9])
    [segment] = segments_from_probabilities(MEDIA, frames, load_config())
    assert segment.extra["frame_probs"]["values"] == [0.9, 0.9, 0.2, 0.9, 0.9]
    assert segment.score == pytest.approx(0.9) and (segment.start_ms, segment.end_ms) == (0, 1000)


def test_no_cnn_segments_when_cnn_is_not_a_source(tmp_path):
    text = (PROJECT_ROOT / "lumi_pipeline/config/pipeline.yaml").read_text(encoding="utf-8")
    path = tmp_path / "vendor-only.yaml"
    path.write_text(text.replace("정적 공간 패턴: cnn", "정적 공간 패턴: vendor"), encoding="utf-8")
    frames, _ = frames_of([0.9] * 5)
    assert segments_from_probabilities(MEDIA, frames, load_config(path)) == []


@pytest.mark.parametrize("change", [
    lambda p: p.update(class_names=list(reversed(CLASSES))),
    lambda p: p.update(times_ms=[0, 200, 200, 600, 800]),
    lambda p: p.update(times_ms=[0, 200.5, 400, 600, 800]),
    lambda p: p.update(probs=p["probs"][:-1]),
    lambda p: p["probs"][0].append(0.0),
    lambda p: p["probs"][0].__setitem__(7, 0.5),         # 합이 1이 아님
    lambda p: p.update(duration_ms=800),
    lambda p: p.pop("device"),
])
def test_rejects_malformed_worker_output(change):
    _, payload = frames_of([0.1, 0.9, 0.9, 0.9, 0.1])
    change(payload)
    with pytest.raises(DetectorError, match="형식"):
        FrameProbabilities.from_worker(payload, CLASSES)


def test_sample_fps_must_match_config():
    frames, _ = frames_of([0.9] * 6, fps=10.0)
    with pytest.raises(DetectorError, match="샘플링"):
        segments_from_probabilities(MEDIA, frames, load_config())


def test_weights_path_comes_from_environment(monkeypatch, tmp_path):
    detector = CnnDetector(load_config())
    monkeypatch.delenv("LUMI_CNN_WEIGHTS", raising=False)
    with pytest.raises(DetectorError, match="LUMI_CNN_WEIGHTS"):
        detector.weights_path()
    monkeypatch.setenv("LUMI_CNN_WEIGHTS", str(tmp_path / "missing.pt"))
    with pytest.raises(DetectorError, match="파일이 없습니다"):
        detector.model_info()
    weights = tmp_path / "w.pt"
    weights.write_bytes(b"weights")
    monkeypatch.setenv("LUMI_CNN_WEIGHTS", str(weights))
    assert detector.model_info().version == hashlib.sha256(b"weights").hexdigest()[:12]


# --- vendor ------------------------------------------------------------------------------------

VENDOR_INFO = {
    "engine": "lumi-lab-rockrovks/vdcorefs", "revision": REVISION, "device": "cpu", "frames": 60,
    "measurements": {"1000-2000": {"교집합": [{"channel": "lum", "transitions": 7}],
                                   "휘도 플래시": [{"channel": "lum", "transitions": 5}]},
                     "300-900": {"정적 공간 패턴": [{"channel": "pattern", "area_pct": 41.3}]}},
}
VENDOR_HAZARDS = [Hazard(start_ms=1000, end_ms=2000, risk_types=["휘도 플래시", "교집합"]),
                  Hazard(start_ms=300, end_ms=900, risk_types=["정적 공간 패턴"])]


def test_vendor_hazards_become_one_segment_per_type():
    segments = segments_from_vendor(MEDIA, VENDOR_HAZARDS, VENDOR_INFO)
    assert [(s.start_ms, s.hazard_type) for s in segments] == [(300, "정적 공간 패턴"), (1000, "교집합"),
                                                               (1000, "휘도 플래시")]
    assert all(s.source == "vendor" and s.score is None and s.threshold is None for s in segments)
    assert segments[0].model.version == REVISION
    assert segments[1].extra == {"measurements": [{"channel": "lum", "transitions": 7}]}
    assert segments[0].extra["measurements"][0]["area_pct"] == 41.3
    assert [s.segment_id for s in segments] == [f"{PREFIX}-s001", f"{PREFIX}-s002", f"{PREFIX}-s003"]
    no_measure = segments_from_vendor(MEDIA, [Hazard(start_ms=0, end_ms=10, risk_types=["적색 연장"])], {})
    assert no_measure[0].extra == {"measurements": []}


async def test_vendor_detector_wraps_existing_detect_hazards(tmp_path):
    calls = []

    async def fake_detect(path):
        calls.append(path)
        return VENDOR_HAZARDS, VENDOR_INFO

    detector = VendorDetector(fake_detect)
    assert isinstance(detector, Detector) and isinstance(CnnDetector(load_config()), Detector)
    segments = await detector.detect(tmp_path / "v.mp4", MEDIA)
    assert calls == [tmp_path / "v.mp4"] and len(segments) == 3


# --- 소스 선택·병합 ---------------------------------------------------------------------------------

def cnn_static(start, end, index=1):
    return DetectedSegment(segment_id=f"{PREFIX}-s{index:03d}", start_ms=start, end_ms=end,
                           hazard_type="정적 공간 패턴", source="cnn",
                           model={"name": "resnet18_trunc6", "version": "bf807e4aca47"},
                           score=0.9, score_max=0.95, threshold=0.5)


def test_merge_selects_source_per_hazard_type_and_renumbers():
    sources = load_config().detector_sources
    vendor = segments_from_vendor(MEDIA, VENDOR_HAZARDS, VENDOR_INFO)
    merged = merge_detections({"cnn": [cnn_static(1000, 2000)], "vendor": vendor}, sources, MEDIA)
    assert [(s.start_ms, s.hazard_type, s.source) for s in merged] == [
        (1000, "휘도 플래시", "vendor"), (1000, "교집합", "vendor"), (1000, "정적 공간 패턴", "cnn")]
    assert [s.segment_id for s in merged] == [f"{PREFIX}-s001", f"{PREFIX}-s002", f"{PREFIX}-s003"]
    # vendor의 정적 공간 패턴(300-900)은 cnn이 판정 소스라서 빠진다.
    assert all(not (s.source == "vendor" and s.hazard_type == "정적 공간 패턴") for s in merged)


def test_merge_requires_every_configured_source():
    sources = load_config().detector_sources
    with pytest.raises(ValueError, match="cnn"):
        merge_detections({"vendor": []}, sources, MEDIA)
    assert merge_detections({"vendor": [], "cnn": []}, sources, MEDIA) == []


def test_merge_rejects_mislabelled_or_foreign_segments():
    sources = load_config().detector_sources
    with pytest.raises(ValueError, match="섞여"):
        merge_detections({"cnn": [], "vendor": [cnn_static(0, 1000)]}, sources, MEDIA)
    foreign = cnn_static(0, 1000).model_copy(update={"segment_id": "ffffffffffff-s001"})
    with pytest.raises(ValueError, match="다른 영상"):
        merge_detections({"cnn": [foreign], "vendor": []}, sources, MEDIA)


def test_to_hazards_groups_identical_intervals_only():
    sources = load_config().detector_sources
    vendor = segments_from_vendor(MEDIA, VENDOR_HAZARDS, VENDOR_INFO)
    merged = merge_detections({"cnn": [cnn_static(1000, 2000), cnn_static(1500, 3000, 2)], "vendor": vendor},
                              sources, MEDIA)
    assert to_hazards(merged) == [
        Hazard(start_ms=1000, end_ms=2000, risk_types=["교집합", "정적 공간 패턴", "휘도 플래시"]),
        Hazard(start_ms=1500, end_ms=3000, risk_types=["정적 공간 패턴"]),
    ]


# --- 실제 워커 (검출 전용 Python) ---------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def detector_env_ready() -> bool:
    python = detector_python()
    if not python.is_file():
        return False
    probe = subprocess.run([str(python), "-c", "import torch, torchvision, cv2"], capture_output=True,
                           timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return probe.returncode == 0


@pytest.fixture(scope="module")
def synthetic_video(tmp_path_factory):
    video = tmp_path_factory.mktemp("한글 경로") / "정적 패턴 테스트.mp4"
    subprocess.run([resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=gray:s=160x90:r=30:d=2", "-vf", "drawgrid=w=8:h=90:t=4:c=white",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                   stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return video


@pytest.fixture(scope="module")
def random_checkpoint(tmp_path_factory):
    if not detector_env_ready():
        pytest.skip("검출 전용 Python(torch, torchvision, cv2)이 없습니다.")
    path = tmp_path_factory.mktemp("ckpt") / "random_8class.pt"
    script = (
        "import sys, torch\n"
        "from lumi_pipeline.detectors.models_8class import CLASS_NAMES, ResNet18Truncated6\n"
        "torch.manual_seed(0)\n"
        "model = ResNet18Truncated6()\n"
        "torch.save({'model_name': 'resnet18_trunc6', 'num_classes': 8, 'class_names': list(CLASS_NAMES),\n"
        "            'class_columns': [], 'image_size': 384, 'pad_value': 128, 'dropout': 0.2,\n"
        "            'model_state_dict': model.state_dict(), 'val_summary': {'accuracy': 0.0}}, sys.argv[1])\n"
    )
    subprocess.run([str(detector_python()), "-B", "-c", script, str(path)], cwd=PROJECT_ROOT, check=True,
                   capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return path


async def test_worker_with_random_init_model(monkeypatch, synthetic_video, random_checkpoint):
    monkeypatch.setenv("LUMI_CNN_WEIGHTS", str(random_checkpoint))
    config = load_config()
    detector = CnnDetector(config)
    async with asyncio.timeout(300):
        frames = await detector.infer(synthetic_video)
    assert frames.times_ms == (0, 200, 400, 600, 800, 1000, 1200, 1400, 1600, 1800)
    assert frames.duration_ms == 2000 and frames.class_names == tuple(config.cnn.class_names)
    assert frames.model.version == hashlib.sha256(random_checkpoint.read_bytes()).hexdigest()[:12]
    assert all(abs(sum(row) - 1) < 1e-3 for row in frames.probs)
    segments = segments_from_probabilities(MEDIA, frames, config)
    assert all(s.source == "cnn" and 0 <= s.start_ms < s.end_ms <= 2000 for s in segments)


async def test_worker_reports_checkpoint_mismatch(monkeypatch, synthetic_video, random_checkpoint):
    monkeypatch.setenv("LUMI_CNN_WEIGHTS", str(random_checkpoint))
    config = load_config()
    config = config.model_copy(update={"cnn": config.cnn.model_copy(update={"image_size": 256})})
    with pytest.raises(DetectorError, match="전처리"):
        async with asyncio.timeout(300):
            await CnnDetector(config).infer(synthetic_video)


@pytest.mark.skipif(not os.getenv("LUMI_CNN_WEIGHTS"), reason="실제 가중치 테스트는 LUMI_CNN_WEIGHTS가 있을 때만 실행")
async def test_worker_with_real_weights(synthetic_video):
    if not detector_env_ready():
        pytest.skip("검출 전용 Python(torch, torchvision, cv2)이 없습니다.")
    config = load_config()
    detector = CnnDetector(config)
    async with asyncio.timeout(300):
        frames = await detector.infer(synthetic_video)
    assert frames.model == detector.model_info()
    assert len(frames.times_ms) == 10 and all(abs(sum(row) - 1) < 1e-3 for row in frames.probs)
    for segment in await detector.detect(synthetic_video, MEDIA):
        assert segment.hazard_type == "정적 공간 패턴" and segment.threshold == config.cnn.threshold
