"""V2.5 M4: after a skip, the caption is the explanation pipeline's saved subtitle (spec 04 §2.1, C05, W03).

Nothing describes frames any more. The MCP server's record comes first; only when the server is off or silent
does the copy saved in the same job's result stand in. When the pipeline is unfinished, failed, or neither
record nor copy is usable, skipping keeps working and the caption shows the hazard types (plus
"설명을 준비하고 있어요" while it runs).
"""
import asyncio
from contextlib import contextmanager
from pathlib import Path
import socket
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED, INVALID_PARAMS, ErrorData

from apps.web_player.backend import b2_runtime, pipeline_adapter, skip_captions
from apps.web_player.backend.main import create_app
from test_pipeline_adapter import (  # noqa: F401  (environment is a fixture)
    LUMI10, LUMI11, PIPELINE_JOB, PIPELINE_JOBS, REASON, SCENE, SEGMENTS, FakeMcp, analyse, connect, environment,
    lumi_run, measurement_record, pipeline_record, segment_id, settled, upload, wait,
)

SKIP = {"view": "original", "start": SEGMENTS[0]["start"], "end": SEGMENTS[0]["end"]}
TYPES_ONLY = {"status": "unavailable", "scene": "", "reason": "", "low_info": False}
LOW_INFO_LINE = "화면 전체가 섬광으로 덮여 내용을 확인하기 어려운 구간이에요. 직전에는 무대, 직후에는 객석이 보여요."
DESCRIBING_TOOLS = {"select_keyframes", "measure_pattern", "get_gradcam", "analyze_scene", "get_adjacent_scenes",
                    "reinforce_uncertain_segment"}


