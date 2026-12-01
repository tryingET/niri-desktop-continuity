"""Offline selection contracts with handwritten expected recipes and private fabricated state."""

import json
from contextlib import nullcontext, redirect_stderr
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace

import pytest

from niri_desktop_continuity import cli, live_desktop, probe, reopen
from niri_desktop_continuity.model import normalized_snapshot
from niri_desktop_continuity.store import Store


def snapshot(window_id, *, boot="saved-boot", unavailable=False, coherent=True):
    return normalized_snapshot(
        {
            "identity": {"boot_id": boot, "socket_inode": 11, "socket_device": 22},
            "coherent": coherent,
            "outputs": [] if unavailable else [{"name": "FAKE", "logical": {}, "current_mode": 0}],
            "workspaces": [{"id": 1, "idx": 1, "output": "FAKE", "is_focused": True}],
            "windows": [
                {
                    "id": window_id,
                    "workspace_id": 1,
                    "layout": {"pos_in_scrolling_layout": [1, 1]},
                    "reopen": {"kind": "app", "argv": ["fabricated-app"], "cwd": None},
                }
            ],
        }
    )


def incoherent_family_snapshot(window_id, **kwargs):
    # Only the new fallback family needs complete producer identity; older paths stay unchanged.
    value = snapshot(window_id, **kwargs)
    value["identity"]["niri_socket"] = "/run/user/1000/niri.wayland-1.4242.sock"
    return value


def contents(store):
    return {p.relative_to(store.root): p.read_bytes() for p in store.root.rglob("*.json")}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    store = Store(tmp_path / "private")
    state = SimpleNamespace(store=store, calls=[], clock=0.0, ready_after=0.0)
    state.current = snapshot(900, boot="current-boot")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected real IPC, process, lock or layout effect")

    class Desktop:
        def ready(self):
            state.calls.append("ready")
            return state.clock >= state.ready_after

        def monotonic(self):
            return state.clock

        def sleep(self, seconds):
            state.clock += seconds

        spawn = action = windows = workspaces = staticmethod(forbidden)

    def identity():
        state.calls.append("identity")
        return dict(state.current["identity"])

    def capture(**kwargs):
        state.calls.append("capture")
        return deepcopy(state.current)

    def lock(identity, *, effectful=True):
        assert effectful is False
        state.calls.append("lock")
        return nullcontext()

    state.operation_lock = reopen.locks.operation_lock
    real_reopen = reopen.reopen

    def hermetic_reopen(*args, **kwargs):
        # No real desktop entries or user routes.json: only this test's fabricated recipes.
        return real_reopen(*args, **kwargs, entries=[], users={})

    monkeypatch.setattr(live_desktop, "LiveDesktop", Desktop)
    monkeypatch.setattr(probe, "compositor_identity", identity)
    monkeypatch.setattr(probe, "capture", capture)
    monkeypatch.setattr(reopen.locks, "operation_lock", lock)
    monkeypatch.setattr(reopen, "reopen", hermetic_reopen)
    monkeypatch.setattr(live_desktop.subprocess, "Popen", forbidden)
    return state


