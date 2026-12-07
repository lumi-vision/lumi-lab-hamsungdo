"""V2.5 M5: the `correction` record of a LUMI analysis job (spec 02 §5).

The web backend fills it from its own LUMI result; nothing runs the engine again. A pipeline segment counts as
`verified` only when a dimming candidate passed the same engine version's re-check. Experimental models get none.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from server import b2_runtime
from server.contracts import Correction
from server.db import Store
from server.main import create_app
from server.pipeline_adapter import correction_record
from tests.test_pipeline_adapter import (  # noqa: F401  (environment is a fixture)
    LUMI10, LUMI11, PIPELINE_JOB, PIPELINE_JOBS, SEGMENTS, FakeMcp, connect, environment, job, measurement_record,
    pipeline_record, segment_id, settled, upload, wait,
)

ID1, ID2 = segment_id(1), segment_id(2)
FLASH = {"start": 1.0, "end": 2.0, "risk": "휘도 플래시", "segment_id": ID1}
PATTERN = {"start": 3.0, "end": 4.0, "risk": "정적 공간 패턴", "segment_id": ID2}
STRENGTHS = [{"reduction_percent": 30, "url": "/api/results/j/processed.mp4"},
             {"reduction_percent": 50, "corrections": ["pattern"], "url": "/api/results/j/strength-50.mp4"}]


def verified_result(processed=(), segments=(FLASH, PATTERN), strengths=STRENGTHS):
    return {"kind": "video", "url": "/api/results/j/processed.mp4", "danger_segments": list(segments),
            "verified_strengths": list(strengths), "processed_danger_segments": list(processed)}


# --- the record ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("job_status", ["running", "completed", "failed", "cancelled"])
def test_detect_mode_never_requests_a_correction(job_status):
    result = {"kind": "detection", "danger_segments": [FLASH], "verified_strengths": []}
    assert correction_record(LUMI11, "detect", job_status, result) == {
        "status": "not_requested", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
        "verified_strengths": [], "segments": []}


@pytest.mark.parametrize(("job_status", "expected"), [
    ("queued", "running"), ("running", "running"), ("failed", "failed"), ("cancelled", "cancelled")])
def test_unfinished_or_stopped_correction_claims_nothing(job_status, expected):
    record = correction_record(LUMI10, "verify", job_status, verified_result())
    assert record == {"status": expected, "engine": {"model_id": LUMI10, "name": "lumi-1.0"},
                      "verified_strengths": [], "segments": []}


def test_passed_candidates_and_cleared_segments_are_recorded():
    record = correction_record(LUMI11, "verify", "completed", verified_result())
    assert record["status"] == "completed"
    assert record["verified_strengths"] == [
        {"reduction_percent": 30, "filename": "processed.mp4", "corrections": []},
        {"reduction_percent": 50, "filename": "strength-50.mp4", "corrections": ["pattern"]}]
    assert record["segments"] == [{"segment_id": ID1, "status": "verified"}, {"segment_id": ID2, "status": "verified"}]


def test_a_segment_the_processed_video_still_shows_is_not_verified():
    processed = [{"start": 1.5, "end": 2.5, "risk": "휘도 플래시"},     # same type over the span: failed
                 {"start": 3.0, "end": 4.0, "risk": "적색 플래시"},     # another type: does not count
                 {"start": 4.0, "end": 5.0, "risk": "정적 공간 패턴"}]  # touches the end only: [start, end)
    record = correction_record(LUMI11, "verify", "completed", verified_result(processed))
    assert record["segments"] == [{"segment_id": ID1, "status": "failed"}, {"segment_id": ID2, "status": "verified"}]
    # A processed segment that cannot be read could hide a detection: nothing is verified then.
    unreadable = correction_record(LUMI11, "verify", "completed", verified_result([{"start": 1}]))
    assert [item["status"] for item in unreadable["segments"]] == ["failed", "failed"]


def test_no_passed_candidate_fails_every_segment():
    result = {"kind": "detection", "danger_segments": [FLASH, PATTERN], "verified_strengths": []}
    record = correction_record(LUMI11, "verify", "completed", result)
    assert (record["status"], record["verified_strengths"]) == ("no_verified_candidate", [])
    assert record["segments"] == [{"segment_id": ID1, "status": "failed"}, {"segment_id": ID2, "status": "failed"}]


def test_segments_without_a_pipeline_id_are_not_listed_and_experimental_models_get_none():
    plain = [{key: value for key, value in FLASH.items() if key != "segment_id"}, PATTERN, {"start": 9}]
    assert correction_record(LUMI11, "verify", "completed", verified_result(segments=plain))["segments"] == [
        {"segment_id": ID2, "status": "verified"}]
    assert correction_record("lumi-spectral-roi-1-2", "verify", "completed", verified_result()) is None
    assert correction_record("f00d", "verify", "running") is None


@pytest.mark.parametrize("record", [
    {"status": "completed", "engine": {"model_id": LUMI10, "name": "lumi-1.1"}},              # names another engine
    {"status": "completed", "engine": {"model_id": LUMI11, "name": "lumi-1.1"}},              # completed, no candidate
    {"status": "running", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
     "verified_strengths": [{"reduction_percent": 30, "filename": "processed.mp4"}]},        # candidate while running
    {"status": "not_requested", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
     "segments": [{"segment_id": ID1, "status": "failed"}]},                                 # segments, no re-check
    {"status": "no_verified_candidate", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
     "segments": [{"segment_id": ID1, "status": "verified"}]},                               # verified, no candidate
    {"status": "failed", "engine": {"model_id": "lumi-spectral-roi-1-2", "name": "lumi-1.1"}},  # experimental
    {"status": "completed", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
     "verified_strengths": [{"reduction_percent": 30, "filename": "../processed.mp4"}]},     # not a file name
    {"status": "completed", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
     "verified_strengths": [{"reduction_percent": 30, "filename": "p.mp4"}],
     "segments": [{"segment_id": ID1, "status": "rule_verified_only"}]},                     # V2.3 value, not used
])
def test_correction_contract_refuses_inconsistent_records(record):
    with pytest.raises(ValidationError):
        Correction.model_validate(record)


# --- the web job ----------------------------------------------------------------------------------------

def lumi_verify(environment, *, verified=True, before_finish=None, fail=False):
    """Stand in for the LUMI subprocess in verify mode (b2_runtime.infer's return shape)."""
    async def infer(source, destination, model_id, *, analysis_mode, hazard_types, on_progress):
        import json
        from server import pipeline_adapter
        (destination.parent / pipeline_adapter.MEASUREMENTS_FILE).write_text(
            json.dumps(measurement_record(model_id)), encoding="utf-8")
        if before_finish is not None:
            await before_finish()
        if fail:
            raise RuntimeError("루미 재검사에 실패했어요.")
        if not verified:
            return {"kind": "detection", "danger_segments": SEGMENTS, "verified_strengths": []}
        destination.write_bytes(b"processed")
        return {"kind": "video", "filename": destination.name, "danger_segments": SEGMENTS,
                "verified_strengths": [{"reduction_percent": 30, "filename": destination.name}],
                "processed_danger_segments": []}

    environment.setattr(b2_runtime, "infer", infer)


def verify(client, model_id=LUMI11):
    video = upload(client)
    response = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"], "model_id": model_id})
    assert response.status_code == 202
    return response.json()["id"]


@pytest.mark.parametrize("pipeline_first", [False, True])
def test_finished_correction_names_the_pipeline_segments(environment, tmp_path, pipeline_first):
    fake = FakeMcp(("completed",) if pipeline_first else ("queued", "running", "completed"))
    connect(environment, fake)
    holder = {}

    async def pipeline_done():
        for _ in range(500):
            [running] = holder["store"].all("jobs")
            if running["pipeline_status"] == "completed":
                assert running["correction"]["status"] == "running"  # the re-check is still going
                return
            await asyncio.sleep(0.01)
        raise AssertionError("pipeline did not finish first")

    lumi_verify(environment, before_finish=pipeline_done if pipeline_first else None)
    with TestClient(create_app(tmp_path)) as client:
        holder["store"] = client.app.state.store
        done = wait(client, verify(client), settled)
    assert done["correction"] == {
        "status": "completed", "engine": {"model_id": LUMI11, "name": "lumi-1.1"},
        "verified_strengths": [{"reduction_percent": 30, "filename": "processed.mp4", "corrections": []}],
        "segments": [{"segment_id": segment_id(), "status": "verified"}]}


def test_correction_follows_the_job_without_the_pipeline(environment, tmp_path):
    lumi_verify(environment, verified=False)  # LUMI_PIPELINE_MCP_URL is not set: no segment ids
    with TestClient(create_app(tmp_path / "none")) as client:
        done = wait(client, verify(client, LUMI10), lambda item: item["status"] == "completed")
    assert done["correction"] == {"status": "no_verified_candidate", "engine": {"model_id": LUMI10, "name": "lumi-1.0"},
                                  "verified_strengths": [], "segments": []}

    lumi_verify(environment, fail=True)
    with TestClient(create_app(tmp_path / "failed")) as client:
        done = wait(client, verify(client), lambda item: item["status"] == "failed")
    assert done["correction"]["status"] == "failed"


def test_cancelled_and_detect_jobs(environment, tmp_path):
    lumi_verify(environment, before_finish=lambda: asyncio.sleep(60))
    with TestClient(create_app(tmp_path / "cancel")) as client:
        job_id = verify(client)
        wait(client, job_id, lambda item: item["status"] == "running" and "correction" in item)
        assert job(client, job_id)["correction"]["status"] == "running"
        client.post(f"/api/jobs/{job_id}/cancel")
        done = wait(client, job_id, lambda item: item.get("correction", {}).get("status") == "cancelled")
    assert done["status"] == "cancelled" and done["correction"]["verified_strengths"] == []

    lumi_verify(environment, verified=False)
    with TestClient(create_app(tmp_path / "detect")) as client:
        video = upload(client)
        job_id = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"], "model_id": LUMI11,
                                                "analysis_mode": "detect"}).json()["id"]
        done = wait(client, job_id, lambda item: item["status"] == "completed")
    assert done["correction"]["status"] == "not_requested"


