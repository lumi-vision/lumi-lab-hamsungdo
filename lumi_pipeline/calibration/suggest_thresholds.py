"""라벨된 신호 CSV를 읽어 임계값 검토용 표를 출력한다. pipeline.yaml 값은 자동으로 바꾸지 않는다.

출력하는 표:
1. 신뢰도 구간별 정확도(reliability): CNN 점수를 같은 폭의 구간으로 나눠 평균 점수와 실제 정확도(맞음/(맞음+틀림))를
   비교하고, 전체 차이(ECE)를 낸다. 애매함·미입력은 정확도에서 빼고 개수만 센다.
2. 오류가 몰리는 점수 구간: 틀림이 있는 구간을 틀림 수 순으로, 전체 오류율보다 높은 구간을 표시한다.
3. 다른 유형과 겹침 여부별 정확도(부록 A 주의점 1: 겹치면 정적 패턴 확률이 낮게 나올 수 있다).
4. 후보 임계값별 불확실 비율: 트리거마다 후보 값을 넣었을 때 표시되는 구간 비율(전체 구간 대비)과,
   틀림 중 몇 개를 잡고 맞음 중 몇 개를 괜히 표시하는지. 계산은 gate.py와 같은 정의를 쓴다.
   OOD 후보는 "맞음" CNN 구간의 엔트로피로 기준 분포를 만들므로 같은 데이터로 평가하면 낙관적으로 나온다.

--ood-reference로 OOD 기준 분포 파일(맞음으로 라벨된 CNN 구간의 정규화 엔트로피)을 쓸 수 있다.
서버는 LUMI_OOD_REFERENCE 환경변수로 이 파일을 읽고, uncertainty_gate.enabled에 OOD가 있을 때만 쓴다.

사용 예:
    python -m lumi_pipeline.calibration.suggest_thresholds data/calibration/signals.csv
    python -m lumi_pipeline.calibration.suggest_thresholds signals.csv --json report.json --ood-reference ood.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import fmean
from typing import Any

import numpy as np

from ..config import PipelineConfig, load_config
from ..gate import FLOAT_TOLERANCE
from .export_signals import LABELS, SIGNAL_COLUMNS

CORRECT, WRONG, AMBIGUOUS = LABELS
UNLABELED = "미입력"
DEFAULT_BINS = 10
# 후보 값 기본 탐색 범위(현재 설정값 기준). 판정 임계값이 아니라 검토용 후보를 만드는 간격이다.
MARGIN_FACTORS = (0.5, 1.0, 1.5, 2.0)
SATURATION_STEPS = (-0.1, -0.05, 0.0, 0.05)
CROSSING_STEPS = (-1, 0, 1, 2)
PERCENTILES = (80.0, 90.0, 95.0, 99.0)
ROUND = 4


@dataclass(frozen=True)
class SignalRow:
    line: int
    hazard_type: str
    source: str
    score: float | None
    score_distance: float | None
    crossings: int | None
    ood_entropy: float | None
    overlaps_other: bool
    saturated_ratio: float | None
    vlm_low_info: bool
    gate_uncertain: bool
    label: str


def _float(row: dict[str, str], name: str, line: int) -> float | None:
    text = (row.get(name) or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{line}행 {name} 값이 숫자가 아닙니다: {text}") from exc
    if not math.isfinite(value):
        raise ValueError(f"{line}행 {name} 값이 유한한 숫자가 아닙니다: {text}")
    return value


def _flag(row: dict[str, str], name: str, line: int) -> bool:
    text = (row.get(name) or "").strip()
    if text not in {"0", "1", ""}:
        raise ValueError(f"{line}행 {name} 값은 0 또는 1이어야 합니다: {text}")
    return text == "1"


def read_signals(path: Path) -> list[SignalRow]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = [name for name in SIGNAL_COLUMNS if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"신호 CSV에 열이 없습니다: {', '.join(missing)}. export_signals로 만든 파일을 쓰세요.")
        rows = []
        for line, row in enumerate(reader, start=2):
            label = (row.get("label") or "").strip()
            if label and label not in LABELS:
                raise ValueError(f"{line}행 label은 {'/'.join(LABELS)} 중 하나이거나 비워 두어야 합니다: {label}")
            crossings = _float(row, "threshold_crossings", line)
            rows.append(SignalRow(
                line=line, hazard_type=row["hazard_type"], source=row["source"],
                score=_float(row, "score", line), score_distance=_float(row, "score_distance", line),
                crossings=None if crossings is None else int(crossings),
                ood_entropy=_float(row, "ood_entropy", line), overlaps_other=_flag(row, "overlaps_other", line),
                saturated_ratio=_float(row, "saturated_ratio", line), vlm_low_info=_flag(row, "vlm_low_info", line),
                gate_uncertain=_flag(row, "gate_uncertain", line), label=label or UNLABELED,
            ))
    return rows


# --- 집계 -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ScoreBin:
    low: float
    high: float
    total: int
    correct: int
    wrong: int
    ambiguous: int
    mean_score: float | None
    accuracy: float | None       # 맞음 / (맞음 + 틀림)
    gap: float | None            # |정확도 - 평균 점수|


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, ROUND) if denominator else None


def _bin(low: float, high: float, members: Sequence[SignalRow]) -> ScoreBin:
    correct = sum(row.label == CORRECT for row in members)
    wrong = sum(row.label == WRONG for row in members)
    labeled = [row.score for row in members if row.label in (CORRECT, WRONG)]
    mean_score = round(fmean(labeled), ROUND) if labeled else None
    accuracy = _ratio(correct, correct + wrong)
    gap = round(abs(accuracy - mean_score), ROUND) if accuracy is not None and mean_score is not None else None
    return ScoreBin(round(low, ROUND), round(high, ROUND), len(members), correct, wrong,
                    sum(row.label == AMBIGUOUS for row in members), mean_score, accuracy, gap)


def scored(rows: Sequence[SignalRow]) -> list[SignalRow]:
    return [row for row in rows if row.score is not None]


def reliability(rows: Sequence[SignalRow], bins: int) -> tuple[list[ScoreBin], float | None]:
    """점수 [0, 1]을 bins개 같은 폭 구간으로 나눈다(마지막 구간은 1.0 포함). ECE는 라벨된 구간 수로 가중 평균."""
    if bins < 1:
        raise ValueError("구간 수는 1 이상이어야 합니다.")
    members: list[list[SignalRow]] = [[] for _ in range(bins)]
    for row in scored(rows):
        members[min(int(row.score * bins), bins - 1)].append(row)
    table = [_bin(index / bins, (index + 1) / bins, group) for index, group in enumerate(members)]
    labeled = sum(item.correct + item.wrong for item in table)
    ece = (round(sum((item.correct + item.wrong) / labeled * item.gap for item in table if item.gap is not None), ROUND)
           if labeled else None)
    return table, ece


def error_bins(table: Sequence[ScoreBin]) -> list[dict[str, Any]]:
    """틀림이 있는 점수 구간을 틀림 수 순으로. 오류율이 전체 오류율보다 높으면 concentrated=True."""
    wrong = sum(item.wrong for item in table)
    labeled = sum(item.correct + item.wrong for item in table)
    if not wrong:
        return []
    overall = wrong / labeled
    rows = [{"low": item.low, "high": item.high, "wrong": item.wrong, "share": _ratio(item.wrong, wrong),
             "error_rate": _ratio(item.wrong, item.correct + item.wrong),
             "concentrated": item.wrong / (item.correct + item.wrong) > overall + FLOAT_TOLERANCE}
            for item in table if item.wrong]
    return sorted(rows, key=lambda row: (-row["wrong"], row["low"]))


def overlap_split(rows: Sequence[SignalRow]) -> list[dict[str, Any]]:
    result = []
    for overlaps in (True, False):
        group = [row for row in scored(rows) if row.overlaps_other == overlaps]
        correct = sum(row.label == CORRECT for row in group)
        wrong = sum(row.label == WRONG for row in group)
        result.append({"overlaps_other": overlaps, "total": len(group),
                       "mean_score": round(fmean(row.score for row in group), ROUND) if group else None,
                       "correct": correct, "wrong": wrong, "accuracy": _ratio(correct, correct + wrong)})
    return result


@dataclass(frozen=True)
class Candidate:
    value: float
    current: bool
    flagged: int
    total: int
    uncertain_ratio: float | None
    wrong_caught: int
    wrong_total: int
    correct_flagged: int
    correct_total: int


def candidate_table(rows: Sequence[SignalRow], values: Sequence[float], current: float,
                    flagged: Callable[[SignalRow, float], bool]) -> list[Candidate]:
    wrong_total = sum(row.label == WRONG for row in rows)
    correct_total = sum(row.label == CORRECT for row in rows)
    table = []
    for value in sorted(set(values)):
        marked = [row for row in rows if flagged(row, value)]
        table.append(Candidate(
            value=value, current=math.isclose(value, current, abs_tol=FLOAT_TOLERANCE), flagged=len(marked),
            total=len(rows), uncertain_ratio=_ratio(len(marked), len(rows)),
            wrong_caught=sum(row.label == WRONG for row in marked), wrong_total=wrong_total,
            correct_flagged=sum(row.label == CORRECT for row in marked), correct_total=correct_total,
        ))
    return table


def ood_reference_values(rows: Sequence[SignalRow]) -> list[float]:
    """기준 분포: 맞음으로 라벨된 CNN 구간의 정규화 엔트로피."""
    return [row.ood_entropy for row in rows if row.label == CORRECT and row.ood_entropy is not None]


def current_values(config: PipelineConfig) -> dict[str, float]:
    """설정에 있는 트리거의 현재 값. CNN 트리거는 CNN 확장 프로필을 읽었을 때만 있다."""
    gate = config.uncertainty_gate
    values = {"VLM_LOW_INFO": gate.VLM_LOW_INFO.luma_saturated_ratio}
    if gate.SCORE_MARGIN is not None:
        values["SCORE_MARGIN"] = gate.SCORE_MARGIN.margin
    if gate.TEMPORAL_FLIP is not None:
        values["TEMPORAL_FLIP"] = float(gate.TEMPORAL_FLIP.min_crossings)
    if gate.OOD is not None:
        values["OOD"] = float(gate.OOD.percentile)
    return values


def default_candidates(config: PipelineConfig) -> dict[str, list[float]]:
    current = current_values(config)
    candidates = {"VLM_LOW_INFO": [round(current["VLM_LOW_INFO"] + step, ROUND) for step in SATURATION_STEPS
                                   if 0 < current["VLM_LOW_INFO"] + step <= 1]}
    if "SCORE_MARGIN" in current:
        candidates["SCORE_MARGIN"] = [round(current["SCORE_MARGIN"] * factor, ROUND) for factor in MARGIN_FACTORS]
    if "TEMPORAL_FLIP" in current:
        crossings = int(current["TEMPORAL_FLIP"])
        candidates["TEMPORAL_FLIP"] = [float(crossings + step) for step in CROSSING_STEPS if crossings + step >= 1]
    if "OOD" in current:
        candidates["OOD"] = sorted({*PERCENTILES, current["OOD"]})
    return candidates


TRIGGER_SETTINGS = {
    "SCORE_MARGIN": ("margin", "|점수 - 임계값| <= 후보"),
    "TEMPORAL_FLIP": ("min_crossings", "확률이 임계값을 넘나든 횟수 >= 후보"),
    "VLM_LOW_INFO": ("luma_saturated_ratio", "VLM 정보 부족이거나 포화 비율 >= 후보"),
    "OOD": ("percentile", "엔트로피 >= 기준 분포(맞음 CNN 구간)의 후보 분위수"),
}


def build_report(rows: Sequence[SignalRow], config: PipelineConfig, *, bins: int = DEFAULT_BINS,
                 candidates: dict[str, Sequence[float]] | None = None) -> dict[str, Any]:
    gate = config.uncertainty_gate
    current = current_values(config)
    unconfigured = sorted(set(candidates or {}) - set(current))
    if unconfigured:
        raise ValueError(f"설정에 없는 트리거의 후보를 받았습니다: {unconfigured}. "
                         "CNN 트리거는 CNN 확장 프로필(pipeline.cnn.yaml)을 함께 읽어야 합니다(--profile).")
    values = {**default_candidates(config), **(candidates or {})}
    table, ece = reliability(rows, bins)
    reference = ood_reference_values(rows)
    rules: dict[str, Callable[[SignalRow, float], bool]] = {
        "SCORE_MARGIN": lambda row, value: row.score_distance is not None
        and row.score_distance <= value + FLOAT_TOLERANCE,
        "TEMPORAL_FLIP": lambda row, value: row.crossings is not None and row.crossings >= value,
        "VLM_LOW_INFO": lambda row, value: row.vlm_low_info or (
            row.saturated_ratio is not None and row.saturated_ratio >= value - FLOAT_TOLERANCE),
    }
    rules = {trigger: rule for trigger, rule in rules.items() if trigger in current}
    if reference and "OOD" in current:
        cutoffs = {value: float(np.percentile(reference, value)) for value in values["OOD"]}
        rules["OOD"] = lambda row, value: row.ood_entropy is not None and row.ood_entropy >= cutoffs[value] - FLOAT_TOLERANCE
    candidate_tables = {
        trigger: {"setting": TRIGGER_SETTINGS[trigger][0], "rule": TRIGGER_SETTINGS[trigger][1],
                  "enabled": trigger in gate.enabled,
                  "rows": [asdict(item) for item in candidate_table(rows, values[trigger], current[trigger], rule)]}
        for trigger, rule in rules.items()
    }
    labels = {name: sum(row.label == name for row in rows) for name in (*LABELS, UNLABELED)}
    return {
        "rows": len(rows), "labels": labels, "config_hash": config.config_hash,
        "threshold": config.cnn.threshold if config.cnn is not None else None,
        "current_uncertain_ratio": _ratio(sum(row.gate_uncertain for row in rows), len(rows)),
        "reliability": {"bins": [asdict(item) for item in table], "ece": ece,
                        "labeled": sum(item.correct + item.wrong for item in table)},
        "error_bins": error_bins(table),
        "overlap": overlap_split(rows),
        "candidates": candidate_tables,
        "ood_configured": "OOD" in current,
        "ood_reference_count": len(reference),
    }


# --- 출력 -----------------------------------------------------------------------------------------------

def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, float):
        return f"{value:.{ROUND}f}".rstrip("0").rstrip(".") if value != int(value) else f"{value:.1f}"
    return str(value)


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(_cell(value) for value in row) + " |" for row in rows]
    return lines


def _percent(numerator: int, denominator: int) -> str:
    return f"{numerator}/{denominator}" + (f" ({numerator / denominator:.0%})" if denominator else "")


def render_report(report: dict[str, Any]) -> str:
    labels = report["labels"]
    lines = [
        "# 임계값 검토표",
        "",
        f"- 구간 {report['rows']}개 · 맞음 {labels[CORRECT]} · 틀림 {labels[WRONG]} · 애매함 {labels[AMBIGUOUS]} "
        f"· 미입력 {labels[UNLABELED]}",
        f"- 현재 설정({report['config_hash']}) 불확실 비율: {_cell(report['current_uncertain_ratio'])} · "
        f"CNN 임계값 {_cell(report['threshold'])}",
        "- 학습에 쓰지 않은 영상으로 라벨링한 결과인지 확인하세요(PLAN 부록 A 주의점 2).",
        "",
        "## 1. 신뢰도 구간별 정확도 (CNN 점수)",
        "",
    ]
    reliability_rows = [(f"{item['low']:.2f}~{item['high']:.2f}", item["total"], item["correct"], item["wrong"],
                         item["ambiguous"], item["mean_score"], item["accuracy"], item["gap"])
                        for item in report["reliability"]["bins"] if item["total"]]
    if reliability_rows:
        lines += _table(("점수 구간", "구간 수", "맞음", "틀림", "애매함", "평균 점수", "정확도", "차이"), reliability_rows)
        lines += ["", f"ECE(라벨된 {report['reliability']['labeled']}개 기준): {_cell(report['reliability']['ece'])}"]
    else:
        lines.append("점수가 있는 구간이 없습니다.")
    lines += ["", "## 2. 오류가 몰리는 점수 구간", ""]
    if report["error_bins"]:
        lines += _table(("점수 구간", "틀림", "전체 틀림 중", "구간 오류율", "평균보다 높음"),
                        [(f"{row['low']:.2f}~{row['high']:.2f}", row["wrong"], row["share"], row["error_rate"],
                          row["concentrated"]) for row in report["error_bins"]])
    else:
        lines.append("틀림으로 라벨된 점수 구간이 없습니다.")
    lines += ["", "## 3. 다른 유형과 겹침 여부별 정확도 (부록 A 주의점 1)", ""]
    lines += _table(("다른 유형과 겹침", "구간 수", "평균 점수", "맞음", "틀림", "정확도"),
                    [(row["overlaps_other"], row["total"], row["mean_score"], row["correct"], row["wrong"],
                      row["accuracy"]) for row in report["overlap"]])
    lines += ["", "## 4. 후보 임계값별 불확실 비율", ""]
    for trigger, table in report["candidates"].items():
        state = "켜짐" if table["enabled"] else "꺼짐"
        lines += [f"### {trigger}.{table['setting']} ({state}) — {table['rule']}", ""]
        lines += _table(("후보", "현재", "표시된 구간", "불확실 비율", "틀림 포착", "맞음도 표시"),
                        [(row["value"], row["current"], row["flagged"], row["uncertain_ratio"],
                          _percent(row["wrong_caught"], row["wrong_total"]),
                          _percent(row["correct_flagged"], row["correct_total"])) for row in table["rows"]])
        lines.append("")
    if not report["ood_configured"]:
        lines += ["CNN 트리거(SCORE_MARGIN·TEMPORAL_FLIP·OOD)는 이 설정에 없습니다. "
                  "검토하려면 --profile lumi_pipeline/config/pipeline.cnn.yaml을 함께 주세요.", ""]
    elif "OOD" not in report["candidates"]:
        lines += ["### OOD", "", "맞음으로 라벨된 CNN 구간이 없어 기준 분포를 만들 수 없습니다.", ""]
    else:
        lines += [f"OOD 기준 분포는 맞음 CNN 구간 {report['ood_reference_count']}개로 만들었습니다. "
                  "같은 데이터로 평가했으므로 실제보다 좋게 나옵니다.", ""]
    lines.append("pipeline.yaml 값은 자동으로 바꾸지 않습니다. 표를 검토한 뒤 직접 수정하세요.")
    return "\n".join(lines) + "\n"


def write_ood_reference(rows: Sequence[SignalRow], out: Path, *, source: str = "") -> int:
    values = ood_reference_values(rows)
    if not values:
        raise ValueError("맞음으로 라벨된 CNN 구간(ood_entropy가 있는 행)이 없어 OOD 기준 분포를 만들 수 없습니다.")
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"kind": "lumi-ood-reference", "version": 1, "measure": "normalized_entropy(model_extra.class_means)",
               "selection": f"label={CORRECT}, source=cnn", "source_csv": source, "count": len(values),
               "values": sorted(values)}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(values)


def _values(text: str) -> list[float]:
    try:
        return [float(item) for item in text.split(",") if item.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"쉼표로 구분한 숫자 목록이어야 합니다: {text}") from exc


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="라벨된 신호 CSV로 임계값 검토표를 출력합니다(설정은 바꾸지 않음).")
    parser.add_argument("csv", type=Path, help="export_signals로 만들고 label을 채운 CSV")
    parser.add_argument("--config", type=Path, help="pipeline.yaml 경로 (기본: LUMI_PIPELINE_CONFIG 또는 기본 설정)")
    parser.add_argument("--profile", type=Path, action="append", default=[],
                        help="기본 설정 위에 덮어쓸 프로필 (CNN 트리거 검토: lumi_pipeline/config/pipeline.cnn.yaml)")
    parser.add_argument("--bins", type=int, default=DEFAULT_BINS, help="신뢰도 표의 점수 구간 수")
    parser.add_argument("--margins", type=_values, help="SCORE_MARGIN.margin 후보 (예: 0.05,0.1,0.2)")
    parser.add_argument("--crossings", type=_values, help="TEMPORAL_FLIP.min_crossings 후보")
    parser.add_argument("--saturation", type=_values, help="VLM_LOW_INFO.luma_saturated_ratio 후보")
    parser.add_argument("--percentiles", type=_values, help="OOD.percentile 후보")
    parser.add_argument("--json", type=Path, help="같은 내용을 JSON으로도 저장")
    parser.add_argument("--ood-reference", type=Path, help="OOD 기준 분포 파일을 저장 (LUMI_OOD_REFERENCE로 사용)")
    args = parser.parse_args(argv)
    overrides = {name: values for name, values in (
        ("SCORE_MARGIN", args.margins), ("TEMPORAL_FLIP", args.crossings),
        ("VLM_LOW_INFO", args.saturation), ("OOD", args.percentiles)) if values}
    try:
        config = load_config(args.config or os.getenv("LUMI_PIPELINE_CONFIG") or None, profiles=args.profile)
        rows = read_signals(args.csv)
        report = build_report(rows, config, bins=args.bins, candidates=overrides)
        print(render_report(report), end="")
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.ood_reference:
            count = write_ood_reference(rows, args.ood_reference, source=args.csv.name)
            print(f"OOD 기준 분포 {count}개 값을 {args.ood_reference}에 썼습니다. "
                  "서버에서 쓰려면 LUMI_OOD_REFERENCE에 이 경로를 넣고 enabled에 OOD를 추가하세요.")
    except (ValueError, OSError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
