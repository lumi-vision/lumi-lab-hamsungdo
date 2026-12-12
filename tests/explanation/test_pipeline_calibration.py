"""Phase 7 캘리브레이션 도구: 신호 CSV 내보내기, 임계값 검토표, OOD 기준 분포 (작은 합성 데이터)."""

import csv
import json
import math
from datetime import datetime, timezone

import pytest
import yaml

from core.explanation.calibration import export_signals, suggest_thresholds
from core.explanation.calibration.export_signals import SIGNAL_COLUMNS, result_rows, store_results, write_signals
from core.explanation.calibration.suggest_thresholds import build_report, read_signals, render_report
from cnn_profile import cnn_profile_data, load_cnn_config
from core.explanation.config import CNN_PROFILE_PATH, DEFAULT_CONFIG_PATH, load_config
from core.explanation.contracts import (
    DetectedSegment, GateDecision, GradcamRegion, KeyframeQuality, PatternMeasurement, PipelineResult,
    SceneDescription, SegmentEvidence, SegmentRecord, SkipSubtitle,
)
from core.explanation.gate import GateError, UncertaintyGate, load_ood_reference, ood_score
from core.explanation.orchestrator import PipelineOrchestrator
from core.explanation.store import PipelineStore
from core.explanation.subtitles import build_warning_result
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.hazard_subtitles.detector import REVISION
from shared.config import Settings
from shared.schemas import MediaMetadata

MEDIA = "0123456789abcdef" * 4
PREFIX = MEDIA[:12]
# 캘리브레이션(Phase 7)은 CNN 점수·트리거를 다루므로 CNN 설정을 쓴다(V2.5 기본값에서는 꺼져 있음).
CONFIG = load_cnn_config()
METADATA = MediaMetadata(duration_ms=60000, width=640, height=360, fps=25.0)
CLASS_MEANS = {"안전": 0.05, "휘도 플래시": 0.1, "교집합": 0.05, "빠른 장면 전환": 0.05, "적색 플래시": 0.05,
               "휘도 연장": 0.05, "적색 연장": 0.05, "정적 공간 패턴": 0.6}


def config_with(tmp_path, **gate):
    data = cnn_profile_data()
    data["uncertainty_gate"].update(gate)
    path = tmp_path / "pipeline.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return load_config(path)


def record(segment, evidence=None, *, subtitle=None, reasons=(), errors=None):
    return SegmentRecord(media_id=MEDIA, segment=segment, evidence=evidence or SegmentEvidence(),
                         gate=GateDecision(uncertain=bool(reasons), reasons=list(reasons), config_hash=CONFIG.config_hash),
                         subtitle=subtitle, errors=errors or {}, pipeline_version=CONFIG.pipeline_version,
                         created_at=datetime(2026, 12, 4, tzinfo=timezone.utc))


def vendor(hazard, start, end, index):
    return DetectedSegment(segment_id=f"{PREFIX}-s{index:03d}", start_ms=start, end_ms=end, hazard_type=hazard,
                           source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION},
                           model_extra={"measurements": [{"channel": "lum", "transitions": 5}]})


def sample_result():
    static = DetectedSegment(
        segment_id=f"{PREFIX}-s001", start_ms=10000, end_ms=12000, hazard_type="정적 공간 패턴", source="cnn",
        model={"name": "resnet18_trunc6", "version": "bf807e4aca47"}, score=0.55, score_max=0.8, threshold=0.5,
        model_extra={"frame_probs": {"fps": 5, "start_ms": 10000, "values": [0.4, 0.7, 0.45, 0.8]},
                     "class_means": CLASS_MEANS})
    static_evidence = SegmentEvidence(
        keyframes_ms=[10200, 11000],
        keyframe_quality=[KeyframeQuality(ms=10200, luma_mean=0.5, saturated_ratio=0.2, sharpness=10.0),
                          KeyframeQuality(ms=11000, luma_mean=0.5, saturated_ratio=0.4, sharpness=10.0)],
        measurement=PatternMeasurement(area_pct=45.0, pairs=6, cpd=2.5, source="vendor-vdcorefs"),
        gradcam=[GradcamRegion(ms=10200, bbox=(0.1, 0.1, 0.5, 0.5), concentration=0.6),
                 GradcamRegion(ms=11000, bbox=(0.0, 0.0, 0.9, 0.5), concentration=0.6)],
        scene=SceneDescription(text="화면이 불분명하다", backend="fake", model="fake-vlm", low_info=False))
    records = [
        record(static, static_evidence, reasons=["SCORE_MARGIN", "VLM_LOW_INFO"],
               subtitle=SkipSubtitle(scene_line="줄무늬 옷을 입은 사람", reason_line="반복 무늬가 있어 건너뛰었어요.",
                                     warning_line="줄무늬 옷", source="pipeline", low_info=True)),
        record(vendor("휘도 플래시", 11000, 13000, 2),
               SegmentEvidence(scene=SceneDescription(text="=1+1 무대 조명", backend="fake", model="fake-vlm",
                                                      low_info=False))),
        record(vendor("적색 플래시", 20000, 21000, 3), errors={"scene": "가짜 VLM 실패", "subtitle": "금지 표현"}),
    ]
    return PipelineResult.assemble(build_warning_result(MEDIA, METADATA, "fake-vlm", records), records)


