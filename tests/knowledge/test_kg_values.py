"""K-3(명세 13 §3.3 K01): 지식그래프의 파라미터·시청 조건 값 = 엔진 버전별 config.py 값.

- 커밋된 스냅샷의 값을 루미 엔진 환경(LUMI_B2_PYTHON, 비우면 lumi-engine-venv)에서 config.py를 실제로 불러 만든 PSEConfig()·ViewingConfig()
  값과 비교한다(1.0·1.1과 루트 vendor 사본). 엔진이 바뀌고 그래프가 그대로면 실패한다.
- 빌드는 config.py를 실행하지 않고 ast로 읽는다. 엔진을 고치면 값과 CHANGED_FROM이 따라 바뀌고,
  읽을 수 없는 기본값이나 vendor 사본과 다른 값은 빌드를 멈춘다.
- 파라미터와 가정은 정의된 줄(:CodeSymbol)을 가리킨다.
"""

import copy
import json
import shutil
import subprocess

import pytest

from core.explanation.hazard_subtitles.detector import engine_env_python
from knowledge.graph.build import KGBuildError, build_snapshot, load_mapping, load_snapshot, read_engine
from shared.config import PROJECT_ROOT

RUNTIME = r"""
import dataclasses, importlib.util, json, sys
out = {}
for index, (name, path) in enumerate(json.loads(sys.argv[1]).items()):
    spec = importlib.util.spec_from_file_location(f"kg_engine_config_{index}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    read = lambda cls: {f.name: getattr(cls(), f.name) for f in dataclasses.fields(cls)}
    out[name] = {"pse": read(module.PSEConfig), "viewing": read(module.ViewingConfig),
                 "profiles": {k: list(v) for k, v in module._PROFILE_DEFAULTS.items()},
                 "labels": {k: v for k, v in vars(module).items() if k.startswith("LABEL_") and isinstance(v, str)}}
print(json.dumps(out, ensure_ascii=False))
"""


def nodes(snapshot, label):
    return {n["id"]: n["props"] for n in snapshot["nodes"] if n["label"] == label}


def edges(snapshot, kind):
    return [e for e in snapshot["edges"] if e["type"] == kind]


