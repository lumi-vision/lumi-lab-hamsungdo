"""지식그래프 조회 결과(kg_trace)를 답변에 쓰는 문장으로(K-4).

문장은 그래프 값으로만 만든다. 판정을 바꾸지 않고, 기준값·비교 방향·출처 성격·근거 역할을 그대로 옮긴다.
- 근거 역할(role): support → "근거", reference → "참고", contrast → "대조(표준과 다른 점)".
  규칙 단위 참고(예: O03의 FLA-2, O07의 W05-2)는 "규칙 배경 참고(기준값의 근거 아님)"이다.
- 출처 성격(provenance): standard_as_is → "표준 값 그대로", standard_interpreted → "표준을 LUMI가 해석·적용",
  lumi_design → "LUMI가 정한 값".
- 비교 방향(op): > 초과, >= 이상, < 미만, <= 이하. within은 시간 창의 길이다.
- 값은 그 구간을 분석한 엔진 버전의 값이다. 버전을 모르면 그 유형을 검사하는 버전들의 값을 쓰고, 같으면 한 번만 쓴다.
"""

from __future__ import annotations

import operator
import re

from .graph import KnowledgeGraph

ROLE_WORDS = {"support": "근거", "reference": "참고", "contrast": "대조(표준과 다른 점)"}
RULE_REFERENCE_WORD = "규칙 배경 참고(기준값의 근거 아님)"
PROVENANCE_WORDS = {"standard_as_is": "표준 값 그대로", "standard_interpreted": "표준을 LUMI가 해석·적용",
                    "lumi_design": "LUMI가 정한 값"}
OP_WORDS = {">": "초과", ">=": "이상", "<": "미만", "<=": "이하"}
OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
# 값 뒤에 붙여 읽는 단위. 그 밖의 단위(마이컬슨 대비, IoU 등)는 파라미터 이름이 설명하므로 숫자만 쓴다.
SUFFIX_UNITS = ("cd/m²", "ms", "s", "cpd", "Hz", "°/s")
COUNT_UNITS = {"명암 쌍": "쌍", "교대 전이 수": "회", "직전 1초 교대 전이 수": "회"}
PERCENT_UNIT = "화면 비율"   # 0~1 비율을 %로 읽는다
MEASURED_NOTE = "측정 비교는 설명용이며 판정은 엔진 결과 그대로입니다."
# 정적 패턴 측정 요약(PatternMeasurement)의 값 → 엔진 측정 열. 요약은 구간 중앙값이다(lumi_pipeline/tools/measure.py).
SUMMARY_METRICS = {"pattern_area": ("area_pct", 0.01), "pattern_pairs": ("pairs", 1), "pattern_cpd": ("cpd", 1)}


def number(value, digits: int = 4) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int) or float(value).is_integer() and digits < 4:
        return str(int(value))
    return f"{round(value, digits):g}"


def amount(value, unit: str | None, measured: bool = False) -> str:
    """값을 단위와 함께 읽는 말로(0.4 화면 비율 → 40%, 6 명암 쌍 → 6쌍, 20 cd/m² → 20 cd/m²).

    measured: 측정값이면 소수 자릿수를 줄인다(비율은 소수 첫째 자리, 그 밖은 둘째 자리). 기준값은 그대로 쓴다.
    """
    if unit == PERCENT_UNIT:
        return f"{number(round(value * 100, 4), 1 if measured else 4)}%"
    text = number(value, 2 if measured else 4)
    if unit in COUNT_UNITS:
        return f"{text}{COUNT_UNITS[unit]}"
    if unit in SUFFIX_UNITS:
        return f"{text} {unit}"
    return text


def value_text(parameter: dict) -> str:
    if parameter["value"] is None:
        return "값 없음"
    expression = parameter.get("expression")
    if expression:   # 엔진 코드의 식 그대로(1.0 / 17.0 → 1/17)
        shown = re.sub(r"(\d+)\.0\b", r"\1", expression).replace(" ", "")
        return f"{shown}(약 {amount(parameter['value'], parameter['unit'])})"
    return amount(parameter["value"], parameter["unit"])