# --- 내보내기 -------------------------------------------------------------------------------------------------

def test_rows_use_gate_signal_definitions():
    static, flash, red = result_rows(sample_result(), CONFIG, video="영상.mp4")
    assert tuple(static) == SIGNAL_COLUMNS
    assert static["video"] == "영상.mp4" and static["source"] == "cnn" and static["duration_ms"] == "2000"
    assert float(static["score_distance"]) == pytest.approx(0.05)
    assert (static["prob_frames"], static["prob_min"], static["prob_max"]) == ("4", "0.4", "0.8")
    assert float(static["prob_median"]) == pytest.approx(0.575) and float(static["prob_std"]) > 0
    assert static["threshold_crossings"] == "3"                     # 0.4 → 0.7 → 0.45 → 0.8
    assert float(static["ood_entropy"]) == pytest.approx(ood_score(sample_result().segments[0].segment), abs=1e-6)
    assert static["overlaps_other"] == "1" and flash["overlaps_other"] == "1" and red["overlaps_other"] == "0"
    assert float(static["saturated_ratio"]) == pytest.approx(0.3)
    assert static["vlm_low_info"] == "1"                            # 키워드 "불분명"
    assert float(static["explanation_overlap"]) > 0 and static["pattern_pairs"] == "6"
    assert static["gate_uncertain"] == "1" and static["gate_reasons"] == "SCORE_MARGIN;VLM_LOW_INFO"
    assert static["scene_line"] == "줄무늬 옷을 입은 사람" and static["subtitle_low_info"] == "1"
    assert static["label"] == "" and static["note"] == ""
    # vendor 구간은 점수·시계열이 없다. 빈 칸은 null이라는 뜻이다(0으로 채우지 않는다).
    assert flash["score"] == flash["threshold_crossings"] == flash["ood_entropy"] == ""
    assert flash["vlm_low_info"] == "0" and flash["scene_text"] == "'=1+1 무대 조명"   # 수식 주입 방지
    assert red["vlm_low_info"] == "1" and red["scene_line"] == "" and red["subtitle_low_info"] == ""
    assert red["errors"] == "scene: 가짜 VLM 실패; subtitle: 금지 표현"


def test_export_from_store_and_label_safety(tmp_path):
    folder = tmp_path / "gated_pipeline"
    store = PipelineStore(folder)
    store.create("1" * 64, MEDIA, str(tmp_path / "영상 폴더" / "첫 영상.mp4"), "v", CONFIG.config_hash)
    store.complete("1" * 64, sample_result())
    store.create("2" * 64, "f" * 64, str(tmp_path / "실패.mp4"), "v", CONFIG.config_hash)   # 미완료 작업은 뺀다
    store.close()
    assert [video for video, _ in store_results(folder)] == ["첫 영상.mp4"]
    out = tmp_path / "calibration" / "signals.csv"
    assert export_signals.main(["--store", str(folder), "--out", str(out)]) == 0
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                            # 엑셀용 UTF-8 BOM
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig", newline="")))
    assert [row["segment_id"] for row in rows] == [f"{PREFIX}-s001", f"{PREFIX}-s002", f"{PREFIX}-s003"]

    rows[0]["label"], rows[0]["note"] = "틀림", "옷 무늬를 위험으로 봄"
    with out.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=SIGNAL_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    labeled = out.read_bytes()
    assert export_signals.main(["--store", str(folder), "--out", str(out)]) == 1   # --force 없이는 덮어쓰지 않는다
    assert out.read_bytes() == labeled
    assert export_signals.main(["--store", str(folder), "--out", str(out), "--force"]) == 0
    again = list(csv.DictReader(out.open(encoding="utf-8-sig", newline="")))
    assert (again[0]["label"], again[0]["note"]) == ("틀림", "옷 무늬를 위험으로 봄")
    assert (out.parent / "signals.csv.bak").read_bytes() == labeled   # 원래 파일을 남긴다

    fresh = result_rows(sample_result(), CONFIG)[1:]                  # 라벨이 있던 구간이 없어진 경우
    assert write_signals(fresh, out, force=True) == (2, 1)