def skip_scene(client, job_id, body=SKIP):
    response = client.post(f"/api/jobs/{job_id}/skip-scene", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def evidence_calls(fake):
    return [arguments for name, arguments in fake.calls if name == "get_segment_evidence"]


@contextmanager
def analysed(environment, tmp_path, fake, *, segments=SEGMENTS, until=settled):
    """Run one LUMI 1.1 analysis whose pipeline is the fake MCP server; yield the app and the finished job."""
    connect(environment, fake)
    lumi_run(environment, measurement_record(segments=segments), segments=segments)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        yield client, wait(client, job_id, until)


# --- C05 / W03: the saved scene_line + reason_line ------------------------------------------------------

def test_c05_w03_skip_returns_the_saved_scene_and_reason(environment, tmp_path):
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        assert skip_scene(client, done["id"]) == {"status": "ready", "scene": SCENE, "reason": REASON,
                                                  "low_info": False}
        assert skip_scene(client, done["id"], {**SKIP, "view": "compare"})["status"] == "ready"
        # Backlog 19: the corrected video offers the original's range and gets the same saved caption.
        assert skip_scene(client, done["id"], {**SKIP, "view": "result"}) == skip_scene(client, done["id"])
    # Read back from this job's own pipeline job; no description tool and no frame is ever asked for.
    assert evidence_calls(fake) == [{"job_id": PIPELINE_JOB, "segment_id": segment_id()}] * 4
    assert not DESCRIBING_TOOLS & set(fake.names())


def test_pipeline_finishing_before_the_analysis_is_attached_when_the_analysis_ends(environment, tmp_path):
    fake = FakeMcp(("completed",))
    connect(environment, fake)
    holder = {}

    async def correction_still_running():
        for _ in range(500):
            [running] = holder["store"].all("jobs")
            if running["pipeline_status"] == "completed":
                assert running["status"] == "running"
                return
            await asyncio.sleep(0.01)
        raise AssertionError("pipeline did not finish first")

    lumi_run(environment, before_finish=correction_still_running)
    with TestClient(create_app(tmp_path)) as client:
        holder["store"] = client.app.state.store
        _, job_id = analyse(client)
        done = wait(client, job_id, settled)
        assert skip_scene(client, done["id"])["scene"] == SCENE
    assert done["result"]["danger_segments"][0]["segment_id"] == segment_id()
    assert done["result"]["pipeline_job_id"] == PIPELINE_JOB


# --- the pipeline is not there: skipping works, the caption shows the hazard types ------------------------

def test_w03_unfinished_pipeline_says_preparing_without_waiting(environment, tmp_path):
    fake = FakeMcp(("running",))
    running = lambda item: item["status"] == "completed" and item.get("pipeline_status") == "running"  # noqa: E731
    with analysed(environment, tmp_path, fake, until=running) as (client, done):
        assert "segment_id" not in done["result"]["danger_segments"][0]
        started = time.monotonic()
        assert skip_scene(client, done["id"]) == {**TYPES_ONLY, "status": "preparing"}
        assert time.monotonic() - started < 2
    assert evidence_calls(fake) == []


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_failed_pipeline_shows_hazard_types_only(environment, tmp_path, state):
    fake = FakeMcp((state,), error_message="장면 설명(VLM) 단계에서 오류가 발생했습니다.")
    with analysed(environment, tmp_path, fake) as (client, done):
        assert done["pipeline_status"] == state and done["result"]["danger_segments"] == SEGMENTS
        assert skip_scene(client, done["id"]) == TYPES_ONLY
    assert evidence_calls(fake) == []


# --- MCP server off or silent: the copy saved in this job's result -----------------------------------------

READY = {"status": "ready", "scene": SCENE, "reason": REASON, "low_info": False}


def test_mcp_answer_comes_first_because_the_agent_may_have_rewritten_it(environment, tmp_path):
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        assert done["result"]["danger_segments"][0]["scene"] == SCENE           # the copy taken at completion
        rewritten = "보강 에이전트가 다시 쓴 장면이에요."
        fake.records[PIPELINE_JOB] = [pipeline_record(scene=rewritten)]
        assert skip_scene(client, done["id"]) == {**READY, "scene": rewritten}


def test_mcp_server_off_shows_the_saved_copy_of_this_job(environment, tmp_path):
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.down = True
        assert skip_scene(client, done["id"]) == READY
    assert evidence_calls(fake) == [{"job_id": PIPELINE_JOB, "segment_id": segment_id()}]   # MCP was tried first


def test_silent_mcp_server_shows_the_saved_copy_without_holding_the_skip(environment, tmp_path):
    environment.setattr(pipeline_adapter, "SKIP_LOOKUP_SECONDS", 0.3)
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.silent = True
        started = time.monotonic()
        assert skip_scene(client, done["id"]) == READY
        assert time.monotonic() - started < 2


def test_a_low_info_copy_is_shown_as_saved(environment, tmp_path):
    record = pipeline_record(scene=LOW_INFO_LINE, low_info=True, vlm_text="무대 위에서 춤추는 가수")
    fake = FakeMcp(records={PIPELINE_JOB: [record]})
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.down = True
        caption = skip_scene(client, done["id"])
    assert caption == {"status": "ready", "scene": LOW_INFO_LINE, "reason": REASON, "low_info": True}


def test_mcp_server_off_without_a_copy_shows_hazard_types_only(environment, tmp_path):
    fake = FakeMcp(records={PIPELINE_JOB: [pipeline_record(subtitle=False)]})   # the pipeline made no subtitle
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.down = True
        assert skip_scene(client, done["id"]) == TYPES_ONLY


def test_an_answering_mcp_server_is_not_overruled_by_the_copy(environment, tmp_path):
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.records[PIPELINE_JOB] = []                                            # "no such segment" (tool error)
        assert skip_scene(client, done["id"]) == TYPES_ONLY
        fake.records[PIPELINE_JOB] = [pipeline_record(engine="lumi-1.0")]          # another engine's record
        assert skip_scene(client, done["id"]) == TYPES_ONLY
        fake.records[PIPELINE_JOB] = [pipeline_record(subtitle=False)]             # no subtitle now
        assert skip_scene(client, done["id"]) == TYPES_ONLY


def test_copy_follows_the_same_job_engine_type_and_time_checks(environment, tmp_path):
    fake = FakeMcp()
    with analysed(environment, tmp_path, fake) as (client, done):
        fake.down = True
        store = client.app.state.store
        result = done["result"]
        cases = [
            {**result, "pipeline_job_id": PIPELINE_JOBS["lumi-1.0"]},             # another pipeline job
            {**result, "pipeline_engine": "lumi-1.0"},                             # another engine's copy
            {key: value for key, value in result.items() if key != "pipeline_engine"},
            # a type this engine never checks (e.g. a 1.0 copy of 동적 공간 패턴) is never shown
            {**result, "danger_segments": [{**result["danger_segments"][0], "risk": "기타 위험"}]},
        ]
        for case in cases:
            store.patch("jobs", done["id"], preserve_order=True, result=case)
            assert skip_scene(client, done["id"]) == TYPES_ONLY, case
        # The copy sits on the segment whose span matched the pipeline record; another span is another range.
        store.patch("jobs", done["id"], preserve_order=True, result=result)
        moved = {**SKIP, "end": SKIP["end"] + 0.5}
        assert client.post(f"/api/jobs/{done['id']}/skip-scene", json=moved).status_code == 404
        assert skip_scene(client, done["id"]) == READY


def test_lumi10_copy_of_a_type_it_does_not_check_is_refused():
    segment = skip_captions.DangerSegment(start=0.2, end=0.3, risk="동적 공간 패턴", scene=SCENE, reason=REASON,
                                          segment_id=segment_id())
    result = {"pipeline_job_id": PIPELINE_JOBS["lumi-1.0"], "pipeline_engine": "lumi-1.0"}
    assert pipeline_adapter.saved_copy(segment, result, LUMI10) is None
    assert pipeline_adapter.saved_copy(segment, {**result, "pipeline_engine": "lumi-1.1"}, LUMI11) is not None


def test_partly_reachable_range_uses_live_records_first_and_copies_for_the_rest(environment, tmp_path):
    segments = [{"start": 1.0, "end": 2.0, "risk": "휘도 플래시"}, {"start": 1.5, "end": 2.5, "risk": "적색 플래시"}]
    red = "강한 붉은빛 변화가 빠르게 반복돼 건너뛰었어요."
    records = [pipeline_record(1000, 2000, scene="처음 저장된 장면이에요."),
               pipeline_record(1500, 2500, "적색 플래시", index=2, scene="붉은 조명 아래의 무대예요.", reason=red)]
    fake = FakeMcp(records={PIPELINE_JOB: records})
    whole = {"view": "original", "start": 1.0, "end": 2.5}
    with analysed(environment, tmp_path, fake, segments=segments) as (client, done):
        fake.records[PIPELINE_JOB][0] = pipeline_record(1000, 2000, scene="에이전트가 다시 쓴 장면이에요.")
        fake.lost = {segment_id(2)}
        caption = skip_scene(client, done["id"], whole)
    assert caption == {"status": "ready", "scene": "에이전트가 다시 쓴 장면이에요. / 붉은 조명 아래의 무대예요.",
                       "reason": f"{REASON} {red}", "low_info": False}


@pytest.mark.parametrize("error, expected", [
    (httpx.ConnectError("refused"), True),
    (ExceptionGroup("task group", [ExceptionGroup("inner", [httpx.ConnectError("refused")])]), True),
    (httpx.ReadTimeout("slow"), True),
    (ConnectionRefusedError(), True),
    (pipeline_adapter.NoResponse(pipeline_adapter.NO_RESPONSE), True),
    (McpError(ErrorData(code=CONNECTION_CLOSED, message="Connection closed")), True),
    (pipeline_adapter.PipelineError("이 작업에서 해당 구간을 찾을 수 없습니다."), False),   # the server answered
    (McpError(ErrorData(code=INVALID_PARAMS, message="bad arguments")), False),
    (ValueError("broken reply"), False),
])
def test_only_an_unreachable_or_silent_server_counts_as_off(error, expected):
    assert pipeline_adapter.unreachable(error) is expected


def test_mcp_server_off_with_the_real_client(environment, tmp_path):
    with socket.socket() as sock:  # nothing listens here
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    connect(environment, None, f"http://127.0.0.1:{port}/mcp")
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        segment = {**SEGMENTS[0], "scene": SCENE, "reason": REASON, "low_info": False, "segment_id": segment_id()}
        result = {"kind": "detection", "danger_segments": [segment], "pipeline_job_id": PIPELINE_JOB,
                  "pipeline_engine": "lumi-1.1"}
        job = {"id": "finished", "video_id": video["id"], "kind": "analysis", "model_id": LUMI11,
               "status": "completed", "pipeline_status": "completed", "pipeline_job_id": PIPELINE_JOB,
               "result": result}
        client.app.state.store.put("jobs", job)
        started = time.monotonic()
        assert skip_scene(client, "finished") == READY
        assert time.monotonic() - started < pipeline_adapter.SKIP_LOOKUP_SECONDS + 2
        no_copy = {**segment, "scene": "", "reason": ""}
        client.app.state.store.put("jobs", {**job, "id": "no-copy", "result": {**result, "danger_segments": [no_copy]}})
        assert skip_scene(client, "no-copy") == TYPES_ONLY


def test_unconnected_pipeline_and_older_results_show_hazard_types_only(environment, tmp_path):
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, lambda item: item["status"] == "completed")
        assert "pipeline_status" not in done and skip_scene(client, job_id) == TYPES_ONLY