def invoke(state, *, login=False, explicit=None, apply=False):
    args = cli.parser().parse_args(
        ["restore", *([explicit] if explicit is not None else [])]
        + (["--at-login"] if login else [])
        + (["--apply"] if apply else [])
    )
    diagnostic = StringIO()
    try:
        with redirect_stderr(diagnostic):
            result = cli.run_restore(args, state.store)
    finally:
        lines = diagnostic.getvalue().splitlines()
        assert len(lines) <= 1, "selection emits at most one diagnostic"
        state.diagnostic = json.loads(lines[0]) if lines else None
        if state.diagnostic is not None:
            assert set(state.diagnostic) == {"source_pointer", "snapshot_digest", "fallback_reason"}
    assert "snapshot_selection" not in result[0]
    return result


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
def test_no_output_latest_selects_preserved_valid_desktop(sandbox, login):
    good = sandbox.store.save_snapshot(snapshot(1))
    latest = sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    before = contents(sandbox.store)
    sandbox.ready_after = 2.0
    result, status = invoke(sandbox, login=login)
    assert status == 0 and result["status"] == "dry-run"
    assert result["snapshot_digest"] == good
    assert sandbox.diagnostic == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-display-unavailable",
    }
    assert [(w["window_id"], w["argv"]) for w in result["windows"]] == [(1, ["fabricated-app"])]
    assert result["effects"] == [] and result["protected_window_ids"] == [900]
    assert sandbox.store.pointer("latest-observed") == latest
    assert sandbox.store.pointer("last-display-valid") == good
    assert all(contents(sandbox.store)[p] == data for p, data in before.items())
    if login:
        assert sandbox.calls[:4] == ["ready", "ready", "ready", "identity"]
    else:
        assert "ready" not in sandbox.calls


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("family", ["display", "incoherent"])
def test_cli_emits_selection_without_changing_receipt_schema(sandbox, capsys, login, family):
    make = incoherent_family_snapshot if family == "incoherent" else snapshot
    good = sandbox.store.save_snapshot(make(1))
    sandbox.store.save_snapshot(
        make(2, unavailable=family == "display", coherent=family != "incoherent")
    )
    argv = ["--state-root", str(sandbox.store.root), "restore"]
    assert cli.main(argv + (["--at-login"] if login else [])) == 0
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result["snapshot_digest"] == good and "snapshot_selection" not in result
    assert len(output.err.splitlines()) == 1
    assert json.loads(output.err) == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": f"latest-{'incoherent' if family == 'incoherent' else 'display-unavailable'}",
    }
    receipt = sandbox.store.get("receipts", result["receipt_digest"])
    assert receipt == {k: v for k, v in result.items() if k != "receipt_digest"}
    assert receipt["effects"] == []


def test_cli_explicit_refusal_keeps_stdout_empty_and_errors_line_oriented(sandbox, capsys):
    key = sandbox.store.save_snapshot(snapshot(1, unavailable=True))
    assert cli.main(["--state-root", str(sandbox.store.root), "restore", key]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    lines = output.err.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == {
        "status": "error",
        "error": "saved snapshot is not display-valid; refusing to reopen from it",
    }


def test_cli_selection_failure_emits_no_provenance(sandbox, capsys):
    sandbox.store.save_snapshot(snapshot(1))
    (sandbox.store.root / "latest-observed.json").write_text("{")
    assert cli.main(["--state-root", str(sandbox.store.root), "restore"]) == 2
    output = capsys.readouterr()
    assert output.out == "" and len(output.err.splitlines()) == 1
    assert set(json.loads(output.err)) == {"status", "error"}


@pytest.mark.parametrize("login", [False, True])
def test_ready_latest_preferred_even_with_corrupt_unused_fallback(sandbox, login):
    sandbox.store.save_snapshot(snapshot(1))
    latest = sandbox.store.save_snapshot(snapshot(2))
    (sandbox.store.root / "last-display-valid.json").write_text("{")
    result, status = invoke(sandbox, login=login)
    assert status == 0 and result["snapshot_digest"] == latest
    assert sandbox.diagnostic is None
    assert [w["window_id"] for w in result["windows"]] == [2]


@pytest.mark.parametrize("login", [False, True])
def test_explicit_unavailable_never_falls_back(sandbox, login):
    sandbox.store.save_snapshot(snapshot(1))
    invalid = sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="display-valid"):
        invoke(sandbox, login=login, explicit=invalid, apply=True)
    assert "capture" not in sandbox.calls and "lock" not in sandbox.calls
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("name", ["latest-observed", "last-display-valid"])
@pytest.mark.parametrize("payload", ["duplicate", "[]", '{"snapshot_digest":42}'])
def test_malformed_pointer_cannot_authorize_restore(sandbox, name, payload):
    good = sandbox.store.save_snapshot(snapshot(1))
    if name == "last-display-valid":
        sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    # Last-key-wins JSON would select the valid snapshot and permit effects.
    if payload == "duplicate":
        payload = f'{{"snapshot_digest":null,"snapshot_digest":"{good}"}}'
    (sandbox.store.root / f"{name}.json").write_text(payload)
    with pytest.raises(ValueError):
        invoke(sandbox, apply=True)
    assert sandbox.calls == []


