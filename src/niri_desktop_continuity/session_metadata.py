"""Read optional session metadata for capture, not immutable Store evidence."""

from __future__ import annotations

import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

MAX_RECORD = 1024 * 1024


@contextmanager
def _owned_file(path: Path):
    # Check the object actually opened. A stale record must not block capture on a FIFO.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("not an owned regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream, info.st_size
    finally:
        os.close(fd)


def _object(data: bytes) -> dict | None:
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def session_record(path: Path) -> dict | None:
    """Absent, oversized and unreadable external records are not resume evidence."""
    try:
        with _owned_file(path) as (stream, size):
            if size > MAX_RECORD:
                return None
            data = stream.read(MAX_RECORD + 1)
    except (ValueError, OSError):
        return None
    return _object(data) if len(data) <= MAX_RECORD else None


def _lines(stream, remaining):
    """Visit complete records within the opening file size, skipping oversized lines."""
    continuation = False
    while remaining > 0:
        chunk = stream.readline(min(MAX_RECORD + 1, remaining))
        if not chunk:
            break
        remaining -= len(chunk)
        if not continuation and len(chunk) <= MAX_RECORD:
            yield chunk
        continuation = not chunk.endswith(b"\n")


def claude_ai_title(session_id: str, cwd: str) -> str | None:
    """Keep the last usable title; transcript contents never become a launch command."""
    if not re.fullmatch(r"[0-9a-f-]{36}", session_id):
        return None
    slug = re.sub(r"[^A-Za-z0-9_]", "-", cwd)
    path = Path.home() / ".claude" / "projects" / slug / f"{session_id}.jsonl"
    title = None
    try:
        with _owned_file(path) as (stream, size):
            for line in _lines(stream, size):
                if b'"ai-title"' not in line and b'"customTitle"' not in line:
                    continue
                if not (record := _object(line)):
                    continue
                candidate = record.get("aiTitle") if record.get("type") == "ai-title" else None
                if not isinstance(candidate, str) or not candidate:
                    candidate = record.get("customTitle")
                if isinstance(candidate, str) and candidate:
                    title = candidate
    except (ValueError, OSError):
        return None
    return title
