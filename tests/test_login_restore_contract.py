"""Given/When/Then CLI contracts using fabricated state and no live desktop boundaries."""

from __future__ import annotations

import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from niri_desktop_continuity import cli, live_desktop, probe, reopen
from niri_desktop_continuity.model import normalized_snapshot
from niri_desktop_continuity.store import Store

IDENTITY = {
    "boot_id": "fabricated-boot",
    "niri_socket": "/fabricated/compositor.sock",
    "socket_inode": 11,
    "socket_device": 22,
}


def snapshot(window_id):
    return normalized_snapshot(
        {
            "captured_at": "2025-01-01T00:00:00+00:00",
            "identity": dict(IDENTITY),
            "coherent": True,
            "outputs": [{"name": "FAKE-1", "logical": {}, "current_mode": 0}],
            "workspaces": [{"id": 1, "idx": 1, "output": "FAKE-1", "is_focused": True}],
            "windows": [
                {
                    "id": window_id,
                    "app_id": "fabricated-app",
                    "workspace_id": 1,
                    "layout": {"pos_in_scrolling_layout": [1, 1]},
                    "reopen": {"kind": "app", "argv": ["fabricated-app"], "cwd": None},
                }
            ],
        }
    )


def stored_bytes(store):
    """Compare only this test's private Store, including pointers and receipts."""
    return {p.relative_to(store.root): p.read_bytes() for p in store.root.rglob("*.json")}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    store = Store(tmp_path / "private")
    state = SimpleNamespace(store=store, calls=[], clock=0.0, ready_after=0.0)
    current = snapshot(900)
    state.identity = dict(IDENTITY)

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected process, IPC, spawn, or layout effect")

    class Desktop:
        def ready(self):
            state.calls.append("ready")
            return state.clock >= state.ready_after

        def monotonic(self):
            return state.clock

        def sleep(self, seconds):
            state.clock += seconds

        spawn = staticmethod(forbidden)
        action = staticmethod(forbidden)
        windows = staticmethod(forbidden)
        workspaces = staticmethod(forbidden)

    def isolated_store(root):
        assert root == store.root  # Never permit implicit operator state.
        return store

    def identity():
        state.calls.append("identity")
        return dict(state.identity)

    def capture(**kwargs):
        state.calls.append("capture")
        return deepcopy(current)

    def lock(identity, *, effectful=True):
        assert effectful is False, "dry-run must request serialized read-only admission"
        state.calls.append("lock")
        return nullcontext()  # Never enter a real per-compositor lock directory.

    real_reopen = reopen.reopen

    def dry_restore(*args, **kwargs):
        state.calls.append("restore")
        assert kwargs["apply"] is False, "login skip must not reach the apply executor"
        # No real desktop entries or user routes.json: only this test's fabricated recipes.
        return real_reopen(*args, **kwargs, entries=[], users={})

    monkeypatch.setattr(cli, "Store", isolated_store)
    monkeypatch.setattr(cli, "capture", capture)
    monkeypatch.setattr(probe, "capture", capture)
    monkeypatch.setattr(probe, "compositor_identity", identity)
    monkeypatch.setattr(reopen.locks, "operation_lock", lock)
    monkeypatch.setattr(live_desktop, "LiveDesktop", Desktop)
    monkeypatch.setattr(reopen, "reopen", dry_restore)
    monkeypatch.setattr(live_desktop.subprocess, "run", forbidden)
    state.argv = ["--state-root", str(store.root), "restore"]
    return state