def test_explicit_valid_ignores_corrupt_pointers(sandbox):
    explicit = sandbox.store.put("snapshots", snapshot(1))
    (sandbox.store.root / "latest-observed.json").write_text("{")
    result, status = invoke(sandbox, explicit=explicit)
    assert status == 0 and result["snapshot_digest"] == explicit
    assert sandbox.diagnostic is None


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("family", ["display", "incoherent"])
@pytest.mark.parametrize(
    "fault", ["json", "digest", "missing-artifact", "symlink", "private", "schema", "address"]
)
def test_latest_errors_do_not_select_good_fallback(sandbox, login, family, fault):
    make = incoherent_family_snapshot if family == "incoherent" else snapshot
    sandbox.store.save_snapshot(make(1))
    latest = sandbox.store.save_snapshot(
        make(2, unavailable=family == "display", coherent=family != "incoherent")
    )
    pointer = sandbox.store.root / "latest-observed.json"
    artifact = sandbox.store.path("snapshots", latest)
    if fault == "json":
        pointer.write_text("{")
    elif fault == "digest":
        artifact.write_text("{}")
    elif fault == "missing-artifact":
        artifact.unlink()
    elif fault == "symlink":
        pointer.unlink()
        pointer.symlink_to("absent-fabricated-target")
    elif fault == "schema":
        invalid = make(3, unavailable=family == "display", coherent=family != "incoherent")
        invalid["schema"] = "unsupported"
        sandbox.store.pointer("latest-observed", sandbox.store.put("snapshots", invalid))
    elif fault == "address":
        pointer.write_text('{"snapshot_digest": "../not-an-address"}')
    else:
        pointer.chmod(0o644)
    before = contents(sandbox.store) if fault != "symlink" else None
    with pytest.raises((ValueError, OSError)):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.calls == []
    if before is not None:
        assert contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("family", ["display", "incoherent"])
@pytest.mark.parametrize(
    "fault", ["missing-pointer", "json", "missing-artifact", "digest", "unavailable", "schema"]
)
def test_invalid_fallback_refuses(sandbox, login, family, fault):
    make = incoherent_family_snapshot if family == "incoherent" else snapshot
    good = sandbox.store.save_snapshot(make(1))
    sandbox.store.save_snapshot(
        make(2, unavailable=family == "display", coherent=family != "incoherent")
    )
    pointer = sandbox.store.root / "last-display-valid.json"
    if fault == "missing-pointer":
        pointer.unlink()
    elif fault == "json":
        pointer.write_text("{")
    elif fault == "missing-artifact":
        sandbox.store.path("snapshots", good).unlink()
    elif fault == "digest":
        sandbox.store.path("snapshots", good).write_text("{}")
    else:
        invalid = make(3, unavailable=fault == "unavailable")
        if fault == "schema":
            invalid["schema"] = "unsupported"
        sandbox.store.pointer("last-display-valid", sandbox.store.put("snapshots", invalid))
    before = contents(sandbox.store)
    with pytest.raises((ValueError, OSError)):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True])
def test_missing_latest_pointer_can_select_valid_fallback(sandbox, login):
    good = sandbox.store.save_snapshot(snapshot(1))
    (sandbox.store.root / "latest-observed.json").unlink()
    result, status = invoke(sandbox, login=login)
    assert status == 0 and result["snapshot_digest"] == good
    assert sandbox.diagnostic["fallback_reason"] == "latest-pointer-missing"
    assert not (sandbox.store.root / "latest-observed.json").exists()


@pytest.mark.parametrize("login", [False, True])
def test_no_pointers_refuses(sandbox, login):
    with pytest.raises(ValueError, match="no saved desktop"):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.calls == []


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("same", ["latest", "fallback"])
def test_default_fallback_skips_current_instance(sandbox, login, apply, same):
    good = sandbox.store.save_snapshot(
        snapshot(1, boot="current-boot" if same == "fallback" else "saved-boot")
    )
    sandbox.store.save_snapshot(
        snapshot(2, boot="current-boot" if same == "latest" else "saved-boot", unavailable=True)
    )
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=login, apply=apply)
    assert status == 0 and result["status"] == "same-compositor-instance"
    assert result == {
        "status": "same-compositor-instance",
        "snapshot_digest": good,
        "skipped": True,
    }
    assert sandbox.diagnostic["source_pointer"] == "last-display-valid"
    assert "capture" not in sandbox.calls and "lock" not in sandbox.calls
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("explicit", [False, True])
def test_login_valid_same_instance_still_skips(sandbox, explicit):
    key = sandbox.store.save_snapshot(snapshot(1, boot="current-boot"))
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=True, explicit=key if explicit else None, apply=True)
    assert status == 0 and result == {
        "status": "same-compositor-instance",
        "snapshot_digest": key,
        "skipped": True,
    }
    assert sandbox.calls == ["ready", "identity"]
    assert contents(sandbox.store) == before


