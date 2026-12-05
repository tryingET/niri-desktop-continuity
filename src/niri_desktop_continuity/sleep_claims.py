"""Read-only Studio sleep-journal loading and shared per-session wake-claim leases.

Wire-compatible with Workspace Studio's C11/jansson implementation:
- Wake-claim dir: `$XDG_STATE_HOME/niri-desktop-continuity/wake-claims` (0700)
- Lock leaf: `<safe_max63>-<fnv1a64_hex16>.lock` (0600, O_NOFOLLOW, flock LOCK_EX|LOCK_NB, never unlinked)
- Claim JSON: `{"state":"active"|"pending"|"idle","owner":"...","session_key":"...","pid":...,"claimed_at":...,"pending_until":...}`
- Studio sleep journal: `$XDG_STATE_HOME/niri-navigator/sleep-journal.json` (`niri-studio-sleep-journal.v1`)

The per-session wake claim is the shared serialization point for both sleep-intent publication
and session launch (manual Wake or login restore).
"""

from __future__ import annotations

import errno
import fcntl
import hmac
import json
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from .store import default_root, strict_json

STUDIO_JOURNAL_SCHEMA = "niri-studio-sleep-journal.v1"
ACTIVE_SLEEP_STATES = frozenset({"closing", "sleeping", "waking"})
VALID_JOURNAL_STATES = frozenset({"closing", "sleeping", "waking", "aborted", "awake"})
VALID_CLAIM_STATES = frozenset({"idle", "active", "pending"})
DEFAULT_WAKE_PENDING_TTL_SEC = 30
MAX_JOURNAL_BYTES = 1024 * 1024
MAX_JOURNAL_ENTRIES = 1024
MAX_CLAIM_BYTES = 4096

_ADAPTER_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,30}\Z")
_SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,126}\Z")
_FNV1A_64_OFFSET = 14695981039346656037
_FNV1A_64_PRIME = 1099511628211
_FNV1A_64_MASK = 0xFFFFFFFFFFFFFFFF


def is_valid_adapter(adapter: object) -> bool:
    return isinstance(adapter, str) and _ADAPTER_RE.fullmatch(adapter) is not None


def is_valid_session_id(session_id: object) -> bool:
    return isinstance(session_id, str) and _SESSION_ID_RE.fullmatch(session_id) is not None


def is_clean_abs_path(value: object) -> bool:
    if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
        return False
    return all(part not in {".", ".."} for part in value.split("/"))


def canonical_session_key(adapter: str, session_id: str) -> str:
    if not is_valid_adapter(adapter):
        raise ValueError("invalid managed session adapter")
    if not is_valid_session_id(session_id):
        raise ValueError("invalid native session id")
    return f"{adapter}:{session_id}"


def validate_session_handle(handle: object) -> dict:
    """Validate durable native session handle fields matching Studio's journal contract."""
    if not isinstance(handle, dict):
        raise ValueError("session handle must be an object")
    adapter = handle.get("adapter")
    session_id = handle.get("session_id")
    session_key = handle.get("session_key")
    cwd = handle.get("cwd")
    repo_key = handle.get("repo_key", "")
    workspace_name = handle.get("workspace_name", "")
    last_window_id = handle.get("last_window_id", 0)
    expected_key = canonical_session_key(adapter, session_id)
    if not isinstance(session_key, str) or not hmac.compare_digest(session_key, expected_key):
        raise ValueError("session_key does not match canonical <adapter>:<session_id>")
    if not is_clean_abs_path(cwd):
        raise ValueError("session handle cwd must be a clean absolute path")
    if not isinstance(repo_key, str) or "\x00" in repo_key:
        raise ValueError("session handle repo_key must be a string")
    if not isinstance(workspace_name, str) or "\x00" in workspace_name:
        raise ValueError("session handle workspace_name must be a string")
    if type(last_window_id) is not int or last_window_id < 0:
        raise ValueError("session handle last_window_id must be a nonnegative integer")
    return {
        "adapter": adapter,
        "session_id": session_id,
        "session_key": expected_key,
        "cwd": cwd,
        "repo_key": repo_key,
        "workspace_name": workspace_name,
        "last_window_id": last_window_id,
    }


