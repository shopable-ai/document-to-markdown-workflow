"""Cooperative disk floor for explicitly guarded PDF collection workers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile


ENV = "WORKFLOW_PDF_COLLECTION_DISK_FLOOR_BYTES"
COLLECTION_PAUSE_ENV = "WORKFLOW_PDF_COLLECTION_PAUSE_FILE"
MINIMUM_FLOOR_BYTES = 500_000_000
PAUSE_REASON = "insufficient-disk-headroom"
PAUSE_EXIT = 75


class DiskFloorReached(Exception):
    """Stop at a safe write boundary without marking a page or book failed."""

    def __init__(self, *, free_bytes: int, floor_bytes: int, phase: str,
                 page: int | None = None, write_bytes: int = 0):
        self.details = {
            "free_bytes": free_bytes, "floor_bytes": floor_bytes, "phase": phase,
            "page": page, "next_write_bytes": write_bytes,
        }
        super().__init__(f"disk floor at {phase}: {free_bytes} bytes free, "
                         f"floor {floor_bytes}, next write {write_bytes}")


def free_bytes_at(path: Path) -> int:
    target = path.resolve()
    while not target.exists():
        target = target.parent
    return shutil.disk_usage(target).free


def configured_floor() -> int | None:
    value = os.environ.get(ENV)
    if value is None:
        return None
    floor = int(value)
    if floor < MINIMUM_FLOOR_BYTES:
        raise ValueError(f"{ENV} must be at least {MINIMUM_FLOOR_BYTES}")
    return floor


def publish_collection_pause(path: Path, details: dict) -> None:
    """Publish the first pause atomically, after the payload is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pause-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(details, stream)
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)


def check(path: Path, *, phase: str, page: int | None = None, write_bytes: int = 0) -> None:
    floor = configured_floor()
    if floor is None:
        return
    marker = os.environ.get(COLLECTION_PAUSE_ENV)
    if marker:
        try:
            peer = json.loads(Path(marker).read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        else:
            raise DiskFloorReached(free_bytes=peer["free_bytes"], floor_bytes=floor,
                                   phase=phase, page=page, write_bytes=write_bytes)
    free = free_bytes_at(path)
    if free <= floor or write_bytes > free - floor:
        pause = DiskFloorReached(free_bytes=free, floor_bytes=floor, phase=phase,
                                 page=page, write_bytes=write_bytes)
        if marker:
            try:
                publish_collection_pause(Path(marker), pause.details)
            except OSError:
                pass  # The local guard must still pause if storage cannot persist a marker.
        raise pause