def test_explicit_display_invalid_same_instance_login_preserves_skip(sandbox):
    key = sandbox.store.save_snapshot(snapshot(1, boot="current-boot", unavailable=True))
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=True, explicit=key, apply=True)
    assert status == 0 and result == {
        "status": "same-compositor-instance",
        "snapshot_digest": key,
        "skipped": True,
    }
    assert sandbox.diagnostic is None
    assert sandbox.calls == ["ready", "identity"] and contents(sandbox.store) == before


@pytest.mark.parametrize("reference", [999, True, 1.0, None, "1"])
def test_invalid_latest_workspace_reference_refuses_fallback(sandbox, reference):
    sandbox.store.save_snapshot(snapshot(1))
    invalid = snapshot(2, unavailable=True)
    invalid["windows"][0]["workspace_id"] = reference
    sandbox.store.save_snapshot(invalid)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="workspace reference"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


def test_active_display_with_missing_workspace_is_not_display_fallback(sandbox):
    sandbox.store.save_snapshot(snapshot(1))
    invalid = snapshot(2)
    invalid["windows"][0]["workspace_id"] = 999
    sandbox.store.save_snapshot(invalid)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="workspace reference"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
@pytest.mark.parametrize("unavailable", [False, True], ids=["display", "no-display"])
def test_incoherent_latest_selects_valid_desktop_of_the_same_instance(sandbox, login, unavailable):
    good = sandbox.store.save_snapshot(incoherent_family_snapshot(1))
    latest = sandbox.store.save_snapshot(
        incoherent_family_snapshot(2, unavailable=unavailable, coherent=False)
    )
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=login)
    assert status == 0 and result["status"] == "dry-run"
    assert result["snapshot_digest"] == good
    assert sandbox.diagnostic == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-incoherent",
    }
    assert [(w["window_id"], w["argv"]) for w in result["windows"]] == [(1, ["fabricated-app"])]
    assert result["effects"] == [] and result["protected_window_ids"] == [900]
    assert sandbox.store.pointer("latest-observed") == latest
    assert all(contents(sandbox.store)[p] == data for p, data in before.items())


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize(
    "field,other",
    [
        ("boot_id", "older-instance"),
        ("niri_socket", "/run/user/1000/another-niri.sock"),
        ("socket_inode", 12),
        ("socket_device", 23),
    ],
)
def test_incoherent_latest_never_selects_another_instance(sandbox, login, field, other):
    older = incoherent_family_snapshot(1)
    older["identity"][field] = other
    sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(incoherent_family_snapshot(2, coherent=False))
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="another Niri instance"):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
@pytest.mark.parametrize("apply", [False, True])
def test_incoherent_latest_of_the_running_instance_skips(sandbox, login, apply):
    sandbox.current = incoherent_family_snapshot(900, boot="current-boot")
    good = sandbox.store.save_snapshot(incoherent_family_snapshot(1, boot="current-boot"))
    sandbox.store.save_snapshot(incoherent_family_snapshot(2, boot="current-boot", coherent=False))
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=login, apply=apply)
    assert status == 0 and result == {
        "status": "same-compositor-instance",
        "snapshot_digest": good,
        "skipped": True,
    }
    assert "capture" not in sandbox.calls and "lock" not in sandbox.calls
    assert contents(sandbox.store) == before


