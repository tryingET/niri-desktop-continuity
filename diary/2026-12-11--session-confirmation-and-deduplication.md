---
summary: "Phase-B session confirmation, wrapper-independent session deduplication, and unannounced-agent diagnostics."
---

# Managed-session confirmation and wrapper-independent deduplication (0.5.1–0.5.2)

## Problem observed

1. **Container vs. payload readiness race (`0.5.1`):** For managed terminal sessions (`pi`),
   `reopen_collect.collect()` returns as soon as Niri maps the new terminal window, before the
   hosted session finishes starting and writing its presence record. A single synchronous
   `observe()` immediately after window map missed slow-starting sessions, set
   `status="ambiguous-windows"`, and tripped `blocked_apps[app_id] = "skipped-after-ambiguity"`,
   blocking all remaining windows of the same terminal host (`com.mitchellh.ghostty`).
2. **Wrapper-sensitive `already-open` matching (`0.5.2`):** Non-managed `SESSION_KINDS`
   (`nodecode`, `claude`, `agy`, `declared`) matched live windows by comparing the full terminal
   wrapper `argv` as JSON. Any drift in `--working-directory`, terminal binary path, window title
   flags, or optional session flags (`agy --model`) prevented `already-open` matching on re-run.
3. **Full-desktop polling overhead and timing attribution (`0.5.2`):** Polling full
   `probe.capture()` during managed-session confirmation scanned the entire compositor and `/proc`
   on every interval, and `place_ms` included confirmation wait time.
4. **Dropped diagnostics on unannounced agents (`0.5.2`):** `terminal_recipe()` called
   `unknown_recipe(reason)` without forwarding the detected `agent` name or working directory,
   leaving unannounced-agent rows opaque in offline previews and result pages.

## Changes

- Extracted `reopen_sessions.py` for canonical `(kind, session_id)` extraction across `claude`,
  `pi`, `nodecode`, and `agy` (with backward-compatible inner-command parsing after `-e` for older
  captures, plus normalized `(cwd, inner_command)` matching for `declared`), and targeted
  single-window presence confirmation via `/proc/<pid>/task/*/children` (with a same-user `/proc`
  stat-scan fallback when `children` is absent).
- Preserved `session_id` in `claude_session`, `nodecode_session`, and `agy_session`.
- Bounded post-launch session confirmation within the remaining `spawn_timeout` budget, failing
  fast when the arrived window closes, isolating misses to `status="session-identity-unconfirmed"`
  on that slot without poisoning `blocked_apps`, and recording `place_ms` strictly after
  confirmation.
- Retained `agent` and `cwd` (never `argv` or prompts) on `unknown` unannounced-agent recipes and
  rendered them as muted diagnostic detail in `map_preview` and `reopen_report`.
