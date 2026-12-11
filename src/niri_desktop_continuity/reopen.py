"""Reopen a saved desktop: launch each app once, adopt only its new windows, rebuild the layout.

This is the 0.1.2 restorer with its three defects fixed: one launch per saved app instance (never a
second launch after a wait), only new windows of the launched app are adopted (never an unrelated
window), and agents are never relaunched from their command line (see launch.py). Every app follows
the same rule; routes.py says where it is launched from. Windows open before restore are never moved.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from . import operation_lock as locks
from . import probe, routes, sleep_claims
from .launch import refusal
from .model import now, readiness, require_snapshot
from .reopen_collect import collect
from .reopen_layout import arrange_workspace, confirm_workspace_moves, layout_of, rename_workspace
from .reopen_sessions import (
    SESSION_CONFIRM_POLL_INTERVAL,
    SESSION_KINDS,
    confirm_session_identity,
    declared_identity,
    live_declared_identities,
    live_session_identities,
    live_session_keys,
    observe_window_session_keys,
    session_identity,
)
from .sleep_continuity import (
    DEFAULT_WAKE_PENDING_TTL_SEC,
    SUPPORTED_SLEEP_ADAPTERS,
    SleepJournalState,
    acquire_wake_claim,
    load_sleep_journal,
    resolve_recipe_session_key,
)

RESTORE_SCHEMA = "desktop-continuity.restore-receipt.v1"
SPAWN_TIMEOUT = 25.0
TERMINAL_KINDS = {"shell", "command", *SESSION_KINDS}
# Earlier controlled restores started Ghostty without the user's configuration; drop that.
LOSSY_TERMINAL_FLAGS = {"--config-default-files=false"}
# niri spawns from its own working directory. An application captured with a relative path
# (`electron .`) starts in its saved one; `exec` keeps its command line exactly as recorded.
CHDIR_EXEC = 'cd -- "$1" && shift && exec "$@"'


def logind_locked() -> bool:
    """Whether logind says the user's active session is locked; unknown counts as unlocked.

    Niri ignores spawn requests while a screen locker runs, so nothing launched then would appear.
    """

    def ask(*args):
        result = subprocess.run(
            ["loginctl", *args], capture_output=True, text=True, timeout=3, check=False
        )
        return result.stdout if result.returncode == 0 else ""

    try:
        for line in ask("list-sessions", "--no-legend").splitlines():
            fields = line.split()
            if len(fields) < 2 or fields[1] != str(os.getuid()):
                continue
            values = ask("show-session", fields[0], "-p", "Active", "-p", "LockedHint")
            if "Active=yes" in values.split() and "LockedHint=yes" in values.split():
                return True
    except (OSError, subprocess.SubprocessError):
        return False
    return False


session_locked = logind_locked  # tests replace this, never the real logind


def terminal_argv(argv: list[str]) -> list[str]:
    """Each saved terminal window is its own Ghostty process, with the user's own configuration."""
    end = argv.index("-e") if "-e" in argv else len(argv)
    head = [a for a in argv[1:end] if a not in LOSSY_TERMINAL_FLAGS]
    if not any(a.startswith("--gtk-single-instance") for a in head):
        head.insert(0, "--gtk-single-instance=false")
    return [argv[0], *head, *argv[end:]]


def spawn_argv(group: dict) -> list[str]:
    argv, cwd = list(group["argv"]), group.get("cwd")
    if group["kind"] == "app" and isinstance(cwd, str) and os.path.isdir(cwd):
        return ["sh", "-c", CHDIR_EXEC, "sh", cwd, *argv]
    return argv