def test_experimental_models_have_no_correction_record(environment, tmp_path):
    environment.setenv("COLAB_API_URL", "https://example.invalid")

    async def remote(payload, output):
        return {"kind": "detection", "verified_strengths": [], "danger_segments": SEGMENTS}

    from server import integrations
    environment.setattr(integrations, "infer", remote)
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        model = client.post("/api/models", files={"file": ("m.onnx", b"weights")}, data={"name": "m"}).json()
        job_id = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"],
                                                "model_id": model["id"]}).json()["id"]
        done = wait(client, job_id, lambda item: item["status"] == "completed")
    assert "correction" not in done


def test_restart_fails_an_interrupted_correction(environment, tmp_path):
    store = Store(tmp_path / "lumi.sqlite3")
    running = correction_record(LUMI11, "verify", "running")
    store.put("jobs", {"id": "interrupted", "video_id": "v", "kind": "analysis", "model_id": LUMI11,
                       "analysis_mode": "verify", "status": "running", "correction": running})
    store.put("jobs", {"id": "old", "video_id": "v", "kind": "analysis", "model_id": LUMI11, "status": "running"})
    store.close()
    with TestClient(create_app(tmp_path)) as client:
        interrupted, old = job(client, "interrupted"), job(client, "old")
    assert (interrupted["status"], interrupted["correction"]["status"]) == ("failed", "failed")
    assert old["status"] == "failed" and "correction" not in old  # a record from before M5 gets none
