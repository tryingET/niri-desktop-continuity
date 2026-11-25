"""Resolve a manual shorthand, never schedule a restore or select by recency."""

from __future__ import annotations

import hmac
import os
import re
import subprocess

from .autostart import RESTORE
from .model import digest
from .probe import compositor_identity
from .store import HEX, raw, strict_json

ID = re.compile(r"[0-9a-f]{32}\Z")
REFUSED = "No verified deferred capture for this login. Check this boot's restore service result."


def remember(store, key, identity):
    # Manual deferral still retains the snapshot, but does not impersonate the login unit.
    invocation = os.environ.get("INVOCATION_ID", "")
    if ID.fullmatch(invocation):
        store.pointer("last-deferred", key, login={"invocation": invocation, "identity": identity})
    else:
        store.pointer("last-deferred", key)


def completed_invocation():
    expected = {
        "LoadState": "loaded",
        "ActiveState": "inactive",
        "SubState": "dead",
        "ConditionResult": "yes",
        "Result": "success",
        "ExecMainStatus": "0",
    }
    cmd = [
        "systemctl",
        "--user",
        "show",
        f"{RESTORE}.service",
        "--no-pager",
        "--property=" + ",".join((*expected, "InvocationID")),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=True)
    props = dict(line.split("=", 1) for line in r.stdout.splitlines())
    invocation = props.pop("InvocationID", "")
    if props != expected or not ID.fullmatch(invocation) or invocation == "0" * 32:
        raise ValueError(REFUSED)
    return invocation


def resolve(store):
    try:
        data, _ = raw(store.root / "last-deferred.json")
        record = strict_json(data)
        expected = {"identity": compositor_identity(), "invocation": completed_invocation()}
        if set(record) != {"snapshot_digest", "login"} or not hmac.compare_digest(
            digest(record["login"]), digest(expected)
        ):
            raise ValueError(REFUSED)
        key = record["snapshot_digest"]
        if not isinstance(key, str) or not HEX.fullmatch(key):
            raise ValueError(REFUSED)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        raise ValueError(REFUSED) from None
    # Ordinary explicit-digest selection checks the immutable snapshot itself. Never use latest.
    return key