def saved_slots(snapshot: dict) -> list[dict]:
    """One slot per saved window, plus one per session found in its extra terminal tabs."""
    workspaces = {item["id"]: item for item in snapshot["workspaces"]}
    slots = []
    for window in sorted(snapshot["windows"], key=lambda item: item["id"]):
        recipe = window.get("reopen") or {"kind": "unknown", "argv": [], "reason": "no-recipe"}
        workspace = workspaces.get(window.get("workspace_id")) or {}
        column, tile = layout_of(window)
        slot = {
            "window_id": window["id"],
            "app_id": window.get("app_id"),
            "pid": window.get("pid"),
            "recipe": recipe,
            "saved_workspace_idx": workspace.get("idx"),
            "saved_workspace_name": workspace.get("name"),
            "column": column,
            "tile": tile,
            "width": ((window.get("layout") or {}).get("tile_size") or [None])[0],
            "floating": bool(window.get("is_floating")),
            "floating_position": (window.get("layout") or {}).get("tile_pos_in_workspace_view"),
        }
        slots.append(slot)
        for extra in recipe.get("extra") or []:
            slots.append(
                {**slot, "recipe": extra, "window_id": None, "extra_of": window["id"]}
                | {"column": None, "tile": 1, "width": None, "floating": False}
            )
    return slots


def live_session_argvs(current_windows: list[dict]) -> set[str]:
    found = set()
    for window in current_windows:
        recipe = window.get("reopen")
        for item in [recipe, *((recipe or {}).get("extra") or [])] if recipe else []:
            if isinstance(item, dict) and item.get("kind") in SESSION_KINDS:
                found.add(json.dumps(item.get("argv"), sort_keys=True))
    return found


def _observe_keys_from_full(observe) -> tuple[set[int], dict[str, set[int]]]:
    live_windows = observe()["windows"]
    live_ids = {w["id"] for w in live_windows if isinstance(w.get("id"), int)}
    return live_ids, live_session_keys(live_windows)


def _sleep_suppression(
    kind: str | None, recipe: dict, sleep_journal: SleepJournalState | None
) -> tuple[str | None, str | None, str | None]:
    """Return `(session_key, status, reason)` when sleep intent or identity blocks launch."""
    if kind not in SUPPORTED_SLEEP_ADAPTERS:
        return None, None, None
    session_key, identity_error = resolve_recipe_session_key(recipe)
    if sleep_journal is None:
        return session_key, None, None
    if sleep_journal.error is not None:
        return session_key, "sleep-intent-ambiguous", "sleep-journal-unreadable"
    if identity_error is not None or session_key is None:
        return None, "sleep-intent-ambiguous", identity_error or "session-key-unresolved"
    entry = sleep_journal.active_by_key.get(session_key)
    if entry is None:
        return session_key, None, None
    state = entry["state"]
    if state == "sleeping":
        return session_key, "sleeping", "session-asleep"
    if state == "closing":
        return session_key, "sleep-intent-ambiguous", "sleep-close-pending"
    if state == "waking":
        return session_key, "wake-in-progress", "session-waking"
    return session_key, None, None