@pytest.mark.parametrize("explicit", [False, True], ids=["latest-pointer", "explicit-digest"])
def test_given_multiple_captures_when_restore_then_selected_snapshot_is_planned(
    sandbox, capsys, explicit
):
    # Given an older capture, a latest capture, and a stored but uncaptured distractor.
    store = sandbox.store
    older = store.save_snapshot(snapshot(1))
    latest = store.save_snapshot(snapshot(2))
    store.put("snapshots", snapshot(3))
    store.pointer("last-display-valid", older)
    store.pointer("last-reopened", older)
    # When the CLI requests the default snapshot or explicitly overrides it.
    assert cli.main(sandbox.argv + ([older] if explicit else [])) == 0
    output = capsys.readouterr()
    result = json.loads(output.out)
    # Then the independent expected window/argv oracle proves actual dry-run planning.
    assert output.err == ""
    assert result["snapshot_digest"] == (older if explicit else latest)
    assert result["status"] == "dry-run" and result["apply"] is False
    assert [(w["window_id"], w["argv"]) for w in result["windows"]] == [
        (1 if explicit else 2, ["fabricated-app"])
    ]
    assert result["effects"] == [] and result["protected_window_ids"] == [900]
    assert store.get("receipts", result["receipt_digest"])["status"] == "dry-run"
    assert store.pointer("latest-observed") == latest
    assert store.pointer("last-reopened") == older


def test_given_latest_headless_in_current_instance_when_restore_then_fallback_is_reported_and_skipped(
    sandbox, capsys
):
    # Given a good older capture and a newer headless capture.
    store = sandbox.store
    good = store.save_snapshot(snapshot(1))
    headless = snapshot(2)
    headless["outputs"] = []
    latest = store.save_snapshot(headless)
    before = stored_bytes(store)
    # When default restoration is requested without effects.
    assert cli.main(sandbox.argv) == 0
    output = capsys.readouterr()
    # Selection is explicit in diagnostics, but current-instance fallback grants no effects.
    assert json.loads(output.out) == {
        "status": "same-compositor-instance",
        "snapshot_digest": good,
        "skipped": True,
    }
    assert json.loads(output.err) == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-display-unavailable",
    }
    assert sandbox.calls == ["identity"]
    assert store.pointer("latest-observed") == latest
    assert store.pointer("last-display-valid") == good
    assert stored_bytes(store) == before


@pytest.mark.parametrize("bad_pointer", [False, True], ids=["absent", "malformed-json"])
def test_given_unusable_latest_pointer_when_login_then_no_restore(sandbox, capsys, bad_pointer):
    # Given either no capture or a corrupted pointer in this test's private Store.
    if bad_pointer:
        sandbox.store.save_snapshot(snapshot(1))
        (sandbox.store.root / "latest-observed.json").write_text("{")
    before = stored_bytes(sandbox.store)
    # When the login command is parsed, its apply boundary remains guarded.
    assert cli.main([*sandbox.argv, "--at-login", "--apply"]) == 2
    output = capsys.readouterr()
    # Then a structured error occurs before readiness, capture, locking, or restoration.
    assert output.out == "" and json.loads(output.err)["status"] == "error"
    if not bad_pointer:
        assert json.loads(output.err)["error"] == "no saved desktop to reopen"
    assert sandbox.calls == []
    assert stored_bytes(sandbox.store) == before


@pytest.mark.parametrize("ready_after", [0.0, 2.0], ids=["ready", "becomes-ready"])
@pytest.mark.parametrize("apply", [False, True], ids=["dry-run", "apply-guarded"])
def test_given_same_compositor_when_login_then_skip_without_restore_effects(
    sandbox, capsys, ready_after, apply
):
    # Given a saved desktop from this compositor and an independently older pointer.
    older = snapshot(1)
    older["identity"]["boot_id"] = "fabricated-previous-boot"
    sandbox.store.save_snapshot(older)
    latest = sandbox.store.save_snapshot(snapshot(2))
    sandbox.ready_after = ready_after
    before = stored_bytes(sandbox.store)
    # When login runs, even --apply must stop before the guarded executor.
    args = [*sandbox.argv, "--at-login", *(["--apply"] if apply else [])]
    assert cli.main(args) == 0
    output = capsys.readouterr()
    # Then no capture, lock, executor, receipt, pointer change, spawn, or layout action occurs.
    assert output.err == ""
    assert json.loads(output.out) == {
        "status": "same-compositor-instance",
        "snapshot_digest": latest,
        "skipped": True,
    }
    assert sandbox.calls == ["ready"] * (int(ready_after) + 1) + ["identity"]
    assert sandbox.clock == ready_after
    assert stored_bytes(sandbox.store) == before


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("boot_id", "fabricated-next-boot"),
        ("niri_socket", "/fabricated/other.sock"),
        ("socket_inode", 33),
        ("socket_device", 44),
    ],
)
def test_given_changed_compositor_when_login_then_dry_run_not_same_instance_skip(
    sandbox, capsys, field, replacement
):
    # Given one changed compositor identity component.
    latest = sandbox.store.save_snapshot(snapshot(1))
    sandbox.identity[field] = replacement
    # When login is requested WITHOUT --apply (the real effect executor remains forbidden).
    assert cli.main([*sandbox.argv, "--at-login"]) == 0
    output = capsys.readouterr()
    # Then the login guard dispatches to the real dry-run planner, not the skip branch.
    result = json.loads(output.out)
    assert output.err == ""
    assert result["status"] == "dry-run" and result["snapshot_digest"] == latest
    assert result["effects"] == []
    assert sandbox.calls == ["ready", "identity", "restore", "identity", "lock", "capture"]


