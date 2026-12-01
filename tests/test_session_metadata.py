"""Optional agent metadata is never authoritative state; these files are all fabricated."""

import os

from niri_desktop_continuity import session_metadata as metadata


def test_only_regular_records_within_the_limit_are_usable(tmp_path):
    good = tmp_path / "good"
    good.write_bytes(b'{"pid":3}')
    assert metadata.session_record(good) == {"pid": 3}
    link, pipe = tmp_path / "link", tmp_path / "pipe"
    link.symlink_to(good)
    os.mkfifo(pipe)
    for path in (link, pipe, tmp_path):
        assert metadata.session_record(path) is None
    good.write_bytes(b" " * (1024 * 1024) + b"{}")
    assert metadata.session_record(good) is None


def test_oversized_title_and_its_continuation_are_not_records(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    sid = "00000000-0000-4000-8000-000000000001"
    project = tmp_path / ".claude" / "projects" / "-work"
    project.mkdir(parents=True)
    transcript = project / f"{sid}.jsonl"
    transcript.write_bytes(
        b'{"customTitle":"Before"}\n'
        + b" " * (1024 * 1024 + 1)
        + b'{"customTitle":"Not a separate line"}\n'
    )
    assert metadata.claude_ai_title(sid, "/work") == "Before"
    with transcript.open("ab") as stream:
        stream.write(b'{"customTitle":"After"}')
    assert metadata.claude_ai_title(sid, "/work") == "After"