def open_trusted_dir_fd(directory: Path, *, create: bool, require_private_leaf: bool = True) -> int:
    """Traverse `/` -> `directory` via pinned dir_fds with O_NOFOLLOW; refuse any symlink."""
    text = str(directory)
    if not is_clean_abs_path(text):
        raise ValueError("directory path must be clean and absolute")
    parts = [part for part in text.split("/") if part]
    uid = os.getuid()
    cur = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for index, part in enumerate(parts):
            is_leaf = index == len(parts) - 1
            try:
                nxt = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=cur
                )
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=cur)
                except FileExistsError:
                    pass
                os.fsync(cur)
                nxt = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=cur
                )
            os.close(cur)
            cur = nxt
            info = os.fstat(cur)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("path component is not a directory")
            if is_leaf and require_private_leaf:
                if info.st_uid != uid or (info.st_mode & 0o777) != 0o700:
                    raise ValueError("leaf directory must be owner-only mode 0700")
            else:
                ok_anc = info.st_uid in {0, uid} and (
                    (info.st_mode & 0o022) == 0 or bool(info.st_mode & stat.S_ISVTX)
                )
                if not ok_anc:
                    raise ValueError("unsafe directory ancestry")
        return cur
    except Exception:
        os.close(cur)
        raise


def _check_private_regular_fd(fd: int, *, max_bytes: int) -> os.stat_result:
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or (info.st_mode & 0o077) != 0
    ):
        raise ValueError("file must be an owner-only single-link regular file")
    if info.st_size > max_bytes:
        raise ValueError("file exceeds maximum size bound")
    return info


# --- Studio sleep journal reader (read-only, fail-closed) ---


def default_sleep_journal_path() -> Path:
    """Resolve Studio's sleep-journal.json from XDG_STATE_HOME / HOME."""
    return default_root().parent / "niri-navigator" / "sleep-journal.json"


@dataclass(frozen=True)
class SleepJournalState:
    path: Path
    active_by_key: dict[str, dict]
    error: str | None = None

    def has_active_adapter(self, adapter: str) -> bool:
        return any(entry["handle"]["adapter"] == adapter for entry in self.active_by_key.values())


def _parse_journal_entry(item: object) -> dict:
    if not isinstance(item, dict):
        raise ValueError("sleep journal entry is not an object")
    state = item.get("state")
    if not isinstance(state, str) or state not in VALID_JOURNAL_STATES:
        raise ValueError("sleep journal entry has invalid state")
    window_id = item.get("window_id")
    if type(window_id) is not int or window_id <= 0:
        raise ValueError("sleep journal entry has invalid window_id")
    plan_id = item.get("plan_id")
    if not isinstance(plan_id, str) or not plan_id:
        raise ValueError("sleep journal entry missing plan_id")
    close_dispatched = item.get("close_dispatched", False)
    if type(close_dispatched) is not bool:
        raise ValueError("sleep journal entry has non-boolean close_dispatched")
    incarnation = item.get("compositor_incarnation", "")
    if not isinstance(incarnation, str) or (state == "closing" and not incarnation):
        raise ValueError("sleep journal closing entry missing compositor_incarnation")
    handle = validate_session_handle(item.get("handle"))
    return {
        "state": state,
        "close_dispatched": close_dispatched,
        "plan_id": plan_id,
        "compositor_incarnation": incarnation,
        "window_id": window_id,
        "handle": handle,
    }


