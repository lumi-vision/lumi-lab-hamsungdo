"""The downloaded original LUMI algorithm must actually detect a flashing video."""

import asyncio
import subprocess

import pytest

from shared.media import resolve_ffmpeg
from core.explanation.hazard_subtitles.detector import REVISION, detect_hazards, detector_ready


@pytest.mark.engine
@pytest.mark.asyncio
@pytest.mark.parametrize("flashing", [False, True])
async def test_original_lumi_worker_on_real_video(tmp_path, flashing):
    if not detector_ready():
        pytest.skip("Local LUMI Python environment is not installed")
    video = tmp_path / "detector.mp4"
    command = [resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
               "color=c=white:s=160x90:r=30:d=2"]
    if flashing:
        command += ["-vf", "negate=enable='lt(mod(n,5),2)'"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)]
    subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    async with asyncio.timeout(180):
        hazards, info = await detect_hazards(video)
    assert info["revision"] == REVISION and info["frames"] == 60
    if flashing:
        # Full-screen flashes meet luminance and rapid-cut criteria together.
        hazard = next(h for h in hazards if "교집합" in h.risk_types)
        samples = info["measurements"][f"{hazard.start_ms}-{hazard.end_ms}"]["교집합"]
        assert [(s["channel"], s["transitions"]) for s in samples] == [("lum", 7), ("scene", 4)]
        assert all(s["min_area_pct"] > 80 and s["max_spacing_ms"] < s["spacing_limit_ms"] for s in samples)
        # Exercise the same auto-detection service and persistent event lookup used by chat.
        from core.explanation.hazard_subtitles.chat import answer_question
        from core.explanation.hazard_subtitles.service import LocalSubtitleService
        from shared.config import Settings

        class Captioner:
            async def describe(self, image, risk_types):
                return "화면"

        service = LocalSubtitleService(Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,)),
                                      captioner=Captioner(), free_project_confirmed=True)
        try:
            started = await service.start(str(video))
            await service.tasks[started["job_id"]]
            result = service.result(started["job_id"])
            selected = next(e for e in result["events"] if "교집합" in e["risk_types"])
            reply = await answer_question(service, "왜 검출됐어?", started["job_id"], selected["event_id"])
            assert "교대 전이 7회" in reply["text"] and "교대 전이 4회" in reply["text"]
            assert reply["sources"]
        finally:
            await service.close()
        assert all(0 <= hazard.start_ms < hazard.end_ms <= 2000 for hazard in hazards)
    else:
        assert hazards == []
