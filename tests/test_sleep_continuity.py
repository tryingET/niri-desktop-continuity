"""Offline tests for managed session sleep/wake continuity, sleep-intent honoring and wake claims."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
from pathlib import Path

from test_reopen import recipe, saved, window
from test_reopen_engine import GHOSTTY, Desktop, isolated, statuses  # noqa: F401

from niri_desktop_continuity import launch, launch_sessions, reopen, reopen_report
from niri_desktop_continuity import sleep_continuity as sc
from niri_desktop_continuity.store import Store


class SessionDesktop(Desktop):
    """Fake desktop that attaches native reopen metadata to spawned Ghostty windows."""

    def __init__(self, live=(), opens=None, spawned_recipes=None):
        super().__init__(live=live, opens=opens)
        self.spawned_recipes = spawned_recipes or {}

    def spawn(self, argv):
        self.actions.append(("spawn", tuple(argv)))
        for app in self.opens.get(tuple(argv), []):
            self.next_id += 1
            rec = self.spawned_recipes.get(tuple(argv))
            win = window(self.next_id, 1, len(self.live) + 1, app=app, reopen=rec)
            self.live.append(win)


def _write_private_json(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _write_pi_checkpoint(
    path: Path, session_id: str, extra_lines: list[dict] | None = None
) -> dict:
    lines = [{"type": "session", "id": session_id, "version": 3}]
    lines.extend(extra_lines or [{"type": "message", "role": "user", "text": "hello"}])
    content = "".join(json.dumps(line) + "\n" for line in lines).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(0o600)
    return {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def _studio_entry(
    session_id: str,
    state: str,
    *,
    close_dispatched: bool = False,
    window_id: int = 42,
    incarnation: str = "boot-1:dev-1:ino-1",
    cwd: str = "/fabricated/repo",
) -> dict:
    return {
        "state": state,
        "close_dispatched": close_dispatched,
        "plan_id": "plan-0001",
        "compositor_incarnation": incarnation,
        "window_id": window_id,
        "intent_epoch": 1700000000,
        "slept_epoch": 1700000005 if state == "sleeping" else 0,
        "waking_until_epoch": 1700000035 if state == "waking" else 0,
        "woken_epoch": 1700000010 if state == "awake" else 0,
        "note": "",
        "handle": {
            "adapter": "pi",
            "session_id": session_id,
            "session_key": f"pi:{session_id}",
            "cwd": cwd,
            "repo_key": "fabricated/repo",
            "workspace_name": "work",
            "last_window_id": window_id,
        },
    }


def _pi_recipe(session_id: str | None = "sess-01", checkpoint: str = "/fabricated/sess-01.jsonl"):
    rec = recipe(
        "pi",
        "ghostty",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        checkpoint,
    )
    if session_id is not None:
        rec["session_id"] = session_id
    return rec


def _run_reopen(
    tmp_path: Path,
    windows: list[dict],
    desktop: Desktop,
    *,
    apply: bool = True,
    journal_path: Path | None = None,
    claims_dir: Path | None = None,
    wake_now=None,
):
    store = Store(tmp_path / "state")
    key = store.put("snapshots", saved(windows))
    return reopen.reopen(
        store,
        key,
        desktop,
        apply=apply,
        observe=lambda: {"windows": desktop.windows()},
        spawn_timeout=10,
        entries=[],
        users={},
        sleep_journal_path=journal_path,
        claims_dir=claims_dir,
        wake_now=wake_now,
    )


# --- 1. First proof slice adapter (pi), checkpoint verification & capture bridge ---


def test_pi_checkpoint_assessment_confirms_flushed_attested_handle(tmp_path):
    checkpoint = tmp_path / "sess-01.jsonl"
    meta = _write_pi_checkpoint(checkpoint, "sess-01")
    presence = {
        "pid": 77,
        "startTicks": 9001,
        "cwd": "/fabricated/repo",
        "sessionId": "sess-01",
        "resumeArgv": ["pi", "--session", str(checkpoint)],
        "checkpointFlushed": True,
        "checkpointPath": str(checkpoint),
        "checkpointSize": meta["size"],
        "checkpointSha256": meta["sha256"],
    }
    result = sc.assess_sleep_checkpoint(
        kind="pi",
        pid=77,
        start_ticks=9001,
        descendants_verified=True,
        has_unknown_descendants=False,
        presence_record=presence,
        repo_key="fabricated/repo",
        workspace_name="work",
        window_id=9,
    )
    assert result["eligible"] is True
    assert result["veto_reasons"] == []
    handle = result["handle"]
    assert handle["schema"] == sc.SLEEP_CHECKPOINT_SCHEMA
    assert hmac.compare_digest(handle["session_key"], "pi:sess-01")
    assert handle["checkpoint_confirmed"] is True
    assert handle["checkpoint_sha256"] == meta["sha256"]
    assert handle["checkpoint_records"] == 2


def test_sleep_assessment_excludes_shells_commands_unknowns_unverified_and_unsupported():
    base = {
        "pid": 10,
        "start_ticks": 500,
        "descendants_verified": True,
        "has_unknown_descendants": False,
    }
    assert sc.assess_sleep_checkpoint(kind="shell", **base) == {
        "eligible": False,
        "veto_reasons": ["ordinary-shell"],
        "handle": None,
    }
    assert sc.assess_sleep_checkpoint(kind="command", **base) == {
        "eligible": False,
        "veto_reasons": ["foreground-command"],
        "handle": None,
    }
    assert sc.assess_sleep_checkpoint(
        kind="pi",
        pid=10,
        start_ticks=500,
        descendants_verified=False,
        has_unknown_descendants=False,
    ) == {"eligible": False, "veto_reasons": ["descendants-unverified"], "handle": None}
    assert sc.assess_sleep_checkpoint(
        kind="pi", pid=10, start_ticks=500, descendants_verified=True, has_unknown_descendants=True
    ) == {"eligible": False, "veto_reasons": ["unknown-descendant"], "handle": None}
    assert sc.assess_sleep_checkpoint(kind="claude", **base) == {
        "eligible": False,
        "veto_reasons": ["unsupported-agent:claude"],
        "handle": None,
    }
    assert sc.assess_sleep_checkpoint(
        kind="unknown", recipe_reason="agent-session-unannounced", **base
    ) == {"eligible": False, "veto_reasons": ["agent-session-unannounced"], "handle": None}


def test_pi_checkpoint_rejects_bad_header_tail_mode_symlink_or_missing_attestation(tmp_path):
    # 1. Wrong header session ID
    wrong_id = tmp_path / "wrong-id.jsonl"
    meta_wrong = _write_pi_checkpoint(wrong_id, "other-session")
    # 2. Truncated final line (no trailing newline)
    trunc = tmp_path / "trunc.jsonl"
    trunc.write_bytes(b'{"type":"session","id":"sess-01"}\n{"type":"msg"')
    trunc.chmod(0o600)
    # 3. Non-private permissions (0644)
    world_read = tmp_path / "world.jsonl"
    _write_pi_checkpoint(world_read, "sess-01")
    world_read.chmod(0o644)
    # 4. Ancestor symlink
    real_dir = tmp_path / "real-dir"
    link_dir = tmp_path / "link-dir"
    _write_pi_checkpoint(real_dir / "sess-01.jsonl", "sess-01")
    os.symlink(real_dir, link_dir)

    for candidate, size in (
        (wrong_id, meta_wrong["size"]),
        (trunc, trunc.stat().st_size),
        (world_read, world_read.stat().st_size),
        (link_dir / "sess-01.jsonl", (real_dir / "sess-01.jsonl").stat().st_size),
    ):
        res = sc.assess_sleep_checkpoint(
            kind="pi",
            pid=77,
            start_ticks=9001,
            descendants_verified=True,
            has_unknown_descendants=False,
            presence_record={
                "pid": 77,
                "cwd": "/fabricated/repo",
                "sessionId": "sess-01",
                "resumeArgv": ["pi", "--session", str(candidate)],
                "checkpointFlushed": True,
                "checkpointSize": size,
            },
        )
        assert res["eligible"] is False
        assert res["veto_reasons"] == ["checkpoint-not-flushed"]

    # 5. Valid file on disk, but missing producer flush attestation -> vetoed.
    good = tmp_path / "good.jsonl"
    _write_pi_checkpoint(good, "sess-01")
    unattested = sc.assess_sleep_checkpoint(
        kind="pi",
        pid=77,
        start_ticks=9001,
        descendants_verified=True,
        has_unknown_descendants=False,
        presence_record={
            "pid": 77,
            "cwd": "/fabricated/repo",
            "sessionId": "sess-01",
            "resumeArgv": ["pi", "--session", str(good)],
        },
    )
    assert unattested == {
        "eligible": False,
        "veto_reasons": ["checkpoint-flush-unconfirmed"],
        "handle": None,
    }


def test_capture_to_eligibility_bridge_and_unknown_descendant_veto(tmp_path, monkeypatch):
    presence_dir = tmp_path / "presence"
    presence_dir.mkdir(mode=0o700)
    checkpoint = tmp_path / "sess-cap.jsonl"
    meta = _write_pi_checkpoint(checkpoint, "sess-cap")
    _write_private_json(
        presence_dir / "20.json",
        {
            "pid": 20,
            "startTicks": 777,
            "cwd": "/fabricated/repo",
            "sessionId": "sess-cap",
            "resumeArgv": ["pi", "--session", str(checkpoint)],
            "checkpointFlushed": True,
            "checkpointSize": meta["size"],
        },
    )
    monkeypatch.setenv("PI_SESSION_PRESENCE_DIR", str(presence_dir))
    monkeypatch.setattr(launch, "claude_session", lambda pid: None)
    monkeypatch.setattr(launch, "nodecode_session", lambda pid, st: None)
    monkeypatch.setattr(launch, "agy_session", lambda pid, st: None)
    monkeypatch.setattr(launch, "declared_session", lambda pid, st: None)

    clean_inventory = [
        {"pid": 10, "ppid": 1, "comm": "ghostty", "start_ticks": 100},
        {"pid": 15, "ppid": 10, "comm": "bash", "start_ticks": 200},
        {"pid": 20, "ppid": 15, "comm": "pi", "start_ticks": 777},
    ]
    eligible = sc.assess_captured_surface(10, clean_inventory, window_id=5)
    assert eligible["eligible"] is True
    assert hmac.compare_digest(eligible["handle"]["session_key"], "pi:sess-cap")

    # Adding an unknown descendant under pi vetoes sleep eligibility.
    dirty_inventory = [
        *clean_inventory,
        {"pid": 25, "ppid": 20, "comm": "python3", "start_ticks": 888},
    ]
    vetoed = sc.assess_captured_surface(10, dirty_inventory, window_id=5)
    assert vetoed == {"eligible": False, "veto_reasons": ["unknown-descendant"], "handle": None}


# --- 2. Wire-compatible wake claim (63-byte boundary, corrupt JSON, cross-process flock) ---


def test_wake_claim_filename_63_byte_boundary_and_fnv1a64_oracle():
    assert sc.fnv1a_64(b"") == 0xCBF29CE484222325
    assert sc.fnv1a_64(b"foobar") == 0x85944171F73967E8
    long_key = "pi:" + ("a" * 60) + "EXTRA_BEYOND_63"
    leaf = sc.wake_claim_filename(long_key)
    # Prefix must truncate to exact 63 bytes ("pi_" + 60 "a"s), while hash hashes the FULL key.
    expected_prefix = "pi_" + ("a" * 60)
    expected_hash = f"{sc.fnv1a_64(long_key.encode('utf-8')):016x}"
    assert leaf == f"{expected_prefix}-{expected_hash}.lock"


def test_wake_claim_rejects_malformed_json_empty_file_and_ancestor_symlink(tmp_path):
    claims_dir = tmp_path / "wake-claims"
    claims_dir.mkdir(mode=0o700)
    key = "pi:sess-bad"
    lock_file = claims_dir / sc.wake_claim_filename(key)

    # Pre-existing 0-byte file (interrupted write) must fail closed, not act as new.
    lock_file.write_bytes(b"")
    lock_file.chmod(0o600)
    res0 = sc.acquire_wake_claim(key, claims_dir=claims_dir, now_epoch=1000)
    assert res0.status == "error" and res0.reason == "wake-claim-corrupt"

    # Array-valued state must NOT raise TypeError or leak lock!
    for bad_payload in (
        {
            "state": ["pending"],
            "owner": "x",
            "session_key": key,
            "pid": 1,
            "claimed_at": 1,
            "pending_until": 0,
        },
        {
            "state": "pending",
            "owner": "x",
            "session_key": key,
            "pid": 1,
            "claimed_at": 1,
            "pending_until": 0,
        },
        {
            "state": "idle",
            "owner": "",
            "session_key": "pi:wrong",
            "pid": 1,
            "claimed_at": 0,
            "pending_until": 0,
        },
    ):
        lock_file.write_text(json.dumps(bad_payload), encoding="utf-8")
        res = sc.acquire_wake_claim(key, claims_dir=claims_dir, now_epoch=1000)
        assert res.status == "error" and res.reason == "wake-claim-corrupt"

    # Ancestor symlink on wake-claims dir must fail closed.
    link_claims = tmp_path / "symlink-claims"
    os.symlink(claims_dir, link_claims)
    res_sym = sc.acquire_wake_claim(key, claims_dir=link_claims, now_epoch=1000)
    assert res_sym.status == "error" and res_sym.reason == "wake-claim-error"


def test_cross_process_flock_contention_matches_studio_lock_protocol(tmp_path):
    claims_dir = tmp_path / "wake-claims"
    claims_dir.mkdir(mode=0o700)
    key = "pi:cross-proc-01"
    lock_path = claims_dir / sc.wake_claim_filename(key)

    # Spawn a real separate process holding flock(LOCK_EX) like Workspace Studio.
    child_code = (
        "import fcntl, json, os, sys; "
        "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600); "
        "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); "
        "payload = json.dumps({'state':'pending','owner':'workspace-studio','session_key':sys.argv[2],"
        "'pid':os.getpid(),'claimed_at':5000,'pending_until':5030}) + '\\n'; "
        "os.ftruncate(fd, 0); os.lseek(fd, 0, 0); os.write(fd, payload.encode()); os.fsync(fd); "
        "print('LOCKED', flush=True); "
        "sys.stdin.readline()"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code, str(lock_path), key],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "LOCKED"
        busy = sc.acquire_wake_claim(key, claims_dir=claims_dir, now_epoch=5005)
        assert busy.status == "busy" and busy.reason == "wake-claim-busy"
        assert proc.stdin is not None
        proc.stdin.write("release\n")
        proc.stdin.flush()
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # After child exits and releases flock, durable pending TTL still blocks until 5030.
    pending = sc.acquire_wake_claim(key, claims_dir=claims_dir, now_epoch=5015)
    assert pending.status == "busy" and pending.reason == "wake-claim-pending"
    # After TTL expiry, acquisition succeeds.
    ok = sc.acquire_wake_claim(key, claims_dir=claims_dir, now_epoch=5030)
    assert ok.status == "acquired" and ok.lease is not None
    ok.lease.clear()
    ok.lease.release()


# --- 3. Login restore: sleep intent, races, duplicate slots, identity confirmation ---


def test_login_restore_suppresses_sleeping_and_keeps_closing_and_waking_visible(tmp_path):
    journal = _write_private_json(
        tmp_path / "niri-navigator" / "sleep-journal.json",
        {
            "schema": sc.STUDIO_JOURNAL_SCHEMA,
            "entries": [
                _studio_entry("sess-asleep", "sleeping", window_id=1),
                _studio_entry("sess-close-pre", "closing", close_dispatched=False, window_id=2),
                _studio_entry("sess-close-post", "closing", close_dispatched=True, window_id=3),
                _studio_entry("sess-waking", "waking", window_id=4),
            ],
        },
    )
    windows = [
        window(1, 1, 1, app=GHOSTTY, pid=10, reopen=_pi_recipe("sess-asleep", "/f/1.jsonl")),
        window(2, 1, 2, app=GHOSTTY, pid=11, reopen=_pi_recipe("sess-close-pre", "/f/2.jsonl")),
        window(3, 1, 3, app=GHOSTTY, pid=12, reopen=_pi_recipe("sess-close-post", "/f/3.jsonl")),
        window(4, 1, 4, app=GHOSTTY, pid=13, reopen=_pi_recipe("sess-waking", "/f/4.jsonl")),
    ]
    desktop = SessionDesktop()
    result = _run_reopen(tmp_path, windows, desktop, apply=True, journal_path=journal)
    assert desktop.spawns() == []
    assert statuses(result) == [
        (1, "sleeping"),
        (2, "sleep-intent-ambiguous"),
        (3, "sleep-intent-ambiguous"),
        (4, "wake-in-progress"),
    ]
    assert result["failures"] == 3
    assert result["status"] == "reopened-partially"


def test_unresolved_or_conflicting_pi_identity_always_fails_closed_even_without_journal(tmp_path):
    missing_journal = tmp_path / "absent" / "sleep-journal.json"
    conflict = _pi_recipe("sess-01")
    conflict["session_key"] = "pi:sess-99"
    windows = [
        window(1, 1, 1, app=GHOSTTY, pid=10, reopen=_pi_recipe(None)),
        window(2, 1, 2, app=GHOSTTY, pid=11, reopen=conflict),
    ]
    desktop = SessionDesktop()
    result = _run_reopen(tmp_path, windows, desktop, apply=True, journal_path=missing_journal)
    assert desktop.spawns() == []
    assert statuses(result) == [(1, "sleep-intent-ambiguous"), (2, "sleep-intent-ambiguous")]
    assert [w["reason"] for w in result["windows"]] == [
        "session-key-unresolved",
        "session-identity-conflict",
    ]


def test_duplicate_slots_for_same_session_key_never_spawn_twice(tmp_path):
    rec = _pi_recipe("sess-dup", "/f/dup.jsonl")
    spawn_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/dup.jsonl",
    )
    windows = [
        window(1, 1, 1, app=GHOSTTY, pid=10, reopen=dict(rec)),
        window(2, 1, 2, app=GHOSTTY, pid=11, reopen=dict(rec)),
    ]
    desktop = SessionDesktop(opens={spawn_cmd: [GHOSTTY]}, spawned_recipes={spawn_cmd: rec})
    result = _run_reopen(
        tmp_path,
        windows,
        desktop,
        apply=True,
        claims_dir=tmp_path / "wake-claims",
        wake_now=lambda: 2000,
    )
    assert desktop.spawns() == [spawn_cmd]
    assert statuses(result) == [(1, "placed"), (2, "sleep-intent-ambiguous")]
    assert result["windows"][1]["reason"] == "duplicate-session-key"


def test_wake_finishing_between_plan_and_acquire_reconciles_live_identity_under_lease(tmp_path):
    rec = _pi_recipe("sess-race-finish", "/f/race.jsonl")
    pi_win = [window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)]
    desktop = SessionDesktop()
    claims_dir = tmp_path / "wake-claims"
    store = Store(tmp_path / "state")
    key = store.put("snapshots", saved(pi_win))

    original_acquire = reopen.acquire_wake_claim

    def studio_finishes_wake_before_restore_acquires(session_key, **kwargs):
        # Studio completed Wake, window is now live with native session_id, and claim was cleared.
        desktop.live.append(window(500, 1, 1, app=GHOSTTY, pid=99, reopen=rec))
        return original_acquire(session_key, **kwargs)

    reopen.acquire_wake_claim = studio_finishes_wake_before_restore_acquires
    try:
        result = reopen.reopen(
            store,
            key,
            desktop,
            apply=True,
            observe=lambda: {"windows": desktop.windows()},
            spawn_timeout=10,
            entries=[],
            users={},
            claims_dir=claims_dir,
            wake_now=lambda: 3000,
        )
    finally:
        reopen.acquire_wake_claim = original_acquire

    assert desktop.spawns() == []
    assert statuses(result) == [(1, "already-open")]
    assert result["failures"] == 0
    assert result["status"] == "reopened"


def test_unrelated_ghostty_arrival_does_not_confirm_session_or_clear_pending_claim(tmp_path):
    rec = _pi_recipe("sess-unrelated", "/f/u.jsonl")
    spawn_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/u.jsonl",
    )
    # Spawned Ghostty opens an ordinary shell instead of pi:sess-unrelated!
    unrelated_shell = recipe("shell", "ghostty", "--working-directory=/fabricated/other")
    desktop = SessionDesktop(
        opens={spawn_cmd: [GHOSTTY]}, spawned_recipes={spawn_cmd: unrelated_shell}
    )
    claims_dir = tmp_path / "wake-claims"
    result = _run_reopen(
        tmp_path,
        [window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)],
        desktop,
        apply=True,
        claims_dir=claims_dir,
        wake_now=lambda: 7000,
    )
    assert len(desktop.spawns()) == 1
    assert statuses(result) == [(1, "session-identity-unconfirmed")]
    assert result["windows"][0]["reason"] == "session-identity-unconfirmed"
    # Unrelated window must NOT have been moved.
    assert not any(a[0] == "move-window-to-workspace" for a in desktop.actions)
    # Pending claim must remain active (NOT cleared to idle).
    claim_data = json.loads(
        (claims_dir / sc.wake_claim_filename("pi:sess-unrelated")).read_text("utf-8")
    )
    assert claim_data["state"] == "pending"


def test_journal_ambiguity_reported_even_when_session_window_is_visible(tmp_path):
    bad_journal = tmp_path / "niri-navigator" / "sleep-journal.json"
    bad_journal.parent.mkdir(parents=True, mode=0o700)
    bad_journal.write_text("{corrupt", encoding="utf-8")
    bad_journal.chmod(0o600)
    rec = _pi_recipe("sess-vis", "/f/vis.jsonl")
    desktop = SessionDesktop(live=[window(99, 1, 1, app=GHOSTTY, pid=20, reopen=rec)])
    result = _run_reopen(
        tmp_path,
        [window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)],
        desktop,
        apply=True,
        journal_path=bad_journal,
    )
    assert desktop.spawns() == []
    assert statuses(result) == [(1, "sleep-intent-ambiguous")]
    assert result["windows"][0]["reason"] == "sleep-journal-unreadable"


def test_journal_ancestor_symlink_fails_closed_and_report_renders_reasons(tmp_path):
    real_dir = tmp_path / "real-nav"
    _write_private_json(
        real_dir / "sleep-journal.json",
        {"schema": sc.STUDIO_JOURNAL_SCHEMA, "entries": [_studio_entry("sess-01", "sleeping")]},
    )
    link_dir = tmp_path / "link-nav"
    os.symlink(real_dir, link_dir)
    loaded = sc.load_sleep_journal(link_dir / "sleep-journal.json")
    assert loaded.error is not None

    # Report renders honest non-launched descriptions.
    valid_journal = real_dir / "sleep-journal.json"
    store = Store(tmp_path / "state")
    snap_key = store.put(
        "snapshots", saved([window(1, 1, 1, app=GHOSTTY, pid=10, reopen=_pi_recipe("sess-01"))])
    )
    receipt = reopen.reopen(
        store,
        snap_key,
        SessionDesktop(),
        apply=True,
        observe=lambda: {"windows": []},
        spawn_timeout=10,
        entries=[],
        users={},
        sleep_journal_path=valid_journal,
    )
    html = reopen_report.render_report(receipt, store.get("snapshots", snap_key))
    assert "session is intentionally asleep" in html
    assert "nothing was launched" in html


def test_pi_session_and_terminal_recipe_preserve_session_id(tmp_path, monkeypatch):
    monkeypatch.setenv("PI_SESSION_PRESENCE_DIR", str(tmp_path))
    (tmp_path / "7.json").write_text(
        json.dumps(
            {
                "pid": 7,
                "cwd": "/fabricated/repo",
                "sessionId": "pi-uuid-123",
                "resumeArgv": ["pi", "--session", "/fabricated/pi-uuid-123.jsonl"],
                "sessionIdentityToken": "tok",
            }
        ),
        encoding="utf-8",
    )
    sess = launch_sessions.pi_session(7)
    assert sess is not None and sess["session_id"] == "pi-uuid-123"
    rec = launch.terminal_recipe(["ghostty"], sess)
    assert rec["session_id"] == "pi-uuid-123"
    assert hmac.compare_digest(sc.recipe_session_key(rec) or "", "pi:pi-uuid-123")


def test_delayed_pi_presence_confirms_within_spawn_timeout_and_clears_claim(tmp_path):
    rec = _pi_recipe("sess-delayed", "/f/delayed.jsonl")
    spawn_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/delayed.jsonl",
    )
    # Ghostty maps immediately before pi boots and writes its presence file.
    shell_boot = recipe("shell", "ghostty", "--working-directory=/fabricated/repo")
    desktop = SessionDesktop(opens={spawn_cmd: [GHOSTTY]}, spawned_recipes={spawn_cmd: shell_boot})
    claims_dir = tmp_path / "wake-claims"
    store = Store(tmp_path / "state")
    key = store.put("snapshots", saved([window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)]))

    post_polls = 0

    def observe():
        nonlocal post_polls
        wins = desktop.windows()
        if desktop.spawns():
            post_polls += 1
            # Pi finishes booting and writes presence on the 3rd post-launch poll.
            if post_polls >= 3:
                for w in wins:
                    if w["id"] == desktop.next_id:
                        w["reopen"] = rec
        return {"windows": wins}

    result = reopen.reopen(
        store,
        key,
        desktop,
        apply=True,
        observe=observe,
        spawn_timeout=10,
        entries=[],
        users={},
        claims_dir=claims_dir,
        wake_now=lambda: 8000,
    )
    assert post_polls == 3
    assert statuses(result) == [(1, "placed")]
    assert result["failures"] == 0
    assert result["status"] == "reopened"
    claim_data = json.loads(
        (claims_dir / sc.wake_claim_filename("pi:sess-delayed")).read_text("utf-8")
    )
    assert claim_data["state"] == "idle"


def test_unconfirmed_pi_session_does_not_block_subsequent_ghostty_windows(tmp_path):
    bad_rec = _pi_recipe("sess-bad", "/f/bad.jsonl")
    good_rec = _pi_recipe("sess-good", "/f/good.jsonl")
    shell_rec = recipe("shell", "ghostty", "--working-directory=/fabricated/other")
    bad_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/bad.jsonl",
    )
    good_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/good.jsonl",
    )
    shell_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/other",
    )
    desktop = SessionDesktop(
        opens={bad_cmd: [GHOSTTY], good_cmd: [GHOSTTY], shell_cmd: [GHOSTTY]},
        spawned_recipes={bad_cmd: shell_rec, good_cmd: good_rec, shell_cmd: shell_rec},
    )
    result = _run_reopen(
        tmp_path,
        [
            window(1, 1, 1, app=GHOSTTY, pid=10, reopen=bad_rec),
            window(2, 1, 2, app=GHOSTTY, pid=11, reopen=good_rec),
            window(3, 1, 3, app=GHOSTTY, pid=12, reopen=shell_rec),
        ],
        desktop,
        apply=True,
        claims_dir=tmp_path / "wake-claims",
        wake_now=lambda: 9000,
    )
    assert desktop.spawns() == [bad_cmd, good_cmd, shell_cmd]
    assert statuses(result) == [
        (1, "session-identity-unconfirmed"),
        (2, "placed"),
        (3, "placed"),
    ]
    assert result["failures"] == 1
    assert result["status"] == "reopened-partially"


def test_session_confirm_fails_fast_when_arrived_window_closes(tmp_path):
    rec = _pi_recipe("sess-exits", "/f/exits.jsonl")
    spawn_cmd = (
        "ghostty",
        "--gtk-single-instance=false",
        "--working-directory=/fabricated/repo",
        "-e",
        "pi",
        "--session",
        "/f/exits.jsonl",
    )
    shell_boot = recipe("shell", "ghostty", "--working-directory=/fabricated/repo")
    desktop = SessionDesktop(opens={spawn_cmd: [GHOSTTY]}, spawned_recipes={spawn_cmd: shell_boot})
    store = Store(tmp_path / "state")
    key = store.put("snapshots", saved([window(1, 1, 1, app=GHOSTTY, pid=10, reopen=rec)]))

    def observe():
        wins = desktop.windows()
        if desktop.spawns():
            # Simulate Ghostty exiting immediately after mapping.
            desktop.live = [w for w in desktop.live if w["id"] != desktop.next_id]
            return {"windows": [w for w in wins if w["id"] != desktop.next_id]}
        return {"windows": wins}

    result = reopen.reopen(
        store,
        key,
        desktop,
        apply=True,
        observe=observe,
        spawn_timeout=25,
        entries=[],
        users={},
        claims_dir=tmp_path / "wake-claims",
        wake_now=lambda: 9500,
    )
    assert statuses(result) == [(1, "session-identity-unconfirmed")]
    assert result["group_timings_ms"][0]["confirm_ms"] < 1000


def test_reopen_report_explains_session_identity_unconfirmed_honestly():
    expected = (
        "window opened, but the expected session did not announce itself in time; left unmoved"
    )
    assert reopen_report.why({"status": "session-identity-unconfirmed"}) == expected
    # Legacy receipts recorded status="ambiguous-windows" with reason="session-identity-unconfirmed".
    assert (
        reopen_report.why({"status": "ambiguous-windows", "reason": "session-identity-unconfirmed"})
        == expected
    )
    assert (
        reopen_report.why({"status": "ambiguous-windows"})
        == "more matching windows appeared than expected; none was moved"
    )
