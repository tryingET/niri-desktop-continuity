"""Durable resumable session checkpoint handles and managed-agent eligibility assessment.

First proof slice: manages the `pi` agent continuity adapter. Ordinary shells, foreground commands,
unknown descendants, unsupported agents and unconfirmed checkpoints are excluded with explicit
veto reasons. Nothing here kills processes, closes windows or mutates Studio's sleep journal.
"""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from . import launch, launch_sessions
from .session_metadata import session_record
from .sleep_claims import (
    ACTIVE_SLEEP_STATES as ACTIVE_SLEEP_STATES,
)
from .sleep_claims import (
    DEFAULT_WAKE_PENDING_TTL_SEC as DEFAULT_WAKE_PENDING_TTL_SEC,
)
from .sleep_claims import (
    STUDIO_JOURNAL_SCHEMA as STUDIO_JOURNAL_SCHEMA,
)
from .sleep_claims import (
    SleepJournalState as SleepJournalState,
)
from .sleep_claims import (
    WakeClaimAcquisition as WakeClaimAcquisition,
)
from .sleep_claims import (
    WakeClaimLease as WakeClaimLease,
)
from .sleep_claims import (
    acquire_wake_claim as acquire_wake_claim,
)
from .sleep_claims import (
    canonical_session_key as canonical_session_key,
)
from .sleep_claims import (
    default_sleep_journal_path as default_sleep_journal_path,
)
from .sleep_claims import (
    fnv1a_64 as fnv1a_64,
)
from .sleep_claims import (
    is_clean_abs_path as is_clean_abs_path,
)
from .sleep_claims import (
    is_valid_adapter as is_valid_adapter,
)
from .sleep_claims import (
    is_valid_session_id as is_valid_session_id,
)
from .sleep_claims import (
    load_sleep_journal as load_sleep_journal,
)
from .sleep_claims import (
    open_trusted_dir_fd,
)
from .sleep_claims import (
    validate_session_handle as validate_session_handle,
)
from .sleep_claims import (
    wake_claim_filename as wake_claim_filename,
)
from .sleep_claims import (
    wake_claims_dir as wake_claims_dir,
)
from .store import strict_json

SLEEP_CHECKPOINT_SCHEMA = "desktop-continuity.session-checkpoint.v1"
SUPPORTED_SLEEP_ADAPTERS = frozenset({"pi"})
MAX_CHECKPOINT_BYTES = 16 * 1024 * 1024


