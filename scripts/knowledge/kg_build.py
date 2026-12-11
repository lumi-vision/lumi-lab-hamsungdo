"""지식그래프 스냅샷 만들기(명세 13 K-2). 원본을 검증·병합해 knowledge/sources/kg_snapshot.json을 다시 쓴다.

원본과 검증 규칙은 knowledge/graph/build.py에 있다. Neo4j에는 접속하지 않는다.

    python scripts/knowledge/kg_build.py           # 스냅샷을 다시 만든다
    python scripts/knowledge/kg_build.py --check   # 커밋된 스냅샷이 원본과 같은지만 확인(다르면 종료 코드 1)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # 저장소 루트(scripts/<분류>/)
sys.path.insert(0, str(ROOT))

from knowledge.graph.build import (  # noqa: E402
    SNAPSHOT_FILE, KGBuildError, build_snapshot, render, summary_lines,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description="지식그래프 스냅샷 만들기")
    parser.add_argument("--check", action="store_true", help="커밋된 스냅샷이 원본과 같은지만 확인")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        snapshot = build_snapshot(ROOT)
    except KGBuildError as error:
        print(error, file=sys.stderr)
        return 2
    path = ROOT / SNAPSHOT_FILE
    if args.check:
        current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        if current != snapshot:
            print(f"{SNAPSHOT_FILE}이 원본과 다릅니다. python scripts/knowledge/kg_build.py로 다시 만드세요.", file=sys.stderr)
            return 1
        print(f"{SNAPSHOT_FILE}이 원본과 같습니다.")
        return 0
    path.write_bytes(render(snapshot).encode("utf-8"))
    print(f"{SNAPSHOT_FILE}을 다시 만들었습니다.")
    for line in summary_lines(snapshot):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