def test_export_from_result_files_and_missing_store(tmp_path, capsys):
    path = tmp_path / "결과.json"
    path.write_text(sample_result().model_dump_json(by_alias=True), encoding="utf-8")
    out = tmp_path / "signals.csv"
    assert export_signals.main(["--result", str(path), "--out", str(out)]) == 0
    assert "구간 3개" in capsys.readouterr().out
    assert {row["video"] for row in csv.DictReader(out.open(encoding="utf-8-sig", newline=""))} == {"결과"}
    assert export_signals.main(["--store", str(tmp_path / "없음"), "--out", str(tmp_path / "x.csv")]) == 1
    assert "저장소가 없습니다" in capsys.readouterr().err


# --- 검토표 ---------------------------------------------------------------------------------------------------

SYNTHETIC = [
    # source, score, crossings, ood, overlaps, saturated, vlm_low_info, gate_uncertain, label
    ("cnn", 0.55, 3, 0.9, 1, None, 0, 1, "틀림"),
    ("cnn", 0.58, 0, 0.8, 0, None, 0, 1, "틀림"),
    ("cnn", 0.65, 1, 0.3, 0, None, 0, 0, "맞음"),
    ("cnn", 0.92, 0, 0.2, 0, None, 0, 0, "맞음"),
    ("cnn", 0.97, 0, 0.1, 1, None, 0, 0, "맞음"),
    ("cnn", 0.95, None, 0.4, 0, None, 0, 0, "애매함"),
    ("vendor", None, None, None, 0, 0.95, 1, 1, "맞음"),
    ("vendor", None, None, None, 0, 0.85, 0, 0, "틀림"),
    ("vendor", None, None, None, 0, 0.1, 0, 0, ""),
]


def write_csv(path, rows=SYNTHETIC, overrides=None):
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=SIGNAL_COLUMNS)
        writer.writeheader()
        for index, (source, score, crossings, ood, overlaps, saturated, low_info, uncertain, label) in enumerate(rows):
            row = dict.fromkeys(SIGNAL_COLUMNS, "")
            row.update(media_id=MEDIA, segment_id=f"{PREFIX}-s{index + 1:03d}", source=source,
                       hazard_type="정적 공간 패턴" if source == "cnn" else "휘도 플래시",
                       score="" if score is None else str(score), threshold="0.5" if score is not None else "",
                       score_distance="" if score is None else str(round(abs(score - 0.5), 6)),
                       threshold_crossings="" if crossings is None else str(crossings),
                       ood_entropy="" if ood is None else str(ood), overlaps_other=str(overlaps),
                       saturated_ratio="" if saturated is None else str(saturated), vlm_low_info=str(low_info),
                       gate_uncertain=str(uncertain), label=label)
            row.update((overrides or {}).get(index, {}))
            writer.writerow(row)
    return path


def candidates(report, trigger):
    return {row["value"]: row for row in report["candidates"][trigger]["rows"]}