def test_given_niri_never_ready_when_login_then_bounded_error_without_restore(sandbox, capsys):
    # Given a saved desktop but no readiness during the entire login budget.
    sandbox.store.save_snapshot(snapshot(1))
    sandbox.ready_after = float("inf")
    before = stored_bytes(sandbox.store)
    # When login waits on a fabricated clock, no real sleeping or IPC is performed.
    assert cli.main([*sandbox.argv, "--at-login", "--apply"]) == 2
    output = capsys.readouterr()
    # Then it stops at the 60-second budget with no restore effects or artifacts.
    assert output.out == ""
    assert json.loads(output.err) == {
        "status": "error",
        "error": "Niri did not become ready; nothing reopened",
    }
    assert sandbox.clock == 60.0 and sandbox.calls == ["ready"] * 61
    assert stored_bytes(sandbox.store) == before


def test_given_identity_probe_interrupted_when_login_then_no_restore(sandbox, monkeypatch, capsys):
    # Given readiness succeeds but the compositor identity cannot be read.
    sandbox.store.save_snapshot(snapshot(1))
    before = stored_bytes(sandbox.store)

    def interrupted():
        raise OSError("fabricated identity read interruption")

    monkeypatch.setattr(probe, "compositor_identity", interrupted)
    # When login encounters this interruption before its skip decision.
    assert cli.main([*sandbox.argv, "--at-login", "--apply"]) == 2
    output = capsys.readouterr()
    # Then it reports an error without entering restoration or modifying saved state.
    assert output.out == ""
    assert json.loads(output.err) == {
        "status": "error",
        "error": "fabricated identity read interruption",
    }
    assert sandbox.calls == ["ready"]
    assert stored_bytes(sandbox.store) == before


