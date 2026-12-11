# Changelog

User-facing changes per release. Versions follow [semantic versioning](https://semver.org);
before 1.0, a minor release may change CLI output or saved-state formats, and its entry says how.
The release process is in [docs/release.md](docs/release.md).

## [0.5.2] - 2026-12-11

Makes ordinary restore idempotent across terminal wrapper drift, cuts post-launch confirmation
overhead on large desktops, and surfaces safe diagnostic context on unannounced coding agents.
Existing captures, recipes, and enabled systemd units remain compatible; no migration is needed.

### Fixed

- **Wrapper-independent `already-open` deduplication (`reopen_sessions`, `launch_sessions`):**
  - `claude_session`, `nodecode_session`, and `agy_session` now record `session_id` alongside `pi`.
  - Ordinary restore deduplicates live `claude`, `pi`, `nodecode`, and `agy` sessions by canonical
    `(kind, session_id)` rather than comparing the full terminal wrapper `argv`, with a
    backward-compatible fallback parsing the inner command after `-e` for older captures (and
    `(cwd, inner_command)` matching for `declared` recipes). Changing Ghostty binary paths,
    flags, working directories, or `agy --model` flags no longer causes duplicate sessions on
    re-restore.
- **Targeted single-window presence polling and truthful `place_ms` (`reopen_sessions`, `reopen`):**
  - Post-launch managed-session confirmation now inspects only the arrived window's process tree
    (via `/proc/<pid>/task/*/children`, with a same-user `/proc` stat-scan fallback) instead of
    running a full desktop `probe.capture()` on every poll interval.
  - `place_ms` in restore receipts now measures actual Niri placement time after confirmation
    instead of including `confirm_ms`.
- **Unannounced-agent diagnostics (`launch`, `map_preview`, `reopen_report`):**
  - Unannounced and unregistered agent recipes (`agent-session-unannounced`,
    `claude-session-unregistered`) now retain the detected `agent` name and working directory
    (`cwd`) — still with empty `argv` and no prompts — and display that context in offline preview
    and restore result pages.

## [0.5.1] - 2026-12-11

Fixes managed-session (`pi`) confirmation during ordinary restore so slow-starting sessions
confirm cleanly within the launch budget and an unconfirmed session never blocks subsequent
windows of the same terminal host. Existing captures, recipes, and enabled systemd units remain
compatible; no migration is needed.

### Fixed

- **Managed-session presence confirmation (`reopen`):**
  - After a newly spawned terminal window maps, restore now polls within the remaining
    `spawn_timeout` budget for the hosted session (`pi`) to publish its native presence instead of
    checking only once immediately after window arrival, and fails fast if the arrived window
    closes before announcing presence.
  - Unconfirmed session identity now records `session-identity-unconfirmed` on that slot only
    (leaving the arrived window `protected` and its wake claim `pending` until TTL) instead of
    setting `ambiguous-windows` and blocking all subsequent windows of `com.mitchellh.ghostty`
    with `skipped-after-ambiguity`.
- **Result page wording (`reopen_report`):**
  - `session-identity-unconfirmed` (including in legacy receipts recorded under
    `ambiguous-windows`) now explains that the window opened but the expected session did not
    announce itself in time, rather than reporting excess matching windows.

## [0.5.0] - 2026-12-05

Adds the shared per-session sleep-intent and wake-claim continuity contract (first proof slice:
`pi`) and hardens restore verification, metadata reads, and snapshot retention. Existing
non-`pi` captures and enabled systemd units remain compatible; legacy `pi` recipes without a
recorded `session_id` now fail closed as `session-key-unresolved` rather than launching without a
wake claim.

### Added

- **Shared sleep-intent and wake-claim contract (`sleep_continuity`, `sleep_claims`):**
  - First proof slice manages `pi` sessions by canonical `<adapter>:<session_id>` key, verifying
    flushed owner-only JSONL checkpoints (header, complete stream, trailing newline, symlink-free
    pinned directory traversal, and producer flush attestation) while excluding ordinary shells,
    foreground commands, unverified/unknown descendants, and unsupported agents with explicit veto
    reasons.
  - Ordinary restore reads Studio's sleep journal read-only from
    `$XDG_STATE_HOME/niri-navigator/sleep-journal.json` (`niri-studio-sleep-journal.v1`),
    suppresses `sleeping` sessions without failure, and keeps `closing`, `waking`, corrupt journal,
    and unresolved/conflicting identity states visible instead of replaying blindly.
  - Managed launches serialize on per-session `flock` + pending-TTL wake claims under
    `$XDG_STATE_HOME/niri-desktop-continuity/wake-claims`, reconcile live native session residency
    under the lease before dispatch, verify arrived window identity before moving or clearing
    pending, and retain pending claims on ambiguous or unconfirmed outcomes.
- `pi_session` and `terminal_recipe` now preserve `session_id` from Pi presence records.
- Result pages (`reopen_report`) explain sleep-suppressed, ambiguous-sleep, and wake-claim
  statuses with `nothing was launched`.

### Fixed

- Confirmed workspace-only placement outcomes and tolerated absent tile sizes during restore.
- Preserved preview sources during snapshot retention and rejected malformed restore pointers.
- Read optional agent metadata in bounded records without following symlinks.

## [0.4.0] - 2026-11-25

Exact restore remains the default. Existing captures and enabled units need no migration.

- `NDC restore` previews the capture retained by this login; `NDC restore --apply` reopens it.
  No copying a digest and no substitution of a newer timer capture.
- Serial restore now listens for Niri window events and rechecks the actual window list. If the
  stream is unavailable, it falls back to polling without dispatching a launch twice. Receipts
  include per-group timings. Restore protects windows seen before each launch, declines excess
  same-app candidates, and skips unnecessary column moves.
- `restore --apply --workspace-only` places windows on workspaces without reconstructing columns,
  renaming workspaces, refocusing the original window, or opening the report. It is **not** a
  guarantee that an app will not take focus or that a concurrent same-app launch is identifiable.
  Stay idle during apply.
- For uninterrupted typing at login, opt in with `autostart --enable --defer-restore`, repeating
  your existing retention and timer settings. The service retains the selected snapshot digest;
  it does not launch apps, move windows, or resume on its own. Preview and apply that **exact
  digest** later, when idle. See [the deferred-login instructions](README.md#start-working-at-login-reopen-later).

## [0.3.3] - 2026-11-21

Adds native Antigravity CLI (`agy`) session resume, multi-window Ghostty title/directory matching,
and refusal hardening for `env`-wrapped agent commands. Existing snapshots and systemd units stay
compatible; no migration is needed.

### Added

- **Antigravity CLI (`agy`) in Ghostty:** `capture` identifies each live `agy` process's
  conversation from the exclusive `FLOCK` presence lock it holds in
  `~/.gemini/antigravity-cli/presence/<id>.lock` (verified via `/proc/<pid>/fd` and `fdinfo`).
  Tabs reopen with `agy --conversation <id>` plus allowlisted session flags (`--model`, `--effort`,
  `--mode`, `--agent`, `--project`, `--add-dir`, `--sandbox`, `--dangerously-skip-permissions`,
  `--remote-agent`, `--remote-control`), never replaying `-i` / `--prompt-interactive` or `-p` /
  `--print` prompts. Without a verified lock, `agy` tabs fail closed as `agent-session-unannounced`.
- `hook agy` now has a built-in resume template (`agy --conversation {id}`), and `agy` is
  recognized in `SESSION_KINDS` (`already-open` matching) and preview legends.
- Multi-window Ghostty matching now reads `agy` conversation titles read-only from
  `~/.gemini/antigravity-cli/conversation_summaries.db` (stripped unless `--include-titles` is
  passed) and adds a second-pass path-boundary working-directory matcher for tabs whose window
  title shows their directory (`cwd` or `~/`).

### Fixed

- `refusal()` now unwraps leading `env [OPT]... [NAME=VALUE]...` wrappers in legacy `command` and
  `app` recipes (for example `ghostty -e env VAR=val agy -i "..."`), so saved agent commands
  launched through `env` are refused rather than replayed.

## [0.3.2] - 2026-11-05

Documentation and release assets only. Runtime behavior, CLI output, saved-state formats and
systemd units are unchanged; no migration is needed.

### Documentation

- The README and package description distinguish reopening after a real reboot from resuming
  process memory through suspend or hibernation. Starting a new kernel is the planned-reboot
  example; unexpected shutdowns require a usable snapshot saved before the loss and a successful
  boot. Completed hibernation and hybrid sleep can also survive power loss.
- The README prominently links a [52-second video tour](docs/announce/niri-desktop-continuity-0.3.2.mp4):
  desktop snapshots, operator-owned OS updates, an alternative sudden blackout, then supported
  windows and known agent conversations reopening. It explicitly excludes OS repair, memory
  recovery and unsaved-work recovery. The first two slides and blackout setup have reading pauses.
- The tour's fabricated source and offline timing regressions are available in
  [docs/announce](docs/announce/README.md). The original 0.3.1 video is preserved.

### Release assets

- The version-matched MP4 is attached to the GitHub Release at creation and included in
  `SHA256SUMS`. PyPI still receives only the wheel and source archive.

## [0.3.1] - 2026-11-04

No change to what the tool does; its documentation now says exactly that.

### Fixed

- `--help` for `restore` says it reopens the windows of a saved desktop and, without a digest, uses
  the latest capture or the last display-valid one. `preview`, `inspect`, `reconcile` and `approve`
  name their profile and resolution kinds.
- The [usage guide](https://github.com/tryingET/niri-desktop-continuity/blob/v0.3.1/docs/usage.md)
  now describes how adopted windows fill their places, when a session counts as already open, which
  units `autostart` writes and what runs at enable time, which declaration or session decides for a
  terminal tab, and when `capture` and `hook` fail, as the code does them.
- The README and the PyPI page lead with a screenshot of the result page.

## [0.3.0] - 2026-11-04

Every reopen now leaves a page that shows what came back and what did not. The strict restore
engine is removed: `restore` has run the reopen engine since 0.2.0 (first published as 0.2.1), and
nothing has run the strict engine since.

### Added

- `restore --apply`, including the login run, writes a result page for its run, adds its path to
  the output as `report` and opens it in your browser as its last step, so you see when it is done
  (`--no-open` skips that). Every saved window is marked `BACK`, `ALREADY OPEN`,
  `APP ALREADY RUNNING` or `NOT BACK`, in green or red, and the windows that did not come back are
  listed with the reason.
  `preview --kind receipts` writes the page again for the latest run, or for any run by its receipt
  digest.

### Removed

- `restore-disposition` and its stages `inspect`, `propose`, `approve` and `apply`. It handled
  interrupted runs of the strict engine, so in 0.2.1 it had nothing to work on.

### Changed

- A record left by the strict engine now always refuses `restore --apply`, `reconcile` and
  `reconstruct` in its Niri session, with exit 2, until Niri restarts. The first two say "a strict
  restore record fences this compositor until it restarts; no action taken". Before, a completed
  record returned its recorded result for the same capture and let a different capture proceed.
  Records live under `$XDG_RUNTIME_DIR/niri-desktop-continuity-locks/`, and no published release
  writes them, so you are unlikely to have one.
- `restore --apply` also looks for such a record for the Niri session the capture came from, not
  only for the running one.
- A saved file with a duplicate field or a non-finite number is refused as before, now with
  "duplicate JSON field" or "nonfinite JSON number" instead of a message about a bootstrap frame.

### Fixed

- A terminal other than Ghostty that was started with a coding agent on its command line
  (`kitty -e claude <prompt>`, `foot codex`) is no longer reopened, which replayed the agent's
  opening prompt. It is reported as `agent-in-other-terminal`. Every word of that command line is
  checked, so a terminal titled after an agent stays closed too.

Apart from the result page and this fix, `capture`, `preview`, `restore` without `--apply`, `restore --apply`
without such a record, `autostart`, `declare` and `hook` behave as in 0.2.1.

## [0.2.1] - 2026-11-02

0.2.0 was tagged but never published, because its release build failed. 0.2.1 is the first release
with everything listed under 0.2.0 in
[CHANGELOG.md](https://github.com/tryingET/niri-desktop-continuity/blob/v0.2.1/CHANGELOG.md), plus:

### Fixed

- `capture` reads the desktop again when a Niri query fails or times out, waiting 10 s first, and
  fails only when all three readings fail. One stalled query no longer costs a whole timer interval
  of changes.
- The test suite gives the same result in a desktop terminal as on a CI runner, and the two
  installed-wheel tests that need a private uv cache skip with a reason when none is set. Their
  failure stopped the 0.2.0 release build.

## [0.2.0] - 2026-11-02

### Changed

- `restore` and the login service run a new reopen engine. Each saved application instance is
  launched once, and only new windows of that application are adopted, until its saved count
  arrives, arrivals stop for 5 s or the spawn timeout passes; nothing is launched a second time and
  no unrelated window is taken. Every window goes back to its saved workspace, column order and
  width. Running applications are skipped (`already-running`), and windows open before the run are
  never moved or closed. The restore receipt now lists launch groups and each window's route
  (`terminal`, `desktop:<entry>`, `argv` or `user`), and a run that places only some windows ends
  `reopened-partially` (exit 2). Column widths no longer come back wider by their border.
- Applications launch from a route in `$XDG_CONFIG_HOME/niri-desktop-continuity/routes.json`, then
  from their desktop entry, then from the captured command line without `://` operands, so a
  browser no longer reopens a sign-in or deep-link URL it was started with.
- Ghostty tabs reopen with your own Ghostty configuration.
- A terminal tab without an agent session is saved as the job in its foreground, as it was started
  (`bash start.sh`, `just dev`), not a helper the program detached (such as a server started with
  `setsid`). A background job (`cmd &`) is no longer reopened as the tab's command.
- A coding agent (Codex, angelX, Aider, Gemini and others) comes back only through a session it
  announced; a tab running one without an announced session is not reopened, so its opening prompt
  is never replayed. Captures from older versions that saved such a tab as a command are refused.
- Without a digest, `restore` uses the latest capture. It falls back to the last display-valid
  capture when the latest saw no usable display (for example a screen that was off), or when the
  desktop changed while the latest was being read and both captures come from the same Niri session.
  A digest you give never falls back.
- `capture` reads the desktop again after 1 s, up to three readings in all, when it changed during a
  reading, and saves the first steady one. Its output then includes `samples`, the number of
  readings taken.
- `restore --apply` refuses while the session is locked, because Niri launches nothing then;
  `--at-login` waits for the unlock.

### Added

- `hook AGENT` for an agent's `SessionStart` hook (Claude Code, Codex, or any agent with
  `-- COMMAND ... {id}`): it records the session a terminal tab holds, so the tab resumes after a
  reboot, and records again when the session changes.
- A nodecode tab resumes its session after a reboot: nodecode's shell records which session it is
  on (nodecode 0.1.6 and later), and the tab reopens with the resume command it recorded. Without
  such a record the tab reopens as its shell in the same profile, as before.
- `capture --keep-days N` and `autostart --enable --keep-days N` keep the snapshots of the N most
  recent days that have captures. A day without captures does not count, and a snapshot that a
  pointer, receipt or other record names is always kept. Without the option nothing is deleted.

## [0.1.2] - 2026-09-19

### Changed

- Releases are built and published by CI from the pushed tag alone: the GitHub Release now carries
  the wheel, sdist and `SHA256SUMS` from the same build that goes to PyPI. The 0.1.1 GitHub Release
  has no attached files (releases here are immutable); its notes list the PyPI digests.
- No change to the tool's behavior.

## [0.1.1] - 2026-09-19

### Changed

- Terminal sessions are read only in Ghostty, by design. Other terminals (kitty, WezTerm, foot,
  Alacritty) now reopen as plain applications with their own command line, instead of receiving
  Ghostty's `--working-directory` and `-e`, which they do not accept. Captures made by 0.1.0 keep
  their old recipes until the next `capture`.

### Added

- On PyPI: `pipx install niri-desktop-continuity`. Each release is built once in CI from its tag,
  attached to the GitHub Release with `SHA256SUMS` and uploaded to PyPI through trusted publishing.
- README links and images are absolute, so the page reads the same on PyPI.

## [0.1.0] - 2026-09-19

First public release. Alpha, for [niri](https://github.com/YaLTeR/niri) on Linux, Python 3.11+,
no runtime dependencies. Install from the release wheel or with
`pipx install git+https://github.com/tryingET/niri-desktop-continuity@v0.1.0`.

### Save and reopen your desktop

- `capture` saves windows, workspaces, column layout and a private reopen recipe per window:
  a Claude Code session (resumed by id), a Pi session, an application command line and working
  directory, a terminal's last command, a shell in the same directory, or a command you gave
  `declare`. Anything else is recorded as `unknown` with a reason.
- `restore` prints the placement plan; `restore --apply` launches each recipe through niri, puts
  the window on its saved workspace, rebuilds the saved column order and widths and re-applies
  workspace names. Windows open before the run are never moved or closed; every run leaves a
  receipt. Browsers, Thunderbird and Obsidian are launched once and restore their own windows.
- `autostart --enable` adds opt-in systemd user units: a capture every 15 minutes and a reopen at
  login when the capture came from a different niri instance. `--disable` removes them.
- `declare --pid PID -- COMMAND` reopens a terminal session that cannot be resumed as a fresh
  command, for example a new session started from a handoff note.
- Applications restart in their saved working directory. Chromium and Electron command lines,
  which those programs rewrite into one process title, are split at a real program file.

### Check before you restart

- `preview` writes an offline HTML/SVG map of the latest capture (or a given digest). Every tile
  says how the window comes back, and an **After a reboot** section lists each window's kind,
  exact command and directory, or why it will not reopen.

### Safety and privacy

- A Claude process without a session registry entry is never replayed from its command line.
  X11 windows (`xwayland-client`) and unresolvable AppImage mounts are reported, not guessed.
- State is private (`0700`/`0600`); window titles and session titles are stored only with
  `capture --include-titles`. No network requests, telemetry or daemon; discovered binaries are
  hashed, never executed.

### Also included, experimental

- Blocked restart proposals, a single-column reorder with exact approvals, and loss-bounded
  reconstruction and resolution lifecycles that need a separately owned adapter (none ships
  here). See [docs/recovery.md](docs/recovery.md).

### Known limits

- Reopening is not restoring memory: unsaved drafts, scrollback and hidden tab order are lost.
- X11 applications are not reopened. Placement is by workspace index; the monitor is not restored.
- Arguments that contained spaces cannot be recovered from a rewritten process title.
- Stay idle while `restore --apply` arranges columns; niri has no atomic focus-and-move.
