"""Offline tests for wrapper-independent session deduplication, targeted presence polling and diagnostics."""

from __future__ import annotations

import json
import os
from pathlib import Path

from test_reopen import recipe, saved, window
from test_reopen_engine import GHOSTTY, Desktop, isolated, statuses  # noqa: F401
from test_sleep_continuity import SessionDesktop, _pi_recipe

from niri_desktop_continuity import (
    launch,
    map_preview,
    probe,
    reopen,
    reopen_report,
    reopen_sessions,
)
from niri_desktop_continuity.store import Store


def _write_fake_proc_tree(
    proc_root: Path,
    nodes: dict[int, tuple[int, str, int]],
    *,
    with_children_files: bool = True,
) -> None:
    """Populate a fabricated `/proc`-like tree: `pid -> (ppid, comm, start_ticks)`."""
    by_parent: dict[int, list[int]] = {}
    for pid, (ppid, _comm, _ticks) in nodes.items():
        by_parent.setdefault(ppid, []).append(pid)
    for pid, (ppid, comm, ticks) in nodes.items():
        pdir = proc_root / str(pid)
        tdir = pdir / "task" / str(pid)
        tdir.mkdir(parents=True, exist_ok=True)
        # /proc/<pid>/stat: fields after `) `: state(0) ppid(1) ... starttime(19)
        fields = ["S", str(ppid)] + ["0"] * 17 + [str(ticks)]
        (pdir / "stat").write_text(f"{pid} ({comm}) {' '.join(fields)}\n", encoding="utf-8")
        if with_children_files:
            kids = " ".join(str(c) for c in sorted(by_parent.get(pid, ())))
            (tdir / "children").write_text(kids, encoding="utf-8")


# --- 1. Wrapper-independent already-open deduplication ---


def test_already_open_matches_nodecode_claude_agy_despite_cwd_binary_and_flag_drift():
    # Saved recipes (legacy shape WITHOUT explicit session_id, plus different binaries/cwds/flags).
    saved_nodecode = recipe(
        "nodecode",
        "/fabricated/bin/ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/unmounted/dir",
        "-e",
        "nodecode",
        "-p",
        "main",
        "resume",
        "s-JBSLQVUH",
    )
    saved_claude = recipe(
        "claude",
        "/fabricated/opt/ghostty",
        "--title=old-title",
        "--working-directory=/fabricated/old-cwd",
        "-e",
        "claude",
        "--resume",
        "00000000-0000-4000-8000-0000000000c1",
    )
    saved_agy = recipe(
        "agy",
        "ghostty",
        "--working-directory=/fabricated/repo",
        "-e",
        "agy",
        "--conversation",
        "11111111-2222-3333-4444-555555555555",
        "--model",
        "old-model",
    )
    saved_other_nodecode = recipe(
        "nodecode",
        "ghostty",
        "--working-directory=/fabricated/home",
        "-e",
        "nodecode",
        "-p",
        "main",
        "resume",
        "s-DIFFERENT",
    )
    saved_declared = {
        **recipe(
            "declared",
            "/fabricated/bin/ghostty",
            "--working-directory=/fabricated/repo",
            "-e",
            "custom-tool",
            "--resume",
            "t1",
        ),
        "cwd": "/fabricated/repo",
    }

    # Live windows carry drifted wrappers (different ghostty path, cwd fallback, new agy --model).
    live_windows = [
        window(
            501,
            1,
            1,
            app=GHOSTTY,
            reopen={
                **recipe(
                    "nodecode",
                    "ghostty",
                    "--gtk-single-instance=false",
                    "--working-directory=/fabricated/home",
                    "-e",
                    "nodecode",
                    "-p",
                    "main",
                    "resume",
                    "s-JBSLQVUH",
                ),
                "session_id": "s-JBSLQVUH",
            },
        ),
        window(
            502,
            1,
            2,
            app=GHOSTTY,
            reopen={
                **recipe(
                    "claude",
                    "ghostty",
                    "--working-directory=/fabricated/new-cwd",
                    "-e",
                    "claude",
                    "--resume",
                    "00000000-0000-4000-8000-0000000000c1",
                ),
                "session_id": "00000000-0000-4000-8000-0000000000c1",
            },
        ),
        window(
            503,
            1,
            3,
            app=GHOSTTY,
            reopen={
                **recipe(
                    "agy",
                    "/fabricated/opt/ghostty-nightly",
                    "--working-directory=/fabricated/repo",
                    "-e",
                    "agy",
                    "--conversation",
                    "11111111-2222-3333-4444-555555555555",
                    "--model",
                    "new-model",
                    "--effort",
                    "high",
                ),
                "session_id": "11111111-2222-3333-4444-555555555555",
            },
        ),
        window(
            504,
            1,
            4,
            app=GHOSTTY,
            reopen={
                **recipe(
                    "declared",
                    "ghostty",
                    "--gtk-single-instance=false",
                    "--working-directory=/fabricated/repo",
                    "-e",
                    "custom-tool",
                    "--resume",
                    "t1",
                ),
                "cwd": "/fabricated/repo",
            },
        ),
    ]

    snap = saved(
        [
            window(1, 1, 1, app=GHOSTTY, reopen=saved_nodecode),
            window(2, 1, 2, app=GHOSTTY, reopen=saved_claude),
            window(3, 1, 3, app=GHOSTTY, reopen=saved_agy),
            window(4, 1, 4, app=GHOSTTY, reopen=saved_other_nodecode),
            window(5, 1, 5, app=GHOSTTY, reopen=saved_declared),
        ]
    )
    planned = reopen.plan(snap, live_windows, entries=[], users={})
    # Handwritten oracle: windows 1, 2, 3, 5 are already-open; only window 4 (s-DIFFERENT) launches.
    by_id = {slot["window_id"]: slot.get("status") for slot in planned["slots"]}
    assert by_id == {
        1: "already-open",
        2: "already-open",
        3: "already-open",
        4: None,
        5: "already-open",
    }
    assert [g["slots"][0]["window_id"] for g in planned["groups"]] == [4]


