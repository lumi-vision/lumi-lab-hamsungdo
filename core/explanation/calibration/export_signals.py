"""여러 영상의 파이프라인 결과에서 구간별 신호를 CSV로 내보낸다. 사람이 label 열(맞음/틀림/애매함)을 채운다.

신호는 게이트가 쓰는 함수(gate.py)로 계산해서, 캘리브레이션 값과 실제 게이트 판정이 같은 정의를 쓰게 한다.
- CNN 점수·임계값과의 거리, 프레임 확률 시계열 요약(개수·최소·중앙값·최대·표준편차·임계값 넘나든 횟수)
- 클래스 평균 확률의 정규화 엔트로피(OOD 신호), 같은 영상의 다른 유형 구간과 겹치는지(부록 A 주의점 1)
- 키프레임 평균 포화 비율, VLM 정보 부족 여부(설명 없음·low_info·키워드. 포화는 따로 둔다)
- 정적 패턴 측정·Grad-CAM 겹침, 게이트 판정, 생성 자막, 실패 기록

입력은 파이프라인 저장소(기본: LUMI_DATA_DIR/gated_pipeline)의 완료 작업과, get_pipeline_result(json)로 받은 파일이다.
출력 CSV는 엑셀에서 한글이 깨지지 않게 UTF-8(BOM)으로 쓴다. 이미 있는 파일은 --force 없이 덮어쓰지 않고,
--force로 덮어쓸 때는 같은 구간(영상·구간 ID·유형·시간이 모두 같음)의 label·note를 옮겨 담는다.

사용 예:
    python -m core.explanation.calibration.export_signals --out data/calibration/signals.csv
    python -m core.explanation.calibration.export_signals --result result1.json --result result2.json
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import median, pstdev
from typing import Any

from pydantic import ValidationError

from shared.config import Settings

from ..config import PipelineConfig, load_config
from ..contracts import PipelineResult, SegmentRecord
from ..gate import explanation_overlap, low_info_keyword, mean_saturated_ratio, ood_score, score_distance, \
    threshold_crossings
from ..store import PipelineStore

LABELS = ("맞음", "틀림", "애매함")
SIGNAL_COLUMNS = (
    "media_id", "video", "segment_id", "hazard_type", "source", "start_ms", "end_ms", "duration_ms",
    "score", "threshold", "score_distance", "score_max",
    "prob_frames", "prob_min", "prob_median", "prob_max", "prob_std", "threshold_crossings",
    "ood_entropy", "overlaps_other",
    "saturated_ratio", "vlm_low_info", "scene_text",
    "pattern_area_pct", "pattern_pairs", "explanation_overlap",
    "gate_uncertain", "gate_reasons", "config_hash",
    "scene_line", "reason_line", "warning_line", "subtitle_low_info", "errors",
    "label", "note",
)
TEXT_COLUMNS = {"video", "scene_text", "scene_line", "reason_line", "warning_line", "errors", "note"}
LABEL_KEY = ("media_id", "segment_id", "hazard_type", "start_ms", "end_ms")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
ROUND = 6


def _number(value: float | int | None) -> str:
    if value is None:
        return ""
    return str(value) if isinstance(value, int) else str(round(value, ROUND))


def _flag(value: bool | None) -> str:
    return "" if value is None else ("1" if value else "0")


def _text(value: str | None) -> str:
    """엑셀이 수식으로 읽지 않도록 =, +, -, @로 시작하는 문장 앞에 '를 붙인다(CSV 수식 주입 방지)."""
    if not value:
        return ""
    return f"'{value}" if value.startswith(FORMULA_PREFIXES) else value


def vlm_low_info(record: SegmentRecord, config: PipelineConfig) -> bool:
    """VLM 쪽 정보 부족(설명 없음·low_info·키워드). 포화 비율은 saturated_ratio 열에 따로 둔다."""
    scene = record.evidence.scene
    keywords = config.uncertainty_gate.VLM_LOW_INFO.keywords
    return scene is None or scene.low_info or low_info_keyword(scene.text, keywords) is not None


def _overlaps(record: SegmentRecord, others: Sequence[SegmentRecord]) -> bool:
    segment = record.segment
    return any(other.segment.hazard_type != segment.hazard_type
               and other.segment.start_ms < segment.end_ms and segment.start_ms < other.segment.end_ms
               for other in others)


def segment_signals(record: SegmentRecord, config: PipelineConfig, *, video: str = "",
                    overlaps_other: bool = False) -> dict[str, str]:
    segment, evidence, subtitle = record.segment, record.evidence, record.subtitle
    frame_probs = segment.extra.get("frame_probs")
    values = [float(v) for v in frame_probs["values"]] if isinstance(frame_probs, dict) and frame_probs.get("values") \
        else []
    measurement = evidence.measurement
    row = {
        "media_id": record.media_id, "video": _text(video), "segment_id": segment.segment_id,
        "hazard_type": segment.hazard_type, "source": segment.source,
        "start_ms": _number(segment.start_ms), "end_ms": _number(segment.end_ms),
        "duration_ms": _number(segment.end_ms - segment.start_ms),
        "score": _number(segment.score), "threshold": _number(segment.threshold),
        "score_distance": _number(score_distance(segment)), "score_max": _number(segment.score_max),
        "prob_frames": _number(len(values)) if values else "",
        "prob_min": _number(min(values)) if values else "", "prob_median": _number(median(values)) if values else "",
        "prob_max": _number(max(values)) if values else "", "prob_std": _number(pstdev(values)) if values else "",
        "threshold_crossings": _number(threshold_crossings(segment)),
        "ood_entropy": _number(ood_score(segment)), "overlaps_other": _flag(overlaps_other),
        "saturated_ratio": _number(mean_saturated_ratio(evidence)), "vlm_low_info": _flag(vlm_low_info(record, config)),
        "scene_text": _text(evidence.scene.text if evidence.scene else None),
        "pattern_area_pct": _number(measurement.area_pct if measurement else None),
        "pattern_pairs": _number(measurement.pairs if measurement else None),
        "explanation_overlap": _number(explanation_overlap(evidence)),
        "gate_uncertain": _flag(record.gate.uncertain), "gate_reasons": ";".join(record.gate.reasons),
        "config_hash": record.gate.config_hash,
        "scene_line": _text(subtitle.scene_line if subtitle else None),
        "reason_line": _text(subtitle.reason_line if subtitle else None),
        "warning_line": _text(subtitle.warning_line if subtitle else None),
        "subtitle_low_info": _flag(subtitle.low_info if subtitle else None),
        "errors": _text("; ".join(f"{step}: {message}" for step, message in record.errors.items())),
        "label": "", "note": "",
    }
    assert tuple(row) == SIGNAL_COLUMNS
    return row


