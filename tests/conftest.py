"""Fail closed: no test may reach the operator's compositor or owner recovery profile."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from niri_desktop_continuity import (  # noqa: E402
    operation_lock,
    recovery_profile,
    reopen,
    sleep_claims,
)


@pytest.fixture(autouse=True)
def no_live_desktop_or_owner_profile(tmp_path_factory, monkeypatch):
    # Tests that need either provide a fabricated one; anything else now fails the same way on
    # a developer desktop as on a runner, instead of touching the real socket or ~/.config.
    # The display variables go too: jail workers assert that none of them reaches them.
    for name in ("NIRI_SOCKET", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    absent = tmp_path_factory.mktemp("no-owner-profile") / "absent" / "recovery-profile.json"
    monkeypatch.setattr(recovery_profile, "profile_path", lambda: absent)
    # Nor its live lock directory, which reopen consults for a source's fence.
    monkeypatch.setattr(operation_lock, "runtime_root", lambda: absent.parent)
    # Nor the operator's live Studio sleep journal or shared wake-claims directory.
    monkeypatch.setattr(
        sleep_claims, "default_sleep_journal_path", lambda: absent.parent / "sleep-journal.json"
    )
    monkeypatch.setattr(sleep_claims, "wake_claims_dir", lambda: absent.parent / "wake-claims")
    # Nor the operator's logind: a screen that locks during a run must not change results.
    monkeypatch.setattr(reopen, "session_locked", lambda: False)
