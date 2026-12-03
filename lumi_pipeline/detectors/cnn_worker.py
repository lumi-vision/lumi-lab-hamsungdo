"""8클래스 CNN 추론 워커. 검출 전용 Python(LUMI_DETECTOR_PYTHON)에서 ``-m``으로 실행한다.

영상 → sample_fps 격자 시각의 프레임 → 학습과 같은 전처리(models_8class) → 8개 클래스 softmax 확률을
JSON 한 줄로 stdout에 출력한다. 구간 집계는 메인 환경의 cnn_adapter가 pipeline.yaml 값으로 한다.
원본 영상은 읽기만 한다. 오류는 stderr 마지막 줄에 남기고 종료 코드 2로 끝난다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

WORKER = "lumi-cnn-8class-v1"


def run(args: argparse.Namespace) -> dict:
    import cv2
    import torch

    from lumi_pipeline.detectors.models_8class import MODEL_BUILDERS, bgr_frame_to_input, load_checkpoint

    weights = Path(args.weights)
    version = hashlib.sha256(weights.read_bytes()).hexdigest()[:12]
    model, transform, class_names = load_checkpoint(weights, args.device)
    if type(model) is not MODEL_BUILDERS.get(args.model):
        raise ValueError(f"체크포인트 모델이 설정({args.model})과 다릅니다.")
    if (transform.size, transform.pad_value) != (args.image_size, args.pad):
        raise ValueError(f"체크포인트 전처리({transform.size}, {transform.pad_value})가 "
                         f"설정({args.image_size}, {args.pad})과 다릅니다.")

    capture = cv2.VideoCapture(args.video)
    if not capture.isOpened():
        raise ValueError("영상을 열 수 없습니다.")
    source_fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    step_ms = 1000.0 / args.sample_fps
    times: list[int] = []
    probs: list[list[float]] = []
    batch, batch_times = [], []

    def flush() -> None:
        with torch.inference_mode():
            logits = model(torch.stack(batch).to(args.device))
            probs.extend(logits.softmax(dim=1).cpu().tolist())
        times.extend(batch_times)
        batch.clear()
        batch_times.clear()

    next_ms, index, last_ms = 0.0, -1, None
    try:
        while capture.grab():
            index += 1
            ms = float(capture.get(cv2.CAP_PROP_POS_MSEC))
            if ms <= 0 and index > 0 and source_fps > 0:   # 시각을 주지 않는 컨테이너
                ms = index * 1000.0 / source_fps
            if last_ms is not None and ms <= last_ms:       # 역행·중복 시각은 건너뛴다
                continue
            last_ms = ms
            if ms + 1e-6 < next_ms:
                continue
            ok, frame = capture.retrieve()
            if not ok:
                continue
            batch.append(bgr_frame_to_input(frame, transform))
            batch_times.append(int(round(ms)))
            while next_ms <= ms + 1e-6:
                next_ms += step_ms
            if len(batch) >= args.batch_size:
                flush()
        if batch:
            flush()
    finally:
        capture.release()
    if not times:
        raise ValueError("영상 프레임을 읽을 수 없습니다.")
    frame_ms = 1000.0 / source_fps if source_fps > 0 else step_ms
    return {
        "worker": WORKER, "model": {"name": args.model, "version": version},
        "class_names": class_names, "sample_fps": args.sample_fps, "source_fps": source_fps,
        "duration_ms": int(round(last_ms + frame_ms)), "device": args.device,
        "times_ms": times, "probs": [[round(p, 6) for p in row] for row in probs],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", required=True)
    parser.add_argument("--weights", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--image-size", type=int, required=True)
    parser.add_argument("--pad", type=int, required=True)
    parser.add_argument("--sample-fps", type=float, required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()
    try:
        import torch

        torch.set_num_threads(4)
        payload = run(args)
    except Exception as exc:  # 워커 경계: 원인만 한 줄로 남긴다
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