def test_session_identity_handles_equals_flags_and_rejects_non_session_kinds():
    assert reopen_sessions.session_identity(
        {"kind": "claude", "argv": ["ghostty", "-e", "claude", "--resume=cid-1"]}
    ) == ("claude", "cid-1")
    assert reopen_sessions.session_identity(
        {"kind": "agy", "argv": ["ghostty", "-e", "agy", "--conversation=aid-2"]}
    ) == ("agy", "aid-2")
    assert (
        reopen_sessions.session_identity(
            {"kind": "shell", "argv": ["ghostty"], "session_id": "ignored"}
        )
        is None
    )
    assert reopen_sessions.declared_identity(
        {"kind": "declared", "cwd": "/w", "argv": ["ghostty", "-e", "tool", "arg"]}
    ) == ("/w", ("tool", "arg"))


# --- 2. Targeted single-window presence polling & truthful place_ms ---


def test_descendant_pids_uses_children_file_and_falls_back_to_stat_scan(tmp_path):
    nodes = {
        10: (1, "ghostty", 100),
        11: (10, "bash", 110),
        12: (11, "pi", 120),
        20: (1, "ghostty", 200),
        21: (20, "pi", 210),
    }
    proc_fast = tmp_path / "proc-fast"
    _write_fake_proc_tree(proc_fast, nodes, with_children_files=True)
    assert reopen_sessions.descendant_pids(10, proc_root=proc_fast, uid=os.getuid()) == [11, 12]

    proc_fallback = tmp_path / "proc-fallback"
    _write_fake_proc_tree(proc_fallback, nodes, with_children_files=False)
    assert reopen_sessions.descendant_pids(10, proc_root=proc_fallback, uid=os.getuid()) == [11, 12]


def test_observe_window_session_keys_targets_only_requested_window_tree(tmp_path, monkeypatch):
    proc_root = tmp_path / "proc"
    _write_fake_proc_tree(
        proc_root,
        {
            100: (1, "ghostty", 500),
            101: (100, "pi", 510),
            200: (1, "ghostty", 600),
            201: (200, "pi", 610),
        },
    )
    presence = tmp_path / "pi-presence"
    presence.mkdir()
    monkeypatch.setenv("PI_SESSION_PRESENCE_DIR", str(presence))
    for pid, sid in [(101, "sess-target"), (201, "sess-other")]:
        (presence / f"{pid}.json").write_text(
            json.dumps(
                {
                    "pid": pid,
                    "cwd": "/fabricated/repo",
                    "sessionId": sid,
                    "resumeArgv": ["pi", "--session", f"/fabricated/{sid}.jsonl"],
                }
            ),
            encoding="utf-8",
        )

    desktop = Desktop(
        live=[
            window(41, 1, 1, app=GHOSTTY, pid=100),
            window(42, 1, 2, app=GHOSTTY, pid=200),
        ]
    )
    live_ids, keys = reopen_sessions.observe_window_session_keys(
        desktop, {41}, proc_root=proc_root, uid=os.getuid()
    )
    assert live_ids == {41}
    assert keys == {"pi:sess-target": {41}}
    # Unrequested window 42 must not be scanned or included.
    assert "pi:sess-other" not in keys


