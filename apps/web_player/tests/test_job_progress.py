"""V2.5 M6: the job API reports the LUMI run and the scene explanation as two tracks (spec 04 §2.2, W04).

The tracks move at their own speed. A job is playable once the LUMI run finished, whatever the explanation does,
and a failed explanation or an MCP server that is off never touches the LUMI track, playback or skipping.
"""
import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from apps.web_player.backend import b2_runtime, pipeline_adapter
from apps.web_player.backend.job_progress import job_phases
from apps.web_player.backend.main import create_app
from test_pipeline_adapter import (  # noqa: F401  (environment is a fixture)
    LUMI10, LUMI11, SEGMENTS, FakeMcp, connect, environment, job, measurement_record, settled, upload, wait,
)
from test_skip_scene import TYPES_ONLY, skip_scene

LUMI_STAGE = "감광 30% 후보 재검사 중"


def stored(**values):
    return {"id": "j", "kind": "analysis", "model_id": LUMI11, "analysis_mode": "verify", "status": "running",
            "progress": 70, "stage": f"루미 1.1 · {LUMI_STAGE}", **values}


# --- the reported tracks --------------------------------------------------------------------------------

def test_both_tracks_are_reported_side_by_side():
    phases = job_phases(stored(pipeline_status="running", pipeline_stage="evidence", pipeline_progress=40))
    assert phases == {
        "playable": False,
        "lumi": {"mode": "verify", "state": "running", "percent": 70, "stage": f"루미 1.1 · {LUMI_STAGE}"},
        "explanation": {"state": "running", "percent": 40, "stage": "evidence", "error": None}}


def test_a_finished_lumi_run_is_playable_while_the_explanation_runs():
    phases = job_phases(stored(status="completed", progress=100, result={"kind": "video"},
                               pipeline_status="running", pipeline_stage="agent", pipeline_progress=92))
    assert phases["playable"] is True
    assert phases["lumi"]["state"] == "completed" and phases["lumi"]["percent"] == 100
    assert phases["explanation"]["state"] == "running"


@pytest.mark.parametrize(("values", "state", "error"), [
    ({"pipeline_status": "failed", "pipeline_error": "장면 설명 서버에 연결하지 못했어요."}, "failed",
     "장면 설명 서버에 연결하지 못했어요."),
    ({"pipeline_status": "cancelled", "pipeline_error": None}, "cancelled", None),
    ({}, "off", None),                                    # pipeline not connected, or a record from before M3
    ({"pipeline_status": "unknown"}, "failed", None),
])
def test_no_explanation_leaves_the_lumi_track_alone(values, state, error):
    record = stored(status="completed", progress=100, result={"kind": "detection"}, **values)
    phases = job_phases(record)
    assert phases["explanation"] == {"state": state, "percent": None, "stage": None, "error": error}
    assert phases["playable"] is True and phases["lumi"] == job_phases(stored(
        status="completed", progress=100, result={"kind": "detection"}))["lumi"]


def test_a_queued_job_waits_for_its_explanation_only_when_one_will_start():
    queued = stored(status="queued", progress=0, stage="대기 중")
    assert job_phases(queued, explanation_expected=True)["explanation"]["state"] == "waiting"
    assert job_phases(queued)["explanation"]["state"] == "off"
    assert job_phases(queued)["lumi"] == {"mode": "verify", "state": "queued", "percent": 0, "stage": "대기 중"}


def test_detect_jobs_have_no_correction_track_and_odd_values_are_not_shown():
    detect = job_phases(stored(analysis_mode="detect", progress=30))
    assert detect["lumi"]["mode"] == "detect"
    for value in (None, True, 4.5, "70"):
        assert job_phases(stored(progress=value))["lumi"]["percent"] is None
    assert job_phases(stored(progress=140))["lumi"]["percent"] == 100
    odd = job_phases(stored(pipeline_status="running", pipeline_stage="subtitles", pipeline_progress=-5))
    assert odd["explanation"] == {"state": "running", "percent": 0, "stage": None, "error": None}
    assert job_phases(stored(status="failed"))["lumi"]["percent"] is None


@pytest.mark.parametrize("record", [
    {"kind": "subtitles", "model_id": None, "status": "running"},
    {"kind": "analysis", "model_id": "lumi-spectral-roi-1-2", "status": "running"},  # experimental (V05)
    {"kind": "analysis", "model_id": "f00d", "status": "completed", "result": {"kind": "video"}},
])
def test_subtitles_and_experimental_models_have_no_tracks(record):
    assert job_phases(record) is None


# --- W04 with the web app -------------------------------------------------------------------------------

def lumi_with_progress(environment, release, *, verified=True):
    """A LUMI run that reports progress, then waits for the test before it finishes."""
    async def infer(source, destination, model_id, *, analysis_mode, hazard_types, on_progress, cache=None):
        on_progress(10, "원본 검사 중")
        (destination.parent / pipeline_adapter.MEASUREMENTS_FILE).write_text(
            json.dumps(measurement_record(model_id)), encoding="utf-8")
        on_progress(50, LUMI_STAGE)
        while not release.is_set():
            await asyncio.sleep(0.01)
        if not verified:
            return {"kind": "detection", "danger_segments": SEGMENTS, "verified_strengths": []}
        destination.write_bytes(b"processed")
        return {"kind": "video", "filename": destination.name, "danger_segments": SEGMENTS,
                "verified_strengths": [{"reduction_percent": 30, "filename": destination.name}],
                "processed_danger_segments": []}

    environment.setattr(b2_runtime, "infer", infer)