def condition_text(parameter: dict) -> str:
    """파라미터 하나의 조건: 이름 값 비교 방향(예: 무늬 면적 40% 초과)."""
    words = f"{parameter['label']} {value_text(parameter)}"
    return f"{words} {OP_WORDS[parameter['op']]}" if parameter.get("op") in OP_WORDS else words


def claims_text(claims: list[dict]) -> str:
    groups: dict[str, list[str]] = {}
    for claim in claims:
        groups.setdefault(ROLE_WORDS.get(claim["role"], "연결"), []).append(claim["id"])
    return ", ".join(f"{role} {'·'.join(ids)}" for role, ids in groups.items())


def criterion_line(criterion: dict) -> str:
    """기준 하나: 설명: 조건들 (출처 성격) · 근거 역할 카드."""
    parameters = criterion["parameters"]
    if parameters:
        joiner = " 또는 " if criterion.get("combine") == "any" else ", "
        kinds = list(dict.fromkeys(p["provenance"] for p in parameters))
        if len(kinds) == 1:
            body = joiner.join(condition_text(p) for p in parameters) + f" ({PROVENANCE_WORDS[kinds[0]]})"
        else:
            body = joiner.join(f"{condition_text(p)} ({PROVENANCE_WORDS[p['provenance']]})" for p in parameters)
        line = f"{criterion['text']}: {body}"
    else:
        line = f"{criterion['text']} ({PROVENANCE_WORDS.get(criterion.get('provenance'), '출처 성격 미정')})"
    claims = claims_text(criterion["claims"])
    return f"{line} · {claims}" if claims else line


def rule_lines(rule: dict) -> list[str]:
    lines = [criterion_line(criterion) for criterion in rule["criteria"]]
    if rule["rule_references"]:
        lines.append(f"{RULE_REFERENCE_WORD} · " + "·".join(c["id"] for c in rule["rule_references"]))
    return lines


def _engines_label(labels: list[str]) -> str:
    prefix = "루미 "
    if len(labels) > 1 and all(label.startswith(prefix) for label in labels):
        return prefix + "·".join(label[len(prefix):] for label in labels)
    return "·".join(labels)


def _checking(kg: KnowledgeGraph, hazard_type: str, engine: str | None) -> list[dict]:
    """값을 쓸 엔진 버전: 분석한 버전이 그 유형을 검사하면 그 버전만, 아니면 그 유형을 검사하는 버전 모두."""
    engines = [item for item in kg.engines() if hazard_type in item["hazard_types"]]
    chosen = [item for item in engines if item["name"] == engine]
    return chosen or engines


def criteria_blocks(kg: KnowledgeGraph, hazard_type: str, engine: str | None = None,
                    rule_id: str | None = None) -> list[dict]:
    """유형(또는 그 규칙 하나)의 구현 기준 문장. [{engines, label, lines}] — 버전별 값이 같으면 한 덩어리.

    engine: 그 구간을 분석한 엔진 버전. 없거나(CNN 구간·유형 설명) 그 유형을 검사하지 않으면 검사하는 버전 모두.
    rule_id: 그 규칙의 기준만(교집합처럼 다른 규칙을 묶는 유형에서 규칙마다 따로 쓸 때).
    """
    blocks: list[dict] = []
    for item in _checking(kg, hazard_type, engine):
        trace = kg.kg_trace(hazard_type, item["name"])
        lines = [line for rule in trace["rules"] if rule_id in (None, rule["id"]) for line in rule_lines(rule)]
        same = next((block for block in blocks if block["lines"] == lines), None)
        if same is not None:
            same["engines"].append(item["name"])
            same["labels"].append(item["label"])
        else:
            blocks.append({"engines": [item["name"]], "labels": [item["label"]], "lines": lines})
    for block in blocks:
        block["label"] = _engines_label(block.pop("labels"))
        if len(block["engines"]) > 1:
            block["label"] += " 공통"
    return blocks


