"""Source selection and operator modes for ordinary restore; no automatic resume."""

from __future__ import annotations

import json
import sys


def run_restore(args, store):
    from .live_desktop import LiveDesktop
    from .probe import compositor_identity
    from .reopen import reopen
    from .restore_selection import select_snapshot

    defer = getattr(args, "defer", False)
    if defer and (not args.at_login or args.apply or args.workspace_only or args.no_open):
        raise ValueError(
            "--defer requires --at-login without --apply, --workspace-only or --no-open"
        )
    source = args.snapshot
    if getattr(args, "from_login", False):
        from .login_source import resolve

        if source is not None or args.at_login or defer:
            raise ValueError("--from-login conflicts with a digest, --at-login or --defer")
        source = resolve(store)
    desktop = LiveDesktop()
    selection = select_snapshot(store, source)
    key = selection.digest
    if selection.fallback_reason is not None:
        print(json.dumps(selection.metadata(), sort_keys=True), file=sys.stderr)
    if args.at_login:
        deadline = desktop.monotonic() + 60
        while not desktop.ready():
            if desktop.monotonic() >= deadline:
                raise ValueError("Niri did not become ready; nothing reopened")
            desktop.sleep(1.0)
        if args.apply:
            from .reopen import session_locked

            # Lock-on-login: wait for the unlock, since a locked session launches nothing.
            unlock = desktop.monotonic() + 600
            while session_locked():
                if desktop.monotonic() >= unlock:
                    raise ValueError("the session stayed locked for 10 minutes; nothing reopened")
                desktop.sleep(2.0)
    if args.at_login or selection.fallback_reason is not None:
        current = compositor_identity()
        if selection.same_instance(current):
            return {
                "status": "same-compositor-instance",
                "snapshot_digest": key,
                "skipped": True,
            }, 0
    if not 1 <= args.spawn_timeout <= 300:
        raise ValueError("spawn timeout must be 1..300 seconds")
    if defer:
        from .model import readiness

        if not readiness(selection.snapshot)["ready"]:
            raise ValueError("saved snapshot is not display-valid; refusing deferral")
        # Retention only. Nothing consumes this pointer as an instruction to execute.
        from .login_source import remember

        remember(store, key, current)
        return {
            "status": "deferred",
            "snapshot_digest": key,
            "desktop_effects": [],
            "automatic_resume": False,
        }, 0
    result = reopen(
        store,
        key,
        desktop,
        apply=args.apply,
        spawn_timeout=args.spawn_timeout,
        workspace_only=args.workspace_only,
    )
    if args.apply:
        from .reopen_report import write_report

        try:  # the run's result never depends on its page
            page = write_report(store, result["receipt_digest"])
        except (ValueError, OSError, KeyError, TypeError) as exc:
            result["report_error"] = str(exc)
        else:
            result["report"] = str(page)
            if args.no_open or args.workspace_only:
                result["report_open"] = "skipped"
            else:  # the last action: the page opening tells the user the run is over
                from .reopen_report import open_report

                result.update(open_report(desktop, page))
    return result, 0 if result["status"] in {"dry-run", "reopened"} else 2
