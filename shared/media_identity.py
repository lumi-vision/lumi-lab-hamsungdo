"""Stable identity shared by player and server without reading entire videos."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MediaIdentity:
    media_id: str
    path: str
    size: int
    mtime_ns: int


def identify_media(path: str | Path) -> MediaIdentity:
    resolved = Path(path).expanduser().resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("미디어 경로가 일반 파일이 아닙니다.")
    stat = resolved.stat()
    descriptor = json.dumps(
        [str(resolved), stat.st_size, stat.st_mtime_ns], ensure_ascii=True
    ).encode("utf-8")
    return MediaIdentity(
        media_id=hashlib.sha256(descriptor).hexdigest(),
        path=str(resolved), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
    )