def test_incoherent_latest_without_valid_desktop_refuses(sandbox):
    sandbox.store.save_snapshot(incoherent_family_snapshot(1, coherent=False))
    with pytest.raises(ValueError, match="no display-valid saved desktop"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == []


@pytest.mark.parametrize("fault", ["missing", "corrupt", "address"])
def test_explicit_artifact_errors_never_fall_back(sandbox, fault):
    sandbox.store.save_snapshot(snapshot(1))
    key = sandbox.store.put("snapshots", snapshot(2))
    if fault == "missing":
        sandbox.store.path("snapshots", key).unlink()
    elif fault == "corrupt":
        sandbox.store.path("snapshots", key).write_text("{}")
    else:
        key = "../not-an-address"
    with pytest.raises((ValueError, OSError)):
        invoke(sandbox, explicit=key, apply=True)
    assert sandbox.calls == []


@pytest.mark.parametrize("explicit", [False, True])
def test_manual_valid_same_instance_is_not_newly_blocked(sandbox, explicit):
    key = sandbox.store.save_snapshot(snapshot(1, boot="current-boot"))
    result, status = invoke(sandbox, explicit=key if explicit else None)
    assert status == 0 and result["status"] == "dry-run"
    assert result["snapshot_digest"] == key and result["effects"] == []


def test_readiness_recomputed_not_cached_display_label(sandbox):
    good = sandbox.store.save_snapshot(snapshot(1))
    latest = snapshot(2, unavailable=True)
    latest["display"] = {"ready": True, "reasons": []}
    sandbox.store.save_snapshot(latest)
    result, status = invoke(sandbox)
    assert status == 0 and result["snapshot_digest"] == good


def test_login_fallback_readiness_timeout_preserved(sandbox):
    sandbox.store.save_snapshot(snapshot(1))
    sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    sandbox.ready_after = float("inf")
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="Niri did not become ready"):
        invoke(sandbox, login=True, apply=True)
    assert sandbox.clock == 60.0 and sandbox.calls == ["ready"] * 61
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True])
def test_fallback_identity_error_cannot_authorize_restore(sandbox, monkeypatch, login):
    sandbox.store.save_snapshot(snapshot(1))
    sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    before = contents(sandbox.store)

    def interrupted():
        raise OSError("fabricated identity refusal")

    monkeypatch.setattr(probe, "compositor_identity", interrupted)
    with pytest.raises(OSError, match="identity refusal"):
        invoke(sandbox, login=login, apply=True)
    assert "capture" not in sandbox.calls and "lock" not in sandbox.calls
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True])
def test_selected_fallback_still_meets_the_unresolved_attempt_fence(sandbox, monkeypatch, login):
    good = sandbox.store.save_snapshot(snapshot(1))
    sandbox.store.save_snapshot(snapshot(2, unavailable=True))
    before = contents(sandbox.store)

    def fenced(identity, *, effectful=True):
        # Effect admission (operation_lock -> require_clear) refuses an unresolved attempt.
        assert effectful is True
        sandbox.calls.append("fenced")
        raise ValueError("fabricated unresolved history refusal")

    monkeypatch.setattr(reopen.locks, "operation_lock", fenced)
    with pytest.raises(ValueError, match="unresolved history"):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.diagnostic["snapshot_digest"] == good
    assert "fenced" in sandbox.calls and "capture" not in sandbox.calls
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
def test_explicit_incoherent_snapshot_keeps_prior_refusal_or_login_skip(sandbox, login):
    sandbox.store.save_snapshot(incoherent_family_snapshot(1))
    # Explicit selection retains the old identity contract, even without a socket path.
    key = sandbox.store.save_snapshot(snapshot(2, boot="current-boot", coherent=False))
    before = contents(sandbox.store)
    if login:
        result, status = invoke(sandbox, explicit=key, login=True, apply=True)
        assert status == 0 and result == {
            "status": "same-compositor-instance",
            "snapshot_digest": key,
            "skipped": True,
        }
    else:
        with pytest.raises(ValueError, match="display-valid"):
            invoke(sandbox, explicit=key, apply=True)
    assert sandbox.diagnostic is None
    assert "capture" not in sandbox.calls and "lock" not in sandbox.calls
    assert contents(sandbox.store) == before


@pytest.mark.parametrize("unavailable", [False, True])
@pytest.mark.parametrize("coherence", ["missing", None, 0, 1, "false", "", [], {}])
def test_incoherent_fallback_requires_explicit_false(sandbox, coherence, unavailable):
    sandbox.store.save_snapshot(incoherent_family_snapshot(1))
    latest = incoherent_family_snapshot(2, unavailable=unavailable)
    if coherence == "missing":
        del latest["coherent"]
    else:
        latest["coherent"] = coherence
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="coherent"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


IDENTITY_FAULTS = [
    (field, fault)
    for field in ("boot_id", "niri_socket", "socket_inode", "socket_device")
    for fault in (
        ["missing", None, True, False, 42, 1.0, [], {}, "", "   ", "bad\x00identity"]
        if field in {"boot_id", "niri_socket"}
        else ["missing", None, True, False, 11.0, "11", [], {}, -1]
    )
]