def plan(
    snapshot: dict,
    current_windows: list[dict],
    *,
    entries=None,
    users=None,
    sleep_journal: SleepJournalState | None = None,
) -> dict:
    """Pure: which groups launch, from where, and where each saved slot goes."""
    require_snapshot(snapshot)
    entries = routes.desktop_entries() if entries is None else entries
    users = routes.user_routes() if users is None else users
    slots = saved_slots(snapshot)
    known = sorted(
        {
            s["saved_workspace_idx"]
            for s in slots
            if s["recipe"].get("kind") != "unknown" and s["saved_workspace_idx"] is not None
        }
    )
    mapping = {idx: position for position, idx in enumerate(known, 1)}
    spare = len(known) + 1  # windows without a known saved place go to one new last workspace
    for slot in slots:
        slot["target_workspace_idx"] = mapping.get(slot["saved_workspace_idx"], spare)
        if slot["target_workspace_idx"] == spare:
            slot["column"] = None
    slots.sort(
        key=lambda s: (
            s["target_workspace_idx"],
            s["column"] is None,
            s["column"] or 0,
            s["tile"],
            s["window_id"] or 0,
        )
    )
    open_sessions = live_session_argvs(current_windows)
    open_keys = live_session_keys(current_windows)
    open_identities = live_session_identities(current_windows)
    open_declared = live_declared_identities(current_windows)
    seen_session_keys: set[str] = set()
    running = {w.get("app_id") for w in current_windows if w.get("app_id")}
    instances = Counter(
        app_id
        for app_id, _ in {
            (s["app_id"], s["pid"]) for s in slots if s["recipe"].get("kind") == "app"
        }
    )
    groups, by_instance = [], {}
    for slot in slots:
        recipe, kind = slot["recipe"], slot["recipe"].get("kind")
        session_key, sleep_status, sleep_reason = _sleep_suppression(kind, recipe, sleep_journal)
        if session_key is not None:
            slot["session_key"] = session_key
        slot_identity = session_identity(recipe)
        slot_declared = declared_identity(recipe)
        is_open = (
            (session_key is not None and session_key in open_keys)
            or (slot_identity is not None and slot_identity in open_identities)
            or (slot_declared is not None and slot_declared in open_declared)
            or (
                kind in SESSION_KINDS
                and slot_identity is None
                and slot_declared is None
                and json.dumps(recipe.get("argv"), sort_keys=True) in open_sessions
            )
        )
        if (reason := refusal(recipe)) is not None:
            slot["status"] = "not-reopened"
            slot["reason"] = reason
        elif sleep_status == "sleep-intent-ambiguous":
            slot["status"] = sleep_status
            slot["reason"] = sleep_reason
        elif session_key is not None and session_key in seen_session_keys:
            slot["status"] = "sleep-intent-ambiguous"
            slot["reason"] = "duplicate-session-key"
        elif is_open:
            if session_key is not None:
                seen_session_keys.add(session_key)
            slot["status"] = "already-open"
        elif sleep_status is not None:
            if session_key is not None:
                seen_session_keys.add(session_key)
            slot["status"] = sleep_status
            slot["reason"] = sleep_reason
        elif kind in TERMINAL_KINDS:
            group = {
                "kind": "terminal",
                "app_id": slot["app_id"],
                "route": "terminal",
                "argv": terminal_argv(recipe["argv"]),
                "cwd": None,
                "slots": [slot],
            }
            if session_key is not None:
                seen_session_keys.add(session_key)
                group["session_key"] = session_key
            groups.append(group)
        elif kind == "app":
            instance = (slot["app_id"], slot["pid"] or json.dumps(recipe["argv"]))
            if instance in by_instance:
                by_instance[instance]["slots"].append(slot)
                continue
            group = {"kind": "app", "app_id": slot["app_id"], "slots": [slot]}
            found = routes.route(
                slot["app_id"],
                recipe,
                single_instance=instances[slot["app_id"]] == 1,
                entries=entries,
                users=users,
            )
            group.update(found or {"skip": "no-route"})  # shown in the dry run even when skipped
            if slot["app_id"] in running:
                group["skip"] = "already-running"  # never a second instance, never its windows
            by_instance[instance] = group
            groups.append(group)
        else:
            slot["status"] = "not-reopened"
            slot["reason"] = f"unsupported-kind:{kind}"
    for number, group in enumerate(groups, 1):
        for slot in group["slots"]:
            slot["group"] = number
    names = {
        mapping[s["saved_workspace_idx"]]: s["saved_workspace_name"]
        for s in slots
        if s["saved_workspace_idx"] in mapping and s["saved_workspace_name"]
    }
    return {
        "slots": slots,
        "groups": groups,
        "workspace_names": names,
        "protected_window_ids": sorted(w["id"] for w in current_windows),
        "unknown_workspace_idx": spare
        if any(s["target_workspace_idx"] == spare for s in slots)
        else None,
    }


def row(slot: dict, group: dict | None) -> dict:
    record = {k: v for k, v in slot.items() if k not in {"recipe", "pid"}}
    recipe = slot["recipe"]
    record["kind"] = recipe.get("kind")
    record["argv"] = group["argv"] if group and group.get("argv") else recipe.get("argv")
    if recipe.get("kind") == "unknown":
        if isinstance(recipe.get("agent"), str) and recipe["agent"]:
            record["agent"] = recipe["agent"]
        if isinstance(recipe.get("cwd"), str) and recipe["cwd"]:
            record["cwd"] = recipe["cwd"]
    if group:
        record["route"] = group.get("route")
    return record