def test_report_tables_on_synthetic_csv(tmp_path):
    report = build_report(read_signals(write_csv(tmp_path / "signals.csv")), CONFIG)
    assert report["rows"] == 9 and report["labels"] == {"맞음": 4, "틀림": 3, "애매함": 1, "미입력": 1}
    assert report["current_uncertain_ratio"] == pytest.approx(3 / 9, abs=1e-4)
    bins = {item["low"]: item for item in report["reliability"]["bins"] if item["total"]}
    assert set(bins) == {0.5, 0.6, 0.9}
    assert (bins[0.5]["correct"], bins[0.5]["wrong"], bins[0.5]["accuracy"]) == (0, 2, 0.0)
    assert bins[0.5]["mean_score"] == pytest.approx(0.565) and bins[0.5]["gap"] == pytest.approx(0.565)
    assert (bins[0.9]["total"], bins[0.9]["ambiguous"], bins[0.9]["accuracy"]) == (3, 1, 1.0)
    assert bins[0.9]["mean_score"] == pytest.approx(0.945)            # 애매함은 평균 점수에서도 뺀다
    assert report["reliability"]["ece"] == pytest.approx(0.4 * 0.565 + 0.2 * 0.35 + 0.4 * 0.055, abs=1e-4)
    (errors,) = report["error_bins"]
    assert (errors["low"], errors["wrong"], errors["share"], errors["concentrated"]) == (0.5, 2, 1.0, True)
    overlapping, separate = report["overlap"]
    assert (overlapping["total"], overlapping["accuracy"]) == (2, 0.5)
    assert (separate["total"], separate["accuracy"]) == (4, pytest.approx(2 / 3, abs=1e-4))

    margin = candidates(report, "SCORE_MARGIN")
    assert sorted(margin) == [0.05, 0.1, 0.15, 0.2] and margin[0.1]["current"] is True
    assert [(margin[v]["flagged"], margin[v]["wrong_caught"], margin[v]["correct_flagged"]) for v in sorted(margin)] \
        == [(1, 1, 0), (2, 2, 0), (3, 2, 1), (3, 2, 1)]
    assert margin[0.1]["uncertain_ratio"] == pytest.approx(2 / 9, abs=1e-4)
    assert (margin[0.1]["wrong_total"], margin[0.1]["correct_total"]) == (3, 4)
    saturation = candidates(report, "VLM_LOW_INFO")
    assert sorted(saturation) == [0.8, 0.85, 0.9, 0.95]
    assert (saturation[0.85]["flagged"], saturation[0.9]["flagged"]) == (2, 1)   # 0.85 포화 구간은 0.9에서 빠진다
    flips = candidates(report, "TEMPORAL_FLIP")
    assert [flips[v]["flagged"] for v in sorted(flips)] == [2, 1, 1, 0] and flips[2.0]["current"] is True
    ood = candidates(report, "OOD")
    assert report["ood_reference_count"] == 3 and ood[95.0]["current"] is True
    assert (ood[95.0]["flagged"], ood[95.0]["wrong_caught"]) == (4, 2)    # 기준 [0.1, 0.2, 0.3]의 95분위 = 0.29 (애매함 0.4 포함)

    text = render_report(report)
    assert text.startswith("# 임계값 검토표")
    for expected in ("| 0.50~0.60 | 2 | 0 | 2 | 0 | 0.565 | 0.0 | 0.565 |", "ECE(라벨된 5개 기준)",
                     "### SCORE_MARGIN.margin (켜짐)", "### TEMPORAL_FLIP.min_crossings (꺼짐)",
                     "| 0.1 | 예 | 2 | 0.2222 | 2/3 (67%) | 0/4 (0%) |", "같은 데이터로 평가했으므로",
                     "pipeline.yaml 값은 자동으로 바꾸지 않습니다"):
        assert expected in text, expected


def test_report_without_labels_or_scores(tmp_path):
    rows = [("vendor", None, None, None, 0, 0.1, 0, 0, "")] * 2
    report = build_report(read_signals(write_csv(tmp_path / "unlabeled.csv", rows)), CONFIG)
    assert report["reliability"]["ece"] is None and report["error_bins"] == [] and "OOD" not in report["candidates"]
    text = render_report(report)
    assert "점수가 있는 구간이 없습니다." in text and "기준 분포를 만들 수 없습니다" in text


@pytest.mark.parametrize("overrides,message", [
    ({1: {"label": "정답"}}, "3행 label"),
    ({0: {"score": "높음"}}, "2행 score"),
    ({0: {"score": "nan"}}, "2행 score"),
    ({0: {"overlaps_other": "예"}}, "2행 overlaps_other"),
])
def test_read_rejects_bad_values_with_row_numbers(tmp_path, overrides, message):
    with pytest.raises(ValueError, match=message):
        read_signals(write_csv(tmp_path / "bad.csv", overrides=overrides))