def pi_checkpoint_path_from_argv(argv: object) -> str | None:
    """Extract the single unambiguous `--session <abs_path>` from a `pi` resume argv."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        return None
    if Path(argv[0]).name.lower() != "pi":
        return None
    found: list[str] = []
    idx = 1
    while idx < len(argv):
        token = argv[idx]
        if token == "--":
            break
        if token == "--session":
            if idx + 1 >= len(argv):
                return None
            found.append(argv[idx + 1])
            idx += 2
            continue
        if token.startswith("--session="):
            found.append(token.split("=", 1)[1])
            idx += 1
            continue
        idx += 1
    if len(found) != 1 or not is_clean_abs_path(found[0]):
        return None
    return found[0]


def _extract_terminal_command_argv(recipe_argv: object) -> list[str] | None:
    if not isinstance(recipe_argv, list) or not recipe_argv:
        return None
    if not all(isinstance(a, str) and a for a in recipe_argv):
        return None
    if "-e" in recipe_argv:
        pos = recipe_argv.index("-e")
        return recipe_argv[pos + 1 :] if pos + 1 < len(recipe_argv) else None
    return recipe_argv


def resolve_recipe_session_key(recipe: dict) -> tuple[str | None, str | None]:
    """Return `(canonical_session_key, error_reason)` for a managed adapter recipe.

    Non-managed kinds return `(None, None)`. Managed kinds fail closed on missing, malformed,
    conflicting session identity or invalid resume target.
    """
    if not isinstance(recipe, dict):
        return None, None
    kind = recipe.get("kind")
    if kind not in SUPPORTED_SLEEP_ADAPTERS:
        return None, None

    raw_key = recipe.get("session_key")
    raw_id = recipe.get("session_id")
    parsed_from_key: str | None = None
    if raw_key is not None:
        if not isinstance(raw_key, str) or ":" not in raw_key:
            return None, "session-identity-malformed"
        adapter, _, sid = raw_key.partition(":")
        if adapter != kind or not is_valid_session_id(sid):
            return None, "session-identity-malformed"
        parsed_from_key = sid

    parsed_from_id: str | None = None
    if raw_id is not None:
        if not is_valid_session_id(raw_id):
            return None, "session-identity-malformed"
        parsed_from_id = raw_id

    if parsed_from_key is not None and parsed_from_id is not None:
        if parsed_from_key != parsed_from_id:
            return None, "session-identity-conflict"
    resolved_id = parsed_from_key or parsed_from_id
    if resolved_id is None:
        return None, "session-key-unresolved"

    # Bind the managed key to a valid, unambiguous resume target in argv.
    cmd_argv = _extract_terminal_command_argv(recipe.get("argv"))
    if kind == "pi" and pi_checkpoint_path_from_argv(cmd_argv) is None:
        return None, "resume-target-invalid"

    return f"{kind}:{resolved_id}", None


def recipe_session_key(recipe: dict) -> str | None:
    key, error = resolve_recipe_session_key(recipe)
    return key if error is None else None


def verify_flushed_jsonl_checkpoint(path_str: str, *, expected_session_id: str) -> dict | None:
    """Verify an owner-only, symlink-free, complete Pi JSONL checkpoint matching session_id."""
    if not is_clean_abs_path(path_str) or not is_valid_session_id(expected_session_id):
        return None
    target = Path(path_str)
    if not target.name:
        return None
    try:
        dir_fd = open_trusted_dir_fd(target.parent, create=False, require_private_leaf=False)
    except (OSError, ValueError):
        return None
    try:
        fd = os.open(
            target.name,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY | os.O_CLOEXEC,
            dir_fd=dir_fd,
        )
    except OSError:
        return None
    finally:
        os.close(dir_fd)

    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or (info.st_mode & 0o077) != 0
            or info.st_size <= 0
            or info.st_size > MAX_CHECKPOINT_BYTES
        ):
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            total += len(block)
            if total > MAX_CHECKPOINT_BYTES:
                return None
            chunks.append(block)
        after = os.fstat(fd)
    except OSError:
        return None
    finally:
        os.close(fd)

    if (
        total != info.st_size
        or after.st_size != info.st_size
        or after.st_mtime_ns != info.st_mtime_ns
    ):
        return None
    data = b"".join(chunks)
    if not data.endswith(b"\n"):
        return None
    lines = data.splitlines()
    if not lines:
        return None
    for index, raw_line in enumerate(lines):
        if not raw_line.strip():
            return None
        try:
            obj = strict_json(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        if not isinstance(obj, dict):
            return None
        if index == 0:
            if obj.get("type") != "session" or obj.get("id") != expected_session_id:
                return None

    return {
        "checkpoint_path": path_str,
        "checkpoint_sha256": hashlib.sha256(data).hexdigest(),
        "checkpoint_size": total,
        "checkpoint_mtime_ns": info.st_mtime_ns,
        "checkpoint_records": len(lines),
        "checkpoint_confirmed": True,
    }


def _verify_producer_flush_attestation(presence_record: dict, checkpoint: dict) -> bool:
    """Require explicit producer flush confirmation bound to the verified checkpoint generation."""
    if presence_record.get("checkpointFlushed") is not True:
        return False
    attested_path = presence_record.get("checkpointPath")
    if attested_path is not None and attested_path != checkpoint["checkpoint_path"]:
        return False
    attested_sha = presence_record.get("checkpointSha256")
    attested_size = presence_record.get("checkpointSize")
    if attested_sha is not None:
        if not isinstance(attested_sha, str) or attested_sha != checkpoint["checkpoint_sha256"]:
            return False
    if attested_size is not None:
        if type(attested_size) is not int or attested_size != checkpoint["checkpoint_size"]:
            return False
    return attested_sha is not None or attested_size is not None


def assess_sleep_checkpoint(
    *,
    kind: str,
    pid: int | None,
    start_ticks: int | None,
    descendants_verified: bool,
    has_unknown_descendants: bool,
    presence_record: dict | None = None,
    recipe_reason: str | None = None,
    repo_key: str = "",
    workspace_name: str = "",
    window_id: int = 0,
) -> dict:
    """Assess whether a live terminal surface has a confirmed resumable sleep checkpoint.

    First proof slice supports only `pi`. Ordinary shells, foreground commands, unknown or
    unverified descendants, unsupported agents, missing process pins and unconfirmed checkpoints
    are excluded with explicit veto reasons.
    """
    vetoes: list[str] = []
    if not descendants_verified:
        vetoes.append("descendants-unverified")
    elif has_unknown_descendants:
        vetoes.append("unknown-descendant")
    if kind == "shell":
        vetoes.append("ordinary-shell")
    elif kind == "command":
        vetoes.append("foreground-command")
    elif kind == "unknown":
        vetoes.append(recipe_reason or "unknown-session")
    elif kind not in SUPPORTED_SLEEP_ADAPTERS:
        vetoes.append(f"unsupported-agent:{kind}")
    if vetoes:
        return {"eligible": False, "veto_reasons": vetoes, "handle": None}

    if type(pid) is not int or pid <= 0 or type(start_ticks) is not int or start_ticks <= 0:
        vetoes.append("missing-process-pin")
    if not isinstance(presence_record, dict):
        vetoes.append("missing-presence-record")
        return {"eligible": False, "veto_reasons": vetoes, "handle": None}
    if presence_record.get("pid") != pid:
        vetoes.append("pid-mismatch")
    rec_ticks = presence_record.get("startTicks")
    if rec_ticks is not None and rec_ticks != start_ticks:
        vetoes.append("start-ticks-mismatch")
    session_id = presence_record.get("sessionId") or presence_record.get("session_id")
    if not is_valid_session_id(session_id):
        vetoes.append("missing-session-id")
    cwd = presence_record.get("cwd")
    if not is_clean_abs_path(cwd):
        vetoes.append("invalid-cwd")
    resume_argv = presence_record.get("resumeArgv")
    checkpoint_path = pi_checkpoint_path_from_argv(resume_argv)
    if checkpoint_path is None:
        vetoes.append("invalid-resume-argv")
    if vetoes:
        return {"eligible": False, "veto_reasons": vetoes, "handle": None}

    checkpoint = verify_flushed_jsonl_checkpoint(checkpoint_path, expected_session_id=session_id)
    if checkpoint is None:
        return {"eligible": False, "veto_reasons": ["checkpoint-not-flushed"], "handle": None}
    if not _verify_producer_flush_attestation(presence_record, checkpoint):
        return {
            "eligible": False,
            "veto_reasons": ["checkpoint-flush-unconfirmed"],
            "handle": None,
        }

    try:
        base = validate_session_handle(
            {
                "adapter": "pi",
                "session_id": session_id,
                "session_key": f"pi:{session_id}",
                "cwd": cwd,
                "repo_key": repo_key,
                "workspace_name": workspace_name,
                "last_window_id": window_id,
            }
        )
    except ValueError:
        return {"eligible": False, "veto_reasons": ["non-canonical-handle"], "handle": None}

    handle = {
        "schema": SLEEP_CHECKPOINT_SCHEMA,
        **base,
        "resume_argv": list(resume_argv),
        **checkpoint,
    }
    return {"eligible": True, "veto_reasons": [], "handle": handle}


def assess_captured_surface(
    terminal_pid: int,
    inventory: list[dict],
    *,
    repo_key: str = "",
    workspace_name: str = "",
    window_id: int = 0,
) -> dict:
    """Bridge live terminal capture (`launch.terminal_sessions`) to sleep-checkpoint eligibility."""
    sessions = launch.terminal_sessions(terminal_pid, inventory)
    if len(sessions) != 1:
        return {
            "eligible": False,
            "veto_reasons": ["ambiguous-terminal-surfaces"],
            "handle": None,
        }
    session = sessions[0]
    kind = str(session.get("kind") or "unknown")
    by_pid = {item["pid"]: item for item in inventory}
    children = launch.children_index(inventory)
    shells = children.get(terminal_pid, [])
    if len(shells) != 1:
        return {
            "eligible": False,
            "veto_reasons": ["ambiguous-terminal-surfaces"],
            "handle": None,
        }
    tree = [shells[0], *launch.descendants(shells[0], children)]
    agent_pid = next(
        (p for p in tree if str(by_pid.get(p, {}).get("comm", "")).lower() == kind), None
    )
    if agent_pid is None and kind in SUPPORTED_SLEEP_ADAPTERS:
        return {"eligible": False, "veto_reasons": ["missing-process-pin"], "handle": None}
    has_unknown_desc = bool(agent_pid is not None and launch.descendants(agent_pid, children))
    start_ticks = by_pid.get(agent_pid, {}).get("start_ticks") if agent_pid is not None else None
    presence = (
        session_record(launch_sessions.pi_presence_root() / f"{agent_pid}.json")
        if kind == "pi" and agent_pid is not None
        else None
    )
    return assess_sleep_checkpoint(
        kind=kind,
        pid=agent_pid,
        start_ticks=start_ticks,
        descendants_verified=True,
        has_unknown_descendants=has_unknown_desc,
        presence_record=presence,
        recipe_reason=session.get("reason"),
        repo_key=repo_key,
        workspace_name=workspace_name,
        window_id=window_id,
    )