@pytest.mark.parametrize("side", ["latest", "fallback", "both"])
@pytest.mark.parametrize("field,fault", IDENTITY_FAULTS)
def test_incoherent_fallback_requires_complete_typed_identities(sandbox, side, field, fault):
    older = incoherent_family_snapshot(1)
    latest = incoherent_family_snapshot(2, coherent=False)
    for name, value in (("fallback", older), ("latest", latest)):
        if side not in {name, "both"}:
            continue
        if fault == "missing":
            del value["identity"][field]
        else:
            value["identity"][field] = fault
    sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="identity|another Niri instance"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


@pytest.mark.parametrize("other", [True, 1.0, None])
def test_incoherent_fallback_does_not_discard_or_coerce_extra_metadata(sandbox, other):
    older = incoherent_family_snapshot(1)
    latest = incoherent_family_snapshot(2, coherent=False)
    older["identity"]["extra"] = 1
    if other is not None:
        latest["identity"]["extra"] = other
    sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="another Niri instance"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


def test_incoherent_fallback_does_not_normalize_socket_paths(sandbox):
    older = incoherent_family_snapshot(1)
    older["identity"]["niri_socket"] = "/run/user/1000/./niri.wayland-1.4242.sock"
    sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(incoherent_family_snapshot(2, coherent=False))
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="another Niri instance"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
def test_incoherent_fallback_preserves_61_window_desktop(sandbox, login):
    older = incoherent_family_snapshot(1)
    older["identity"] = {
        "boot_id": "a1111111-2222-4333-8444-555555555555",
        "niri_socket": "/run/user/1000/niri.wayland-1.4242.sock",
        "socket_inode": 123456789,
        "socket_device": 27,
        "extra": {"producer": "fabricated", "generation": 1},
    }
    older["captured_at"] = "2026-10-29T12:00:00+00:00"
    older["finished_at"] = "2026-10-29T12:00:02+00:00"
    older["niri_version"] = {"compositor": "fabricated", "cli": "fabricated"}
    older["outputs"] = [
        {
            "name": "FAKE",
            "make": "Fabricated",
            "model": "Display",
            "current_mode": 0,
            "modes": [{"width": 2560, "height": 1440, "refresh_rate": 60000}],
            "logical": {"x": 0, "y": 0, "width": 2560, "height": 1440, "scale": 1.0},
        }
    ]
    older["processes"] = [
        {
            "pid": 4242,
            "ppid": 1,
            "start_ticks": 123456,
            "exe": "/fabricated/bin/fabricated-app",
            "exe_sha256": "a" * 64,
            "exe_inode": 987654,
            "exe_device": 2049,
            "cgroup": "/fabricated/app.scope",
        }
    ]
    older["process_inventory"] = [{"pid": 4242, "ppid": 1, "start_ticks": 123456}]
    older["inventory_complete"] = True
    older["workspaces"] = [
        {"id": i, "idx": i, "output": "FAKE", "is_focused": i == 1} for i in range(1, 6)
    ]
    older["windows"] = [
        {
            **deepcopy(older["windows"][0]),
            "id": i,
            "pid": 4242,
            "app_id": "fabricated-app",
            "workspace_id": (i - 1) // 13 + 1,
            "is_focused": i == 1,
            "is_floating": False,
            "layout": {
                "pos_in_scrolling_layout": [(i - 1) % 13 + 1, 1],
                "tile_size": [900.0, 1400.0],
                "window_size": [888.0, 1388.0],
            },
        }
        for i in range(1, 62)
    ]
    latest = deepcopy(older)
    latest["coherent"] = False
    latest["captured_at"] = "2026-10-29T12:15:00+00:00"
    latest["finished_at"] = "2026-10-29T12:15:02+00:00"
    latest["warnings"] = ["fabricated-process-unavailable:ProcessLookupError"]
    good = sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    result, status = invoke(sandbox, login=login)
    assert status == 0 and result["status"] == "dry-run"
    assert result["snapshot_digest"] == good
    assert [(w["window_id"], w["argv"]) for w in result["windows"]] == [
        (i, ["fabricated-app"]) for i in range(1, 62)
    ]
    assert sandbox.diagnostic == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-incoherent",
    }
    assert result["effects"] == [] and result["protected_window_ids"] == [900]
    assert all(contents(sandbox.store)[p] == data for p, data in before.items())