# --- low_info: never invent a scene -----------------------------------------------------------------------

def test_low_info_segment_shows_the_pipeline_low_info_line_not_the_vlm_text(environment, tmp_path):
    record = pipeline_record(scene=LOW_INFO_LINE, low_info=True, vlm_text="무대 위에서 춤추는 가수")
    fake = FakeMcp(records={PIPELINE_JOB: [record]})
    with analysed(environment, tmp_path, fake) as (client, done):
        caption = skip_scene(client, done["id"])
    assert caption == {"status": "ready", "scene": LOW_INFO_LINE, "reason": REASON, "low_info": True}
    assert done["result"]["danger_segments"][0] | {} == {**SEGMENTS[0], "scene": LOW_INFO_LINE, "reason": REASON,
                                                         "low_info": True, "segment_id": segment_id()}
    assert "춤추는" not in str(caption) + str(done["result"])


def test_segment_without_a_saved_subtitle_is_not_described_from_its_evidence(environment, tmp_path):
    record = pipeline_record(subtitle=False, low_info=True, vlm_text="무대 위에서 춤추는 가수")
    fake = FakeMcp(records={PIPELINE_JOB: [record]})
    with analysed(environment, tmp_path, fake) as (client, done):
        assert skip_scene(client, done["id"]) == TYPES_ONLY
    assert done["result"]["danger_segments"] == [{**SEGMENTS[0], "scene": "", "reason": "", "low_info": False,
                                                  "segment_id": segment_id()}]