def test_defer_pins_selection_without_dispatch_and_exact_preview_ignores_new_latest(
    sandbox, capsys
):
    source = sandbox.store.save_snapshot(snapshot(1))
    sandbox.identity["boot_id"] = "another-boot"
    assert cli.main([*sandbox.argv, "--at-login", "--defer"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "deferred",
        "snapshot_digest": source,
        "automatic_resume": False,
        "desktop_effects": [],
    }
    assert sandbox.calls == ["ready", "identity"]
    assert sandbox.store.pointer("last-deferred") == source
    assert not list((sandbox.store.root / "receipts").iterdir())
    sandbox.store.save_snapshot(snapshot(99))
    import os

    os.utime(sandbox.store.path("snapshots", source), (10, 10))
    assert sandbox.store.prune_snapshots(1, history=sandbox.store.root / "unused")["protected"] == 1
    assert cli.main([*sandbox.argv, source]) == 0
    assert json.loads(capsys.readouterr().out)["windows"][0]["window_id"] == 1
    sandbox.store.path("snapshots", source).unlink()
    sandbox.calls.clear()
    assert cli.main([*sandbox.argv, source, "--apply"]) == 2
    assert sandbox.calls == []  # no substitution of latest


@pytest.mark.parametrize("which", ["source-current", "latest-current", "neither", "missing-latest"])
def test_defer_honors_both_fallback_identity_guards(sandbox, capsys, which):
    old = snapshot(1)
    new = snapshot(2)
    if which != "source-current":
        old["identity"]["boot_id"] = "old-source"
    if which != "latest-current":
        new["identity"]["boot_id"] = "old-latest"
    new["outputs"] = []
    key = sandbox.store.save_snapshot(old)
    sandbox.store.save_snapshot(new)
    if which == "missing-latest":
        (sandbox.store.root / "latest-observed.json").unlink()
    assert cli.main([*sandbox.argv, "--at-login", "--defer"]) == 0
    skipped = which in ("source-current", "latest-current")
    assert json.loads(capsys.readouterr().out)["status"] == (
        "same-compositor-instance" if skipped else "deferred"
    )
    assert sandbox.store.pointer("last-deferred") == (None if skipped else key)
    assert sandbox.calls == ["ready", "identity"]


@pytest.mark.parametrize("case", ["explicit-unready", "malformed", "pin-failed", "identity-failed"])
def test_defer_does_not_advertise_stale_pointer_on_refusal(sandbox, capsys, monkeypatch, case):
    sandbox.identity["boot_id"] = "other"
    retained = sandbox.store.save_snapshot(snapshot(1))
    sandbox.store.pointer("last-deferred", retained)
    sandbox.store.save_snapshot(snapshot(2))
    args = []

    def fail(*a, **k):
        raise OSError("fabricated failure")

    if case == "explicit-unready":
        headless = snapshot(3)
        headless["outputs"] = []
        args = [sandbox.store.save_snapshot(headless)]
    if case == "malformed":
        (sandbox.store.root / "latest-observed.json").write_text("{")
    if case == "pin-failed":
        wrapped = sandbox.store.pointer

        def pointer(name, key=None):
            return fail() if name == "last-deferred" and key else wrapped(name, key)

        monkeypatch.setattr(sandbox.store, "pointer", pointer)
    if case == "identity-failed":
        monkeypatch.setattr(probe, "compositor_identity", fail)
    assert cli.main([*sandbox.argv, *args, "--at-login", "--defer"]) == 2
    assert capsys.readouterr().out == "" and sandbox.store.pointer("last-deferred") == retained
    assert "restore" not in sandbox.calls and "capture" not in sandbox.calls


def test_defer_conflicts_cannot_reach_executor(sandbox):
    with pytest.raises(SystemExit) as error:
        cli.main([*sandbox.argv, "--apply", "--defer", "--at-login"])
    assert error.value.code == 2
    for flags in ([], ["--at-login", "--no-open"], ["--at-login", "--workspace-only"]):
        assert cli.main([*sandbox.argv, "--defer", *flags]) == 2
    assert not sandbox.calls


def test_deferred_unit_selection_is_opt_in_and_preserves_capture_order(tmp_path, monkeypatch):
    from niri_desktop_continuity import autostart

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "state"
    calls = []

    def control(*args):
        calls.append(args)

    autostart.enable(state_root=root, keep_days=2, defer_restore=True, control=control)
    directory = autostart.unit_directory()
    unit = (directory / f"{autostart.RESTORE}.service").read_text()
    expected = f"ExecStart={autostart.command()} --state-root {root} restore --defer --at-login"
    assert expected in unit.splitlines() and "--apply" not in unit
    assert [line for line in unit.splitlines() if line.startswith("ConditionPathExists")] == [
        f"ConditionPathExists=|{root}/latest-observed.json",
        f"ConditionPathExists=|{root}/last-display-valid.json",
    ]
    assert ("start", f"{autostart.RESTORE}.service") not in calls
    plain = autostart.render(15, root, 2)
    assert "restore --apply --at-login" in plain[f"{autostart.RESTORE}.service"]
    for suffix in ("service", "timer"):
        name = f"{autostart.CAPTURE}.{suffix}"
        assert (directory / name).read_text() == plain[name]
    assert (
        f"After=graphical-session.target {autostart.RESTORE}.service"
        in plain[f"{autostart.CAPTURE}.service"]
    )


def test_deferred_autostart_cli_passes_opt_in_only_with_enable(sandbox, monkeypatch):
    from niri_desktop_continuity import autostart

    calls = []
    monkeypatch.setattr(autostart, "enable", lambda **opts: calls.append(opts) or {})
    argv = [*sandbox.argv[:-1], "autostart", "--defer-restore"]
    assert cli.main(argv) == 2 and calls == []
    assert cli.main(argv + ["--disable"]) == 2 and calls == []
    assert cli.main(argv + ["--enable"]) == 0
    assert calls[0]["defer_restore"] is True and calls[0]["state_root"] == sandbox.store.root


def test_short_restore_tracks_only_this_login(sandbox, monkeypatch, capsys):
    from niri_desktop_continuity import login_source

    iid = "a" * 32
    monkeypatch.setenv("INVOCATION_ID", iid)
    monkeypatch.setattr(login_source, "completed_invocation", lambda: iid)
    monkeypatch.setattr(login_source, "compositor_identity", lambda: dict(sandbox.identity))
    first = sandbox.store.save_snapshot(snapshot(12))
    sandbox.identity["boot_id"] = "this-boot"
    assert cli.main([*sandbox.argv, "--at-login", "--defer"]) == 0
    assert json.loads(capsys.readouterr().out)["snapshot_digest"] == first
    sandbox.store.save_snapshot(snapshot(23))
    for short, extra, expected in [(True, [], 12), (False, ["--from-login"], 12), (False, [], 23)]:
        assert cli.main([*sandbox.argv, *extra], short=short) == 0
        assert json.loads(capsys.readouterr().out)["windows"][0]["window_id"] == expected
    for update in ("boot", "compositor", "invocation", "missing", "unbound"):
        with monkeypatch.context() as mp:
            if update == "invocation":
                mp.setattr(login_source, "completed_invocation", lambda: "b" * 32)
            elif update == "boot":
                mp.setitem(sandbox.identity, "boot_id", "next-boot")
            elif update == "compositor":
                mp.setitem(sandbox.identity, "socket_inode", 123)
            elif update == "missing":
                sandbox.store.path("snapshots", first).unlink()
            else:
                sandbox.store.pointer("last-deferred", sandbox.store.pointer("latest-observed"))
            sandbox.calls.clear()
            assert cli.main([*sandbox.argv, "--apply"], short=True) == 2
            assert not sandbox.calls
            assert json.loads(capsys.readouterr().err)["status"] == "error"


@pytest.mark.parametrize(
    "change",
    [
        None,
        "ActiveState=active",
        "ConditionResult=no",
        "Result=exit-code",
        "InvocationID=",
        "InvocationID=" + "0" * 32,
        "ExecMainStatus=1",
    ],
)
def test_only_completed_current_service_selectable(change, monkeypatch):
    from niri_desktop_continuity import login_source

    iid = "d" * 32
    lines = [
        "LoadState=loaded",
        "ActiveState=inactive",
        "SubState=dead",
        "ConditionResult=yes",
        "Result=success",
        "ExecMainStatus=0",
        "InvocationID=" + iid,
    ]
    if change:
        lines = [
            change if line.partition("=")[0] == change.partition("=")[0] else line for line in lines
        ]

    def show(cmd, **kwargs):
        assert cmd[:4] == ["systemctl", "--user", "show", "niri-desktop-continuity-restore.service"]
        assert kwargs["check"] and kwargs["timeout"] == 5
        return SimpleNamespace(stdout="\n".join(lines))

    monkeypatch.setattr(login_source.subprocess, "run", show)
    if change:
        with pytest.raises(ValueError, match="No verified deferred capture"):
            login_source.completed_invocation()
    else:
        assert login_source.completed_invocation() == iid
