"""Run with ``python -m player.main [video_path]``."""
from __future__ import annotations

import argparse
import sys

from PySide6.QtWidgets import QApplication

from player.ui import PlayerWindow


def main() -> int:
    parser = argparse.ArgumentParser(description="LUMI 로컬 미디어 플레이어")
    parser.add_argument("video_path", nargs="?", help="시작할 때 열 영상 파일")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("LUMI Player")
    window = PlayerWindow()
    window.show()
    if args.video_path:
        window.open_video(args.video_path)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