def test_overlapping_segments_prefer_a_scene_with_enough_information(environment, tmp_path):
    segments = [{"start": 1.0, "end": 2.0, "risk": "휘도 플래시"}, {"start": 1.5, "end": 2.5, "risk": "적색 플래시"}]
    red = "강한 붉은빛 변화가 빠르게 반복돼 건너뛰었어요."
    records = [pipeline_record(1000, 2000, scene=LOW_INFO_LINE, low_info=True),
               pipeline_record(1500, 2500, "적색 플래시", index=2, reason=red)]
    fake = FakeMcp(records={PIPELINE_JOB: records})
    with analysed(environment, tmp_path, fake, segments=segments) as (client, done):
        caption =skip_scene(client, done["id"], {"view": "original", "start": 1.0, "end": 2.5})
        assert caption == {"status": "ready", "scene": SCENE, "reason": f"{REASON} {red}", "low_info": False}
        fake.records[PIPELINE_JOB][1] = pipeline_record(1500, 2500, "적색 플래시", index=2, subtitle=False)
        # One segment of the range has no saved subtitle: no partial explanation, the hazard types stay.
        assert skip_scene(client, done["id"], {"view": "original", "start": 1.0, "end": 2.5}) == TYPES_ONLY


# --- 1.0 and 1.1 never mix ------------------------------------------------------------------------------