def result_rows(result: PipelineResult, config: PipelineConfig, *, video: str = "") -> list[dict[str, str]]:
    return [segment_signals(record, config, video=video, overlaps_other=_overlaps(record, result.segments))
            for record in result.segments]


def store_results(folder: Path) -> list[tuple[str, PipelineResult]]:
    """저장소의 완료 작업을 (영상 파일 이름, 결과)로. 결과만 읽고 원본 영상은 열지 않는다."""
    if not (folder / "pipeline.sqlite3").is_file():
        raise ValueError(f"파이프라인 저장소가 없습니다: {folder}")
    store = PipelineStore(folder)
    try:
        return [(Path(job["source_path"]).name, store.result(job["id"])) for job in store.completed_jobs()]
    finally:
        store.close()


def file_result(path: Path) -> tuple[str, PipelineResult]:
    try:
        return path.stem, PipelineResult.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise ValueError(f"파이프라인 결과 파일을 읽을 수 없습니다({path}): {exc}") from exc


def read_labels(path: Path) -> dict[tuple[str, ...], tuple[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return {tuple(row.get(key, "") for key in LABEL_KEY): (row.get("label", ""), row.get("note", ""))
                for row in csv.DictReader(source) if row.get("label") or row.get("note")}


def write_signals(rows: Iterable[dict[str, str]], out: Path, *, force: bool = False) -> tuple[int, int]:
    """CSV를 쓰고 (행 수, 옮기지 못한 라벨 수)를 돌려준다. 임시 파일에 다 쓴 뒤 바꿔서 중간에 깨지지 않게 하고,
    라벨이 있던 파일을 덮어쓸 때는 원래 파일을 <이름>.bak으로 남긴다."""
    labels: dict[tuple[str, ...], tuple[str, str]] = {}
    if out.exists():
        if not force:
            raise ValueError(f"{out} 파일이 이미 있습니다. 라벨을 지우지 않도록 덮어쓰지 않았습니다. "
                             "--force를 주면 같은 구간의 라벨을 옮겨 담고 덮어씁니다.")
        labels = read_labels(out)
    rows = list(rows)
    carried = 0
    for row in rows:
        key = tuple(row[name] for name in LABEL_KEY)
        if key in labels:
            row["label"], row["note"] = labels[key]
            carried += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    temporary = out.with_name(out.name + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=SIGNAL_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    if labels:
        os.replace(out, backup_path(out))
    os.replace(temporary, out)
    return len(rows), len(labels) - carried


def backup_path(out: Path) -> Path:
    return out.with_name(out.name + ".bak")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="파이프라인 결과의 구간별 신호를 라벨링용 CSV로 내보냅니다.")
    parser.add_argument("--store", type=Path, help="파이프라인 저장소 폴더 (기본: LUMI_DATA_DIR/gated_pipeline)")
    parser.add_argument("--result", type=Path, action="append", default=[],
                        help="get_pipeline_result(json)로 저장한 결과 파일. 여러 번 줄 수 있고, 주면 저장소는 읽지 않습니다.")
    parser.add_argument("--out", type=Path, help="출력 CSV (기본: LUMI_DATA_DIR/calibration/signals.csv)")
    parser.add_argument("--config", type=Path, help="pipeline.yaml 경로 (기본: LUMI_PIPELINE_CONFIG 또는 기본 설정)")
    parser.add_argument("--force", action="store_true", help="이미 있는 CSV를 덮어씁니다(같은 구간의 라벨은 옮겨 담음).")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config or os.getenv("LUMI_PIPELINE_CONFIG") or None)
        # 기본 경로가 필요할 때만 .env를 읽는다(LUMI_DATA_DIR).
        data_dir = Settings.from_env().data_dir if (args.out is None or (args.store is None and not args.result)) \
            else None
        results = ([file_result(path) for path in args.result] if args.result
                   else store_results(args.store or data_dir / "gated_pipeline"))
        rows = [row for video, result in results for row in result_rows(result, config, video=video)]
        out = args.out or data_dir / "calibration" / "signals.csv"
        written, dropped = write_signals(rows, out, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    print(f"영상 {len(results)}개, 구간 {written}개를 {out}에 썼습니다. label 열에 {'/'.join(LABELS)} 중 하나를 채우세요.")
    print("학습에 쓰지 않은 영상만 라벨링하세요(PLAN 부록 A 주의점 2).")
    if dropped:
        print(f"주의: 기존 라벨 {dropped}개는 같은 구간이 없어 옮기지 못했습니다. 원래 파일: {backup_path(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