def test_read_rejects_missing_columns(tmp_path):
    path = tmp_path / "short.csv"
    path.write_text("media_id,label\nx,맞음\n", encoding="utf-8")
    with pytest.raises(ValueError, match="열이 없습니다"):
        read_signals(path)


def test_cli_writes_json_and_ood_reference_without_touching_config(tmp_path, capsys):
    before = DEFAULT_CONFIG_PATH.read_bytes(), CNN_PROFILE_PATH.read_bytes()
    signals = write_csv(tmp_path / "signals.csv")
    report_path, reference_path = tmp_path / "report.json", tmp_path / "ood_reference.json"
    assert suggest_thresholds.main([str(signals), "--profile", str(CNN_PROFILE_PATH), "--margins", "0.05,0.3",
                                    "--json", str(report_path), "--ood-reference", str(reference_path)]) == 0
    output = capsys.readouterr().out
    assert "# 임계값 검토표" in output and "LUMI_OOD_REFERENCE" in output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert sorted(candidates(report, "SCORE_MARGIN")) == [0.05, 0.3]
    assert report["config_hash"] == load_cnn_config().config_hash and report["threshold"] == 0.5
    assert load_ood_reference(reference_path) == [0.1, 0.2, 0.3]
    assert (DEFAULT_CONFIG_PATH.read_bytes(), CNN_PROFILE_PATH.read_bytes()) == before   # 설정 파일은 바꾸지 않는다
    assert suggest_thresholds.main([str(tmp_path / "없는 파일.csv")]) == 1


def test_cli_without_cnn_profile_reviews_only_v2_triggers(tmp_path, capsys):
    # V2.5 기본 설정에는 CNN 트리거 설정이 없다. 표는 VLM_LOW_INFO만 만들고, CNN 후보를 주면 멈춘다.
    signals = write_csv(tmp_path / "signals.csv")
    report_path = tmp_path / "report.json"
    assert suggest_thresholds.main([str(signals), "--json", str(report_path)]) == 0
    output = capsys.readouterr().out
    assert "--profile" in output and "CNN 임계값 -" in output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert list(report["candidates"]) == ["VLM_LOW_INFO"] and report["threshold"] is None
    assert report["ood_configured"] is False and report["config_hash"] == load_config().config_hash
    assert suggest_thresholds.main([str(signals), "--margins", "0.05"]) == 1
    assert "pipeline.cnn.yaml" in capsys.readouterr().err


# --- OOD 기준 분포 연결 -----------------------------------------------------------------------------------------

def test_ood_reference_reaches_gate_and_cache_key(tmp_path, monkeypatch):
    config = config_with(tmp_path, enabled=["SCORE_MARGIN", "VLM_LOW_INFO", "OOD"])
    reference = tmp_path / "ood.json"
    reference.write_text(json.dumps({"values": [0.1, 0.2, 0.3]}), encoding="utf-8")
    gate = UncertaintyGate(config, ood_reference=load_ood_reference(reference))
    assert gate.ood_cutoff == pytest.approx(0.29)
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,))
    detectors = {"cnn": type("D", (), {"source": "cnn", "version": "x"})(),
                 "vendor": type("D", (), {"source": "vendor", "version": "y"})()}
    monkeypatch.delenv("LUMI_OOD_REFERENCE", raising=False)
    with pytest.raises(GateError, match="기준 분포"):
        PipelineOrchestrator(settings, config, detectors=detectors, describer=FakeSceneDescriber())
    monkeypatch.setenv("LUMI_OOD_REFERENCE", str(reference))
    pipeline = PipelineOrchestrator(settings, config, detectors=detectors, describer=FakeSceneDescriber())
    try:
        assert math.isclose(pipeline.gate.ood_cutoff, 0.29) and ";ood=" in pipeline.model_version()
    finally:
        pipeline.store.close()
    plain = PipelineOrchestrator(Settings(data_dir=tmp_path / "data2"), CONFIG, detectors=detectors,
                                 describer=FakeSceneDescriber())
    try:
        assert "ood=" not in plain.model_version()                    # OOD가 꺼져 있으면 파일을 읽지 않는다
    finally:
        plain.store.close()


@pytest.mark.parametrize("content", ['{"values": []}', '{"values": [1.5]}', '[0.1]', "not json"])
def test_ood_reference_file_must_be_valid(tmp_path, content):
    path = tmp_path / "ood.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(GateError):
        load_ood_reference(path)
