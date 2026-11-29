"""Explicit opt-in live Gemini smoke check using a synthetic video only."""
import argparse
import asyncio
import json
from dataclasses import replace

from server.jobs import JobManager
from server.media import _run, resolve_ffmpeg
from shared.config import Settings
from shared.schemas import AnalysisOptions


async def verify():
    configured = Settings.from_env()
    if configured.caption_backend != "gemini" or not configured.gemini_api_key.strip():
        raise ValueError(".env에 LUMI_CAPTION_BACKEND=gemini와 GEMINI_API_KEY를 설정하세요.")
    folder = configured.data_dir / "verification"
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "gemini-colors.mp4"
    code, _, _ = await _run([
        resolve_ffmpeg(configured.ffmpeg_path), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "color=c=red:s=160x90:r=25:d=1.5",
        "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=25:d=1.5",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-c:v", "mpeg4", str(video),
    ])
    if code:
        raise ValueError("합성 검증 영상 생성에 실패했습니다.")
    settings = replace(configured, data_dir=folder / "jobs", allowed_dirs=(folder,), model_version="")
    manager = JobManager(settings)
    try:
        job = await manager.start(str(video), options=AnalysisOptions(scene_detection=True, max_frames=10))
        async with asyncio.timeout(180):
            while True:
                status = await manager.status(job.job_id)
                if status.status == "failed":
                    raise ValueError(status.error_message)
                if status.status == "completed":
                    result = await manager.result(job.job_id)
                    return {"live_gemini": True, "is_mock": result.is_mock,
                            "model_version": result.model_version,
                            "scenes": [scene.model_dump() for scene in result.scenes],
                            "captions": [caption.model_dump() for caption in result.results],
                            "agent_tools": [step.tool for step in result.agent_trace]}
                await asyncio.sleep(0.1)
    finally:
        await manager.close()


def main():
    parser = argparse.ArgumentParser(description="합성 영상으로 실제 Gemini API를 검증합니다. API 사용량이 발생합니다.")
    parser.add_argument("--live", action="store_true", help="실제 API 사용을 명시적으로 선택")
    args = parser.parse_args()
    if not args.live:
        parser.error("실제 API 검증을 실행하려면 --live를 지정하세요.")
    try:
        print(json.dumps(asyncio.run(verify()), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"AI verification failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