@pytest.fixture(scope="module")
def runtime():
    python = engine_env_python()
    if not python.is_file():
        pytest.skip("루미 엔진 환경이 없습니다(LUMI_B2_PYTHON, lumi-engine-venv).")
    engines = load_mapping()["engines"]
    paths = {name: str(PROJECT_ROOT / info["config"]) for name, info in engines.items()}
    paths["vendor"] = str(PROJECT_ROOT / engines["lumi-1.0"]["same_config"])
    done = subprocess.run([str(python), "-B", "-I", "-X", "utf8", "-c", RUNTIME, json.dumps(paths)], cwd=PROJECT_ROOT,
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.engine
def test_k01_graph_values_equal_engine_config(runtime):
    snapshot = load_snapshot()   # 커밋된 스냅샷: 엔진만 바뀌면 여기서 실패한다
    parameters = nodes(snapshot, "Parameter")
    assumptions = nodes(snapshot, "Assumption")
    mapping = load_mapping()
    for engine in mapping["engines"]:
        live = runtime[engine]
        graph = {props["name"]: props["value"] for props in parameters.values() if props["engine"] == engine}
        assert graph == live["pse"], engine
        assert all(type(graph[name]) is type(value) for name, value in live["pse"].items()), engine
        # 시청 조건: 값이 없으면 프로필 기본값(ViewingConfig.resolve_geometry와 같은 규칙)
        peak = assumptions[f"assumption:{engine}:display_peak_luminance"]
        assert peak["l_max_cd_m2"] == live["viewing"]["l_max_cd_m2"]
        geometry = assumptions[f"assumption:{engine}:viewing_geometry"]
        defaults = dict(zip(["diagonal_inch", "viewing_distance_cm"], live["profiles"][live["viewing"]["profile"]]))
        assert geometry["profile"] == live["viewing"]["profile"]
        for field in ("diagonal_inch", "viewing_distance_cm"):
            expected = live["viewing"][field] if live["viewing"][field] is not None else defaults[field]
            assert geometry.get(field) == expected, (engine, field)
        # 유형 목록도 엔진 라벨과 같다('안전' 제외)
        labels = [label for const, label in live["labels"].items()
                  if const not in mapping["hazard_types"]["exclude"]]
        assert snapshot["report"]["engines"][engine]["hazard_types"] == labels
    # 루트 검출기가 쓰는 vendor 사본은 1.0과 값이 같다.
    for key in ("pse", "viewing", "profiles", "labels"):
        assert runtime["vendor"][key] == runtime["lumi-1.0"][key], key


def test_expression_defaults_keep_the_expression():
    parameters = nodes(load_snapshot(), "Parameter")
    for engine in ("lumi-1.0", "lumi-1.1"):
        props = parameters[f"parameter:{engine}:bright_michelson_min"]
        assert props["expression"] == "1.0 / 17.0" and props["value"] == 1.0 / 17.0
        assert "expression" not in parameters[f"parameter:{engine}:flash_area_min"]


def test_code_symbols_point_at_the_definitions():
    snapshot = load_snapshot()
    symbols = nodes(snapshot, "CodeSymbol")
    engines = nodes(snapshot, "EngineVersion")
    for props in symbols.values():
        line = (PROJECT_ROOT / props["file"]).read_text(encoding="utf-8").splitlines()[props["line"] - 1].strip()
        name = props["symbol"].rsplit(".", 1)[-1]
        assert line.startswith(f"{name}:"), (props["symbol"], line)
        assert props["commit"] == engines[f"engine:{props['engine']}"]["commit"]
    defined = {}
    for edge in edges(snapshot, "DEFINED_IN"):
        defined.setdefault(edge["source"], []).append(edge["target"])
    for node_id, props in nodes(snapshot, "Parameter").items():
        assert defined[node_id] == [f"code:{props['engine']}:PSEConfig.{props['name']}"]
    for node_id, props in nodes(snapshot, "Assumption").items():
        expected = {f"ViewingConfig.{field}" for field in props["viewing_fields"]}
        assert {symbols[s]["symbol"] for s in defined[node_id]} >= expected


def test_assumptions_are_per_engine():
    snapshot = load_snapshot()
    for edge in edges(snapshot, "ASSUMES"):
        assert edge["source"].split(":")[1] == edge["target"].split(":")[1], edge
    geometry = nodes(snapshot, "Assumption")["assumption:lumi-1.0:viewing_geometry"]
    assert geometry["from_profile"] == ["diagonal_inch", "viewing_distance_cm"]
    assert any(p.startswith("tv:") and "viewing_distance_cm=없음" in p for p in geometry["profiles"])


def test_changed_from_lists_the_version_difference():
    snapshot = load_snapshot()
    (edge,) = edges(snapshot, "CHANGED_FROM")
    assert (edge["source"], edge["target"]) == ("engine:lumi-1.1", "engine:lumi-1.0")
    engines = load_mapping()["engines"]
    old, new = (read_engine(PROJECT_ROOT / engines[name]["config"]) for name in ("lumi-1.0", "lumi-1.1"))
    added = [line.split(" = ")[0] for line in edge["props"]["pse_added"]]
    assert added == [name for name in new["pse_fields"] if name not in old["pse_fields"]]
    assert added and all(name.startswith("dynamic_pattern_") for name in added)
    assert edge["props"]["types_added"] == ["동적 공간 패턴"] and edge["props"]["types_removed"] == []
    assert edge["props"]["pse_changed"] == edge["props"]["pse_removed"] == edge["props"]["viewing_changed"] == []
    assert snapshot["report"]["engine_changes"]["lumi-1.1"]["diff"] == edge["props"]["diff"]


def _engine_copy(tmp_path, edit, folder="core/engine/runner/lumi11/vdcoreps", engine="lumi-1.1", key="config"):
    target = tmp_path / "engine"
    shutil.copytree(PROJECT_ROOT / folder, target, ignore=shutil.ignore_patterns("__pycache__"))
    config = target / "config.py"
    config.write_text(edit(config.read_text(encoding="utf-8")), encoding="utf-8")
    mapping = copy.deepcopy(load_mapping())
    mapping["engines"][engine][key] = str(config)   # 절대 경로는 저장소 경로를 대신한다
    return mapping


def test_values_follow_engine_edits(tmp_path):
    mapping = _engine_copy(tmp_path, lambda text: text.replace("flash_area_min: float = 0.25",
                                                               "flash_area_min: float = 0.30"))
    built = build_snapshot(mapping=mapping)
    assert nodes(built, "Parameter")["parameter:lumi-1.1:flash_area_min"]["value"] == 0.30
    assert nodes(built, "Parameter")["parameter:lumi-1.0:flash_area_min"]["value"] == 0.25
    (edge,) = edges(built, "CHANGED_FROM")
    assert edge["props"]["pse_changed"] == ["flash_area_min: 0.25 → 0.3"]
    assert built["nodes"] != load_snapshot()["nodes"]   # 스냅샷을 다시 만들지 않으면 K-2 스냅샷 검사가 실패한다


def test_unreadable_default_stops_the_build(tmp_path):
    mapping = _engine_copy(tmp_path, lambda text: text.replace("flash_area_min: float = 0.25",
                                                               "flash_area_min: float = max(0.2, 0.25)"))
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=mapping)
    assert any("PSEConfig.flash_area_min 기본값을 읽지 못했습니다(max(0.2, 0.25))" in p for p in info.value.problems)


def test_vendor_copy_must_have_the_same_values(tmp_path):
    mapping = _engine_copy(tmp_path, lambda text: text.replace("scene_area_min: float = 0.80",
                                                               "scene_area_min: float = 0.75"),
                           folder="vendor/lumi/vdcorefs", engine="lumi-1.0", key="same_config")
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=mapping)
    assert any("PSEConfig 값이 다릅니다: scene_area_min" in p for p in info.value.problems), info.value.problems