def criteria_text(kg: KnowledgeGraph, hazard_type: str, engine: str | None = None,
                  rule_id: str | None = None) -> list[str]:
    """criteria_blocks를 줄 목록으로: "[루미 1.1 값]" 머리줄과 "- 기준" 줄."""
    lines: list[str] = []
    for block in criteria_blocks(kg, hazard_type, engine, rule_id):
        lines.append(f"[{block['label']} 값]")
        lines.extend(f"- {line}" for line in block["lines"])
    return lines


def card_roles(kg: KnowledgeGraph, hazard_type: str, engine: str | None = None) -> dict[str, list[str]]:
    """근거 카드 → 이 유형의 기준과 이어진 방식(예: ITU-4 → ["무늬가 차지하는 면적 근거", …])."""
    roles: dict[str, list[str]] = {}
    for item in _checking(kg, hazard_type, engine):
        for rule in kg.kg_trace(hazard_type, item["name"])["rules"]:
            for criterion in rule["criteria"]:
                for claim in criterion["claims"]:
                    text = f"{rule['id']} {criterion['text']} {ROLE_WORDS.get(claim['role'], '연결')}"
                    roles.setdefault(claim["id"], [])
                    if text not in roles[claim["id"]]:
                        roles[claim["id"]].append(text)
            for claim in rule["rule_references"]:
                text = f"{rule['id']} {RULE_REFERENCE_WORD}"
                roles.setdefault(claim["id"], [])
                if text not in roles[claim["id"]]:
                    roles[claim["id"]].append(text)
    return roles


def _metric_name(trace: dict, metric: str) -> str:
    return trace["metrics"].get(metric, metric).split("(", 1)[0].strip()


def _compared(trace: dict):
    """측정 열로 비교할 수 있는 (파라미터, 측정 열). 같은 쌍은 한 번만."""
    seen = set()
    for rule in trace["rules"]:
        for criterion in rule["criteria"]:
            for parameter in criterion["parameters"]:
                if parameter.get("op") not in OPS or parameter["value"] is None:
                    continue
                for metric in parameter["metrics"]:
                    if (parameter["name"], metric) not in seen:
                        seen.add((parameter["name"], metric))
                        yield parameter, metric


def measured_lines(trace: dict, frames: dict) -> list[str]:
    """그 버전 엔진의 구간 프레임 측정(model_extra.frame_measurements)을 같은 버전 기준값과 비교한 문장.

    프레임마다 기준을 만족하는지 세고 측정 범위를 함께 적는다. 판정(여러 기준·시간 창의 조합)은 바꾸지 않는다.
    """
    lines = []
    for parameter, metric in _compared(trace):
        values = [v for v in frames.get(metric) or [] if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not values:
            continue
        met = sum(OPS[parameter["op"]](v, parameter["value"]) for v in values)
        unit = parameter["unit"]
        lines.append(f"측정 비교 · {_metric_name(trace, metric)}: 구간 {len(values)}프레임의 측정 범위 "
                     f"{amount(min(values), unit, True)}–{amount(max(values), unit, True)}, "
                     f"기준({condition_text(parameter)})을 만족한 프레임 {met}개.")
    return lines + [MEASURED_NOTE] if lines else []


def summary_lines(trace: dict, measurement) -> list[str]:
    """정적 패턴 측정 요약(구간 중앙값, 같은 엔진 버전)을 같은 버전 기준값과 비교한 문장."""
    lines = []
    for parameter, metric in _compared(trace):
        if metric not in SUMMARY_METRICS:
            continue
        field, scale = SUMMARY_METRICS[metric]
        value = getattr(measurement, field) * scale
        state = "만족" if OPS[parameter["op"]](value, parameter["value"]) else "만족하지 않음"
        lines.append(f"측정 비교 · {_metric_name(trace, metric)} 구간 중앙값 "
                     f"{amount(value, parameter['unit'], True)}: "
                     f"기준({condition_text(parameter)}) {state}.")
    return lines + [MEASURED_NOTE] if lines else []