def reopen(
    store,
    snapshot_key: str,
    desktop,
    *,
    apply: bool,
    observe=None,
    spawn_timeout: float = SPAWN_TIMEOUT,
    workspace_only: bool = False,
    entries=None,
    users=None,
    sleep_journal_path: Path | None = None,
    claims_dir: Path | None = None,
    wake_now=None,
) -> dict:
    """observe() is a full capture of the current desktop (with recipes); desktop is Niri IPC."""
    snapshot = store.get("snapshots", snapshot_key)
    if not readiness(snapshot)["ready"]:
        raise ValueError("saved snapshot is not display-valid; refusing to reopen from it")
    custom_observe = observe is not None
    full_observe = observe or probe.capture
    confirm_observe = (
        (lambda _wids: _observe_keys_from_full(full_observe))
        if custom_observe
        else (lambda wids: observe_window_session_keys(desktop, wids))
    )
    journal_path = sleep_journal_path or sleep_claims.default_sleep_journal_path()
    wake_dir = claims_dir or sleep_claims.wake_claims_dir()
    now_epoch = wake_now or (lambda: int(time.time()))
    if apply and session_locked():
        raise ValueError(
            "the session is locked: Niri would not launch anything; unlock and run again"
        )
    source = snapshot.get("identity")
    if apply and isinstance(source, dict):
        # The lock below covers the running compositor; this source may come from an earlier one.
        locks.require_clear(source)
    identity = probe.compositor_identity()
    # A record of the retired strict engine blocks --apply; a dry run only serializes.
    with locks.operation_lock(identity, effectful=apply):
        current = full_observe()
        sleep_journal = load_sleep_journal(journal_path)
        the_plan = plan(
            snapshot,
            current["windows"],
            entries=entries,
            users=users,
            sleep_journal=sleep_journal,
        )
        subscribe = getattr(desktop, "window_wake", None)
        listen = apply and subscribe and any(not g.get("skip") for g in the_plan["groups"])
        with subscribe(identity["niri_socket"]) if listen else nullcontext(None) as wake:
            return _run(
                store,
                snapshot_key,
                desktop,
                current,
                the_plan,
                apply,
                spawn_timeout,
                workspace_only,
                wake,
                observe=full_observe,
                confirm_observe=confirm_observe,
                journal_path=journal_path,
                claims_dir=wake_dir,
                wake_now=now_epoch,
            )