def test_lumi10_and_lumi11_jobs_on_one_video_use_only_their_own_pipeline_job(environment, tmp_path):
    # Both pipeline jobs number their segments from s001; only the pipeline job tells them apart.
    records = {PIPELINE_JOBS["lumi-1.0"]: [pipeline_record(engine="lumi-1.0", scene="1.0이 설명한 장면이에요.")],
               PIPELINE_JOB: [pipeline_record(scene="1.1이 설명한 장면이에요.")]}
    fake = FakeMcp(("completed",), records=records)
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        video, first = analyse(client, LUMI10)
        _, second = analyse(client, LUMI11, video)
        jobs = {model: wait(client, job_id, settled) for model, job_id in ((LUMI10, first), (LUMI11, second))}
        assert skip_scene(client, first)["scene"] == "1.0이 설명한 장면이에요."
        assert skip_scene(client, second)["scene"] == "1.1이 설명한 장면이에요."
        assert evidence_calls(fake) == [{"job_id": PIPELINE_JOBS["lumi-1.0"], "segment_id": segment_id()},
                                        {"job_id": PIPELINE_JOB, "segment_id": segment_id()}]
        # A record of the other engine under this job, or ids saved from another pipeline job, are refused.
        fake.records[PIPELINE_JOB] = [pipeline_record(engine="lumi-1.0")]
        assert skip_scene(client, second) == TYPES_ONLY
        store = client.app.state.store
        store.patch("jobs", first, preserve_order=True,
                    result={**jobs[LUMI10]["result"], "pipeline_job_id": PIPELINE_JOB})
        calls = len(evidence_calls(fake))
        assert skip_scene(client, first) == TYPES_ONLY and len(evidence_calls(fake)) == calls
    assert {model: item["result"]["pipeline_job_id"] for model, item in jobs.items()} == {
        LUMI10: PIPELINE_JOBS["lumi-1.0"], LUMI11: PIPELINE_JOB}


def test_attach_uses_the_engines_own_hazard_types_and_exact_spans():
    result = {"kind": "detection", "danger_segments": [
        {"start": 0.033, "end": 0.1, "risk": "휘도 플래시"},
        {"start": 0.2, "end": 0.3, "risk": "동적 공간 패턴"},
        {"start": 0.4, "end": 0.5, "risk": "적색 플래시"},
    ]}
    records = {"segments": [
        pipeline_record(engine="lumi-1.0"),
        # 1.0 does not check 동적 공간 패턴 (B2_HAZARD_TYPES): such a record is never attached to a 1.0 job.
        pipeline_record(200, 300, "동적 공간 패턴", index=2, engine="lumi-1.0"),
        pipeline_record(400, 499, "적색 플래시", index=3, engine="lumi-1.0"),  # another span
    ]}
    attached = pipeline_adapter.attach_pipeline(result, records, LUMI10, PIPELINE_JOBS["lumi-1.0"])
    assert [segment.get("segment_id") for segment in attached["danger_segments"]] == [segment_id(), None, None]
    assert attached["danger_segments"][1:] == result["danger_segments"][1:]


