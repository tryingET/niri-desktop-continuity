"""Session identity deduplication and targeted post-launch presence confirmation for restore."""

from __future__ import annotations

import os
from collections import deque
from pathlib import Path

from . import launch_sessions
from .sleep_continuity import resolve_recipe_session_key

SESSION_KINDS = {"claude", "pi", "nodecode", "agy", "declared"}
SESSION_CONFIRM_POLL_INTERVAL = 0.25
MAX_DESCENDANTS = 512


def _inner_command(argv: object) -> list[str]:
    """Command executed inside a terminal wrapper (after `-e`), or raw argv."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        return []
    if "-e" in argv:
        pos = argv.index("-e")
        return list(argv[pos + 1 :])
    return list(argv)


def _flag_value(cmd: list[str], flag: str) -> str | None:
    prefix = f"{flag}="
    for idx, token in enumerate(cmd):
        if token == flag and idx + 1 < len(cmd):
            candidate = cmd[idx + 1]
            if candidate and not candidate.startswith("-"):
                return candidate
        elif token.startswith(prefix):
            candidate = token[len(prefix) :]
            if candidate and not candidate.startswith("-"):
                return candidate
    return None


def session_identity(recipe: dict) -> tuple[str, str] | None:
    """Canonical `(kind, session_id)` for a native agent session recipe, independent of wrapper."""
    if not isinstance(recipe, dict):
        return None
    kind = recipe.get("kind")
    if kind not in SESSION_KINDS or kind == "declared":
        return None
    explicit_id = recipe.get("session_id")
    if isinstance(explicit_id, str) and explicit_id:
        return (kind, explicit_id)
    explicit_key = recipe.get("session_key")
    if isinstance(explicit_key, str) and ":" in explicit_key:
        adapter, _, sid = explicit_key.partition(":")
        if adapter == kind and sid:
            return (kind, sid)
    # Backward-compatible fallback for captures written before native session_id was recorded.
    cmd = _inner_command(recipe.get("argv"))
    if not cmd:
        return None
    if kind == "claude":
        sid = _flag_value(cmd, "--resume")
        return ("claude", sid) if sid else None
    if kind == "agy":
        sid = _flag_value(cmd, "--conversation")
        return ("agy", sid) if sid else None
    if kind == "nodecode":
        for idx, token in enumerate(cmd):
            if token == "resume" and idx + 1 < len(cmd):
                candidate = cmd[idx + 1]
                if candidate and not candidate.startswith("-"):
                    return ("nodecode", candidate)
    return None


def declared_identity(recipe: dict) -> tuple[str | None, tuple[str, ...]] | None:
    """Wrapper-independent `(cwd, inner_command)` identity for `declared` recipes."""
    if not isinstance(recipe, dict) or recipe.get("kind") != "declared":
        return None
    cmd = _inner_command(recipe.get("argv"))
    if not cmd:
        return None
    cwd = recipe.get("cwd") if isinstance(recipe.get("cwd"), str) else None
    return (cwd, tuple(cmd))


def _iter_recipes(current_windows: list[dict]):
    for window in current_windows:
        recipe = window.get("reopen")
        for item in [recipe, *((recipe or {}).get("extra") or [])] if recipe else []:
            if isinstance(item, dict):
                yield window, item


def live_session_identities(current_windows: list[dict]) -> set[tuple[str, str]]:
    """Native `(kind, session_id)` pairs currently open on the live desktop."""
    found: set[tuple[str, str]] = set()
    for _, item in _iter_recipes(current_windows):
        ident = session_identity(item)
        if ident is not None:
            found.add(ident)
    return found


def live_declared_identities(
    current_windows: list[dict],
) -> set[tuple[str | None, tuple[str, ...]]]:
    """Normalized `declared` identities currently open on the live desktop."""
    found: set[tuple[str | None, tuple[str, ...]]] = set()
    for _, item in _iter_recipes(current_windows):
        ident = declared_identity(item)
        if ident is not None:
            found.add(ident)
    return found


def live_session_keys(current_windows: list[dict]) -> dict[str, set[int]]:
    """Map canonical managed session keys currently observed live -> set of live window IDs."""
    found: dict[str, set[int]] = {}
    for window, item in _iter_recipes(current_windows):
        wid = window.get("id")
        key, error = resolve_recipe_session_key(item)
        if key is not None and error is None and isinstance(wid, int):
            found.setdefault(key, set()).add(wid)
    return found


def _read_start_ticks(pid: int, *, proc_root: Path, uid: int) -> int | None:
    proc_dir = proc_root / str(pid)
    try:
        if proc_dir.stat().st_uid != uid:
            return None
        raw = (proc_dir / "stat").read_text()
        fields = raw[raw.rindex(")") + 2 :].split()
        return int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def _descendants_via_stat_scan(
    root_pid: int, *, proc_root: Path, uid: int, max_nodes: int
) -> list[int]:
    children: dict[int, list[int]] = {}
    try:
        entries = list(os.scandir(proc_root))
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            pid = int(entry.name)
            raw = (proc_root / entry.name / "stat").read_text()
            fields = raw[raw.rindex(")") + 2 :].split()
            ppid = int(fields[1])
            children.setdefault(ppid, []).append(pid)
        except (OSError, ValueError, IndexError):
            continue
    seen = {root_pid}
    out: list[int] = []
    queue = deque([root_pid])
    while queue and len(out) < max_nodes:
        cur = queue.popleft()
        for child in sorted(children.get(cur, ())):
            if child in seen:
                continue
            seen.add(child)
            out.append(child)
            queue.append(child)
            if len(out) >= max_nodes:
                break
    return out


def descendant_pids(
    root_pid: int,
    *,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
    max_nodes: int = MAX_DESCENDANTS,
) -> list[int]:
    """Same-user descendant PIDs of `root_pid`, using `/proc/<pid>/task/*/children` when present."""
    owner = os.getuid() if uid is None else uid
    try:
        if (proc_root / str(root_pid)).stat().st_uid != owner:
            return []
    except OSError:
        return []
    seen = {root_pid}
    out: list[int] = []
    queue = deque([root_pid])
    while queue and len(out) < max_nodes:
        cur = queue.popleft()
        task_dir = proc_root / str(cur) / "task"
        try:
            tids = list(task_dir.iterdir())
        except OSError:
            continue
        for tid_dir in tids:
            children_file = tid_dir / "children"
            try:
                raw = children_file.read_text()
            except FileNotFoundError:
                if tid_dir.exists():
                    # Kernel without CONFIG_PROC_CHILDREN: fall back to a single-pass stat scan.
                    return _descendants_via_stat_scan(
                        root_pid, proc_root=proc_root, uid=owner, max_nodes=max_nodes
                    )
                continue
            except OSError:
                continue
            for token in raw.split():
                if not token.isdecimal():
                    continue
                child = int(token)
                if child in seen:
                    continue
                try:
                    if (proc_root / str(child)).stat().st_uid != owner:
                        continue
                except OSError:
                    continue
                seen.add(child)
                out.append(child)
                queue.append(child)
                if len(out) >= max_nodes:
                    break
    return out


def observe_window_session_keys(
    desktop,
    window_ids: set[int],
    *,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
) -> tuple[set[int], dict[str, set[int]]]:
    """Inspect only the specified live windows' process trees for managed session presence."""
    owner = os.getuid() if uid is None else uid
    present = {
        w["id"]: w
        for w in desktop.windows()
        if isinstance(w.get("id"), int) and w["id"] in window_ids
    }
    matched: dict[str, set[int]] = {}
    for wid, win in present.items():
        root_pid = win.get("pid")
        if not isinstance(root_pid, int) or root_pid <= 0:
            continue
        before_ticks = _read_start_ticks(root_pid, proc_root=proc_root, uid=owner)
        if before_ticks is None:
            continue
        tree = [root_pid, *descendant_pids(root_pid, proc_root=proc_root, uid=owner)]
        for candidate in tree:
            sess = launch_sessions.pi_session(candidate)
            if sess is None:
                continue
            key, error = resolve_recipe_session_key(sess)
            if (
                key is not None
                and error is None
                and _read_start_ticks(root_pid, proc_root=proc_root, uid=owner) == before_ticks
            ):
                matched.setdefault(key, set()).add(wid)
    return set(present), matched


def confirm_session_identity(
    desktop,
    observe_keys,
    arrived: list[dict],
    session_key: str,
    deadline: float,
    *,
    poll_interval: float = SESSION_CONFIRM_POLL_INTERVAL,
) -> bool:
    """Wait within the launch budget for the arrived window's native session_key to appear."""
    arrived_ids = {w["id"] for w in arrived}
    while True:
        live_ids, keys = observe_keys(arrived_ids)
        if arrived_ids <= keys.get(session_key, set()):
            return True
        if not (arrived_ids <= live_ids):
            return False
        remaining = deadline - desktop.monotonic()
        if remaining <= 0:
            return False
        desktop.sleep(min(poll_interval, remaining))