def start(client, model_id=LUMI11, mode="verify"):
    video = upload(client)
    response = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"], "model_id": model_id,
                                              "analysis_mode": mode})
    assert response.status_code == 202
    created = response.json()
    assert created["phases"]["lumi"]["state"] == "queued"  # the creating response already carries the tracks
    return created["id"]


def test_w04_explanation_finishing_first_does_not_make_the_job_playable(environment, tmp_path):
    release = threading.Event()
    connect(environment, FakeMcp(("completed",)))
    lumi_with_progress(environment, release)
    with TestClient(create_app(tmp_path)) as client:
        job_id = start(client)
        current = wait(client, job_id, lambda item: item.get("pipeline_status") == "completed")
        assert current["phases"] == {
            "playable": False,
            "lumi": {"mode": "verify", "state": "running", "percent": 50, "stage": f"루미 1.1 · {LUMI_STAGE}"},
            "explanation": {"state": "completed", "percent": 100, "stage": None, "error": None}}
        release.set()
        done = wait(client, job_id, settled)
    assert done["phases"]["playable"] is True and done["phases"]["lumi"]["percent"] == 100
    assert done["correction"]["status"] == "completed"


def test_w04_a_corrected_video_plays_while_the_explanation_still_runs(environment, tmp_path):
    release = threading.Event()
    release.set()
    fake = FakeMcp(("running",))
    connect(environment, fake)
    lumi_with_progress(environment, release)
    with TestClient(create_app(tmp_path)) as client:
        job_id = start(client)
        current = wait(client, job_id, lambda item: item["status"] == "completed"
                       and item["phases"]["explanation"]["state"] == "running")
        assert current["phases"]["playable"] is True
        assert current["phases"]["explanation"]["percent"] == 50
        assert client.get(current["result"]["url"]).status_code == 200  # the corrected video is served
        assert skip_scene(client, job_id) == {**TYPES_ONLY, "status": "preparing"}
        fake.statuses = ["completed"]
        done = wait(client, job_id, settled)
        assert done["phases"]["explanation"]["state"] == "completed"
        assert skip_scene(client, job_id)["status"] == "ready"


@pytest.mark.parametrize("failure", ["pipeline", "mcp_off", "mcp_lost"])
def test_explanation_failure_or_mcp_off_never_touches_correction_playback_or_skipping(environment, tmp_path,
                                                                                    failure):
    release = threading.Event()
    fake = FakeMcp(("running", "failed") if failure == "pipeline" else ("running",),
                   error_message="장면 설명(VLM) 단계에서 오류가 발생했습니다.")
    fake.down = failure == "mcp_off"
    connect(environment, fake)
    lumi_with_progress(environment, release)
    with TestClient(create_app(tmp_path)) as client:
        job_id = start(client)
        if failure == "mcp_lost":  # the server goes away while the explanation runs
            wait(client, job_id, lambda item: item["phases"]["explanation"]["state"] == "running")
            fake.down = True
        running = wait(client, job_id, lambda item: item["phases"]["explanation"]["state"] == "failed")
        # The correction keeps reporting its own progress.
        assert running["phases"]["lumi"] == {"mode": "verify", "state": "running", "percent": 50,
                                             "stage": f"루미 1.1 · {LUMI_STAGE}"}
        release.set()
        done = wait(client, job_id, settled)
        assert done["status"] == "completed" and done["phases"]["playable"] is True
        assert client.get(done["result"]["url"]).status_code == 200
        assert done["correction"]["status"] == "completed"
        assert done["result"]["danger_segments"] == SEGMENTS
        assert skip_scene(client, job_id) == TYPES_ONLY  # skipping works; the caption shows the hazard types
    expected = {"pipeline": "장면 설명(VLM) 단계에서 오류가 발생했습니다.", "mcp_off": pipeline_adapter.UNREACHABLE,
                "mcp_lost": pipeline_adapter.UNREACHABLE}[failure]
    assert done["phases"]["explanation"] == {"state": "failed", "percent": None, "stage": None, "error": expected}


def test_detect_job_without_a_pipeline_reports_the_original_check_and_no_explanation(environment, tmp_path):
    release = threading.Event()
    release.set()
    lumi_with_progress(environment, release, verified=False)  # LUMI_PIPELINE_MCP_URL is not set
    with TestClient(create_app(tmp_path)) as client:
        job_id = start(client, LUMI10, "detect")
        done = wait(client, job_id, lambda item: item["status"] == "completed")
        cancelled = client.post(f"/api/jobs/{job_id}/cancel").json()  # nothing to cancel: the job is returned
    assert done["phases"]["lumi"]["mode"] == "detect" and done["phases"]["playable"] is True
    assert done["phases"]["explanation"]["state"] == "off"
    assert cancelled["phases"] == done["phases"]
    assert done["correction"]["status"] == "not_requested"


def test_job_list_of_subtitles_and_experimental_models_has_no_tracks(environment, tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        imported = client.post(f"/api/videos/{video['id']}/subtitles",
                               files={"file": ("a.srt", b"1\n00:00:00,100 --> 00:00:01,200\nHello")}).json()
        assert imported["phases"] is None
        assert [item["phases"] for item in client.get("/api/jobs").json()] == [None]
        assert job(client, imported["id"])["status"] == "completed"