def load_sleep_journal(path: Path | None = None) -> SleepJournalState:
    """Read Studio's sleep journal via pinned dir_fd; fail closed on trust or schema errors."""
    target = Path(path) if path is not None else default_sleep_journal_path()
    if not is_clean_abs_path(str(target)) or not target.name:
        return SleepJournalState(target, {}, "sleep journal path is invalid")
    try:
        dir_fd = open_trusted_dir_fd(target.parent, create=False, require_private_leaf=True)
    except FileNotFoundError:
        return SleepJournalState(target, {}, None)
    except (OSError, ValueError) as exc:
        return SleepJournalState(target, {}, f"sleep journal directory failed trust check: {exc}")

    try:
        try:
            fd = os.open(
                target.name,
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY | os.O_CLOEXEC,
                dir_fd=dir_fd,
            )
        except FileNotFoundError:
            return SleepJournalState(target, {}, None)
        except OSError as exc:
            return SleepJournalState(target, {}, f"cannot open sleep journal: {exc}")
    finally:
        os.close(dir_fd)

    try:
        info = _check_private_regular_fd(fd, max_bytes=MAX_JOURNAL_BYTES)
        if info.st_size <= 0:
            return SleepJournalState(target, {}, "sleep journal file is empty")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(MAX_JOURNAL_BYTES + 1)
        after = os.fstat(fd)
    except (OSError, ValueError) as exc:
        return SleepJournalState(target, {}, f"sleep journal read error: {exc}")
    finally:
        os.close(fd)

    if len(data) != info.st_size or after.st_size != info.st_size:
        return SleepJournalState(target, {}, "sleep journal changed during read")

    try:
        root = strict_json(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return SleepJournalState(target, {}, f"sleep journal JSON invalid: {exc}")

    if not isinstance(root, dict) or root.get("schema") != STUDIO_JOURNAL_SCHEMA:
        return SleepJournalState(target, {}, "sleep journal schema mismatch")
    entries = root.get("entries")
    if not isinstance(entries, list) or len(entries) > MAX_JOURNAL_ENTRIES:
        return SleepJournalState(target, {}, "sleep journal entries invalid or exceed capacity")

    active_by_key: dict[str, dict] = {}
    for raw_entry in entries:
        try:
            parsed = _parse_journal_entry(raw_entry)
        except ValueError as exc:
            return SleepJournalState(target, {}, str(exc))
        if parsed["state"] in ACTIVE_SLEEP_STATES:
            key = parsed["handle"]["session_key"]
            if key in active_by_key:
                return SleepJournalState(
                    target, {}, f"sleep journal has duplicate active entry for {key}"
                )
            active_by_key[key] = parsed
    return SleepJournalState(target, active_by_key, None)


# --- Shared per-session wake claim (wire-compatible with Studio flock + pending TTL) ---


def fnv1a_64(data: bytes) -> int:
    h = _FNV1A_64_OFFSET
    for byte in data:
        h ^= byte
        h = (h * _FNV1A_64_PRIME) & _FNV1A_64_MASK
    return h


def wake_claim_filename(session_key: str) -> str:
    """Deterministic lock leaf matching Studio's `<safe_max63>-<fnv1a64_hex16>.lock`."""
    if not isinstance(session_key, str) or not session_key or "\x00" in session_key:
        raise ValueError("session_key must be a non-empty string")
    raw = session_key.encode("utf-8")
    safe = "".join(
        chr(b) if (b < 128 and (chr(b).isalnum() or chr(b) in "-_.")) else "_" for b in raw[:63]
    )
    return f"{safe}-{fnv1a_64(raw):016x}.lock"


def wake_claims_dir() -> Path:
    """Resolve shared wake-claims dir from XDG_STATE_HOME / HOME (independent of snapshot store)."""
    return default_root() / "wake-claims"


def _write_claim_json(
    fd: int, *, state: str, owner: str, session_key: str, now_epoch: int, pending_until: int
) -> None:
    payload = (
        json.dumps(
            {
                "state": state,
                "owner": owner,
                "session_key": session_key,
                "pid": os.getpid(),
                "claimed_at": int(now_epoch),
                "pending_until": int(pending_until),
            },
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    written = 0
    while written < len(payload):
        step = os.write(fd, payload[written:])
        if step <= 0:
            raise OSError("short write on wake claim file")
        written += step
    os.fsync(fd)


def _validate_claim_payload(raw: bytes, expected_key: str) -> dict:
    obj = strict_json(raw.decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("claim payload is not an object")
    state = obj.get("state")
    if not isinstance(state, str) or state not in VALID_CLAIM_STATES:
        raise ValueError("claim state invalid")
    if obj.get("session_key") != expected_key:
        raise ValueError("claim session_key mismatch")
    if not isinstance(obj.get("owner"), str):
        raise ValueError("claim owner invalid")
    for field in ("pid", "claimed_at", "pending_until"):
        val = obj.get(field)
        if type(val) is not int or val < 0:
            raise ValueError(f"claim {field} invalid")
    if state == "pending" and obj["pending_until"] <= 0:
        raise ValueError("pending claim missing positive pending_until")
    return obj


class WakeClaimLease:
    """Active exclusive flock lease on one per-session wake claim. Never unlinks the lockfile."""

    def __init__(self, fd: int, session_key: str, owner: str, path: Path) -> None:
        self._fd: int | None = fd
        self.session_key = session_key
        self.owner = owner
        self.path = path

    def mark_pending(self, pending_until: int, *, now_epoch: int | None = None) -> None:
        if self._fd is None:
            raise ValueError("wake claim lease already released")
        now = int(time.time()) if now_epoch is None else int(now_epoch)
        _write_claim_json(
            self._fd,
            state="pending",
            owner=self.owner,
            session_key=self.session_key,
            now_epoch=now,
            pending_until=int(pending_until),
        )

    def clear(self) -> None:
        if self._fd is None:
            raise ValueError("wake claim lease already released")
        _write_claim_json(
            self._fd,
            state="idle",
            owner="",
            session_key=self.session_key,
            now_epoch=0,
            pending_until=0,
        )

    def release(self) -> None:
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@dataclass(frozen=True)
class WakeClaimAcquisition:
    status: str  # "acquired" | "busy" | "error"
    reason: str | None
    lease: WakeClaimLease | None


def acquire_wake_claim(
    session_key: str,
    *,
    owner: str = "niri-desktop-continuity",
    claims_dir: Path | None = None,
    now_epoch: int | None = None,
) -> WakeClaimAcquisition:
    """Acquire non-blocking exclusive per-session wake claim via pinned dir_fd."""
    directory = Path(claims_dir) if claims_dir is not None else wake_claims_dir()
    now = int(time.time()) if now_epoch is None else int(now_epoch)
    try:
        leaf = wake_claim_filename(session_key)
        dir_fd = open_trusted_dir_fd(directory, create=True, require_private_leaf=True)
    except (OSError, ValueError):
        return WakeClaimAcquisition("error", "wake-claim-error", None)

    fd = -1
    created_new = False
    try:
        try:
            fd = os.open(
                leaf,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dir_fd,
            )
            created_new = True
            os.fsync(dir_fd)
        except FileExistsError:
            fd = os.open(leaf, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    except OSError:
        return WakeClaimAcquisition("error", "wake-claim-error", None)
    finally:
        os.close(dir_fd)

    locked = False
    returned_lease = False
    try:
        _check_private_regular_fd(fd, max_bytes=MAX_CLAIM_BYTES)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError:
            return WakeClaimAcquisition("busy", "wake-claim-busy", None)

        info = _check_private_regular_fd(fd, max_bytes=MAX_CLAIM_BYTES)
        if not created_new:
            if info.st_size == 0:
                return WakeClaimAcquisition("error", "wake-claim-corrupt", None)
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, MAX_CLAIM_BYTES + 1)
            if len(raw) != info.st_size:
                return WakeClaimAcquisition("error", "wake-claim-corrupt", None)
            try:
                existing = _validate_claim_payload(raw, session_key)
            except (UnicodeDecodeError, ValueError):
                return WakeClaimAcquisition("error", "wake-claim-corrupt", None)
            if existing["state"] == "pending" and existing["pending_until"] > now:
                return WakeClaimAcquisition("busy", "wake-claim-pending", None)

        _write_claim_json(
            fd,
            state="active",
            owner=owner,
            session_key=session_key,
            now_epoch=now,
            pending_until=0,
        )
        lease = WakeClaimLease(fd, session_key, owner, directory / leaf)
        returned_lease = True
        return WakeClaimAcquisition("acquired", None, lease)
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno in {errno.EWOULDBLOCK, errno.EAGAIN}:
            return WakeClaimAcquisition("busy", "wake-claim-busy", None)
        return WakeClaimAcquisition("error", "wake-claim-error", None)
    finally:
        if not returned_lease and fd >= 0:
            if locked:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)