def test_place_ms_excludes_confirm_ms_and_default_reopen_uses_targeted_confirm(
    tmp_path, monkeypatch
):
    rec = _pi_recipe("sess-timing", "/f/timing.jsonl")
    spawn_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/timing.jsonl",
    )
    desktop = SessionDesktop(opens={spawn_cmd: [GHOSTTY]}, spawned_recipes={spawn_cmd: rec})
    store = Store(tmp_path / "state")
    key = store.put("snapshots", saved([window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)]))

    full_capture_calls = 0
    targeted_polls = 0

    def fake_capture():
        nonlocal full_capture_calls
        full_capture_calls += 1
        return {"windows": []}

    def fake_targeted(desk, wids):
        nonlocal targeted_polls
        targeted_polls += 1
        if targeted_polls < 4:
            return set(wids), {}
        return set(wids), {"pi:sess-timing": set(wids)}

    monkeypatch.setattr(probe, "capture", fake_capture)
    monkeypatch.setattr(reopen, "observe_window_session_keys", fake_targeted)

    result = reopen.reopen(
        store,
        key,
        desktop,
        apply=True,
        spawn_timeout=10,
        entries=[],
        users={},
        claims_dir=tmp_path / "wake-claims",
        wake_now=lambda: 8500,
    )
    assert statuses(result) == [(1, "placed")]
    # Full capture ran only for initial plan + pre-dispatch reconciliation, NOT during polling.
    assert full_capture_calls == 2
    assert targeted_polls == 4
    timing = result["group_timings_ms"][0]
    assert timing["confirm_ms"] >= 700
    assert timing["place_ms"] < timing["confirm_ms"]
    assert timing["place_ms"] == 0


# --- 3. Unannounced-agent diagnostic context in preview & restore report ---


def test_unannounced_agent_keeps_agent_and_cwd_and_renders_in_preview_and_report(
    tmp_path, monkeypatch
):
    inventory = [
        {"pid": 10, "ppid": 1, "comm": "ghostty", "start_ticks": 10},
        {"pid": 11, "ppid": 10, "comm": "bash", "start_ticks": 20},
        {"pid": 12, "ppid": 11, "comm": "codex", "start_ticks": 30},
    ]
    monkeypatch.setattr(
        launch,
        "read_cmdline",
        lambda pid: {10: ["ghostty"], 12: ["codex", "fabricated opening prompt"]}[pid],
    )
    monkeypatch.setattr(launch, "read_cwd", lambda pid: "/fabricated/work/repo")
    monkeypatch.setattr(launch, "claude_session", lambda pid: None)
    monkeypatch.setattr(launch, "pi_session", lambda pid: None)
    monkeypatch.setattr(launch, "nodecode_session", lambda pid, st: None)
    monkeypatch.setattr(launch, "agy_session", lambda pid, st: None)
    monkeypatch.setattr(launch, "declared_session", lambda pid, st: None)

    recipes = launch.window_recipes(
        [{"id": 9, "pid": 10, "app_id": GHOSTTY}],
        [{"pid": 10, "comm": "ghostty"}],
        inventory,
        {},
    )
    assert recipes[9] == {
        "schema": launch.RECIPE_SCHEMA,
        "kind": "unknown",
        "argv": [],
        "cwd": "/fabricated/work/repo",
        "label": None,
        "reason": "agent-session-unannounced",
        "agent": "codex",
    }
    assert "fabricated opening prompt" not in json.dumps(recipes[9])

    snap = saved([window(9, 2, 1, app=GHOSTTY, pid=10, reopen=recipes[9])])
    preview_html = map_preview.reopen_html(snap)
    assert "unannounced codex in /fabricated/work/repo" in preview_html

    store = Store(tmp_path / "state")
    snap_key = store.put("snapshots", snap)
    receipt = reopen.reopen(
        store,
        snap_key,
        SessionDesktop(),
        apply=True,
        observe=lambda: {"windows": []},
        spawn_timeout=5,
        entries=[],
        users={},
    )
    assert receipt["windows"][0]["agent"] == "codex"
    assert receipt["windows"][0]["cwd"] == "/fabricated/work/repo"
    report_html = reopen_report.render_report(receipt, snap)
    assert "unannounced codex in /fabricated/work/repo" in report_html
