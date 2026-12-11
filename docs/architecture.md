---
summary: "Niri-only module boundaries, evidence model and portable packaging."
read_when:
  - "You change the runtime, state model or packaging."
---

# Architecture

One CLI, no daemon, no platform plugin framework. Python standard library at runtime; Niri/Linux
is the supported environment. Plain JSON on stdout composes with Unix tools; errors go to stderr.
No exact application restart/migration adapter is implemented. A distinct loss-bounded reconstruction
coordinator drives a separately owned and reviewed machine adapter, which does not ship in the wheel.
Pi/Claude/Codex/btop support is **implemented and independently reviewed with isolated integration
tests; native desktop qualification unperformed**. The private `machine.v3` implementation uses
unchanged public v1/v2 schemas and the existing CLI; it is not a public protocol v3.
See the [coverage table](usage.md#conversationtool-coverage-and-evidence-limits) for proof limits.

- `probe`: bounded read-only Niri queries and Linux same-user process metadata. Discovered
  application binaries are hashed, never executed. Version remains unknown.
- `model`: snapshot normalization, topology/process identity, output readiness, separate focus
  predicates and same-compositor verification. Titles are never identity keys.
- `store`: private immutable JSON/HTML/SVG artifacts, durable pointer writes and replay markers.
- `planner`: intersected selectors, observed shared-process impact and explicit admission blockers.
  Only same-workspace single-tile column reorder is effect-modelled.
- `approval`: complete plan digest, bounded lifetime, source/current state and focus revalidation.
- `operation_lock`: one cooperating writer per boot/compositor inode/device across state roots.
  A [strict record](#strict-records) for that compositor refuses effects.
- `reconcile`: predict, lock/revalidate, consume, persist intent, act, observe, compare. No retry or
  rollback after indeterminate effects. Niri focus/move remains non-atomic against external input.
- `map_preview`: escaped offline schematic and complete HTML ledger, including the per-window
  reopen ledger read from saved recipes (it never imports or runs `reopen`). CSS is packaged beside
  the module; no access to a source checkout or external design service is needed after installation.
- `reopen_report`: the offline result page of one `restore --apply` run, read from its stored
  receipt and the snapshot it reopened: each window back, already open or not back, with reasons.
  Its one effect, `open_report`, asks Niri to open the page with `xdg-open` at the end of the run.
- `launch`: per-window reopen recipes from the same-user process tree (argv, cwd; inside Ghostty
  only: Claude session registry, Pi presence, nodecode shell records pinned to the shell's start
  time, Antigravity CLI (`agy`) presence locks verified via `/proc` fdinfo, declarations, the
  foreground job's command). One agent-name table
  refuses agent surfaces without an announced session, including an agent named on another
  terminal's command line; `hook` declares an agent's announced session.
  Titles match sessions to windows and are never stored.
- `routes`: where an app is launched from: user `routes.json`, desktop entry (XDG search, Desktop
  Entry `Exec` quoting, field codes dropped) or the captured command line without URL operands.
- `reopen`, `reopen_collect`, `reopen_sessions`, `window_wake`, `reopen_layout`: plan ordinary
  restore, deduplicate live sessions by canonical identity, dispatch one launch per runnable group,
  identify candidates by querying Niri, confirm managed session presence against the arrived
  window's process tree, and place accepted windows. Optional event hints reduce polling waits;
  they never prove ownership or trigger another launch.
- `sleep_continuity`, `sleep_claims`: first-slice (`pi`) durable resumable checkpoint verification,
  read-only Studio sleep-journal loading, and shared per-session `flock` + pending-TTL wake claims
  under `$XDG_STATE_HOME/niri-desktop-continuity/wake-claims`. Ordinary restore suppresses
  sleeping sessions, keeps ambiguous sleep/wake states visible, and serializes managed launches
  against manual Wake by canonical `<adapter>:<session_id>` key.
- `restore_selection`: default source selection with the display-unavailable fallback and the
  same-instance fallback for an explicitly `coherent: false` latest capture. Only this new family
  requires complete typed identities on both sources: nonblank, NUL-free boot/socket strings and
  nonnegative integer inode/device pins, excluding booleans/floats. All retained identity metadata
  must match without numeric type coercion, projection or path normalization; no UUID grammar,
  new persisted schema or historical socket lookup is introduced.
- `live_desktop`: Niri IPC transport (`LiveDesktop`) of the `restore` command: one ten-second read
  budget, constructor-only retry, no retry or kill after an ambiguous action.
- `autostart`: opt-in systemd user units (periodic capture, reopen at login) and their removal.
- `cli` / `__main__`: console script and `python -m` entrypoints; no private infrastructure imports.
- `recovery` / `recovery_verification`: fresh proposal/admission, exact losses and typed process-pin
  omissions, deterministic approval, execution and non-upgrading fresh native verification.
- `recovery_protocol` / `recovery_requests`: closed bounded, exactly routed v1/v2 schemas and separate native proof
  dimensions, never native transcript/environment payloads or arbitrary effect commands.
- `recovery_additive`: distinct saved-set protocol branch on that same lifecycle. Missing,
  present and unresolved refs partition a bound private selection; no old live PID is invented.
  The coordinator permits only an exact missing-ref launch and admitted-focus restoration,
  never shutdown/service/layout. Already-present-only execution has a canonical zero-effect
  receipt. Its proofs concern native identities/images, focus and protected preservation,
  not old-tree exit, services or reconstructed geometry. V1/v2 replacement behavior is unchanged.
- `recovery_projection`: optional closed additive grouping/diagnostics projected by a reviewed
  source owner, bound to saved set/private manifest/plan and retained unchanged through admission.
  Desired group/member sequence is visible in plan/preview/inspect, not inferred native topology.
  Absent historical projections never gain defaults or new meaning.
- `recovery_profile` / `recovery_adapter`: account-home owner trust anchor, closed recovery-control and critical platform pins,
  explicit isolated JSON socketpair IPC, per-effect permits, liveness and cancellation without kill.
  Additive-only pending keepalives correlate the exact existing intent; they cannot grant another
  effect or extend absolute expiry. Replacement v1/v2 pending-heartbeat behavior remains frozen.
  Monotonic complete-frame checks reject late renewal even with a patient/trickled socket.
- `recovery_ledger`: fixed owner-profile canonical Store, prepare/CLI-consume/ready crash fence,
  cross-root replay refusal and retained indeterminate history. Worker inherits the compositor
  lock; applications must not. An unresolved attempt blocks new reconstruction, not automatic repair.

## Ordinary restore (IS-2 small restorer)

Both console commands use `reopen` for ordinary preview and apply. Each saved app instance
(the windows of one process) is one group, launched once from its route; only new windows with the
group's app ID are adopted, serially per group, until the saved count arrives, arrivals stop for 5 s
or the timeout passes; there is no relaunch and no any-window fallback. Running apps are skipped.
Each Ghostty window is its own launch with the user's configuration. Agents return only through an
announced session. Trust is stated, not proved: an app is trusted to open its own windows, and a
window of the same app ID that the user opens while its group is collecting could be adopted (stay
idle during restore). Before each launch a fresh window list excludes already-visible IDs. Excess
candidates or missing windows block later groups of the same app ID rather than attributing a
straggler to another launch. Neither a count match nor a wake event proves launch provenance.

`window_wake` subscribes once per effectful run with runnable groups. A dedicated read-only socket
provides bounded wake hints; split frames are buffered, unrelated events ignored, and a bad or lost
stream falls back to the existing polling cadence without reconnecting. `reopen_collect` selects
candidates only by full window queries, retaining the original serial ordering and monotonic quiet
and timeout limits. Workspace-only placement opts out of all focus-based layout actions; it does not
suppress application activation. The report map always depicts the saved layout.

Deferred login (`restore --at-login --defer`) stops after ordinary selection, readiness and
same-instance guards. It retains one validated digest in the private `last-deferred` pointer and
prints the digest only after the pointer write. This pointer protects against routine retention;
it is never read as execution authority. There is no desktop observation for placement, spawn,
layout operation, report or delayed resume. The later explicit digest invocation re-plans under
the usual fences. `login_source` lets the manual `NDC restore` shortcut resolve that digest only
when the retained binding matches the current compositor identity (including boot) and a completed,
successful invocation of the restore service. From there it uses ordinary explicit-digest selection;
it does not consult `latest-observed` or schedule an apply. A completed deferral is not a reopen.
Stay idle during both exact and workspace-only apply: observing an app ID establishes neither
map-time focus nor ownership of a new same-app window.

Effect admission uses `operation_lock(effectful=True)`; see
[strict records](#strict-records).

Incoherent fallback changes source selection only: it writes no pointers and retains explicit-digest
selection, display-unavailable/missing-pointer behavior, current-instance manual/login skips and
effect admission. Malformed identity or coherence now refuses only the incoherent fallback family.
Selection diagnostics and restore stdout/receipt shapes are unchanged. Separately, the existing
capture-only bounded retry can add `samples` and select later content/timestamps/digests: exact-output
callers are not universally unaffected. Incoherence does not identify a historical focus-switch cause.

## Strict records

An earlier controlled-Ghostty engine kept one append-only record per attempt at
`/run/user/<uid>/niri-desktop-continuity-locks/<digest>.restore`, with a legacy `<digest>.permit`
beside it. The digest names boot ID, socket device and socket inode. No released CLI wrote these
records, and that engine, its reader and its disposition commands have been removed. What remains
is a refusal: `operation_lock` asks only whether either name exists, so any file, directory or link
refuses effects, and a check that fails refuses too. `restore --apply` asks the same for the
compositor its source came from, because the lock covers only the running one. Nothing reads,
repairs or removes a record. A new compositor instance has a new name, and the runtime directory
does not outlive a boot. Dry runs and read-only commands are unaffected, and `capture --keep-days`
still keeps any snapshot such a record names.

## Resolution implementation boundary

`resolution_candidate`, `resolution_graph`, `resolution_evidence`, `resolution_observer`,
`recovery_transition`, and `recovery_resolution` add exact candidate admission, observation-only
settlement proposals and append-only profile activation. `resolution_io` isolates bounded canonical
objects; `resolution_lock` establishes anchor → ledger → compositor ordering. `resolution_cli`
routes new offline previews/inspection before Store construction. Normal admission consumes one
shared explicit old-to-new edge without relabelling historical indeterminate accounting as success.

Exact retained owner-history decoding and its configuration binding are implemented here, with
fabricated oracles for original and later completed record shapes. This is **not native
qualification**. The native producer and closed owner loader are separately owned and are not
shipped here. Unknown formats block; the separate prospective codec must never be written beside
old records to manufacture settlement evidence. The detailed
[checkout-only owner contract](project/resolution-protocol.md) lists supported history, APIs and
wire fields.
That new document is not in the current sdist allowlist; runtime modules do not depend on it.

## Evidence model

Observed is not desired; desired is not approved; approved is not executed; acknowledged is not
verified. Layout verification is not native application-state verification or memory recovery.
Process pins include boot context, PID start ticks, executable hash/inode/device and cgroup.
No title heuristic or PID alone establishes continuity across compositor/process replacement.

## Tests and packaging

Pure fabricated fixtures cover selectors, missing windows, unknown identity, absent output,
privacy, immutable storage, stale/expired/replayed approval, writer exclusion and ambiguous effects.
A handwritten action-order oracle complements fake transport self-consistency tests. No test sends
live desktop actions. Build tests should exercise the installed wheel from outside the repository
and verify packaged map assets and absence of runtime dependencies.

Wheel contains only the Python package/assets plus license metadata. Sdist uses an explicit
source allowlist. Local private template snapshot context and runtime state are not distributed.
The source tree's reusable code is Apache-2.0; generated personal capture data is never sample data.

## Reconstruction integration boundary

The [exact internal protocol](project/2026-09-06-integrated-reconstruction-protocol.md) fixes the
separately owned machine adapter's contract. The coordinator validates all declared profile/source pins before
every phase. Recovery-control Python code is closed and source checked; installed OS/ELF/Pi/Jiti
is explicitly owner-trusted, not an exhaustive dependency capsule or sandbox. The owner still pins
critical executable/entrypoint/provider/presence/config surfaces and proves native ownership,
observable running images, saved-file/runtime/cwd/bootstrap presence, services and layout.
`recovery_utilities` validates only the exact v2 btop identity/proof branches. Capability-bearing
btop may explicitly lack an observable running image; separate exact utility-ref approval caps
success and exposes incomplete image coverage. No synthetic sessions or utility association omissions.
Canonical inspection routes historical versions without executing foreign-profile code; strict
admission and fresh verification still refuse foreign or damaged accounting.
Protocol validation is not a sandbox or native-state proof. Endpoint read-only phases are an audited
no-effects contract, not OS capability isolation. A defective effect worker can retain exclusion and
block indefinitely; the coordinator does not kill it, retry or clean up after ambiguity.

Installed wheel smoke drives the actual console script outside the checkout through all reconstruction
phases with a fabricated endpoint and isolated capture/profile/lock boundaries. Synthetic tests also
exercise parent disconnect, worker-retained exclusion, application FD noninheritance, replay, omissions
and independent native-dimension counterexamples. Three opaque saved references and mixed utilities
exercise unchanged v1/v2 semantics, not a public app classifier or native identity producer. Machine
implementation/review has separate owner evidence; deployment qualification and live desktop proof
remain unperformed. Preview retains the original target topology, with explicit coverage,
loss and omission warnings; it does not fabricate replacement identities or draw native recovery groups.
