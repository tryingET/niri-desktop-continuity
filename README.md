# niri-desktop-continuity

[![ci](https://github.com/tryingET/niri-desktop-continuity/actions/workflows/ci.yml/badge.svg)](https://github.com/tryingET/niri-desktop-continuity/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/niri-desktop-continuity)](https://pypi.org/project/niri-desktop-continuity/)
[![license](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/tryingET/niri-desktop-continuity/blob/main/LICENSE)

**Reopen your [niri](https://github.com/YaLTeR/niri) desktop after a real reboot—for example,
to start a new kernel.** Supported windows reopen on their workspaces, in their columns, at their
widths. Coding-agent conversations in [Ghostty](https://ghostty.org) resume by id in new processes.
Windows it knows it cannot reopen safely, such as X11 apps and agent tabs without a known session,
stay closed and are reported. This reconstructs a desktop; it does not restore process memory.

It is a Python command-line tool for niri on Linux. Opt in to periodic saves (every 15 minutes by
default), then choose what happens at login: reopen automatically, or hold the capture so you can
start typing immediately and reopen later. No daemon or network requests.

## Video tour

**[Which desktop comes back? Narrated, 35 seconds](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/announce/which-desktop.mp4)**
— see why `NDC restore` still previews the desktop held at login after a newer timer save arrives.
English narration and word-highlighted captions; all desktops shown are illustrations.

[![Watch the silent 39-second tour: Your keyboard comes first](https://raw.githubusercontent.com/tryingET/niri-desktop-continuity/main/docs/assets/keyboard-first.png)](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/announce/niri-desktop-continuity-0.4.0.mp4)

[Silent tour, four standalone clips and transcripts](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/announce/README.md)
· [Earlier tour: reboot or power loss](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/announce/niri-desktop-continuity-0.3.2.mp4).

## Why not suspend or hibernate?

If you only want to stop using the computer and later continue the **same running system**, use
[suspend or hibernate](https://wiki.archlinux.org/title/Power_management/Suspend_and_hibernate)
when supported and working on your machine. They preserve the running session, including
application memory that this tool cannot recover. Hibernation can power the machine off; powering
off alone is not a reason to use this tool.

This tool is for **a fresh session after a real reboot**, such as booting a new kernel, or reopening
captured windows after session loss. Hibernation resumes the old system; it does not perform that
fresh start. This tool launches new processes, resumes recorded agent conversations and rebuilds
window placement. Applications recover their own tabs and documents; unsaved drafts, terminal
scrollback and in-memory jobs are not restored. It can complement hibernation, not replace its
memory preservation.

After a crash or unexpected power cut, reopening needs a usable capture saved **before** the loss,
a surviving disk and snapshot, and an OS that boots. Changes since the last successful capture may
be lost; this tool does not repair a damaged OS or disk. **Completed hibernation and hybrid sleep
can also survive power loss**; ordinary suspend-to-RAM cannot if RAM loses power. The distinction
is recovery after an unplanned loss while working, not a claim that only this tool handles outages.

## What comes back

| Window | How it reopens |
|---|---|
| An application | Launched once per saved instance, from your own route, its desktop entry or its saved command line. New windows with its app ID fill the saved places. |
| Claude Code in Ghostty | `claude --resume <id>`, in the session's directory |
| Antigravity CLI (`agy`) in Ghostty | `agy --conversation <id>`, in the session's directory |
| Pi in Ghostty | Pi's own resume command for that session (needs a Pi extension, see [Agent sessions](#agent-sessions)) |
| nodecode in Ghostty | The resume command nodecode recorded for its session (nodecode 0.1.5 and later); without a record, like any other command |
| Codex, or another agent whose `SessionStart` hook passes its session id | The session it announced through `hook` |
| A command in a Ghostty tab | The same command, started again (`btop`, `just dev`) |
| A shell in a Ghostty tab | A shell in the same directory |
| An X11 window, or an agent tab in Ghostty with no known session | Not reopened; the preview and the plan say why |

Applications restore their own content. Tabs, documents and drafts are theirs to bring back.

## Requirements

- Linux with niri, and a systemd user session for the automatic save and reopen.
- Python 3.11 or newer. There are no third-party runtime dependencies.
- `xdg-open` (xdg-utils), to open the result page. Without it the page is still written.
- Ghostty, for terminal tabs and the sessions in them. Other terminals reopen as ordinary
  applications; see [Limits](#limits).

## Install

```sh
pipx install niri-desktop-continuity
# or: uv tool install niri-desktop-continuity
```

Releases since 0.1.2 are also on
[GitHub](https://github.com/tryingET/niri-desktop-continuity/releases), with `SHA256SUMS`. What changed is in the
[changelog](https://github.com/tryingET/niri-desktop-continuity/blob/main/CHANGELOG.md).

## Quick start

**1. Save once and look at what would come back.**

```sh
niri-desktop-continuity capture
niri-desktop-continuity preview    # prints the path of an offline HTML page; open it in a browser
```

The page's **After a reboot** section lists every saved window with its saved reopen recipe (kind,
command and directory) or the reason it will not reopen. Your routes and desktop entries can change
the command that actually runs. `niri-desktop-continuity restore` shows the plan without launching anything.

![The "After a reboot" section of the preview for the same demo desktop: 21 of 23 reopen; an unregistered Claude session and an X11 IDE will not, each with its reason](https://raw.githubusercontent.com/tryingET/niri-desktop-continuity/main/docs/assets/preview-after-reboot.png)

**2. Choose what happens at login.** Run **one** of these commands. Both start the same periodic
capture timer; neither reopens anything at enable time.

| At the next login | Enable it now |
|---|---|
| **Reopen automatically** (default when enabled). Stay idle until placement finishes. | `niri-desktop-continuity autostart --enable --keep-days 3` |
| **Start working immediately.** Hold the chosen capture; launch nothing until you ask. | `niri-desktop-continuity autostart --enable --defer-restore --keep-days 3` |

These examples keep the three most recent days with captures, plus snapshots still referenced by
the tool. To switch modes, enable again with your desired `--keep-days` and `--interval-minutes`
settings. `autostart --disable` removes the units but keeps your captures.

**3. Save before a planned reboot.** With the display on, run:

```sh
systemctl --user start niri-desktop-continuity-capture.service
```

At login the service selects a usable capture. If the last observation had no usable display,
it can select an older, display-valid capture instead. In automatic mode it waits for Niri and
unlock, then reopens supported windows. **Stay idle during apply**: new apps can take focus, and
Niri's focus and column-move actions are not atomic.

### Start working at login, reopen later

In **deferred** mode, nothing launches, moves, or opens a result page at login. There is no idle
timer that later starts restore. Use uppercase `NDC` after login:

```sh
NDC restore           # preview this login’s retained desktop; launches nothing
NDC restore --apply   # reopen that same capture when ready to stay idle
```

A newer periodic save does not replace this login choice. If `NDC restore` reports no verified
deferred capture, **don't substitute a bare `niri-desktop-continuity restore --apply`**: it can
select a different snapshot. See [which capture each command uses and how to inspect this login](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/usage.md#which-capture-will-restore-use).

## After a reboot: what happened

After an ordinary exact `--apply`, restore writes a result page and asks `xdg-open` to display it.
The page lists what came back, what was already running and what could not be reopened, with the
reason for each miss. [See an example result page](https://raw.githubusercontent.com/tryingET/niri-desktop-continuity/main/docs/assets/reopen-result.png).
A deferred login is not an apply; it produces no result page. A run skipped or refused before the
reopen engine also has no page. Check the journal if an expected result is missing.

For a manual restore where workspace placement is enough, `restore --apply --workspace-only`
skips column order, sizes, stacking, floating placement, workspace renaming and final refocus. It
writes the result page without opening it. Login still uses exact placement by default. **This is
not a background-safe mode**: an app may take focus when launched, and Niri does not distinguish a
window you open from a restore window of the same app. Wait until restore finishes to start working.

`restore --apply --no-open` keeps exact placement but writes the page without opening it. To write it again for the latest run,
or for any run by its receipt digest:

```sh
niri-desktop-continuity preview --kind receipts    # prints the path of the page
```

For an automatic or deferred login, read the service output from this boot:

```sh
journalctl --user -b -u niri-desktop-continuity-restore
```

A run that got as far as reopening prints its receipt, with the page's path as `report`, and a copy
is kept with your captures. The receipt's `status` is `reopened` when nothing failed and
`reopened-partially` when some windows did not come back. Each window has its own `status`, for
example `placed`, `already-running` or `not-detected`, and a refused window also has a `reason`.

A partial run exits with status 2, so systemd shows the unit as **failed**. One refused window is
enough, such as an agent tab with no announced session; windows of applications that were already
running count as done. Exit status 2 also means a refused or interrupted run, and the journal says
which.

When the latest capture is unusable because it saw no display (a screen that was off) or caught the
desktop changing, the restore can fall back to the last capture that saw a usable display. It then
logs one line with the `fallback_reason` first. A digest you name never falls back.

## Restore by hand

```sh
niri-desktop-continuity restore                    # dry run: the plan for the current desktop as JSON
niri-desktop-continuity restore --apply            # apply the default selection; may use a display-valid fallback
niri-desktop-continuity history --kind snapshots   # older captures, by digest
niri-desktop-continuity restore <digest> --apply   # reopen an older one
```

The dry run launches and moves nothing. Use `--apply` when windows are gone while you stay logged in,
for example after closing them by mistake. By default it requests that the result page open when
finished. It skips every saved window of an application that already
has a window open, and every agent session already open with the same reopen command. A plain shell
or command tab cannot be recognised as already open, so on a desktop where it still runs it opens a
second time.

## Agent sessions

A recognised agent (`claude`, `codex`, `pi`, `agy`, `angel` or `angelx`, `aider`, `gemini`, `opencode`, `goose`,
`crush`, `qwen`, `grok`, `cursor-agent`) in a Ghostty tab or in a window of its own comes back only
through a session it announced or one you declared. It is never relaunched from its command line,
which would replay its opening prompt and start the same work over. A terminal of another kind
that was started with an agent on its command line (`kitty -e claude …`) stays closed for the same
reason; see [Limits](#limits).

- **Claude Code:** read from its per-process session registry, `~/.claude/sessions/<pid>.json`.
  That registry is an undocumented part of Claude Code
  ([anthropics/claude-code#100824](https://github.com/anthropics/claude-code/issues/100824)), so
  the [`SessionStart` hook](https://code.claude.com/docs/en/hooks) below is the documented way to
  cover every session.
- **Antigravity CLI (`agy`):** read from the exclusive presence lock each live `agy` process holds
  in `~/.gemini/antigravity-cli/presence/<id>.lock` (verified via `/proc/<pid>/fd` and `fdinfo`).
  Reopens with `agy --conversation <id>` (preserving allowlisted session flags such as `--model`,
  `--effort`, `--mode`, `--agent`, `--project`, `--add-dir`, `--sandbox`,
  `--dangerously-skip-permissions`, `--remote-agent`, `--remote-control`) and never replays `-i` /
  `--prompt-interactive` flags.
- **Pi:** needs the `session-presence` extension from
  [`@tryinget/pi-little-helpers`](https://github.com/tryingET/pi-extensions/tree/main/packages/pi-little-helpers),
  which records each Pi process's session. Install it with
  `pi install npm:@tryinget/pi-little-helpers`
  ([Pi packages](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/packages.md));
  as with any Pi package, its extensions run code, so review it first.
- **nodecode 0.1.5 and later:** records its own session
  ([nodecode#52](https://github.com/nodecode-ai/nodecode/pull/52),
  [release 0.1.5](https://github.com/nodecode-ai/nodecode/releases/tag/v0.1.5)). Nothing to set up.
- **Codex, or another agent whose `SessionStart` hook passes its session id as JSON:** add one hook
  command to the agent's settings.

  ```sh
  niri-desktop-continuity hook claude                           # in ~/.claude/settings.json, hooks.SessionStart
  niri-desktop-continuity hook codex                            # in ~/.codex/hooks.json; trust it once with /hooks
  niri-desktop-continuity hook myagent -- myagent --resume {id} # any other agent
  ```

  See [Codex hooks](https://developers.openai.com/codex/hooks). Interactive Codex sessions run in a
  shared background server by default, which cannot be tied to a tab; start Codex with
  [`--no-daemon`](https://developers.openai.com/codex/cli/reference) where a tab should come back.
- **angelX:** gained a `SessionStart` hook in
  [angelX#22](https://github.com/newjordan/angelX/pull/22), merged on 2 November 2026.
  `niri-desktop-continuity hook angelx` is meant for it but has not been tested with it yet. Until
  your angelX announces its session, its tabs are not reopened unless you declare them.

A session this tool cannot resume, such as a Claude Code session missing from Claude's session
registry, can come back as a fresh session. Declare it while it still runs:

```sh
niri-desktop-continuity declare --pid <pid> -- claude "Continue from docs/handoff.md"
```

`<pid>` is the agent's process (`pgrep -a claude`). The declaration holds while that exact process
runs, at most until the next reboot, and `declare --pid <pid> --clear` removes it. Captures from then
on record it; run `capture` to record it now.

## Guarantees

When it saves and reopens your desktop:

- **It never closes windows.** Restore protects the windows it sees before a launch and places
  restored columns after existing ones. This does not make concurrent use safe: a new same-app
  window can be mistaken for a restored one, and input between focus and move can change the target.
- **It launches each saved application instance at most once.** Only new windows with that
  application's app ID are adopted, never a window of another application.
- **It does not replay an agent it cannot resume.** A recognised agent in a Ghostty tab, in a
  window of its own or on another terminal's command line is not relaunched without an announced
  session or a declaration.
- **It refuses what it cannot identify.** An X11 window, an AppImage it cannot resolve or a window
  whose process it cannot read is reported, not launched.
- **It drops saved sign-in and deep links.** When an application falls back to its saved command
  line, arguments containing `://` are removed.
- **Nothing runs at login unless you opt in** with `autostart --enable`. Saving and reopening install
  nothing else and edit none of your configuration.
- **Capture never runs a program it finds.** It reads each window's process and hashes its
  executable.
- **No network requests, telemetry or daemon.** The preview and the result page are static HTML with
  no scripts or remote assets. The only page opened for you is the result page, once, at the end of
  a reopen.
- **It never reads terminal contents or browser profiles.** Session ids come from Claude Code's
  session registry, Pi's presence files (from the extension above), nodecode's shell records and
  Antigravity CLI's (`agy`) presence locks.
  From a Claude Code transcript or `agy`'s summary database
  it extracts only session titles, to tell apart windows of one terminal process.

## Limits

- **Reopening is not restoring memory.** This tool does not recover unsaved drafts, scrollback, shell
  state or the order of hidden tabs.
- **X11 applications are not reopened**, because niri does not reveal which program owns an X11
  window.
- **Applications decide how many windows they reopen.** If a browser restores fewer windows than were
  saved, the rest are reported `not-detected`; it is never launched a second time.
- **Sessions in other tabs of one Ghostty window reopen as separate windows.**
- **Other terminals are not looked inside.** kitty, foot, Alacritty, WezTerm and the rest reopen
  from their own command line: what you started in them is not reopened, and a command they were
  launched with (`kitty -e htop`) runs again. If any word of that command line names a recognised
  agent, the window stays closed and is reported, even when the word was only a title.
- **Workspaces are matched by position, not by monitor.** Windows return to the first, second or
  third workspace and so on, with empty gaps closed up; which monitor they were on is not restored.
  Saved workspace names are set again, even on a workspace that has another name now.
- **Column widths and floating positions come back; tile heights and floating sizes do not.**

## Your data

Captures, receipts and previews are private: `0700` directories and `0600` files under
`$XDG_STATE_HOME/niri-desktop-continuity` (usually `~/.local/state/niri-desktop-continuity`), or
under `--state-root DIR`. Window and session titles are left out unless you run
`capture --include-titles`. Reopen commands still contain command lines and working directories, so
do not publish captures or previews.

## How it works

`capture` reads the desktop from niri's IPC twice, to check that it held still, and reads the `/proc`
entries of your own processes. It saves a content-addressed snapshot with a reopen recipe for every
window. `restore --apply` takes a lock for the running niri instance and launches the saved
applications through niri, one group at a time. A Niri event can wake restore early, but only a
fresh window list supplies candidates for placement. If the event stream fails, it polls instead;
that does not relaunch the app. The receipt includes per-group timings (`group_timings_ms`). The
[architecture](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/architecture.md)
explains the modules, and
[usage](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/usage.md) documents the
commands and their options.

The tool also has experimental planning, layout and reconstruction commands. None of them is needed
to save and reopen a desktop; see
[recovery](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/recovery.md).

## Status

Alpha. Before 1.0 a minor release may change the CLI output or the saved-state format, and its
changelog entry says how. On the maintainer's desktop, a login restore on 2 November 2026 reopened
71 of 72 windows in 48 seconds: 30 Claude Code, 24 Pi and 6 nodecode sessions, plus applications,
commands and shells. The one left out was an agent tab with no announced session.

## Develop

```sh
uv sync --group dev
just check         # lint, formatting, tests, portable-source and privacy check
just ci            # check, build the wheel and sdist, then smoke-test the installed wheel
just screenshots   # re-render the README images from the fabricated demo desktop
```

Tests never contact a real compositor. The preview and result-page screenshots use the fabricated
desktop in `scripts/demo-desktop.py`; the film poster uses illustrated scenes. `just check` rejects
PNG metadata that could carry private text.
Releases follow
[docs/release.md](https://github.com/tryingET/niri-desktop-continuity/blob/main/docs/release.md);
the preview's visual rules are in
[DESIGN.md](https://github.com/tryingET/niri-desktop-continuity/blob/main/DESIGN.md).

## Credits

- [niri](https://github.com/niri-wm/niri), by [Ivan Molodetskikh (YaLTeR)](https://github.com/YaLTeR)
  and contributors. [Mastodon](https://mastodon.online/@YaLTeR)
- [Ghostty](https://ghostty.org/), by [Mitchell Hashimoto](https://mitchellh.com) and contributors.
  [X](https://x.com/mitchellh) · [Mastodon](https://hachyderm.io/@mitchellh)
- [Claude Code](https://github.com/anthropics/claude-code), by [Anthropic](https://www.anthropic.com).
  [X](https://x.com/AnthropicAI)
- [Pi](https://github.com/earendil-works/pi), created by [Mario Zechner](https://mariozechner.at),
  with Pi contributors. [X](https://x.com/badlogicgames) ·
  [Mastodon](https://mastodon.gamedev.place/@badlogic) ·
  [Bluesky](https://bsky.app/profile/mariozechner.at)
- [nodecode](https://github.com/nodecode-ai/nodecode), by [Nodecode AI](https://nodecode.ai/).
- [Codex](https://github.com/openai/codex), by [OpenAI](https://github.com/openai).
  [X](https://x.com/OpenAIDevs)
- [angelX](https://github.com/newjordan/angelX), by [Jordan Newman (newjordan)](https://github.com/newjordan)
  and contributors. [X](https://x.com/FrostForger)
- Pi session presence comes from
  [pi-little-helpers](https://github.com/tryingET/pi-extensions/tree/main/packages/pi-little-helpers),
  by [tryingET](https://github.com/tryingET).

## License

Apache-2.0. See [LICENSE](https://github.com/tryingET/niri-desktop-continuity/blob/main/LICENSE).