@pytest.mark.parametrize("subtitle", [
    {"scene_line": SCENE, "reason_line": "가" * 61, "low_info": False},  # longer than the web contract
    {"scene_line": "", "reason_line": REASON, "low_info": False},
    {"scene_line": SCENE, "reason_line": REASON, "low_info": "false"},
])
def test_subtitles_outside_the_web_contract_are_not_shown(subtitle):
    assert pipeline_adapter.saved_subtitle({"subtitle": subtitle}) is None


# --- the removed local description paths ------------------------------------------------------------------

def test_no_local_scene_model_or_prepass_is_left(monkeypatch, tmp_path):
    assert not hasattr(skip_captions, "LocalSceneModel") and not hasattr(skip_captions, "annotate_segments")
    model = tmp_path / "model.gguf"
    model.write_bytes(b"x")
    for name in ("LUMI_SCENE_SERVER", "LUMI_SCENE_MODEL", "LUMI_SCENE_PROJECTOR"):
        monkeypatch.setenv(name, str(model))  # a full old local-model setup changes nothing now
    monkeypatch.delenv("LUMI_SCENE_PREPASS", raising=False)
    seen = {}

    async def spawn(*arguments, env, **options):
        seen.update(env)
        raise RuntimeError("stopped before running LUMI")

    monkeypatch.setattr(b2_runtime.asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(RuntimeError, match="stopped"):
        asyncio.run(b2_runtime.run_prediction("python", tmp_path / "in.mp4", tmp_path / "out.mp4", LUMI11))
    assert "LUMI_SCENE_PREPASS" not in seen


def test_lumi_engine_results_carry_no_pipeline_fields(monkeypatch, tmp_path):
    async def run_runner(*arguments, **options):  # the lumi_engine runner subprocess (spec 12 §2.1 P1)
        return {"kind": "detection", "danger_segments": [{"start": 1, "end": 2, "risk": "휘도 플래시"}]}

    monkeypatch.setattr(b2_runtime, "local_python", lambda: "python")
    monkeypatch.setattr(b2_runtime.engine_run, "run_runner", run_runner)
    result = asyncio.run(b2_runtime.infer(tmp_path / "in.mp4", tmp_path / "out.mp4", LUMI11))
    assert result["danger_segments"] == [{"start": 1.0, "end": 2.0, "risk": "휘도 플래시", "scene": ""}]


def test_the_web_runs_lumi_through_the_shared_engine_module():
    """Spec 12 §2.1 P1: the web backend uses the shared engine package (release: core/engine), and its ids match the web contract."""
    from core import engine as lumi_engine
    from apps.web_player.backend import contracts, engine_link
    from shared.paths import ENGINE_DIR

    # 릴리스: engine_link는 옛 DEFAULT_FOLDER 대신 저장소의 core.engine을 그대로 불러온다(이름 충돌이 없어졌다).
    assert engine_link.lumi_engine is lumi_engine
    assert Path(lumi_engine.__file__).resolve().parent == ENGINE_DIR.resolve()
    assert Path(contracts.__file__).resolve().parents[1] == Path(__file__).resolve().parents[1]  # web's own server
    assert b2_runtime.engine_run is lumi_engine.run
    models = lumi_engine.MODELS
    assert set(models) == set(contracts.B2_VERSIONS)
    for model_id, model in models.items():
        assert model.runner_version == contracts.B2_VERSIONS[model_id] == contracts.RUNNER_VERSIONS[model_id]
        assert model.engine == contracts.B2_ENGINE_NAMES[model_id]
        assert model.hazard_types == tuple(contracts.B2_HAZARD_TYPES[model_id])
        assert model.name == contracts.B2_MODELS[model_id]["name"]
    assert [model.model_id for model in lumi_engine.list_models()] == list(contracts.PIPELINE_MODELS)
    assert lumi_engine.HAZARD_TYPES == contracts.HAZARD_TYPES