def _run(
    store,
    snapshot_key,
    desktop,
    current,
    the_plan,
    apply,
    spawn_timeout,
    workspace_only,
    wake,
    *,
    observe,
    confirm_observe,
    journal_path: Path,
    claims_dir: Path,
    wake_now,
) -> dict:
    receipt = {
        "schema": RESTORE_SCHEMA,
        "snapshot_digest": snapshot_key,
        "started_at": now(),
        "apply": apply,
        "placement": "workspaces" if workspace_only else "exact",
        "protected_window_ids": the_plan["protected_window_ids"],
        "unknown_workspace_idx": the_plan["unknown_workspace_idx"],
        "groups": len(the_plan["groups"]),
        "windows": [],
        "effects": [],
        "status": "dry-run",
    }
    groups = {id(s): g for g in the_plan["groups"] for s in g["slots"]}
    failures = 0
    if not apply:
        for slot in the_plan["slots"]:
            group = groups.get(id(slot))
            record = row(slot, group)
            record.setdefault("status", (group or {}).get("skip") or "planned")
            receipt["windows"].append(record)
        return finish(store, receipt, snapshot_key, 0)
    protected = set(the_plan["protected_window_ids"])
    known = set(protected)
    focus = next((w["id"] for w in current["windows"] if w.get("is_focused")), None)
    placed: dict[int, list[dict]] = {}
    records = {id(s): row(s, groups.get(id(s))) for s in the_plan["slots"]}
    failures = sum(
        1
        for s in the_plan["slots"]
        if s.get("status") in {"not-reopened", "sleep-intent-ambiguous", "wake-in-progress"}
    )
    blocked_apps = {}
    timings = receipt["group_timings_ms"] = []
    try:
        for number, group in enumerate(the_plan["groups"], 1):
            if group.get("skip"):
                for slot in group["slots"]:
                    records[id(slot)]["status"] = group["skip"]
                failures += len(group["slots"]) if group["skip"] == "no-route" else 0
                continue
            if prior := blocked_apps.get(group["app_id"]):
                for slot in group["slots"]:
                    records[id(slot)]["status"] = prior
                failures += len(group["slots"])
                continue
            lease = None
            session_key = group.get("session_key")
            if session_key is not None:
                claim = acquire_wake_claim(
                    session_key,
                    owner="niri-desktop-continuity",
                    claims_dir=claims_dir,
                    now_epoch=wake_now(),
                )
                if claim.status != "acquired" or claim.lease is None:
                    for slot in group["slots"]:
                        records[id(slot)]["status"] = claim.reason or "wake-claim-error"
                    failures += len(group["slots"])
                    continue
                lease = claim.lease
            clear_lease_on_exit = True
            try:
                if lease is not None:
                    fresh_journal = load_sleep_journal(journal_path)
                    slot_recipe = group["slots"][0]["recipe"]
                    _, fresh_status, fresh_reason = _sleep_suppression(
                        slot_recipe.get("kind"), slot_recipe, fresh_journal
                    )
                    if fresh_status is not None:
                        for slot in group["slots"]:
                            records[id(slot)]["status"] = fresh_status
                            records[id(slot)]["reason"] = fresh_reason
                        if fresh_status != "sleeping":
                            failures += len(group["slots"])
                        continue
                    # Reconcile live native session residency under the lease before dispatch.
                    fresh_live = observe()
                    if session_key in live_session_keys(fresh_live["windows"]):
                        for slot in group["slots"]:
                            records[id(slot)]["status"] = "already-open"
                        continue
                start = desktop.monotonic()
                before = desktop.windows()
                # IDs seen before this launch cannot belong to it, even if their app ID matches.
                protected.update(w["id"] for w in before if w["id"] not in known)
                known.update(protected)
                if group["kind"] == "app" and any(
                    w["id"] in protected and w.get("app_id") == group["app_id"] for w in before
                ):
                    for slot in group["slots"]:
                        records[id(slot)]["status"] = "already-running"
                    continue
                dispatch = desktop.monotonic()
                timing = {"group": number, "prelaunch_ms": round(1000 * (dispatch - start))}
                timings.append(timing)
                if lease is not None:
                    now_ts = wake_now()
                    ttl = max(int(spawn_timeout) + 5, DEFAULT_WAKE_PENDING_TTL_SEC)
                    lease.mark_pending(now_ts + ttl, now_epoch=now_ts)
                    # Once pending is persisted and spawn is attempted, keep pending on ambiguity.
                    clear_lease_on_exit = False
                for slot in group["slots"]:
                    records[id(slot)]["status"] = "launch-outcome-unknown"
                desktop.spawn(spawn_argv(group))  # exactly once per group, never again
                receipt["effects"].append(
                    {"action": "spawn", "group": number, "route": group["route"], "at": now()}
                )
                for slot in group["slots"]:
                    records[id(slot)]["status"] = "placement-unconfirmed"
                launched = desktop.monotonic()
                timing["spawn_ms"] = round(1000 * (launched - dispatch))
                arrived, excess = collect(
                    desktop,
                    known,
                    group["app_id"],
                    len(group["slots"]),
                    spawn_timeout,
                    wake,
                    timing,
                )
                collected = desktop.monotonic()
                timing["collect_ms"] = round(1000 * (collected - launched))
                known.update(w["id"] for w in arrived)
                if excess:
                    for slot in group["slots"]:
                        records[id(slot)]["status"] = "ambiguous-windows"
                    blocked_apps[group["app_id"]] = "skipped-after-ambiguity"
                    protected.update(w["id"] for w in arrived)
                    failures += len(group["slots"])
                    continue
                if lease is not None and arrived:
                    # Confirm arrived window carries the exact native session_key before moving
                    # or clearing the pending wake claim. Wait within the launch budget for the
                    # hosted session to publish presence; a miss isolates to this slot only.
                    confirm_start = desktop.monotonic()
                    confirmed = confirm_session_identity(
                        desktop,
                        confirm_observe,
                        arrived,
                        session_key,
                        launched + spawn_timeout,
                        poll_interval=SESSION_CONFIRM_POLL_INTERVAL,
                    )
                    timing["confirm_ms"] = round(1000 * (desktop.monotonic() - confirm_start))
                    if not confirmed:
                        for slot in group["slots"]:
                            records[id(slot)]["status"] = "session-identity-unconfirmed"
                            records[id(slot)]["reason"] = "session-identity-unconfirmed"
                        protected.update(w["id"] for w in arrived)
                        failures += len(group["slots"])
                        continue
                if len(arrived) == len(group["slots"]):
                    clear_lease_on_exit = True
                placing = desktop.monotonic()
                for slot, window in zip(group["slots"], arrived):
                    record = records[id(slot)]
                    record["restored_window_id"] = window["id"]
                    target = str(slot["target_workspace_idx"])
                    desktop.action(
                        "move-window-to-workspace",
                        "--window-id",
                        str(window["id"]),
                        "--focus",
                        "false",
                        target,
                    )
                    receipt["effects"].append(
                        {
                            "action": "move-window-to-workspace",
                            "window_id": window["id"],
                            "index": target,
                        }
                    )
                    if not workspace_only:
                        record["status"] = "placed"
                    placed.setdefault(slot["target_workspace_idx"], []).append(record)
                if len(arrived) < len(group["slots"]):
                    # A delayed first launch must not fill a later launch of the same app.
                    blocked_apps[group["app_id"]] = "skipped-after-shortfall"
                for slot in group["slots"][len(arrived) :]:
                    records[id(slot)]["status"] = "not-detected"
                    failures += 1
                timing["place_ms"] = round(1000 * (desktop.monotonic() - placing))
            finally:
                if lease is not None:
                    try:
                        if clear_lease_on_exit:
                            lease.clear()
                    finally:
                        lease.release()
        arranging = desktop.monotonic()
        if workspace_only and placed:
            failures += confirm_workspace_moves(desktop, placed)
        for idx in sorted(placed) if not workspace_only else ():
            wid = arrange_workspace(desktop, idx, placed[idx], receipt["effects"])
            if name := the_plan["workspace_names"].get(idx):
                rename_workspace(desktop, idx, wid, name, receipt["effects"])
        if (
            not workspace_only
            and focus is not None
            and any(w["id"] == focus for w in desktop.windows())
        ):
            desktop.action("focus-window", "--id", str(focus))
        receipt["arrange_ms"] = round(1000 * (desktop.monotonic() - arranging))
        receipt["status"] = "reopened" if not failures else "reopened-partially"
    except Exception as exc:  # noqa: BLE001 - the receipt must record any interruption
        receipt["status"] = "interrupted"
        receipt["error_type"] = type(exc).__name__
        receipt["error"] = str(exc)
    receipt["protected_window_ids"] = sorted(protected)
    receipt["event_wakes"] = wake.wakes if wake else 0
    receipt["event_stream"] = getattr(wake, "status", "not-subscribed")
    receipt["windows"] = [records[id(s)] for s in the_plan["slots"]]
    return finish(store, receipt, snapshot_key, failures)


def finish(store, receipt: dict, snapshot_key: str, failures: int) -> dict:
    for record in receipt["windows"]:
        record.setdefault("status", "planned" if not receipt["apply"] else "not-attempted")
    receipt["failures"] = failures
    receipt["finished_at"] = now()
    key = store.put("receipts", receipt)
    if receipt["status"].startswith("reopened"):
        store.pointer("last-reopened", snapshot_key)
    return {"receipt_digest": key, **receipt}