@pytest.mark.parametrize("login", [False, True], ids=["manual", "login"])
@pytest.mark.parametrize("suffix", [".restore", ".permit"])
def test_incoherent_fallback_still_refused_by_real_history_fence(
    sandbox, tmp_path, monkeypatch, login, suffix
):
    good = sandbox.store.save_snapshot(incoherent_family_snapshot(1))
    sandbox.store.save_snapshot(incoherent_family_snapshot(2, coherent=False))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setattr(reopen.locks, "runtime_root", lambda: runtime)
    monkeypatch.setattr(reopen.locks, "operation_lock", sandbox.operation_lock)
    identity = sandbox.current["identity"]
    with sandbox.operation_lock(identity, effectful=False):
        marker = reopen.locks.fence_path(identity).with_suffix(suffix)
        marker.write_text("{")  # A record refuses effects whatever it holds.
        marker.chmod(0o600)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="fences this compositor"):
        invoke(sandbox, login=login, apply=True)
    assert sandbox.diagnostic["snapshot_digest"] == good
    assert sandbox.diagnostic["fallback_reason"] == "latest-incoherent"
    assert "capture" not in sandbox.calls
    assert contents(sandbox.store) == before and marker.read_text() == "{"


@pytest.mark.parametrize("field", ["socket_inode", "socket_device"])
@pytest.mark.parametrize("pin", [0, 2**256], ids=["zero", "very-large"])
def test_incoherent_fallback_accepts_nonnegative_integer_pin_boundaries(sandbox, field, pin):
    older = incoherent_family_snapshot(1)
    latest = incoherent_family_snapshot(2, coherent=False)
    older["identity"][field] = latest["identity"][field] = pin
    good = sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    result, status = invoke(sandbox)
    assert status == 0 and result["status"] == "dry-run"
    assert result["snapshot_digest"] == good
    assert [(w["window_id"], w["argv"]) for w in result["windows"]] == [(1, ["fabricated-app"])]
    assert sandbox.diagnostic == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-incoherent",
    }
    assert result["effects"] == [] and result["protected_window_ids"] == [900]
    assert all(contents(sandbox.store)[p] == data for p, data in before.items())


@pytest.mark.parametrize("container", ["object", "array"])
@pytest.mark.parametrize("alias", [True, 1.0], ids=["bool-vs-int", "float-vs-int"])
def test_incoherent_fallback_rejects_nested_extra_metadata_aliases(sandbox, container, alias):
    older = incoherent_family_snapshot(1)
    latest = incoherent_family_snapshot(2, coherent=False)
    older["identity"]["extra"] = {
        "nested": {"value": 1} if container == "object" else [{"value": 1}]
    }
    latest["identity"]["extra"] = {
        "nested": {"value": alias} if container == "object" else [{"value": alias}]
    }
    sandbox.store.save_snapshot(older)
    sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    with pytest.raises(ValueError, match="another Niri instance"):
        invoke(sandbox, apply=True)
    assert sandbox.calls == [] and contents(sandbox.store) == before


def test_incoherent_fallback_identity_object_key_order_is_irrelevant(sandbox, monkeypatch):
    from niri_desktop_continuity.restore_selection import select_snapshot

    older = incoherent_family_snapshot(1)
    older["identity"]["extra"] = {"first": 1, "nested": {"a": True, "b": [2, 3]}}
    latest = incoherent_family_snapshot(2, coherent=False)
    latest["identity"] = dict(reversed(list(older["identity"].items())))
    latest["identity"]["extra"] = {"nested": {"b": [2, 3], "a": True}, "first": 1}
    good = sandbox.store.save_snapshot(older)
    bad = sandbox.store.save_snapshot(latest)
    before = contents(sandbox.store)
    values = {good: older, bad: latest}
    observed = {}

    def read_preserving_order(kind, key):
        # Store normally sorts object keys; retain distinct orders at selection's own boundary.
        assert kind == "snapshots"
        value = deepcopy(values[key])
        observed[key] = (
            list(value["identity"]),
            list(value["identity"]["extra"]),
            list(value["identity"]["extra"]["nested"]),
        )
        return value

    monkeypatch.setattr(sandbox.store, "get", read_preserving_order)
    selected = select_snapshot(sandbox.store)
    assert selected.metadata() == {
        "source_pointer": "last-display-valid",
        "snapshot_digest": good,
        "fallback_reason": "latest-incoherent",
    }
    assert [w["id"] for w in selected.snapshot["windows"]] == [1]
    assert all(a != b for a, b in zip(observed[good], observed[bad], strict=True))
    assert sandbox.calls == [] and contents(sandbox.store) == before
