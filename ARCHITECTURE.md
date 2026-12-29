# HoneyChat Architecture

## Design goals

TodoHelper is a stateful Windows automation application. Its architecture favors a small number of shared truths over independent worker guesses:

- one focused game window;
- one shared capture cadence;
- one authoritative minimap geometry record;
- one input arbitration boundary;
- one durable user configuration;
- explicit ownership and release of every held key.
- local signature verification separated from server-side activation authority.

This keeps patrol recovery, combat, alerts, and optional helpers from fighting over the same keyboard state.

## System map

```text
                         ┌───────────────────────┐
                         │   Maple UI / Hotkeys   │
                         │ configuration + intent │
                         └───────────┬───────────┘
                                     │
                         ┌───────────▼───────────┐
                         │     assistant.py       │
                         │ lifecycle + wiring     │
                         └───────┬───────┬───────┘
                                 │       │
                  ┌──────────────▼───┐ ┌─▼─────────────────────┐
                  │ Shared capture    │ │ Window/input boundary │
                  │ 5 FPS game frames │ │ focus + key ownership │
                  └──────┬────────────┘ └─┬─────────────────────┘
                         │                │
       ┌─────────────────┼──────────────┐ │
       │                 │              │ │
┌──────▼──────┐  ┌───────▼────────┐ ┌──▼─▼───────────┐
│ Minimap and │  │ Status/character│ │ Movement and   │
│ map geometry│  │ event detection │ │ motion arbiter │
└──────┬──────┘  └───────┬────────┘ └──┬─────────────┘
       │                 │             │
       └──────────┬──────┴──────┬──────┘
                  │             │
       ┌──────────▼───┐   ┌─────▼─────────────────┐
       │ Patrol state │   │ Optional workers       │
       │ and recording│   │ attack, drugs, alerts │
       └──────────────┘   │ reconnect, auto lie    │
                          └────────────────────────┘
```

## Auto-lie cursor trajectory

The desktop UI owns the saved **新轨迹** selection and an in-memory set of trajectory parameters. **摇参数** replaces that set with bounded random values; its tooltip displays them. When a live pass or local-video test starts, the worker receives a snapshot, so rolling during a pass does not alter the active controller. New configurations default to the ABCurves profile; an existing saved selection is respected.

`api_lie_test.py` and `api_lie_video.py` create the exclusive `MouseAimController`. `target_smoothing.py` filters small target changes; `abcurves_motion.py` warms the ABCurves continuous model and leases its stream to one controller. The controller limits lateral and backwards motion and applies the selected speed, deadband, curve, retarget, and delay settings. If the model is unavailable, the controller logs and falls back to linear movement. With 新轨迹 off, the prior linear settings are used. The success-dialog confirmation follows the independent focus-and-click path rather than this trajectory controller.

Video testing records the executed cursor path and shows it after playback. The local service handshake is refreshed after selecting a video. Python 3.11, ABCurves code, and its required model assets are included in the packaging flow; the standalone build freezes the application and ships its assets alongside it.

## Runtime ownership

### Application coordinator

`assistant.py` creates workers, supplies their callbacks, manages startup/shutdown, and owns the integration decisions that cross component boundaries. It also prepares the automatic-lie WebSocket endpoint in the background at application startup.

The coordinator is intentionally the only place where a capture source, a worker callback, and a UI action are connected together. Feature workers should remain independently understandable and should not reach across the application to manipulate unrelated state.

### Startup hint and launch timing (v1.3.51)

A hidden, elevated launch (`.bat` → `launch_assistant.vbs` → `HoneyChat.exe` →
`startup_probe.py` → `assistant.main`) shows nothing until the dashboard exists,
so `startup_splash.py` draws a small rounded card in the top-left corner of the
primary screen for that interval: background `#f3f3f3`, centred text
`启动中...` in `#00a4fa`, no border, click-through (`WS_EX_TRANSPARENT`), never
activated (`WS_EX_NOACTIVATE`), no taskbar entry, removed after
`MAX_SECONDS = 90` if nobody closes it. Three rules are each the result of a
field failure: it is **Win32-only** (a Tk root in a background thread set
`tkinter._default_root`, so the dashboard's first `StringVar` failed with
`RuntimeError: main thread is not in main loop`); it is **topmost and re-asserts**
`HWND_TOPMOST` every 0.5 s (`WS_EX_TOPMOST` alone was covered by a desktop icon);
and it **paints itself on `WM_PAINT`** from a class brush + `DrawTextW` instead of
using a layered surface, because `UpdateLayeredWindow` loses its content when the
window is shown or re-positioned — which the topmost rule requires.

`assistant.main()` shows it as its first statement; `ui_worker.run()` calls
`_close_startup_hint()` through `root.after(0, …)` right after `deiconify()`, so
it disappears the moment the window is mapped. `startup_timing.py` is the launch
clock behind the three `STARTUP:` log lines (imports done / worker threads
created / window shown); its origin is the probe on a source launch and
`assistant`'s own import in a packaged build.

### Licensing and online-service boundary

`licensing.py` is the local authorization boundary: it verifies signed license
documents using the public key packaged with the desktop application and keeps
the automation gate non-throwing. The latest submitted activation code and its
safe validation result live in the user-owned `license` configuration section;
the signed `license.json` is the entitlement authority. A verified rejected
replacement code removes that entitlement and locks every automation worker,
whereas transport/TLS/server-availability failures remain distinguishable and
do not erase a previous entitlement. For a `MAL-` activation code, it derives
an opaque stable fingerprint locally and calls the fixed activation API at
`https://211.149.169.194:8443/api/v1/activate`. The customer never supplies an
endpoint. A successful v2 response is Ed25519-verified, checked against the
local fingerprint, and atomically saved as `license.json`.

Fingerprint collection has its own explicit failure category. Immediately
after Windows boot, CIM/WMI firmware or motherboard providers may not yet be
ready; fewer than two stable signals returns **设备未就绪，稍后重试**. A failed
pinned server request returns **激活验证失败** instead. This prevents a local
startup race from being presented as a server outage while keeping raw device
values out of logs.

**Device binding is by signal digests, not by one hash (v1.3.16).** The composite is
a SHA-256 over the readable subset of `windows` (`MachineGuid`), `firmware` (SMBIOS
UUID) and `board` (baseboard serial), and it changes for the same hardware when
Windows rolls its registry back or when only two signals answer. Both sides therefore
work with the per-signal digests: `licensing.device_identity_for_request()` returns the
composite **and** the digests in one read, every licensing request carries
`{fingerprint, components}`, and the server stores them on the binding
(`ActivationCode.binding_components`, `binding_minimum_matches = 2`). A request is
accepted when the composite matches or when at least two recorded digests still agree;
the code then re-anchors to the composite that request reported, and
`carry_device_state()` moves the device row (equipment id, counters, memo, ban) to that
composite in the same transaction so one PC keeps one equipment id. Client document
verification mirrors it: a payload carrying `machine_binding` is judged by
`_machine_binding_status` (≥ `minimum_matches` digests), a payload without it by
composite equality. A refusal caused only by the device check (`BOUND_CODE`,
`DEVICE_MISMATCH`) records the attempt but never spends the 10-failure budget, because
that is what used to ban a customer's own restored PC. Reverse compatibility: a client
that sends no digests is answered with a document that has no `machine_binding` and
keeps the exact-composite rule, and a heartbeat or activation can never claim a code
that is currently unbound (an operator `unbind` must stay effective).

The activation server is a separate Django repository and owns code issuance,
device binding, expiry, bans, the PostgreSQL database, and private signing
material. `LICENSE_SIGNING_PRIVATE_KEY` is an environment-only Base64url
Ed25519 private key. Its matching public key is the `license_public_key.json`
file shipped with the desktop release. The desktop repository must never
contain the server database, plaintext activation inventory, signing private
key, TLS private key, operator token, or auto-lie product secret. Its binding
policy is one code to one fingerprint and one *current* code per equipment:
activating a new code detaches the earlier binding, while that earlier code keeps
its expiry and its own remaining auto-lie balance for a later rebind. The
remaining balance is code-owned and the device column the desktop is shown is
only the aggregate of the equipment's active codes.

`pinned_tls.py` is a transport-only component. It reads the public pin from
`activation_server_pin.json`, checks the server TLS public-key hash before a
request body is sent, and never falls back to plain HTTP. Safe milestones are
written to the dedicated `server-client` logger, which `assistant.py` persists
as `server_client.log`. This log records no activation code, fingerprint,
token, or secret. `post_json(..., logger=…)` lets a caller send a request's
connection trace somewhere else: the lie-events accounting request is part of
automatic lie handling, so its trace goes to `auto_lie.log` with the rest of
that feature instead of into the licensing connection log.

`auto_lie_secret.py` is the in-process credential boundary. A successful
activation or three-hour license heartbeat may contain an optional auto-lie
credential. `licensing.py` hands it to this module only after the pinned TLS
request and signed license response have been accepted; the module keeps it in
memory and replaces or clears it atomically. `assistant.py` reads this runtime
value only while opening the auto-lie WebSocket. No configuration, local
license, client log, or release package stores it. The server encrypts its
operator-managed copy at rest in PostgreSQL. This path is additive to the
versioned activation response so older clients can safely ignore it, and it
does not modify vendor `autolie_api/` code.

Only an explicit `auto_lie` object in a reply changes the credential:

- a non-empty `secret_key` stores it, and an empty one clears it (the server
  withholding it — what a device with no passes left receives);
- a reply that does not mention `auto_lie` at all leaves it **alone**; silence is
  not a verdict, and treating it as one used to disarm 自动过测谎 until the next
  three-hourly heartbeat;
- the credential is **not** cleared before a request. Clearing it up front meant a
  licensed device with passes left held no credential for the whole heartbeat
  round trip, which is what produced "测谎窗口出现时本机没有测谎密钥";
- `validate_via_server()` drops it on the outcome instead: any failed heartbeat
  (transport, TLS, or device-not-ready) and any verdict that the license expired
  or was revoked. A successful heartbeat never does. `activate_via_server()` drops
  it on a refusal, a failure, a rejected document, and on a success whose reply
  carries no `auto_lie` — a new code must not inherit the previous code's
  credential.

`CredentialRedactionFilter` is attached to every file handler, so the credential
cannot reach a log even through vendor code that prints a masked preview of it.

### Asynchronous auto-lie lifecycle accounting

`lie_accounting.py` is a durable accounting boundary, never part of the live
WebSocket/cursor stream. Once the authenticated WebSocket handshake is ready,
the adapter persists a UUID locally and asynchronously queues a `STARTED`
report with a random 0–30 second spread. The upload stream never waits for that
request. The live stream is outcome-controlled rather than fixed to a frame
count: after the feed begins, the UI observes the game from 10 to 40 seconds.
Two consecutive fresh captures containing a sufficiently covered 40×40 blue
success box queue `success`; only a verified black-room marker loss queues
`failed_marker_missing`. Terminal reports use their own 0–30 second spread,
but are never scheduled before `STARTED` has been acknowledged.

The outbox makes retries idempotent by UUID. A normal close queues success for
unfinished events, gives the sender a bounded 500 ms chance, and preserves any
unsent update for next launch. A forced termination cannot run client code;
the server therefore settles only rows older than two minutes at the same
device's heartbeat, and rows older than ten minutes in one indexed periodic
cleanup. Both windows use server `recorded_at`, never the client occurrence
time, so a newly received start cannot be inferred complete while its delayed
terminal report is still expected. Each event is settled independently; the
cleanup is one server job, not one timer per client.

Two details keep the outbox honest across versions and outages. A transport
failure (`server` or `device_not_ready`) is not a verdict: the row is kept and
its due time moves 60 s out, and a start that has not been accepted yet blocks
its own final report — the ordering rule is enforced by the data, not by the
caller's timing. A row persisted by a pre-lifecycle release (a completed event
with no `started_due_at`) is migrated on load into a start followed by its prior
`success`, so an update cannot orphan an older pending event.

The terminal outcome is evidence-based, and the failure evidence belongs to the
UI layer because the marker is read there. `ui_worker.py` arms the observer on
`feed_started`, waits ten seconds for the lie dialog to reach its terminal
state, then accepts `success` only after two consecutive fresh blue-box matches
at at least 0.90 coverage. It queues `failed_marker_missing` only after
`_AUTO_LIE_FAILURE_MISSING_FRAMES` (15) consecutive fresh snapshots without a
marker — the black-room state. A server-initiated socket close is transport
state, not a verdict: capture and observation continue through the 40-second
deadline. If the socket is closed and neither visual result arrives by then,
the agreed fallback queues `success` without a confirmation click, resumes the
previously paused patrol, and ignores the stale detector square until it clears.
That clear event resets the one-window guard so the next real lie dialog is not
disarmed. An interrupted pass (Esc, application close) is not a failure and
stays pending for the server's own settlement. The manual **测试API** drill is an
operator-run check of the same upstream service, so it keeps the immediate
begin-and-finalize-`success` accounting instead of the live lifecycle.

The server keeps its established `device` response for compatibility and adds
`autolie_fingerprint_usage` containing current auto-lie permission, remaining
balance, usage counters, mode, and unsettled count. `licensing._with_server_device()`
merges that additive object into the live `LicenseStatus`; `UiWorker` applies
it on its Tk thread and redraws the always-visible 设备码/usage line immediately.
Routine local license checks retain this online state for the same license,
rather than erasing heartbeat data that local signed documents cannot contain.

That merge deliberately resolves the two representations of the balance in one
order: a numeric `remaining_auto_lie_count` in the response wins outright, the
count is cleared only when the response carries the key with a null value, and
`remaining_auto_lie_unlimited` is believed only together with that null. The
desktop state therefore cannot hold a finite balance and the unlimited marker at
once, which previously let a stale `true` flag render a genuinely limited grant
as 无限 until the next restart; `UiWorker._render_lie_usage()` prints the count
before the marker for the same reason. The authorization caption treats
`device_not_ready` as a purely local device-readiness state, so it shows that
message alone instead of pairing it with 设备：等待服务器返回, and clicking the
device code renders （已复制） for 1.5 s before re-rendering from the authoritative
status — a heartbeat that arrives during that second is not overwritten by stale
caption text.

### Unified license edition and device notes

Licensing no longer has NORMAL/NP product behavior. New server-issued records
use the single compatible `normal` wire value, while the desktop accepts older
signed NORMAL/NP values without exposing an edition choice or enforcing a
feature split. This keeps previously issued documents valid while making all
future activation and feature gates identical.

The operator console maps an activation code's stored fingerprint binding to
the corresponding opaque `equipment_id` before displaying it. Raw fingerprint
hashes stay off the operator-facing code table. `FingerprintSecurityState.memo`
is a 24-character shared label. `POST /api/v1/device-memo` validates the same
allowed character set on the pinned server boundary, saves it to the bound
device, and returns the updated normal device response. The desktop persists
its local copy in `user_config.json` and sends this request asynchronously, so
memo editing cannot block capture, movement, or auto-lie handling.

### Customer self-unbind

`POST /api/v1/device-unbind` is a narrow, pinned-TLS customer operation. The
desktop reads the original code from its local `user_config.json` and combines
it with a freshly collected fingerprint. `licensing.unbind_device()` canonicalizes
and hashes the code, locks the matching `ActivationCode` and
`FingerprintSecurityState`, and accepts only the code currently bound to that
same fingerprint. The plaintext code is neither persisted by the server nor
placed in a client/server log.

The server rejects an unlimited-mode code with the Chinese message
`测谎未结算，请联系管理员结算后解绑。`; operator settlement is required before a
device move, even with an unsettled value of zero. For a counting-mode code,
the server uses its `Asia/Shanghai` local date with
`FingerprintSecurityState.self_unbind_day` and `self_unbind_count`: a new date
resets the count and at most two successful self-unbinds are allowed that day.
The successful transaction clears only `ActivationCode.fingerprint_hash` and
refreshes the old equipment's derived quota cache; expiry, code-owned balance,
and auto-lie history remain with the code for its next activation.

On the desktop, `UiWorker` starts this request on the `device-self-unbind`
thread. Its result queue is consumed on Tk: success copies the original code,
removes `license.json`, clears the in-memory auto-lie secret, and invokes the
normal licensed-function lock before showing the success dialog. A refusal
changes none of that local state and instead presents the server's Chinese
reason. This ownership split ensures TLS I/O cannot delay capture, movement,
or automatic-lie handling.

`ActivationCode.auto_lie_unlimited_mode` selects code-owned counting versus
unsettled usage. A finite code reduces `remaining_auto_lie_count`; an unsettled
code leaves it unlimited and increments `auto_lie_unsettled_count` on `STARTED`.
`auto_lie_settled_at` is a code-owned accounting baseline, so settlement and a
count-to-unsettled mode switch reset the current-window total/success/failure
view without rewriting historical lie-event rows. The device console's settle
and switch actions are enabled only where that mode permits them.

The authorization-code list has one authenticated lookup boundary:
`POST /console/api/codes` accepts either a public `equipment_id` or an original
activation code. For the latter, `operator_api._list_codes()` passes the value
through `canonical_code()` and `code_hash()` before querying the unique
`ActivationCode.activation_code_hash` index. This lets an operator resolve a
plaintext code to its authorization ID without ever exposing the stored digest
or writing the plaintext to URL logs, audit rows, or response data. The legacy
GET list form remains available for a paged, non-sensitive list request.

### Automatic lie service endpoints

`auto_lie_backend.py` owns the live RoiTrack deployment route, so an endpoint
change never touches vendor files or the licensing backend. The table itself lives
in `endpoints_protected.py`, which releases ship compiled as a `.pyd`: WebSocket
`117.50.223.113` ports **8001, 8003, 8007, 8009, 8010, 8013 and the 8888
dispatcher**, plus the HTTP sync instances 8002, 8011 and 8012. The split is
measured, not assumed: 8002/8011/8012 answer every WebSocket upgrade with `404`
because the HTTP sync service owns them, 8888 serves both transports so roughly a
third of its connections land on the wrong one, and a probe that fails is simply
skipped by the preflight. `select_auto_lie_ws_endpoints()` returns a
system-entropy Fisher-Yates order over the WS rows and the startup preflight probes
that whole set in one concurrent batch (highest `slots_left` wins, arrival order
breaks ties). The choice is deliberately random rather than a fingerprint modulo:
a modulo assignment leaves devices lopsided when workers are added, removed, or
overloaded.

`assistant.py` consumes that order twice:

1. **Preflight** (`warm_auto_lie_endpoint`, the `auto-lie-preflight` thread)
   takes concurrent random groups of three ports. It chooses the first returned
   `ProbeResult` whose `slots_left` is positive and cancels the unneeded sibling
   probes instead of waiting for them. A probe is a capacity observation, not a
   reservation or connection allocation; the selected endpoint and the full
   shuffled fallback order are cached. No handshake happens here because the
   protocol drops an idle authenticated connection after ten seconds without
   frames.
2. **Live pass** (`open_prepared_auto_lie_backend`) tries `ordered_candidates()`
   — the cached instance first, then every remaining instance of the same order,
   no duplicates — doing a real connect + RTF1 handshake per instance. A failure
   is logged to the run log and to `auto_lie.log` and the next instance is tried;
   only when all fourteen fail does the pass raise. The HTTP health check stays
   excluded, because it is diagnostic-only and must never delay a live event.

The video drill takes one randomly chosen host with all of that host's ports, so
the vendor's own probe selects the best instance of it.

### Focus loss is a pause, not a stop

`focus_worker.py` clears the automation gate and releases the held direction
keys the moment the selected window stops being foreground, and re-opens the gate
by itself when it is foreground again — for any gap length. Only a manual Stop
Patrol ends a run, so `FocusWorker` has no terminal-stop callback and
`assistant.py` no longer supplies one. Nothing can be delivered while the game is
away regardless, because `WindowKeySender.key_down()` and `tap()` both refuse a
key unless the foreground predicate is true.

That predicate accepts two windows: the game window itself, and — since a hung
client keeps the foreground but not in its own process — the DWM *ghost* stand-in
Windows draws for it (class `Ghost`, owned by `dwm.exe`, title = the game's own
title plus a localized "not responding" suffix). A lag spike therefore no longer
reads as "the operator switched away" and no longer stops the patrol after the
grace window. The match is by class plus that title relationship, so an unrelated
focus thief, another window's ghost, or a vanished game window still counts as a
loss, and the hang is reported once per episode.

### Game-window identity and auto-lie transition guard

`WindowKeySender` tracks each discovered game HWND together with its process ID,
Windows process-creation token, and executable name. An HWND replacement in the
same process is a soft UI/renderer recreation, which is common while a leaking
client is temporarily unresponsive; it produces only a five-second auto-lie
surface-settle guard. A replacement belonging to a new process remains a true
restart and produces the 30-second login-surface guard. The guard is evaluated
only when the lie detector supplies a candidate, clears stale candidate work,
and never changes the persisted 自动测谎 setting. The corresponding ttk control
does not accept keyboard focus and consumes Space/Enter, because patrol's global
input must not silently change an auto-lie entitlement setting if the dashboard
temporarily becomes foreground.

### Server deployment compatibility boundary

The desktop application and `maple-assistant-server` are independently
deployable only across their stable, versioned API contract. A compatible
server replacement retains the TLS private key (therefore the client pin),
`LICENSE_SIGNING_PRIVATE_KEY`, PostgreSQL database, `/api/v1/activate`, and
`/api/v1/validate`. Response additions are optional; removals, renamed fields,
new mandatory fields, signing-key rotation, or TLS-key rotation require a
coordinated desktop release.

The self-unbind feature additionally requires server migration
`licensing.0015_fingerprint_self_unbind_limit`. It is additive: two nullable/
defaulted rate-limit fields on `FingerprintSecurityState` and the new
`/api/v1/device-unbind` route. Deploy the migration before distributing a
desktop client that shows **解绑**. Older clients are unaffected; a new client
against an older server receives a normal pinned request failure rather than
changing any binding locally.

On a server failure, restoring the previous compatible server code against the
same database and keys restores existing clients. Online validation runs
immediately at desktop launch, so a newly started client locks while the server
is unavailable. A client already running from a successful validation stays
active only until its next three-hour heartbeat; that failed validation locks
automation. Server schema updates should be additive and code rollbacks should
remain compatible with the migrated schema rather than attempting a destructive
database downgrade.

**A pending online check can never freeze the desktop (v1.3.22).** The header shows
`正在验证在线授权…` and the automation panels stay locked while
`_license_online_validation_pending` is set, so that indicator must always resolve.
Three rules guarantee it: `UiWorker._license_heartbeat_round()` wraps one validation
round in `try/except` and turns any raise into a `heartbeat_error` verdict (a dead
heartbeat thread used to leave the yellow text on screen with no way out);
`_drain_license_heartbeat_results()` clears the indicator **before** applying the
verdict, so a failure while rendering it cannot keep the header pending; and
`LICENSE_PENDING_WATCHDOG_SECONDS = 75` resolves a check that never answers into a
`heartbeat_timeout` failure that keeps the `↻` refresh usable and asks for a
background retry. The same module therefore never reports an unknown local-service
or CIM state as a licence verdict, and an operator always has a button to press.

### Shared capture pipeline

`capture_worker.py` establishes the shared frame cadence: **5 FPS**. Consumers receive the same capture generation instead of each creating their own screen-grab loop. Frame-count thresholds are calibrated against this cadence, so time-based behavior stays consistent.

The capture path follows this order:

1. Select and verify the target game window when capture requires focus.
2. Capture one game frame.
3. Publish that frame and its generation timestamp.
4. Let vision and event consumers analyze it without performing another capture.

This shared model prevents conflicting focus changes, reduces capture overhead, and makes marker-loss and timeout counters meaningful.

`LieScreenshotRecorder` is a passive diagnostic consumer of that same stream.
When a lie window, disconnect, or countdown begins, it receives the already
published 5 FPS frames through a one-frame overwrite queue, writes JPG evidence
on its background writer, and later composes the diagnostic MP4. It never calls
the window capture API itself. If disk writing falls behind, stale diagnostic
frames are discarded rather than delaying the shared capture, minimap analysis,
movement, or live auto-lie stream. While the normal capture worker is parked,
the existing parked-watch capture publishes the same cadence to the recorder
only for an active recording.

### Minimap geometry and position

`minimap_detector.py` locates the actual minimap border and detects the yellow character marker. All normalized map coordinates are calculated from the detected border, not from a fixed screen region.

There are three distinct concepts:

- **Search region:** a broad area used to find a candidate minimap.
- **Verified geometry:** an OpenCV-confirmed border that is safe to record and use for normalized coordinates.
- **Measured canvas:** the map panel's own inner rectangle inside that border. Whenever it can be measured (or is recalled from earlier in the session) it is the marker/patrol analysis region and the yellow diagnostic rectangle; when it cannot be, no canvas is claimed at all.

A broad search region is never promoted to saved geometry. This protects patrol calibration when the minimap changes size, the UI overlays the game, or a candidate search rectangle is larger than the map itself.

The canvas is measured from the captured pixels, not derived from the window: `_measure_inner_canvas()` takes the frame's detected window, builds its border contour tree, and accepts the largest rectangle nested directly inside the window's border that is inset on every side and covers a plausible share of the window. A fixed height, a fixed bottom offset, and a proportion of the window are all deliberately rejected — the game does not rescale this HUD uniformly between client widths, so a proportion that happens to fit one client is wrong on the next. Rectangles nested deeper than the window's border are map artwork or a panel drawn inside the canvas and are never adopted, because one of them would cut the character marker out of the analysis region. Two further passes (a fainter Canny threshold, then a gap-bridged edge map) cover a faint border and a border broken by map artwork, and the plain pass is preferred because closing an edge map can merge the canvas with the artwork and widen the box.

The resolution order is: the separate inner-border detector's measurement (including its held previous result) → an inner contour the outer pass already found → this pixel measurement → the canvas measured earlier in the same session, held through a few pixels of jitter so the coordinate frame does not move under a standing character, and cleared by `reset_geometry()` with the rest of the session geometry → and otherwise no canvas at all. That last case is deliberately honest rather than generous: `MinimapDetection.canvas_measured` is false, `assistant.py` flashes only the minimap frame, and it logs that no yellow marker/patrol region was drawn. A rectangle that claims the whole minimap window (or the broad search region) as the map canvas is worse than no rectangle.

Recorded points contain minimap-relative X/Y values. Layer recognition uses recorded Y anchors and asymmetric layer bands: the top of a layer is more tolerant than its confirmed base. World-Y tracking provides continuity between frames and is re-anchored only by explicit recovery logic, not by ordinary movement such as stepping onto a bench. A recorded `rope_pos` is a physical landmark: its normalised X/Y is passed through unchanged for the climb target. Unlike adaptable endpoints, it is never reprojected through a later canvas or diamond measurement, because that measurement can jitter and turn a correctly recorded rope into an unreachable air target.

**The marker is quantised to whole minimap pixels.** The yellow diamond is drawn at whole pixels of the measured canvas, so a normalised X can only take values one **column** apart — `1 / analysis_width` (0.007692 on the operator's 130 px canvas, 0.006849 on the earlier 146 px one) — and Y one **row** (`1 / analysis_height`: 0.008772 at 114 px, 0.007143 at 140 px). Any rule that asks "did it move" finer than a column or a row is measuring the drawing, not the character: a 站桩 resting window whose near side was 0.0075 could never accept the 0.007692 column next to the anchor, and an X-stall epsilon of 0.003 (0.39 of a column) "proved" a stall on a marker that had advanced a whole one. `_layer_marker_row()` and `MovementWorker._stationary_marker_column()` therefore read the row and the column from the recorded `coordinate_v2.recorded_layout` of the layer in question, with the historical constants (`STATIONARY_MARKER_ROW_REFERENCE` 0.008772, `STATIONARY_ATTACK_FACING_ZONE_SHIFT` 0.0075) only as fallbacks, and every 站桩 window, turn point and stall epsilon is built from those two values.

Each layer may also own X-sorted, immutable directional jump points. A point records X, Y, and either left or right travel direction. During a horizontal leg, the direction must match the leg. During an active rope climb, either directional record may be selected if the marker matches its X/Y window: the recorded direction is only a preference there (it breaks a tie when a 左跳 and a 右跳 sit at the same height), because a climb has no horizontal leg to compare against. Gating a rope point on the direction the character happened to *walk in* to the rope made a point recorded as a right jump invisible during a return climb that approached from the right — the rope jump point that never fired. The matching policy is intentionally asymmetric: X is ±0.010, while Y is ±0.020 to accommodate vertical rope movement. A matched point is marked passed only after the dedicated jump worker accepts it.

`PatrolController` also stores global X-sorted split points and layer-owned flower and skill
points. A split is a vertical map boundary rather than a floor: `part_for_x()` assigns records to
one of the left-to-right parts. Route construction skips a layer in a part with no supporter, so a
second floor can exist only in one side of a divided map. On entering an available layer/part,
`MovementWorker` chooses the nearer endpoint as the first target; the selected endpoint order then
remains fixed for that layer's configured number of patrol passes. Skill points retain a bindable
key and issue it when the marker crosses the point. Flower points deliberately retain their own Y
identity even when they share rope X, allowing a rope circuit to distinguish 花1 from 花2.

### Patrol and movement

`movement_worker.py` owns the patrol state machine. It reads the latest character/map state, resolves the current recorded layer, and emits decisions such as patrol left/right, move-to-rope, climb, return-to-route, recovery, or safe wait.

Movement decisions remain per-frame; their INFO rendering is not part of the
control loop. `_movement_status_log_signature` records stage, route, layer,
action, and a log-only rounded target. A signature change is emitted
immediately. `_movement_status_log_position` independently emits a `[moved]`
sample whenever either normalized coordinate differs by at least `0.003` from
the last emitted position. If neither changes, a three-second `[steady]`
heartbeat preserves liveness. Stuck/no-progress/layer-fallback warnings have
their own paths and are not rate-limited by this status sampler.

Patrol has these core rules:

- Routes are an inclusive range of recorded layers, from bottom to top.
- The assistant can start on any layer. It either patrols that layer or follows the recorded route back into range.
- Crossing a recorded endpoint advances the route phase only after the intended direction reaches or passes its target.
- A return drop ends on landing evidence read from the marker, never on the world-Y tracker: the marker's own recorded band, or — when the landing is away from the recorded row and therefore matches no band — the at/below-bottom-floor and bounded nearest-floor answers ordinary patrol already uses. Those answers are computed over **every recorded floor** (`_landing_candidate_layers()`), not only the patrol range: with a single-floor range the floor a descent is aimed at is otherwise not even a candidate. Both relaxed answers require an Alt+Down chord to have really moved the marker down by at least `RECONNECT_DROP_Y_PROGRESS` (0.015) and the reading to hold for two consecutive settled frames, so a character falling *through* a floor is never read as landed. The world-Y tracker is excluded here because at a fresh start above the route its origin is anchored to the route's top floor while the character is still above it.
- The world-Y tracker is guarded against its own drift (v1.3.35). The two shift estimates (against the stored reference and against the previous frame) must agree within `ESTIMATOR_AGREEMENT_DIAMONDS = 0.35` diamond before one may replace the other — the previous 1.50 / 0.75 allowed a silent switch more than two floors apart. `reanchor_world_y()` refuses a correction larger than `WORLD_REANCHOR_MAX_FLOOR_FRACTION` (one floor) and logs the refusal, because such a correction means the floor belief is wrong and writing it puts the coordinate outside every recorded band. `_world_drift_check()` re-anchors a cruising drift (strict, so refused when a floor or more) at most `WORLD_DRIFT_MAX_REANCHORS` (2) times per `WORLD_DRIFT_WINDOW_SECONDS` (20 s) and then marks the origin untrusted instead of trusting a belief. Evidence: the 11:24 log re-anchored +1.647 and then −1.602 while the character stood still at its 桩, after which every floor read unresolved and the unresolved-floor recovery started pressing Alt+Down.
- A marker that matches **no recorded floor at all** is an unresolved floor, and the worker changes layer deliberately instead of walking it (`_unresolved_floor_drop_decision()`). It arms after four settled frames, presses Alt+Down, and after two chords without downward progress holds the nearer outer side (X > 0.5 → left, X < 0.5 → right) for 5 s, then the opposite side, resuming the chords whenever a hold produces a descent; it stops after 3 edge cycles or 12 chords. Since v1.3.51 those two side passes are `drop_edge_left_down` / `drop_edge_right_down` — the reconnect respawn's Direction+Down hold, started through `_start_reconnect_drop_edge_hold(..., source="unresolved")` with the rope-attach watch armed for that side — and not plain walks: left/right are ignored on a rope, while the Down half still slides it (the 14:54 log stayed at `pos=(0.260000, 0.230392)` through a plain-walk pass on each side). Placement matters: the check runs after `route-complete` and before `stationary-attack`, so it preempts the anchor/patrol walking an unresolved reading would otherwise produce. It is gated on real vertical owners only — `_return_mode`, `_descending_to_first`, `_climb_state.up_held`, a jump-point Up claim, the reconnect drop recovery (and only while its `drop-to-route` return is running), a pickup leg, and a pending post-reconnect route check — and `_unresolved_drop_blocker()` names the owner in the log. `_climb_state.phase` is deliberately *not* a gate: a completed rope attempt leaves the phase non-idle after Up was released, and treating that bookkeeping as a climb kept the recovery from ever running.
- **The ladder needs a real descent, and giving up is not permanent (v1.3.53–v1.3.63).** A character bouncing on a rope moves one marker row on almost every frame, so "the marker moved" is not evidence of a fall: the Alt+Down accept now requires `UNRESOLVED_FLOOR_DROP_FRAMES = 4` settled frames AND `UNRESOLVED_FLOOR_SWEEP_FRAMES = 3` further **monotone** descending frames (the 16:01 log oscillated 0.097938 ↔ 0.170103 for six seconds and not one chord was sent), and the Direction+Down edge hold only counts as "there is a drop here" after `UNRESOLVED_EDGE_DESCENT_FRAMES = 3` samples stay down (one sample below the start cancelled every hold after ~0.2 s in the 17:48 log). Running out of attempts is no longer the end: after the last chord the ladder waits `UNRESOLVED_DROP_RETRY_COOLDOWN_SECONDS = 30` and tries again, instead of leaving the character parked for ever (`action=wait (left-most reached or crossed)`). While the ladder runs it owns the layer: `recovery_owns_layer()` makes `AttackWorker._recovery_blocked()` pause attacks and keeps the self-rescue probe from restarting the episode mid-sequence, and a completed rope attempt that produces no landing never re-arms the Up hold.
- A planned descent never spends a chord on a falling marker (v1.3.51). `_final_drop_arrived()` requires at least one real Alt+Down chord before it accepts a landing, and that rule used to press Down+Alt on a marker that was still mid-fall — the 12:32 log did it one capture after the 等死花 rope departure, on a character standing on layer1, which reads as a wrong jump because Alt is the game's jump key. Two gates keep it honest: the `drop` branch of the frame loop withholds the chord while `self._marker_settled_now()` is false for a descent (`_descent_drop_needs_settled_marker()` covers `drop-to-first`, the return drop and the split/timed circuits) and logs `DROP hold: …`; and `_descent_entry_on_first_layer` — recorded on the frame that ARMS the descent — lets a descent that began with the marker already inside the first layer's band be accepted on a settled marker, because there is nothing under the character to drop through.
- Vertical ownership claims are dropped together with the physical key. `_forget_up_claims()` clears `_climb_state.up_held` and the whole jump-point session, and `_release_stuck_keys()` calls it immediately after its forced key-ups — the Start Patrol, confirmed-fall and global `INPUT RESET` paths all pass through there. `_begin_jump_point_pass()` refuses to inherit a claim from the previous pass, and `_jump_point_session_expired()` releases a jump-point claim that produced no landing, no handoff and no rising marker after `JUMP_POINT_SESSION_MAX_SECONDS` (3 s). A claim that outlives its key is what replaced every later rope climb with `action=wait (recorded directional jump point owns Up; waiting for landing)`.
- Rope jumps have no patrol-start grace (v1.2.280). Standing inside the rope band means the mount jump is the wanted action; the old three-second "do not jump onto the rope the character happens to start next to" hold cost three seconds of every Start Patrol at a rope and left the attack blocked for the same window. The stair-jump stall detector keeps its own start grace, because a character that has not moved yet is not one stuck at a stair.
- The reconnect drop recovery walks an edge after `RECONNECT_DROP_STALLED_ATTEMPTS` (2) stalled chords and is bounded by `RECONNECT_DROP_MAX_EDGE_CYCLES` and `RECONNECT_DROP_RECOVERY_MAX_SECONDS`.
- A missing route produces a safe wait state rather than accidental movement.
- Stand-still attack captures its temporary position at each manual patrol start and does not require recorded layer membership.

Endpoint turnover is a short movement-owned transaction. `_advance_route_endpoint()`
immediately releases the old held direction and records the one expected
opposite direction. It sets `direction_transition_event`, which blocks attack
and other competing input, through the 100 ms neutral interval. `_send_walk_hold()`
is the only sender that may satisfy that pending direction; it sends the new
key immediately after the neutral interval, even if the preceding attack is
still active, then holds the gate for a 60 ms post-send guard. If that attack
was active, `_service_endpoint_turn_rearm()` retains the gate through the
attack, samples a post-attack X baseline, and accepts the original key only on
the next fresh frame with at least 0.003 X reverse progress. Otherwise it
performs one `20 ms` reverse key-up/key-down re-arm. The hold manager preserves
the reverse hold while this state exists. The gate is then cleared, and a
watchdog clears a stranded pending turnover on lifecycle interruption. This
prevents overlapping directions and attack swallowing without making the
endpoint gate a long patrol pause.

**An endpoint that leads to the rope is a handoff, not a reverse (v1.3.51).**
The last horizontal leg can end with the next route phase being `rope`/`up`/`stand`;
`_begin_endpoint_turn()` used to return immediately for that case, so nothing
released the old walk key (the character rode up to 0.11 past the recorded
endpoint while `route state: …rope` was already active) and the following
direction change went through the *general* `_send_walk_hold()` switch, which
pends on `MotionArbiter.attack_motion_active()` for `max(1.0, attack_grace + 0.1)`
— 1.3 s with a 1.2 s grace. At a 0.8 s attack cadence that predicate is true
almost continuously, so every such handoff burned the whole cap: the 15:09 log
holds the rope phase for 4 s of `attack skipped: patrol direction handoff is
active` plus the walk back from the overshoot. Now the non-directional phase
releases the walk at once through `_release_endpoint_walk()` (no event is set,
because nothing is reserved to protect), and the general handoff asks
`_attack_handoff_wait_seconds()` for the **remaining** part of the current grace
(`grace - (now - last_attack_at) + 0.05`, clamped to 0.05–1.25 s). The classic
left↔right turnover is unchanged.

Movement never sends raw, competing direction requests. Every decision goes through the input boundary and, for atomic motions, the dedicated motion worker.

**A Direction+Down chord is never split (v1.3.63).** `_start_reconnect_drop_edge_hold()`
owns a two-key action, while `_release_endpoint_walk()`, `_begin_endpoint_turn()` and the
walk-direction switch could each release just the direction half through
`force_key_up()`, which bypasses the input ledger and therefore does not know a chord is
held: the field log showed `key-up forced=left reason=patrol endpoint reached`
releasing Left while Down stayed down. `_edge_chord_owns()` now guards all three call
sites, so an edge hold ends only when the whole chord is released.

The rope escape (`DROP_ROPE_ESCAPE_*`) is cancelled by a **real** descent only:
`DROP_ROPE_ESCAPE_MATERIAL_DESCENT = 0.08` replaced "any movement larger than the
tiny-step window", because a character bouncing on a rope swings its marker 0.04–0.07
per frame and cleared the whole watch on the first bob, which made the escape
unreachable.

Self-rescue uses a private `MovementWorker` ownership gate rather than the
shared `PatrolController`. A suspected stall is verified after
`rescue_stuck_frames` near-unchanged captures (the shipped 10 frames ≈ 2.0 s at
5 FPS, see the stall rescue section): attacks are blocked for
`rescue_probe_attack_block_seconds` (2.0 s) while the rescue worker presses Right
for two sampled frames, waits for a fresh marker, then Left for two sampled frames
(`RESCUE_STALL_PROBE_FRAMES = 2`, `RESCUE_STALL_PROBE_FRAME_SECONDS = 0.20`). A
marker X displacement of at least 0.006 rejects the rescue; no drop or route
restart is allowed. The probe is bounded to 1.8 seconds, and a rejected probe
leaves the detector quiet for `RESCUE_PROBE_BACKOFF_SECONDS = 15`.

While this private gate is active, the main movement loop continues to consume
captures and publish `last_observation` for the probe, but skips ordinary
route key decisions. Patrol remains logically enabled, so a rejected probe
cannot generate `patrol-paused`, a false external-stop UI update, or a normal
route `wait` decision. Only a confirmed rescue holds this private gate while
it performs its separate recovery work; only terminal failure or auto reconnect
may disable the shared patrol controller.

**What does not count as a stall (v1.3.53–v1.3.63).** Three false positives were
closed. A recorded skill point freezes horizontal movement for its cast (~0.55 s), and
those frames used to count: the 18:42 log showed ten stationary frames during a C cast
probing Left/Right against the arbiter's own motion, declaring the character stuck on a
rope and jumping it off layer2 — `_skill_cast_in_flight()` now freezes the counter and
the anchor (it neither counts nor resets, so the honest 10-frame / 2 s detection is not
pushed out to ~5 s either). Vertical movement is not "no progress": the on-route block
returns early while `_movement_busy_now()` (rope climb, stair, jump) or a return mode
owns the character. And off-route progress is judged on X plus a **monotone vertical
run** — `OFF_ROUTE_MONOTONE_PROGRESS = 0.04` accumulated in one direction over
`OFF_ROUTE_MONOTONE_STREAK = 3` steps larger than `OFF_ROUTE_STEP_EPSILON = 0.004` — so
a slow climb counts while a rope bob (sign flips every frame) does not.

An attached rope climb has a separate raw-position watchdog. `ClimbState`
retains its last marker X and Y; four consecutive fresh captures with neither
coordinate changing, outside a next-layer arrival confirmation, indicate that
the physical Up hold was likely interrupted even though the climb state remains
attached. The movement worker releases the stale Up claim and performs one
`Alt+Left` persistent climb jump, then resumes normal attachment verification.
This is deliberately earlier than the world-Y stall fallback and is suppressed
at rope-top arrival, where a stationary marker is normal.

### Stand-still attack and its recovery (v1.3.27 – v1.3.35)

The 站桩 anchor is temporary: `_stationary_attack_anchor` is captured at a manual
patrol start (and again when a dual post changes), so the recovery window is local
to that anchor rather than to a recorded layer.

**The X side owns position and facing.** `_stationary_anchor_x_accepted()` is the
single resting window: ±`STATIONARY_ATTACK_X_TOLERANCE` (0.015) shifted toward
the selected 朝向 by `STATIONARY_ATTACK_FACING_ZONE_SHIFT` (0.0075), with each side
forced to be at least one marker column wide. Corrections always target the exact
anchor, and `_stationary_facing_turn_x()` snaps the opposite-side turn point to at
least 1.05 columns from it, so a turn point can never sit between two columns and
be unreachable. **范围桩** widens the half-window to `stationary_blur_zone` - an INSTANCE value,
seeded from `STATIONARY_ATTACK_BLUR_ZONE` (0.045) and changed by
`set_stationary_blur_zone()`, which clamps to
`STATIONARY_ATTACK_BLUR_ZONE_MIN`..`_MAX` (0.015..0.200) and drops the pending
per-leg goal.  The panel's `范围` field edits exactly that value (it displays
thousandths: 15..200 in steps of 5) and imports the same bounds, so the UI can
never offer a width the worker would refuse.  A leg that genuinely needs a walk
draws one offset goal within
±`stationary_blur_zone × STATIONARY_ATTACK_BLUR_TARGET_JITTER` of the anchor,
kept until the marker is accepted; the window's centre stays the anchor, because
centring it on the offset goal made the settled verdict random from frame to
frame (the 14:16 log drew 15 targets in 4 s while the marker sat still).

**The Y side is a bounded episode.** With X settled,
`_stationary_y_recovery_decision()` compares the anchor row with the marker row: a
gap within `max(STATIONARY_ATTACK_Y_TOLERANCE, STATIONARY_Y_EPISODE_MIN_ROWS rows)`
is "back on the row" and resets the episode; anything larger on the anchor's own
layer is handled by `_stationary_y_motion_decision()`. That rule sends the chord
that points AT the anchor row (minimap Y grows downwards, so `gap_y > 0` means the
桩 is BELOW the marker and earns Alt+Down, `gap_y < 0` means it is ABOVE and earns
Alt), and it refuses Alt+Down when the gap is under
`STATIONARY_Y_DROP_MIN_ROWS` (6 rows): one to five rows below is the same
platform, and pressing Alt+Down there drops straight through it (the 10:13 log
turned a 3-row gap into a 14-row fall onto layer1). A motion is judged by how much
of the gap it closed — fewer than `STATIONARY_Y_PROGRESS_MIN_ROWS` (2 rows) counts
as "still on a rope", and after `STATIONARY_Y_NO_PROGRESS_MAX` (2) of those
`_stationary_rope_rescue_decision()` leaves the rope with one lateral direction+Alt
chord, at most `STATIONARY_Y_ROPE_RESCUE_MAX` (3), alternating sides and paced 1 s
apart. The episode is capped at `STATIONARY_Y_MOTION_MAX_ATTEMPTS` (6) motions;
once it is spent the character attacks from where it stands until the marker is
back on its row.

**Walking is not always possible, and then the frame is handed over.**
`_stationary_attack_decision()` counts queued corrections that leave the marker on
the same column (the epsilon is one column). `STATIONARY_X_STALL_MIN_STEPS` (3) of
them open an `STATIONARY_X_STALL_HANDOVER_SECONDS` (8 s) window during which
`_stationary_stuck_handover_decision()` lets the 桩 Y rule own the frame — the only
thing a character on a rope can answer — and, once that episode is spent too,
`_stationary_stuck_quiet_decision()` pauses `STATIONARY_X_STALL_QUIET_SECONDS`
(15 s) before one fresh bounded attempt, instead of correcting and attacking on
one column for ever (the 09:51 log) or standing still for good. Inside
`STATIONARY_STUCK_RESCUE_MIN_COLUMNS` (3 columns) of the anchor the hand-over never
earns the lateral rescue jump: a vertical gap there is a row detail while the X
offset is quantisation, and the 17:49 log shows what the jump did to a character
standing 0.0077 from its anchor (`y 0.536458 -> 0.463542`, which restarted the
whole return churn).

**The attack gate is the same window.** `_stationary_off_anchor_exclusive()`
decides whether the shared `stationary_recovery_active` event is raised, and that
event is one input of `_AnyEvent action_motion_active` (beside `climbing_active`
and `stair_jump_active`), which gates `AttackWorker`, `MotionArbiter` and
`SmallStepWorker`. The gate therefore must use `_stationary_anchor_x_accepted()`:
a symmetric `STATIONARY_ATTACK_FINAL_APPROACH_X_RANGE` (0.030) is 0.0075 wider
than the acceptance window on the facing-far side, and in that band the decision
printed `attack [steady]` while every beat was skipped as
`movement recovery/action input is active` (the 16:22 log).

**延时回桩 is a movement-only pause.** It is armed by the 定时巡逻 circuit's return
(`_finish_return()` / `_begin_stationary_timed_patrol_return()`) and by
`_stationary_attack_decision()` for an ordinary knockback, for one random
`STATIONARY_DELAYED_RETURN_MIN_SECONDS` – `..._MAX_SECONDS` (1.0–2.0 s). It holds
no input event: `_stationary_delayed_return_pause_active()` keeps the frame out of
`_stationary_off_anchor_exclusive()`, so the fixed cadence, the buff arbiter,
potions and 小碎步 keep running during it. Raising the shared motion event for it
stopped all of them for the whole delay.

### Input, focus, and motion arbitration

**`EnumCycleControl` is the panel's enum.** An enumerated setting is one compact
cell whose text is the active option: LEFT click advances, RIGHT click goes back
(wrap-around, the wheel does the same), and the cell uses the same
`NumericValue.TLabel` family as the numeric cells, so a row of settings steps the
same way whichever kind of value it edits.  There is deliberately no drop-down
and no row of radio buttons: the option text is the caption, and the cell is
sized to the longest option so stepping never reflows the row.  组合攻击 uses it
for 顺序 / 乱序.


`status_worker.py` supplies the target-window selection and key-sending abstraction. It tracks key ownership so a key is released only when its final owner is finished.

Horizontal directions are mutually exclusive with each other, as are vertical directions. A horizontal and vertical key may coexist for rope and jump-point chords. A horizontal direction switch follows this sequence:

1. release the active walk direction;
2. allow the brief handoff interval;
3. arm the new direction;
4. restore pickup ownership only when walking is active.

`motion_arbiter.py` handles finite, atomic motions: rope jumps, return motions, small steps, queued buffs, stationary-facing taps, the 站桩 anchor correction, and the **被撞反击** hit reaction. The dedicated stair-jump worker owns recorded jump-point taps: it presses the recorded horizontal direction with Alt and preserves Up until the movement worker observes a stable landing Y. Atomic workers return control to patrol after completion and are deliberately not used for ordinary continuous walking.

Stationary-return cleanup is selective. `cancel_pending_stationary_steps()` may remove only obsolete, unstarted `STEP:*` anchor corrections after the character's position changes; it never clears `buff:*` tokens. If a stationary return closes the safe-motion gate between a queued buff's gate check and its input attempt, the arbiter treats that as a defer rather than a delivery failure: it keeps the buff queued and retries after the return settles. `cancel_pending()` remains the lifecycle boundary used by an actual Stop Patrol, where all pending automation motions—including buffs—must be removed.

The periodic-buff lifecycle spans three modules and is deliberately serialized end to end (v1.2.280 documents it in README). `StatusWorker._check_buffs()` compares each `buffN_interval` against `_last_buff`; an unbound key (`-`) or a key outside `BINDABLE_KEYS` is skipped, buff1 (宠物食品) and a flower-gated buff2 are tapped directly, and everything else is queued with `MotionArbiter.request_buff(key, on_complete)`. The timer is deliberately *not* restarted at queue time — it restarts only when the arbiter reports the tap executed — and `_buff_pending` is claimed before the request so a fast completion cannot be lost. While queued, the buff waits for `movement_arbiter_motion_allowed()` (a left/right patrol walk, a walk toward a rope, or a started patrol standing still) and for attack/charge reservations and the shared post-attack grace to clear; a closed gate produces `motion arbiter waiting X.Xs to emit buff:<key>` every `gate_wait_warn_seconds` (4 s) rather than a silent loss. `MovementWorker.perform_arbiter_buff()` then releases the walk hold under the direction lock, taps the key for `buff_tap_hold_seconds` (0.20 s, measured 219–281 ms in the field), and the arbiter reserves `buff_motion_seconds` (1.0 s) as a quiet window — `_busy_until` blocks every other queued motion and refuses `try_begin_attack()` for its duration — before the completion callbacks run and the 2.5 s HP/MP cast check is armed.

Patrol hit reactions are a motion type of their own (`COUNTERATTACK`) rather than a walk beside the cadence, so the short recovery hold and its bound counterattack key cannot overlap a jump, buff, climb, or ordinary attack. `request_counterattack()` refuses to stack, and the arbiter carries the optional hit X in its own token (`COUNTERATTACK:<direction>:<key>[:<hit_x>]`), so the reaction that finally executes still knows where the hit happened. For a clear knockback the direction is retained. For a walking-compensated hit (`abs(ΔX) < 0.003`) the token carries the marker X captured at the HP-drop frame, and `perform_counterattack()` re-derives the direction from the live marker against that saved X when it executes; the planned-walk opposite direction is the fallback, and a reaction whose marker has not moved a whole minimap column is sent as `direction="none"`, which taps the key without stepping. The reaction holds for `COUNTERATTACK_STEP_HOLD_SECONDS` (0.10 s), taps the independent key, then calls `note_attack()`.

Three details keep one hit equal to one reaction. The cooldown is claimed where the hit is *decided* (`COUNTERATTACK_COOLDOWN_FRAMES` = 3 frames), not where the arbiter happens to run it, so a damage animation that lowers HP across adjacent reads cannot queue a row of delayed reactions. The reaction is resolved immediately from marker samples the movement worker has already published, with `COUNTERATTACK_MARKER_SEQUENCE_TOLERANCE` (2 captures) absorbing the fact that HP parsing and marker detection finish at slightly different moments; only a hit whose sample has genuinely not been published yet stays queued for the next movement tick. And when the marker moved less than 0.003, `COUNTERATTACK_IMPACT_LOOKBACK_FRAMES` (4 captures) is searched for motion *against* the planned patrol direction, which is the only surviving evidence of a knockback the character's own walk cancelled.

The 站桩 half of the reaction owns no movement at all. `attack_slot.py` is a thread-safe, one-use key replacement created by the coordinator and handed to both sides: `AttackWorker` consumes it for the next cadence beat, and `MovementWorker._consume_attack_slot()` consumes it for the anchor correction and for 小碎步's middle attack. A stationary hit therefore only calls `replace_next()`, and whichever approved beat was going to happen anyway spends the counterattack key instead of the default one; an unconsumed replacement is retained rather than overwritten. This is what removed the competing movement transaction that used to fight the anchor correction for the same hit.

Disabling 被撞反击 is also a cancellation boundary. `MovementWorker.set_counterattack(False)` drains unresolved HP-drop samples, asks `MotionArbiter` to discard only unstarted `COUNTERATTACK` tokens, and clears the unspent `AttackSlot`. It does not interrupt a physical input transaction already executing, which keeps the key ledger balanced, but no disabled reaction can later reserve motion or replace an ordinary attack.

The anchor correction is the one motion that also carries an attack (see the combat section). It is exclusive in the usual way — while it is queued or running, the fixed cadence cannot reserve a beat, so the correction’s own attack can never be doubled — but it is exempt from the arbiter’s shared post-attack grace, because that grace is measured from the correction’s own attack and would stretch a correction into one per second.

While the optional 小碎步 pair is queued or running the movement loop queues nothing behind it: neither an anchor correction nor a 朝向 tap. The pair moves the character on purpose (away from, then back to the selected 朝向) and records the facing itself when it completes, so anything queued during it executed as an extra step straight after the pair. The facing obligation stays owed, so a pair that is dropped is corrected on the next settled capture.

`SmallStepWorker` owns the **between-pair** clock, while `MovementWorker.perform_micro_step()` owns the complete pair itself: first direction for 100 ms, attack, configurable `small_step_post_attack_seconds`, then return direction for 100 ms. The post-attack value is a persisted single-value `NumericValueRangeControl` (`0.20–5.00 s`, step `0.05 s`, default `0.70 s`). After the worker asks `MotionArbiter` to queue `MICRO_STEP`, it polls the arbiter’s `micro_step_pending()` ownership state and starts its next `step_interval + jitter` only when that token has drained. This prevents the post-attack wait from being silently subtracted from the cadence and prevents a new pair being admitted immediately after the prior return direction.

Attack and buff workers ask whether a conflicting motion is active before sending input. Movement does not wait while holding the arbiter’s internal lock; this avoids a stalled worker deadlock at a direction handoff.

The initial long stationary-return walk has one additional, bounded gate. If an
attack is already inside the game-side animation window when the marker first
falls outside the final approach zone, `movement_worker.py` waits for that
specific animation to end before sending its first Left/Right. The stationary
recovery event has already prevented later attack beats. This avoids the game
swallowing that initial walk key while the hold manager continues to renew a
worker-side hold that never reached the game.

That gate only covers the first key-down of one return. A key-down swallowed
later in the same walk — by a hit reaction or by a cast — is caught by a progress
watch that belongs to the walk itself: while the 站桩 return walks toward its
temporary anchor, the worker tracks the marker's distance to that anchor, and
after `STATIONARY_RETURN_REARM_NO_PROGRESS_FRAMES` (3 captures, about 0.6 seconds
at the shared cadence) without a 0.001 X improvement it releases the walk hold and
arms the same direction again. The watch is reset by any progress, by a change of
direction, and whenever the decision is no longer a far stationary return, so an
ordinary patrol hold is never interrupted by it.

**The 自动测谎 radios and the armed flag are one selection (v1.3.24).**
`ui_worker.auto_lie_radio_value(armed, saved_backend)` is the only writer of the
radio group's value: a disarmed selection reads `off`, and an armed one reads
`local`/`cloud` with an absent or unknown saved value meaning `cloud` (the rule
every pre-backend-split config relies on).  The constructor, the settings-restore
path and the "测谎 off disarms its dependents" path all use it, and the save path
keeps the previously stored backend while the row reads 关闭.  Before this the
panel could show 云端测谎 while `_auto_lie_backend_mode()` answered `off`, and a
real lie window was ignored with no visible reason.

### Combat and consumables

`attack_worker.py` performs fixed-interval attack in one selected delivery form: stand tap, jump attack, charge hold, or no attack. Charge holds the attack key for an inclusive random value between `charge_min_seconds` and `charge_max_seconds` (0.1–5.0 s), through `AtomicMotionRunner`. Its charge gate admits only the owning charge key and ordinary patrol Left/Right; queued buffs and other action-key motions defer until release. HP/MP recovery may cancel the charge, waits at most 80 ms for the handoff plus 100 ms for release, and then takes priority. With 跳反打 enabled, `AtomicMotionRunner` remains the transaction owner: it delegates only the patrol-direction handoff to `MovementWorker.execute_jump_counterattack_recoil()`, which holds the shared direction/hold locks, releases the current patrol Left/Right claim, taps the opposite direction for 45 ms, waits 10 ms, taps the attack, then restores the original hold. The persisted `jump_counterattack_chance_percent` is clamped to 0–100 and sampled once after that mode gate; a miss continues through the ordinary jump attack path. It returns `None` outside an ordinary continuous patrol hold so the runner falls back to ordinary jump attack. `drug_worker.py` prioritizes HP/MP thresholds and runs pet food as a non-movement timed consumable. Small-step and stair-jump logic are isolated from ordinary patrol decisions so recovery behavior does not repeatedly enqueue the same input.

`MovementWorker.set_random_turn()` enables a 巡逻模式-only turning variation. It clears the active target cache when settings change. During a left/right route phase, `_random_turn_target()` samples `uniform(0, random_turn_max_percent)`, computes an interior X from the layer's recorded left/right span, and caches that X under `(layer_name, direction)`. Therefore every frame of the same leg retains one target; the opposite direction naturally creates a new target. The route still uses its ordinary left/right phase labels and endpoint logic, so stair detection, skill points, and direction ownership remain unchanged.

**The six timed rows are two 时间药 and four 增益 (v1.3.22).** Both workers keep their
timers out of `StatusWorker` — one thread, one lock, a 100 ms tick, reading the row
config through a provider so the drug panel's edits apply live — and `StatusWorker`
keeps only HP/MP potions, the HUD publication and `apply_drug_settings`. Two
consequences are deliberate: a row keeps firing when the status capture stalls or the
bar cannot be read, and a cast is no longer judged by an HP/MP delta (that signal
wrongly reported "did not cast" for every buff that does not touch HP/MP, and because
the timer had already been restarted the next attempt was a whole interval away).

**The local 测谎 service start distinguishes booting from refusal (v1.3.23).**
`local_lie_service.ensure_started()` keeps the launcher handle
(`_record_launch` / `_launch_still_booting`), so three outcomes are now distinct:
the service answers (running), the launcher is still alive after the budget
(`state="starting"`, no `card_rejected` — a first start after a package update is
slow because Defender is scanning the freshly copied 339 MB folder and the service
validates its card and WS handshake first), or the launcher **exited**
(`state="failed"` with its exit code, which is the only case that latches
`card_rejected`). While a launcher of this app is alive, no second vendor process
is started — the binary is a single-instance service and two of them collide on
8765, which is what left the panel on `启动失败` until the app restarted. A process
left over from the previous run is waited for up to
`STALE_SERVICE_GRACE_SECONDS = 8` and adopted as `external` if it answers; it is
never killed, because a hand-started service must keep running.

**Local-service diagnostic reporting is not service supervision.**
`local_lie_failure_reporter.py` has its own durable JSON outbox at
`work/local_lie_failure_reports.json`, so it never holds the supervisor lock,
waits on Tk, or changes a service restart decision. The report is created only
from the local backend opener after a real lie window arrives (`init_failed`), or
from the pass lifecycle when that local pass ends before completion
(`backend_aborted`). Pre-start attempts, their 3-second retries, an exhausted
launch budget, selection changes and planned shutdown are intentionally excluded.
At enqueue time it reads the newest `*.log` from the resolved vendor
`data/logs` directory, redacts card/key-like values and truncates the complete
line tail to 2,048 UTF-8 bytes. The sender independently waits a persisted random
0–30 second due time, posts only `{id, type, version, equipment_id, at, detail}`
over the existing pinned TLS transport, and retries with backoff/jitter. It sends
no license, fingerprint, CT card or files. The activation server deduplicates the
UUID into `LocalLieServiceFailureReport`; staff-only console APIs provide
equipment-ID filtering, paging and an audited clear-all operation.

`time_drug_worker.TimeDrugWorker` owns `饲料` (`buff1`) and `补药` (`buff2`). They are
consumed by the press, so each refresh is exactly ONE 150 ms press
(`TIME_DRUG_TAP_HOLD_SECONDS`), sent directly and never through the arbiter; a held
charge defers them and a refused press keeps the timer due. `buff_scheduler.BuffScheduler`
owns `增益 1..4` (`buff3`…`buff6`) through `MotionArbiter.request_buff()`, and each
refresh is a DOUBLE tap — `BUFF_TAP_HOLD_SECONDS = 0.150`, an 80 ms release
(`BUFF_DOUBLE_TAP_GAP_SECONDS`) and the same press again — because the client drops a
single short press often enough to lose a whole refresh. A queued buff whose completion
is not reported keeps its timer due, so a refused delivery retries instead of waiting a
full interval. The storage field names are historical and unchanged, which is what lets
an old `user_config.json` keep every key, interval and enable; `补药` additionally opens
the 死花模式 flower gate through the same worker.

The 药品 panel is laid out for density, not for a form: two four-row columns, a
checkbox column sized to its text (`Drug.TCheckbutton`, `width=5`, no internal
padding), a key column also sized to its text (`DrugKey.TButton`, `width=9`), rows
1 px apart and frame padding `(4, 3)`.  A model of the same widgets measures
500×120 px before that work and 438×111 px after it, with the widest label
(`增益1`, 31 px) still inside its 35 px of cell.  饲料 and 补药 carry the item hints
`宠物食品` and `增加攻击药等`; the numeric cells are documented under *UI,
configuration, and optional tools*.

**The attack-animation window is `attack_grace_seconds` (v1.3.16).** `MotionArbiter`
refuses to emit any motion key inside that window after the last attack tap; it was a
hard-coded 0.73 s and is now 1.2 s (configurable per map profile). The client discards a
key pressed while its attack animation still runs, so the value is a safety window, not
a nicety: 0.73 s expired mid-animation for longer attacks. The same constant feeds
`attack_motion_active()`, which movement uses to decide that X progress may be masked by
an animation (endpoint-turn re-arm, stationary-return re-arm, stair-stall window), and
the opposite-direction press before an endpoint turn now derives its wait from it instead
of a fixed 1.0 s cap.

**随机休息 pauses both input paths (v1.3.16).** `random_rest_worker.RandomRestWorker`
draws a gap of 75–120 min and then a break of 3–15 s, both fresh each time, and asks
`MovementWorker.request_rest(seconds)`. That method sets a private deadline (the same
pattern as `_rescue_active`, so patrol stays enabled and the UI never shows a stopped
patrol), releases the held walk/climb keys, and raises the shared
`climbing_active_event` / `dropping_active_event` that the attack workers treat as
"action input is active". The movement frame loop yields with `random rest owns movement
input`, `_patrol_input_allowed()` is false for the duration, and the frames are excluded
from the stall counter. `cancel_rest()` (also called when patrol stops) clears the events
and resets the counter; a request is refused while auto-reconnect owns the input.
Potions and the buff schedule keep running during a break.

`NumericValueRangeControl` is the reusable fixed-height UI primitive for direct numeric settings.
It supports a single value or inclusive min/max range, preserves the surrounding label baseline,
and owns no setting label itself. Wheel input changes one `step`; left-click changes `10 × step`
upward; right-click changes `10 × step` downward. It clamps lower/upper bounds and repairs inverted
min/max values at the component boundary. Hover and selected state are separate: redraws from a live
countdown do not clear hover, and the state clears only after the pointer truly exits the component.

The fixed attack interval is represented in seconds and is quantized at the UI boundary to 0.05 s
(`0.20`–`30.00`). It remains a two-decimal configuration value end-to-end; formatting removes only
unneeded display zeroes. This avoids the former one-decimal slider save path silently turning a
selected 0.25 s cadence into 0.3 s.

The additional-functions countdown uses a single integer `1–300` minute component and three
single-value `HH:mm:ss` components. `_refresh_countdown_status()` updates only clock components whose
numeric value changed; this prevents Tk redraw traffic from cancelling the hovered clock field.

**HP/MP recovery when the HUD cannot be read (v1.2.302).** `StatusWorker` keeps
`_last_ratio` (the last *readable* bar ratio) and `_low_latched` per resource. A
frame whose confidence is below `minimum_action_confidence` used to zero every
counter and return, so an unreadable HUD - a covered window, a bar the detector
cannot measure - silently stopped eating even when the last good read was below
threshold (23:13 field log: 32 s with no potion at MP 4-27%). `_check_latched_resource`
now keeps the cooldown-limited attempt alive while the read fails: it taps at
most once per `potion_cooldown` (refused taps included), never arms the effect
verification (there is no bar to verify), and is cleared by the next readable
reading at or above the threshold. The accompanying suppression warning is
rate-limited to one line per 3 s instead of five per second.
Manual clock edits call `CountdownWorker.set_remaining_seconds()` directly and do not pause the worker.

Dead-flower mode is a separately gated movement program. It never activates ordinary attack,
counterattack, or small-step paths. With reset disabled it permits no movement. With reset enabled
it uses the established rope attachment and jump routes; a single flower point refreshes at that
point and a multi-point circuit moves vertically between distinct flower Ys. The reset-ground
routine starts only after attachment is confirmed, so a failed rope jump cannot start its timer or
simulate a completed flower circuit.

**等死花** is deliberately separate from that private 死花/重置花 program. It is enabled only
when 巡逻攻击 is the active attack mode and reuses the same persisted interval row, while its
own `MovementWorker` schedule leaves the ordinary patrol and `AttackWorker` alive. The timer is
wall-clock based: on each deadline it immediately samples and arms the next interval; no Buff
delivery, flower event, rope departure, or landing is allowed to reset it. Ten seconds before a
deadline, `_wait_dead_flower_route()` selects a recorded flower point and `_route_target_impl()`
temporarily returns that point's X as the next rope target. A flower point is **not** added to
`_route_layers` and never becomes a layer-band supporter: it may be in mid-air on a rope. After
the normal climb state has independently proven rope attachment, the first marker-Y sample inside
the **asymmetric** flower band (`dead_flower_y_accepted(gap)` with `gap = flower.y − player.y`,
`DEAD_FLOWER_Y_ACCEPT_BELOW = 0.005` / `DEAD_FLOWER_Y_ACCEPT_ABOVE = 0.015`, v1.3.59) switches to
the private wait state and releases Up immediately. The band is asymmetric because a climb approaches
from below and one marker step is ~1.4 rows: a symmetric band stopped on the first sample inside it,
which parked the character slightly LOW every time (17:24 field log: `y_gap=-0.001202`, and every
earlier stop negative). Accepting only 0.005 below but 0.015 above lets the climb carry past the point
into the generous side. The climb machine itself keeps Up held inside the WIDER (upper) side, so it is
never stricter than the acceptance. It intentionally bypasses the ordinary two-stable-frame floor
resolver;
that resolver would keep Up held and climb through the flower. At the deadline, the private state
uses the established rope departure jump and then returns vertical descent/next-loop ownership to
the normal route state machine. Patrol startup validation accepts a flower-only layer only for
this enabled 巡逻攻击 option; it remains excluded from normal route construction, so other modes
retain their ordinary 最左/最右 requirements and layer-resolution semantics.

**定时休息** is another private `MovementWorker` route, available to normal patrol and the two
stationary modes. The UI persists `timed_rest_enabled`, interval and duration; Ctrl+H records a
pink `rest_points` waypoint (`休`). Its Y participates in the layer's support band, and a layer
containing only that waypoint is accepted while the feature is enabled, but it is never a normal
left/right/rope patrol action. `_service_timed_rest_schedule()` owns the wall-clock interval and
the 0–5% one-sided random extension. At expiry it selects a recorded rest point, sets
`_timed_rest_preparing`, and `_route_target_impl()` gives that private target precedence over a
stale stationary return or `drop-to-route` state. `_run_climb_step()` verifies attachment and the
private point Y before starting `_timed_rest_until`; only then does the schedule consume ordinary
movement frames and pause attacks. Expiry enters `_timed_rest_leaving`, which makes the bounded
Alt+Left rope departure before `_finish_timed_rest_round()` returns ownership to the normal route.
Refreshing panel settings during any of these states updates only the next round's timings: it does
not clear the live private target and accidentally hand the rope to generic Alt+Down recovery.

**空打** is a two-worker EXP-progress safety gate. `StatusWorker` samples a visual EXP-text
fingerprint every 10 seconds; three unchanged samples invoke the coordinator callback. That callback
sets both `AttackWorker.exp_stall_paused` and `MovementWorker.exp_stall_paused`. On its next capture
frame, `_service_exp_stall_pause()` releases movement-owned walk, climb, jump-point Up and
Direction+Down recovery input, clears stale climb bookkeeping, and emits no new route decision.
The workers remain alive and continue observing frames. A changed later fingerprint clears both
flags, so the existing patrol state resumes without a new Start Patrol. Buffs and potions remain
independent of this gate.

In stationary attack mode, the temporary anchor is captured only on a manual patrol start. Its X/Y recovery band is local to that anchor and never depends on a recorded layer (the window, facing shift, 范围桩 option and hand-over rules are in the stand-still attack section above). A requested stationary facing is queued only after a real recovery or a later setting change: startup deliberately records the current position without injecting a directional tap. 双向 changes the desired facing after 80 settled observations; the arbiter performs one short facing tap rather than a walking movement.

That facing tap is a 30 ms turn, deliberately as short as the tiny anchor step: it exists to turn the character, and a longer hold walks it out of the anchor band, after which the correction walks it back, turns it again and re-arms the facing — the face/walk twitch.

The anchor correction is one atomic motion per correction, shaped as “direction hold, then the attack belonging to that correction”. The hold is the tiny step inside the small-step band (±0.010X of the anchor) and the longer walk when the character is further out; both carry exactly one attack, and the near hold is 0.11 s. The design reason is direct field evidence: as an ordinary walk hold the correction either deferred the fixed cadence (direction handoff) or blocked it (exclusive recovery), so the character corrected its position and attacked nothing. Corrections repeat until the marker is inside the arrival band (±0.006X), spaced by the arbiter's own correction reservation (`step_motion_seconds`, **0.60 s**, shared with 被撞反击 through `_duration_for()`) rather than by the shorter 0.30 s re-request interval — the executor sleeps that reservation after every correction, so it is the effective spacing. That band is not widened to “hold” a small drift: a position that is off the band is always walked back, because tolerating it left the character standing a pixel or two away from its 桩.

Stair jump observes sustained position stalls and submits one direction-preserving recovery jump. It uses a post-trigger frame cooldown and a movement-progress reset, preventing a single long stall from producing a burst of jumps. Recorded jump points are separate from this recovery rule: they are deliberate X/Y triggers, have their own once-per-leg pass record, and can fire while a rope climb is active.

**被撞反击** is an event path beside the fixed cadence, not a mode of it, and its two halves deliberately live in two workers:

- **`status_worker.py` owns the fact of a hit.** The HP reading is trusted only at action-grade confidence, and a hit is a *decrease* between two such samples, so a one-frame wobble in a weak OCR/colour read cannot press a direction key. The worker publishes `(previous_hp, current_hp, frame_sequence)` through a callback and does nothing else with it — it never chooses a direction and never sends input.
- **`movement_worker.py` owns the direction and input.** It records the exact hit-frame marker X in a twelve-sample window — now as `(sequence, x, planned patrol direction)` under `_counterattack_marker_lock`, because the status thread resolves the reaction from that window instead of only the movement thread — and claims the three-frame HP-drop cooldown when the hit is decided. `_queue_counterattack_from_samples()` is called immediately from `notify_hp_drop()`, so a hit whose marker sample is already published is queued without paying another capture tick; the sample may sit up to `COUNTERATTACK_MARKER_SEQUENCE_TOLERANCE` (2) captures from the HP frame, and only a genuinely unpublished sample leaves the hit on the retry queue. The evidence for the direction is the displacement across the hit frame, or, when that is below `COUNTERATTACK_X_DIRECTION_MIN_DELTA` (0.003), the largest motion over `COUNTERATTACK_IMPACT_LOOKBACK_FRAMES` (4) captures that opposed the planned walk. In stationary mode it places only the bound key into the shared one-use `AttackSlot` (`attack_slot.py`, `replace_next()`), so the next cadence, anchor-correction, or 小碎步 attack spends that key instead of the default one and no counterattack movement is created at all. On patrol, a clear displacement keeps the inferred direction; a compensated hit queues `request_counterattack(direction, key, hit_x)` so the later reaction can step back toward the saved X, and the token is sent with `direction="none"` when no direction survives — the key is then tapped without a step.
- **The wiring is coordinator-owned.** `assistant.py` creates the single `AttackSlot`, passes it to `AttackWorker` and to `MovementWorker.set_attack_slot()`, sets `status_worker.hp_drop_callback` and `motion_arbiter.set_counterattack_callback()` only after both workers exist, and `ui_worker.py` applies the checkbox state through `MovementWorker.set_counterattack()`. Status and movement therefore share the hit without importing or controlling each other (concurrency rule 5), and the one-use slot is the only piece of state the two attack paths may share.

### Alerts, disconnects, and reconnect

`character_worker.py` identifies marker loss, disconnect candidates, other-player conditions, and related alerts. A marker absence alone is not a disconnect:

1. the yellow marker must be absent for 50 shared frames;
2. the same frame must pass the login-page check supplied by `reconnect_worker.py`, or match its dedicated offline-prompt square;
3. only then may disconnect alerting, patrol stop, and reconnect begin.

If the absence threshold occurs without either offline evidence — for example in a minimap-less zone — the worker enters a quiet paused state. It resets and resumes normally when the marker returns. `reconnect_worker.py` owns the prompt dismissal, login-page interaction, world/channel selection, and confirmation clicks; its frame-only evidence checks are also used for the disconnect gate.

World selection is intentionally its own verified gesture. `reconnect_worker.py` sends a double-click to the configured world row, waits 0.5 seconds, checks the page again, and only sends the second double-click if the world page remains visible. A transition to the channel page after the first double-click ends the step immediately; the second gesture must never land on a channel row. This path has no single-click or Enter fallback, because either can confirm the wrong/default world.

The reconnect-only drop-recovery policy belongs to `movement_worker.py`, but is armed by the reconnect restart path in `assistant.py`. It remains inert for a manual patrol start and for a reconnect that begins within the route. After three genuine down-jump attempts without enough positive Y progress, it probes left for five seconds, then right for five seconds only if left did not reveal a drop. A successful descent returns control to normal drop-to-route movement.

`auto_restart_worker.py` is a distinct memory-leak recovery lifecycle. It samples Windows system memory every 30 seconds and publishes that reading to the authorization header whether or not restart is enabled. At or above 98% with 自动重开 selected, it stops patrol, sends the optional 重开消息, signs out, terminates the game process tree, and waits without a fixed abandonment timeout until the old game window and process tree are gone. It then focuses the persistent `launcher3.0` dialog and clicks its measured launch point. A newly visible game window is not enough to start reconnect: the worker re-focuses it once per second while waiting for `ReconnectWorker`'s existing login-page colour evidence. Only a confirmed login page receives the dedicated reconnect handoff. If the fresh game remains visible but login/reconnect cannot complete, it is retained rather than killed into a restart loop. Auto-restart reports its lifecycle through the 图层校准与逻辑 status line; the Additional Functions panel contains controls only.

### Message channels, 定时下机, and the log-off owner (v1.2.302)

Every optional message channel is fed by ONE helper in `assistant.py`:

```python
def _message_alert(event_type):
    telegram_notifier.notify(event_type)   # optional, proxy-aware
    dingtalk_notifier.notify(event_type)   # 钉钉, keyword-safe
```

so no worker knows how many channels exist; the three alert producers (countdown
循环, lie detector 测谎, character detector 掉线) still pass a plain event string.
`dingtalk_notifier.DingTalkNotifier` owns a bounded queue and one thread: it drops
an event while the 消息 switch is off or no webhook is stored, coalesces the same
event for 10 s (`EVENT_COALESCE_SECONDS`) to protect the robot's 20-per-minute
quota, and reports one short state (`未设置` / `已设置，未开启` / `已开启` /
`已发送(掉线)` / `失败 - …`) that the UI reads through `status_text()`.
`send_dingtalk_text` posts direct first and once through the system proxy, always
prepends `DINGTALK_KEYWORD = "HoneyChat"`, and maps the answers that matter
(`310000` keyword/sign, `130101` rate limit, `300001`/`300005` token, `555
webhook not found` for an unpublished 连接器 flow).

定时下机 is a **one-shot** timer owned by the UI poll, not a worker: the Tk tick
compares `time.monotonic()` against one deadline, rewrites the three
`NumericValueRangeControl` clock fields with the remaining `HH:mm:ss` (the
control is the countdown - no sentence is drawn), and fires once. The fired
action is deliberately NOT `AutoRestartWorker.trigger_test()`: that entry point
runs the whole 清理内存 lifecycle, whose `_handoff_to_reconnect()` logs the
character back in. 定时下机 calls the new `trigger_logoff()`, which runs only
`stop_patrol` + `_send_offline_sequence` (`_run_logoff`) and stops before the
login-page wait, so a log-off can never turn into a reconnect. `自动重连` is
ticked off through its normal handler (`_reconnect_on_change`, which disarms the
worker and persists the choice) before the log-off begins, and the whole action
is skipped when a restart or log-off is already running.

### Other-player detection and the channel switch

`movement_worker.py` owns the 有人换线 workflow: the per-frame red-marker scan (`_maybe_check_other_players`), the staged request/wait phase, and the switch loop. `channel_routing.py` plans a route (pure functions), `channel_switch.py` sends it, and the coordinator is told only about a channel the character is really on.

Detection and proof are deliberately separate concerns:

- **Detection is a colour-family question with the marker's own shape floor.** `marker_detector.detect_red_diamonds()` accepts only strongly red pixels — `red ≥ 190`, green and blue below their ceilings, saturation ≥ 0.60 — whose red dominates green three to one and **blue eight to one** (`RED_MIN_RED_BLUE_RATIO`). The shape model is deliberately not part of the tightening: the operator's marker is a 2×2 block (a square, or a diamond when the client draws it rotated), so the gate stays "minimum 3 pixels, span ≥ 2, aspect 0.45–2.2, compactness ≥ 0.50" and only the colour range moved. The calibration is the operator's own picture of a map with nobody on it (`red_markder_missing.jpg`, a 150 %-scaled desktop capture): its reds are a magenta-red UI red of `(203, 0, 32)` and pinkish glyph reds of `(209, 29, 36)` and `(192, 5, 44)`, and the client's marker shades `(255, 0, 0)`, `(227, 0, 0)`, `(200, 0, 0)` and `(190, 20, 20)` all sit at 9.5× or more. Those false reds sit in marker-sized blobs (5×5 to 8×8 in that capture), so a size or aspect gate cannot separate them from a real marker without risking the marker itself; the shape model therefore stays untouched and the separation is made where the two populations are furthest apart — the red-to-blue ratio.
- **A channel change is proven by the map, not by a timer.** `_wait_for_switch_reload()` treats the marker's absence for `OTHER_PLAYER_SWITCH_RELOAD_FRAMES` captures (the client's loading screen hides the whole minimap) followed by its return as the only success test. The old `_wait_for_switch_evidence()` wrapped that same signature in a twelve-second budget and additionally required four clean or two occupied captures before it answered, so a verdict came from elapsed time rather than from the map: the field log of 2026-10-03 shows three attempts on one channel all reporting "no loading screen" at 13 s each while the UI had already been committed to the target. The only remaining bound is a hang guard counted in fresh captures (`OTHER_PLAYER_SWITCH_RELOAD_IDLE_FRAMES`): a marker that never goes away means the change never started, and the same target is re-planned at once instead of after a spent budget.
- **Committing the channel and asking whether the new channel is occupied are separate steps.** `_note_channel_landed()` commits to `user_config.json`, to the reconnect worker and to the 频道 field through the coordinator's `note_player_channel_landed()` immediately after the reload is proven and before the occupancy question, so the field follows a successful change whether or not somebody is on the new channel, and a route that never took the character off its channel never commits at all. `_wait_for_new_channel_occupancy()` then answers exactly one thing — switch on to the next channel of the route (two confirmed captures of a red marker) or resume patrol (four consecutive clean captures) — with the post-reload settle (`other_player_switch_settle_seconds`) giving the new map time to draw its markers.
- **Ownership and exit.** The workflow runs on its own thread, stands the patrol down through the patrol controller, and injects keys only through the shared sender, so no stale held direction keeps the character walking while the menu keys are sent. A fresh patrol start cancels it (`reset_other_player_switch`) and Esc cancels it through `WorkflowCancelWorker`. A workflow that ends without a proven change leaves the patrol stopped; only a cleared mission (an empty channel reached, or the other player gone) hands it back. A failed attempt is re-planned from the channel the character is really on, so the same target is retried `OTHER_PLAYER_SWITCH_SAME_TARGET_ATTEMPTS` times before the route moves on.
- **Timing is one presence window plus a configured wait, both in seconds.** `OTHER_PLAYER_INITIAL_PAUSE_SECONDS` (180 s) is the whole presence phase: the 求让消息 goes out at a random `OTHER_PLAYER_REQUEST_MIN_SECONDS`–`OTHER_PLAYER_REQUEST_MAX_SECONDS` (30–60 s) point inside it, and the workflow then watches only to the three-minute boundary, so a departure at any time ends it. The 多等 delay is the operator's own value in **real seconds** (`player_channel_wait_seconds`, 0–1200, default 300) — the unit that makes the 组队 hand-over work — and `OTHER_PLAYER_TIME_SCALE` (1.0 shipped) multiplies every duration in the workflow so a shortened field test changes one constant instead of the timing code. The UI stores seconds and migrates a pre-change `player_channel_wait_minutes` value by ×60 on load, so an old five-minute preference cannot silently become a five-second switch.
- **A resumed patrol is prepared, never merely switched on.** After a proven change onto an empty channel the workflow asks the coordinator (`on_other_player_resume` → `prepare_patrol_after_other_player_channel()`) to re-run the reconnect map/layer preparation before `patrol_controller.set_enabled(True)`. A channel can spawn the character above the recorded range, and that preparation is what arms the existing above-route `drop-to-route` path from a fresh marker reading. If it cannot be completed, the patrol stays stopped with a warning instead of walking on stale route state; a cleared mission (the other player left, no switch needed) needs no preparation and hands patrol back directly.

### Automatic lie handling

`api_lie_test.py` is the local client adapter. `autolie_api/` is vendor reference material and must remain unchanged.

At UI/application startup, `assistant.py` performs an inexpensive WebSocket endpoint probe and caches the usable endpoint. When a lie event occurs, the adapter uses that cached endpoint to create a fresh authenticated connection while the game completes its visual transition — and moves to the next listed service instance whenever a handshake fails (see *Automatic lie service endpoints*). The feed target is absolute: it is the detector timestamp plus three seconds, never handshake completion plus three seconds. If connection is late, the first frame is sent immediately rather than discarding the takeover. The event timeline is:

```text
event start ── detect timestamp ── connect/setup in parallel ── target: +3 s
            └──────────────────────────────────────────────────► outcome-controlled RTF1 uploads
                                                └► round_end + WebSocket close
```

`rtf1_burst.py` owns the application-level RTF1 flow-control window. At frame
standard 5 it permits three outstanding frame IDs; the automatic pass polls
available JSON `frame_result` messages before sending the next capture. It
does not create concurrent WebSocket writers: the pass worker is the only
socket owner, while capture, cursor execution, and UI remain separate.

A full window is treated as back-pressure rather than loss. `api_lie_test.py`
checks `has_capacity` before capturing, so it neither encodes a JPEG it must
reject nor advances `frame_id` past a frame the server never saw (IDs must stay
contiguous); while it waits it reports `pending_count/max_in_flight` at most once
per second, and a stall of `FRAME_RESULT_STALL_SECONDS` (2.5 s) raises a
`ConnectionError` to end the pass before the service's own ten-second no-frame
timeout closes the socket. That error path sets no `completed_successfully`, which
is exactly what the UI layer gates on: `UiWorker` schedules the dialog's measured
confirmation click and the patrol resume only for a pass that completed its
frame feed, and leaves a transport-failed pass to the operator
(`自动过测谎: pass ended before completion; confirmation click and patrol resume are
skipped`).

The **测试API** video drill uses the same packed-JPEG handshake and sends no
frames during its three-second visual settle. Its connection log and summary
record the transport and handshake duration for field verification.

ROI geometry is resolved by the local `lie_roi_geometry.py` adapter, not by
the vendor client. It begins with the service-compatible preset box while the
dialog is animating, then looks for the long horizontal and vertical evidence
of the native dark-red (`#db231b`) playfield border in the captured bitmap. A
measured border is locked for the remaining pass; a missing or incomplete
border safely retains the preset. This preserves the service's client-pixel
coordinate contract while allowing the 1366×768 and 1080×768 dialog layouts to
have their actual, different rectangle sizes.

The live frame stream uses the shared capture cadence. The temporary detection rectangle and one-shot target marker are display-only overlays and must never become tracking input.

`lie_detector_worker.LieDetectorWorker` owns the *event* side of that stream, and its alarm is one frame wide by design. `_update_alert()` raises 声音 (`dingdong.mp3` through `run_sound_async`, never inline), 闪烁 (`screen_blinker`) and 消息 (`_message_alert`) on the **first** scan whose `detect_lie_square()` returns a box, at most once per window (`_alerted_for_current_event`), and the first scan that returns `None` re-arms it — which is what lets the next lie window alert again. Every scan of a window that stays up is still forwarded to the raw listeners (`add_lie_seen_callback`: the diagnostic recorder and the auto-lie candidate forwarder), so only the operator-facing alarm is rate-limited, not the diagnosis.

That width is not tunable. The grey `#c9ced0` block is a transitional paint: `detect_lie_square()` accepts a modest ±14 RGB-channel tolerance so the same first-stage square can be slightly darker or lighter on another client, while the fixed scaled square dimensions still reject unrelated grey areas. In the diagnostic recordings, which begin on the first sighting, 142 frames contain exactly one match, because the next frame already shows the popup at ≈`#f3f4f7`. A "two consecutive matching scans" confirmation therefore fires never, not rarely — replaying those frames through the worker gave 0 alarms and 0 flashes. Beware the tempting inverse too: `set_enabled()` clears `_alerted_for_current_event` whenever the panel re-applies settings, so any confirmation state would have to be re-derived from the frames themselves instead of carried across a settings refresh. Filtering a false alarm belongs on the 测谎 window's geometry and contents, never on a run of grey frames.

A server answer is fed to the real cursor as a physical desktop point. `api_lie_test.py` converts the answer with `point.to_screen()`, the same conversion its overlay draws with, and pushes it through `MouseAimController.push_screen_target(..., immediate=True)`. Sending it as client pixels would re-map an already-correct screen coordinate through the video's client rectangle, which is wrong under DPI virtualization because the captured bitmap and Windows' logical client size differ; `immediate=True` also bypasses the interactive viewer's dead band and speed limit, both of which are hover affordances rather than part of an automated pass.

When the pass ends, `ui_worker.py` focuses the game and uses `click_screen()` to press the lie dialog's measured confirmation point. The point is `(630, 428)` on a 1080×768 client; all other clients derive from `(800, 472)` in the 1366×768 reference layout by width scaling. This post-pass acknowledgement is separate from WebSocket completion and must complete (or safely refuse when focus is unavailable) before patrol is resumed.

### UI, configuration, and optional tools

`ui_worker.py` presents the Chinese desktop interface. It reads and writes only through configuration callbacks supplied by the coordinator. UI redraw work is deferred during resize/drag operations to avoid black component flashes and expensive intermediate layouts. `screen_blinker.py` owns click-through diagnostic overlays: crosshairs and all patrol-point symbols are painted on persistent native canvases, never into capture input.

`HoverTooltip` is the shared, cursor-adjacent hover-message component. The
alert selections use it to explain their visible effects, and the automatic-lie
selection additionally explains its mouse ownership, Esc interruption, and
accounting behavior. Tooltips have a shared maximum width and wrap only at that
limit. Hint wording names the operator's action or item rather than the
mechanism, because the same sentence is also what a field report quotes back:
导入配置 and 导出配置 share `导入/导出 地图和其他配置`, 导入地图 says only
`只导入地图录制（地图/图层/绳索/跳点），不改其它设置`, and the 药品 panel's 饲料 and
补药 checkboxes read `宠物食品` and `增加攻击药等`.

The status line carries one sentence per refusal. `_start_patrol()` used to
concatenate the underlying `OSError` into it (`无法开始: 游戏窗口选择失败: <paragraph>`)
and to use a second sentence for a start that was vetoed before arming; both now
read `无法开始: 检测不到游戏窗口`, while the cause is logged as
`START PATROL refused: …` for the diagnosis. The rule for new UI text is the
same: the status line stays short and recognisable, and the reason goes to the
log. The line wraps at `_STATUS_HINT_WRAPLENGTH` (440 px): on the vista theme with
TkDefaultFont the longest operator sentence needs 440 px for one line and took two
at the old 330 px, which is why `_LEFT_COLUMN_WIDTH` is 460 — the panel's own
2×8 px padding leaves exactly 444 px for it. A wrap length above the column's
inner width does not wrap, it clips.

`NumericValueRangeControl` is the shared direct-value field (wheel, click, arrow
keys) in the right-hand panels. It keeps a fixed pixel width so a row never
reflows while a value changes, and it takes an `align` option: `value_width`
characters of cell with a centred label left blank space on both sides of a short
value, which read as padding between the row label and its number. The
single-cell fields (HP/MP 阈值, the 饲料/补药/增益 intervals, 小碎步后摇) pass
`align="w"` (measured 6–7 px → 1 px of gap); a min~max pair stays centred,
because hugging one cell of a pair moves the blank into the middle of the
expression. The cell width is unchanged either way, so `600s`, `12.5m` and `55.5s`
still fit.

**Telegram is retired; 钉钉 is the alert channel.** The `消息` checkbox in the 提醒
row is the master switch for it, the `钉钉消息` button stores the group robot's
webhook, and `dingtalk_notifier.py` delivers the push on its own short-lived
thread (`send_in_background`) so a slow or unreachable robot can never stall the
UI or a gameplay worker. Every message starts with the `HoneyChat` keyword
(DingTalk rejects a robot message without it, `errcode 310000`) followed by the
device name, the event and the time, which is what lets a group message be traced
to the machine that sent it. A normal left click on **设备名称** opens a set/clear
dialog for that name (the button then reads **名称已设置**). Each attempt is
appended to `dingtalk_sent.log` in the install root — `assistant.log` is wiped at
every start, so that file is the only durable evidence for a report like "the
group got a 掉线警报 at 09:52 while no such machine was running".
`telegram_notifier.py` still exists and `UiWorker` still accepts a
`telegram_notifier`, but nothing constructs a live notifier: the old
proxy-detection path is not reachable from the panel.

The title-bar teaching viewer independently loads one JPG at a time from packaged
`teach-assets/`; `build_release.ps1` copies that folder unchanged for both package
formats.

A diagnostic region is converted from captured-pixel coordinates to screen coordinates by `_capture_pixel_to_screen()`: scaling through the logical client rectangle is correct only while the captured bitmap matches it, and when the bitmap is DPI-virtualized (a different width/height) its pixels are already screen pixels relative to the capture origin. That conversion is display-only. The logical window rectangle that game input and the auto-lie cursor workflow use is never derived from it — changing the shared rectangle to fix an overlay was what made earlier builds unstable.

Each recorded layer row carries an axis band whose point menu (添加最左 / 添加绳索 / 添加最右 / 添加左跳 / 添加右跳) opens only on a **right click**. Left-clicking never opens the menu; it remains reserved for normal selection behavior. The menu itself is refused while patrol runs, because recording is locked then.

One optional control deliberately uses its own unit: **定时巡逻** is a stand-still-mode timer in **minutes** (`每 … m`, 1.0m to 30.0m). The UI converts before publishing and after loading, while the backwards-compatible `stationary_pickup_interval_seconds` configuration and movement worker continue to use seconds. When it fires, `MovementWorker` temporarily borrows the validated full patrol route, limits each layer to one pass, and returns through the existing route recovery to the anchor layer. With `stationary_delayed_return_enabled`, reaching that return layer arms one `1.0–2.0 s` randomized movement-only pause before the final return — and the same pause answers an ordinary knockback return in 站桩攻击. No climb/input event is held during it and `_stationary_delayed_return_pause_active()` keeps it out of `_stationary_off_anchor_exclusive()`, so attack, buffs, potions and 小碎步 continue independently. The timed circuit owns movement only while active and sends no pickup key, so the ordinary stationary attack, dual-post choice, and all normal patrol modes remain independent.

The other-player 多等 delay is the mirror image of that rule: it is a **seconds** control (its validator accepts 0–1200 and `_normalized_player_channel_wait_seconds()` clamps to the same range), published as `player_channel_wait_seconds` and consumed by the movement worker in real seconds. A configuration written before the seconds UI stored whole minutes, so loading migrates it by ×60 rather than reading the old number as seconds — a stored five meant five minutes, and reading it as five seconds would have turned the operator's hand-over delay into a no-op. The field commits on blur and on an outside click, because clicking a label or a panel does not move Tk focus, and its hint text is rebuilt from the displayed value so the row never explains a different number than it shows.

Combat panel state is applied in both directions. The selected `attack_delivery` (`stand`, `jump`, `charge`, or `none`), its charge range, and the 被撞反击 checkbox/key are kept in the unified `user_config.json` fixed-attack section. The mode handler pushes counterattack state through `MovementWorker.set_counterattack()` for 巡逻攻击 and 站桩攻击 and clears it when no attack mode is active. The stationary-only lock is re-applied after a settings load and after an authorization unlock, because the generic unlock enables every product widget and previously left a saved 巡逻攻击 session exposing mode-specific controls until the operator switched modes once.

`Ctrl+Z` is local configuration undo, not a game-input action. `UiWorker` stores at most ten pre-change `user_config.json` byte snapshots in memory. Recording mutations and ordinary settings changes create one snapshot each; a contiguous sequence on the same numeric control is coalesced for 0.75 seconds into one undo step. Undo is refused while patrol is running, atomically restores the latest snapshot, then reloads the UI and workers from it. The history is intentionally cleared on process exit and is never written to disk.

Personal settings are stored in `user_config.json`; application defaults are stored in `system_config.json`. Runtime scratch data belongs under `work/`, including patrol state and timer persistence. Critical exceptions additionally go to `error.log`. **Configuration import is an in-process refresh:** the UI validates the selected JSON, immediately stops patrol, then a background task waits for the key-release cleanup, copies through a same-folder temporary file, atomically replaces `user_config.json`, reloads user-owned settings, and redraws the panels. The helper remains running; importing never needs a manual restart. The status line is set to `↻ 正在刷新导入配置…` until completion. If Reset Recording encounters an inaccessible configuration from an older package, the UI reports `配置版本与当前助手版本不匹配，请重新录制以后导出新配置。` instead of presenting a raw access-denied path.

`hotkey_worker.py`, quick messages, trade helpers, Telegram notification, screen blinking, countdowns, and shutdown logic are optional subsystems. They use isolated configuration/state and may request input only through the shared focus/key boundary.

### Tk scheduling and urgent dispatch

Tk widgets are owned exclusively by `UiWorker`; worker threads publish results
through queues and never mutate widgets. One `_poll()` iteration gives the
latency-sensitive paths a strict order:

```text
pre-armed physical Stop Patrol
→ queued hotkey actions
→ automatic-lie event service/result drain
→ shared-frame outcome observation
→ routine result queues and panel refreshes
→ optional diagnostic rendering
```

The physical hotkey hook disarms automation before Tk is involved, so game
input stops even if the UI thread is late. The Tk half then updates controls
without waiting for reconnect, license/accounting, channel, or
other-player result drains. Automatic-lie startup follows the urgent hotkey
path and therefore cannot wait behind those routine handlers. The handlers
remain on Tk only for their widget work; network communication and worker I/O
remain on their dedicated threads.

The normal panel does not continuously request `DebugSnapshotWorker` analysis.
That secondary OpenCV path receives frames only when a diagnostic view has a
consumer or during the brief post-auto-lie marker verification. Patrol,
status, character, lie-window, and cursor workers continue consuming the shared
capture independently.

Timing instrumentation is diagnostic-only and uses monotonic/performance
timestamps captured when work runs, not when asynchronous logs reach disk.
`TK EVENT LOOP GAP` measures a late Tk callback; `UI POLL timing: total` measures
the current callback; and `UI POLL timing: phase=...` isolates slow substeps,
including `prearmed-hotkey-stop`, `hotkey-actions`, and each `auto-lie:` step.
These measurements do not gate or reschedule any frame-based worker.

The attack cadence uses `WindowKeySender.tap_attack()` for compact release
diagnostics. It shares the exact verified `tap()` delivery, focus, ownership,
hold, and retry path; only the INFO presentation differs. The first line pairs
the cadence choice with key-down and owner count, and the second pairs key-up,
remaining owners, and actual hold duration. Generic movement/action keys retain
their ordinary lifecycle logging.

## Data and persistence

| Location | Owner | Contents |
| --- | --- | --- |
| `user_config.json` | UI/config callbacks | User choices, keys, patrol layers, message list, alerts. |
| `system_config.json` | Application defaults | Internal defaults and non-personal settings. |
| `hotkey.json` | Hotkey worker | Ordered hotkey bindings. |
| `user_config.json` fixed-attack section | UI / combat panel | Attack delivery, interval and charge ranges, attack key, combo slots, 跳打/小碎步/朝向, 被撞反击 enable + key. |
| `work/` | Runtime workers | Recoverable patrol/timer/session state. |
| `lie_accounting_pending.json` | `lie_accounting.py` | Durable auto-lie event outbox: one row per unresolved `started`/terminal report. |
| `error.log` | Error reporting | Critical unexpected-error record. |
| `server_client.log` | Licensing transport | Safe activation connection, pin, HTTP, and local verification events; never secrets. Automatic lie handling logs to its own file instead. |
| `auto_lie.log` | `auto-lie` logger family | The whole automatic-lie feature: detector handoff, prepared WebSocket connection, pass outcomes, the credential lines, the event-accounting outbox, and the accounting request's connection trace. The credential is redacted even in masked form. |
| `assistant-launch-error.log` | `startup_probe.py` | Hidden-launch failures, including the missing dependency that triggered the automatic install. |
| `assistant-launch-status.log` | `startup_probe.py` | Launcher milestones: probe reached, repair started/finished, normal exit. |
| `teach-assets/` | UI teaching viewer | Shipped JPG pages, loaded one at a time in natural filename order; copied unchanged into both packages. |
| `update_info.json` | `update_core` | Cached 更新说明 for a released version this installation has not installed yet: version, notes, link, `fetched_at`. Written once per announced version, deleted by the build that matches it. |
| `update/` | `update_core` | Staging folder for the update archive (`HoneyChat-<version>.zip`); the shipped helper consumes and deletes the ZIP after installing it. |
| `autolie_api/` | Vendor | Reference protocol implementation; read-only. |

Atomic file replacement is used for runtime state where possible. A permission failure while writing a runtime file must be reported and must not leave held input active.

**The runtime log covers exactly one patrol run (v1.2.302).** `async_log_writer`
gained a `_SectionBoundary` marker and `AsyncBatchLogWriter.start_new_run(header)`;
the marker travels through the same queue as the log records, so the writer
truncates the file and writes the new header *between* the batches that were
already logged - the cut is order-exact and never splits a line. `assistant.py`
calls it from `start_patrol_log_document()` at every Start Patrol, with the
version and the current recording snapshot as the new document header, so
`work\assistant.log` describes the run on screen instead of accumulating history;
`max_bytes=0` means it never rotates mid-run (the old 2 MB × 3-chunk rotation
silently cut a long run). Side logs (`server_client.log`, `auto_lie.log`,
`ui_poll.log`) keep their caps, and startup also deletes rotated `*.log.N`
chunks left by older builds.

The 附加功能 section of `user_config.json` also carries the message and timer
settings added in v1.2.302: `dingtalk_webhook` / `dingtalk_enabled` (the 消息
switch) and `timed_logout_enabled` / `timed_logout_seconds`, so the webhook, the
device name and an armed 定时下机 survive an update - the helper skips those files
by name.

### Licensed profile resolution (v1.2.290)

The signed entitlement lives in the **selected install root's** `助手配置`
(`auth.json`), because the launcher writes `HONEYCHAT_CONFIG_DIR=<selected>\助手配置`
and `licensing._recording_config_root()` honours it. An installation activated by
an older build keeps it elsewhere: a build that ran straight out of `app\` uses
`<selected>\app\助手配置`, and a package unzipped into its own folder (no
`助手配置` of its own, e.g. `HoneyChat-release-1.2.274(2)`) made the app fall
back to `<parent>\助手配置`. The separate installer therefore:

- searches all three folders (`_profile_search_dirs`) and accepts any document;
- target of the silent move is always `<selected>\助手配置\auth.json`; the
  document is copied, verified present, and only then is the old copy removed
  (only for a copy inside the selected folder's own `app\` tree - a shared
  `<parent>\助手配置` is never touched), and an existing target is never
  overwritten;
- takes the code from `license_settings.json`, else from the document's
  `_local.activation_code` (the issued `MAL-…` code, 256 characters), and only
  as a last resort derives a token with `licensing.activation_code` - a derived
  token is not the issued code and the server answers **设备未授权** for it;
- opens its activation prompt only for a folder that has no profile at all;
- recognises an existing installation from the executable or `VERSION` at the
  root, the legacy `app\` layout, or any profile file in the searched folders -
  there is no install marker file, because every update ships the complete
  netdisk package and a folder is judged only by what it contains.

### Install and update (v1.2.291)

The installer downloads the whole published archive from the netdisk share and
extracts it over the selected folder, so no local manifest, per-file diff or
removal step exists any more. `_extract_bundle` preserves `助手配置` (an existing
file is never overwritten by the package's default), the legacy `app\` tree is
deleted only after every legacy config file is confirmed present at the root
(`_legacy_config_missing`), and the downgrade guard compares the archive version
with the folder's `VERSION` (`_installed_version`).

**The operator picks the version (v1.3.50).** The window's 选择版本 step lists
what the activation server offers (`/api/v1/update/list`, one row per
`ReleaseUpdate` whose 开放 switch is on), and the installer downloads THAT
version's share link into `<install root>\版本` and keeps the archive there —
`版本` and the older scratch `update\` directory are different things, and the
leftover `update_dir.rmdir()` from the scratch design survived the rewrite as a
`name 'update_dir' is not defined` failure that aborted the install *after*
unpacking, before `authorize_installation()`. Every folder the flow needs is
created on demand (`root`, `版本`, `助手配置`, and every extracted file's parent),
so a deleted or never-created target folder is not an error. 仅下载保存 stops
after the verified archive; 下载并安装 extracts it over the root. The same two
choices exist in the client's 更新 window, where `update_core.install_from_library()`
copies the chosen ZIP into `<root>\update` for `todohelper_update.ps1` and leaves
the library copy untouched.

**The installation authorizes itself (v1.3.16).** `/api/v1/installer/session` only proves
the code so the download may start; it binds nothing and returns no entitlement, which is
why a freshly installed copy used to open unlicensed. After the extraction and the legacy
cleanup, `installer/HoneyChatInstaller.py` calls `authorize_installation()`:
`_acquire_entitlement()` posts `/api/v1/activate` with the same
`{fingerprint, components}` identity, `_write_entitlement()` writes the signed document to
`<install root>/auth.json` exactly like `licensing._persist_document` (atomic replace,
existing `_local` display state preserved), and `_write_license_settings()` records the
submitted code plus the equipment id in `<install root>/助手配置/license_settings.json`,
which is also what `_previous_install_profile_code()` reads so a later update skips the
prompt. The step never fails an otherwise complete installation: on any error it returns a
note for the completion dialog and the client can still activate. That path deliberately
uses `/api/v1/activate` rather than the preview/confirm pair because the installer runs
before any heartbeat could re-anchor anything, and the tolerant device check
(`binding_matches`) makes it accept a restored PC.

**The installer waits for the authorisation instead of cancelling (v1.3.63).** A folder
without a licence is a NEW location, and the installer is not allowed to end the run
because the customer has not finished: `_await_authorisation()` runs on the install
thread, asks the two customer steps through the Tk thread
(`_request_code_from_operator()` → the `code-ask` drain branch: 绑定授权 first, then
the activation code), and when either is dismissed it puts `等待授权完成…` in the
status row (`("status", …)` event — no dialog) and asks again after
`AUTHORIZATION_WAIT_RETRY_SECONDS = 15`. An accepted code continues into the ordinary
version list → install path. A refused activation takes the same route: the reason is
shown, the thread waits, and `MAX_CODE_ATTEMPTS = 4` only pauses the wording — the
counter resets after each wait, so a wrong code never ends an install that the customer
is still authorised to complete. Closing the window ends the wait at once:
`WM_DELETE_WINDOW` → `_on_window_closed()` sets `self.closed`, releases the parked
question and destroys the root, instead of the question sitting for
`CODE_REQUEST_TIMEOUT_SECONDS = 600` (the wait polls that flag every 0.25 s). An
existing installation still never asks: its code comes from `auth.json`
(`_previous_install_profile_code()`), and the "is this PC licensed elsewhere?" question
is only shown when another installation on the machine really carries an entitlement.

**A brand-new PC waits for its own signals (v1.3.35, repaced v1.3.52).**
`warm_device_identity(20.0)` re-reads the hardware signals until two of the three
are available (MachineGuid, firmware UUID, motherboard serial) — a readiness wait
that sends nothing to the server — and only then does the single activation attempt
run. On a fresh machine the two CIM reads are PowerShell calls with a 4 s budget
while the WMI providers are still starting and Defender is scanning the freshly
copied package, so the first read often returned nothing and the install stopped at
its very first step with `设备未就绪，稍后重试`. v1.3.52 fixed the *pacing* of that
wait: `machine_fingerprint_components(retry_cim=False)` reads each signal exactly
once, so one attempt can no longer consume the whole budget — the inner retry could
spend up to 8.4 s per signal (17 s for one attempt, inside an 8 s budget), which
made the wait a single-shot check that always failed on a cold start while the same
PC authenticated normally a minute later. The installer now waits up to 20 s and
adds one more `_activate()` attempt after `DEVICE_RETRY_SLEEP_SECONDS = 5` when the
device is still cold. Measured: 4 attempts inside a 3 s budget with every CIM read
failing, versus one attempt before. The signal set and the hashing are unchanged, so
a client's fingerprint still matches the installer's. For the same reason a
`device_not_ready` verdict no longer refuses the write: the local
check needs those same signals, so its failure is not evidence against the document the
server has just signed for the composite this process proved. The installer logs
`local device check postponed` and writes the entitlement; the desktop re-verifies it on
first start, where its own readiness schedule covers the same window.

### In-application update and restart (v1.2.302)

The helper that installs an update lives in the INSTALL ROOT, so it belongs to the
version that is running - a helper fix would otherwise take effect one update
later, and the update that needs it most is the one being started. Three rules
close that gap:

1. `update_core.verify_archive_layout` refuses an archive whose package root (the
   folder holding `VERSION`) carries no entry point for THIS installation -
   `ARCHIVE_ENTRY_POINTS[frozen] = HoneyChat.exe`, `…[source] = assistant.py` -
   and it runs in `apply_staged_update` *before* the app closes, so the refusal is
   a message instead of a dead installation.
2. `update_core.extract_package_helper` extracts `todohelper_update.ps1` from the
   verified archive into `update\` and `update_manager.schedule_package_update`
   runs that copy (`_persistent_helper(install_root, helper)`), so the package's
   own helper performs this update.
3. `todohelper_update.ps1` never leaves the operator without an app: a failed
   install is caught (`INSTALL FAILED (current installation kept, restarting
   anyway)`), the restart is always attempted - `HoneyChat.exe` first (no UAC
   prompt, the helper already runs at the assistant's integrity level), then
   `launch_assistant.vbs`, then `start_assistant.bat` - the exit wait is two
   minutes, the launcher choice and the new PID are logged, and the copy skips
   `user_config.json` / `auth.json` / `cim_identity.dat` **by name** so a package
   template can never replace the live recording or the entitlement.

**The helper now restarts into a clean field (v1.3.35).** Two field failures drove
this rewrite: the copy aborted on `文件"E:\辅助\endpoints_protected.pyd"正由另一进程使用`
while a second instance had the packaged files mapped, and after a restart the new
copy exited **silently** because that instance still held
`Local\TodoHelper.Singleton.v1` (the mutex guard makes a duplicate exit with code 0,
with nothing on screen). The helper therefore:

- enumerates every assistant instance, not just the one that asked:
  `Get-RunningAssistantIds()` scans the `HoneyChat` / `TodoHelper` /
  `MapleAssistant` process names plus the `pythonw.exe`/`python.exe` command lines
  that run `startup_probe.py` under the install root (CIM, because a
  `Get-Process` object has no command line);
- waits for the calling PID with the two-minute budget, then
  `Stop-RunningAssistants()` terminates the rest and `Wait-ForNoAssistants()`
  allows 10 s for the field to clear, logging `stopped other assistant instance(s): …`
  and warning (instead of failing silently) when one survives;
- retries a single locked file for 20 s in `Copy-Package()` before giving up, so a
  slow unmap cannot leave the package half applied;
- starts through `Start-Assistant()` with `-PassThru` and records the PID of the
  process it actually created, then judges that PID in `Test-AssistantAlive()`
  instead of scanning names once after 8 s (that scan reported
  `no HoneyChat process` at 21:57 while pid 19496 was alive);
- retries the launch through the same chain once when the first instance dies, and
  only then reports a failure — through `Show-OperatorMessage()`, which logs the
  sentence and shows a WScript `Popup` with a 20 s timeout, because a blocking
  `MessageBox` from a `CREATE_NO_WINDOW` helper stayed invisible behind the game;
- logs `restart confirmed: pid=…` / `restart confirmed after retry: pid=…`, which
  is the line to look for in `update-helper.log`.

One deployment detail is deliberate: a **package update** runs the helper extracted
from the package being installed (`update_core.extract_package_helper`, rule 2
above), while the 重启 button's plain restart runs the copy already in the install
root.  This rewrite therefore applies to every update that carries it, and to a
plain restart only after such an update has been installed — copy
`todohelper_update.ps1` into the install root by hand to fix a machine immediately.

### Server-managed release link (v1.2.292)

The download address is no longer compiled into the installer. The activation
service owns a version table (`licensing.ReleaseUpdate`): **版本号 / 更新说明 /
下载链接** (+ optional 备用链接 and an explicit `is_current` switch), edited in the
console's **更新链接** panel and audited as `release_update`. Three consumers read
one record:

- `POST /api/v1/validate` (heartbeat) answers `release: {"version": …}` only - the
  notes and link never ride the three-hourly reply;
- `POST /api/v1/update/info` returns the full record to a device that decided the
  version differs (same fingerprint/license ownership check as the heartbeat, but
  it writes nothing: no counters, no attempt rows, no `last_seen_time`);
- `POST /api/v1/installer/session` returns the same record so an installer learns
  the link at run time. A netdisk-only deployment therefore answers `ok` with
  `session_token: null`; `NO_RELEASE` remains only for "neither a manifest nor a
  release record exists".

The record is served from process memory (`licensing/release_cache.py`). One
database read fills a plain dict per worker; afterwards a heartbeat costs one
`stat`-sized read of a shared epoch file (`RELEASE_STORAGE_ROOT/.release-update-epoch`).
A console write bumps that stamp, so every gunicorn worker refills on its next
read without a restart and without a query per heartbeat. A cached `None` ("nothing
published") is cached too, with a time-based fallback used only when the stamp file
cannot be written at all.

### Shared update path (v1.2.292)

`update_core.py` is the single implementation both programs use: fetch the record
(`fetch_release_info`, pinned TLS), resolve a share link, download with progress,
verify the archive's own `VERSION`, and stage it. `lanzou_source.py` moved to the
package root for the same reason - the desktop app now resolves 蓝奏 / QQ 中转
links itself instead of delegating every update to the installer.

The desktop half of the feature:

- the heartbeat's `release.version` is compared with the local `VERSION` on the
  heartbeat thread (`version_key`, so `1.2.10` sorts above `1.2.9`);
- only a strictly newer version starts a fetch; the result is cached in
  `update_info.json` next to `VERSION`, so a user who skips the update still sees
  the notice on the next start, and the build that matches the version deletes it;
- the caption's release icon is grey when current, green when an update exists,
  blue while downloading; hovering shows 版本 + 说明, clicking downloads into
  `update\`, confirms, stops patrol and hands the archive to the shipped
  `todohelper_update.ps1`, which installs it after the process exits and restarts
  the application. A running executable is never overwritten in place.

### Installer link precedence (v1.2.292)

`_share_sources` accepts, in order: the served release record's `link` and
`extra_links`, a legacy manifest's `mirrors`, and `installer_mirrors.json` beside
the installer (manual escape hatch). There is deliberately **no built-in link** -
a compiled address is stale the moment it ships - and a folder with no source at
all fails with a clear 无法从服务器获取最新下载地址 rather than a silent one.

## Movement route order (v1.2.290)

`_layer_phases(name)` builds one pass per layer: the two recorded edges ordered by
the entry decision, then the way-up phase. The entry decision
(`_choose_route_entry_phase`) is re-made every time the layer is entered - patrol
start, layer resync, drop/route-loop restart, climb arrival, new split part - by
comparing the marker X with the recorded edges, and it must win regardless of the
split-part index (a part change used to fall back to left/right and walk
right → left → right). A leg whose endpoint the marker already occupies is
consumed on the first frame, and the other leg follows.

The way-up phase is `rope` when the layer recorded `rope_pos`, otherwise `up`
when it recorded an up jump point:

- `rope` walks to the recorded rope X (`near_target=True`) and hands over to the
  climb machinery; there is no longer a legacy profile-wide rope X fallback, so a
  layer that never recorded a rope cannot be walked to x = 0.5.
- `up` walks to the up jump point (`near_target=False`): no Up claim, no climb.
  The point itself fires only in this phase (target match) or through the
  dwell rule, after a `JUMP_UP_LANDING_WAIT_SECONDS` window the phase falls back
  to the layer's own actions, and the horizontal legs never fire it.

### Jump-point triggers (v1.2.290)

- Position: `|Δx| ≤ 0.010` and `|Δy| ≤ 0.015` of a recorded point, direction
  matched to the travel direction (右跳 only while travelling right, 左跳 only
  while travelling left, up points independent of travel).
- Entry: fresh entry into the box, once per leg (`already fired on this leg`),
  with a 0.4 s refire cooldown and suppression while the marker stays inside.
- Dwell: more than `JUMP_POINT_DWELL_FRAMES = 3` captured frames inside the box.
  This trigger is reusable while the character keeps standing there - the dwell
  counter restarts on every fire and the per-leg cap is
  `JUMP_POINT_DWELL_MAX_ATTEMPTS = 3` - because a stair jump that did not carry
  the character up leaves it in the same spot with the walk deferred.
- The climbing path keeps its own rule: a point already used in this pass is not
  re-fired from the rope it just grabbed.

### Stall rescue (v1.2.290, thresholds v1.3.16, timer retired v1.3.35)

`_rescue_stuck_check` measures progress from a **fixed anchor** (not from the previous
frame, so slow walking is not a stall) and the axis it uses depends on the stage, because
only one stage can move along X:

- a plain horizontal patrol leg → **X only** (`RESCUE_STUCK_STEP_TOLERANCE = 0.02`). The
  marker's Y flickers across a layer-band edge while the character walks (the field trace
  alternates `now on layer1` / `now on none` with X frozen), and a Y-aware test counted
  that flicker as progress and reset the run, which is why a real freeze never rescued.
  On-route and off-band frames share this one run, so the band flicker cannot reset it;
- a rope climb, a stair/jump point that owns Up, a jump grab, a return leg and 跳打 in the
  air → **either axis**, because X stands still there by design and Y is the only proof of
  life. A climb whose Y also stops is still rescued;
- an Alt+Down drop — the chord, the fall after it and the stand on the platform between
  two chords — is **skipped outright**: a fixed X there is the plan, not a stall.

The threshold is `rescue_stuck_frames`, a legacy 4 fps frame count converted to the live
5 fps stream by `five_fps_frames(v) = ceil(v × 1.25)`. It is read from
`config_store.read_section("rope_calibration")`, i.e. from the packaged
`system_config.json` — the code default is only a fallback — and ships as **8 → 10 frames
≈ 2 s** (it still carried 20 → 25 frames ≈ 5 s until v1.3.22, which is why the field log
showed a 25-frame rescue). Exempt: no patrol/route, auto-reconnect, the planned descent to
the first layer, 站桩攻击, the 死花 waiting for its `补药` cadence, a scheduled
**随机休息** break, an active attack (`attack_state.json`, written only by the YOLO
subprocess), and any frame that is not commanding a walk at all.

`_rescue_verify_stuck_by_probe` presses Left then Right, two captured frames
each, and compares the marker X (`RESCUE_STALL_PROBE_FRAMES`,
`RESCUE_STALL_PROBE_FRAME_SECONDS`). Movement on any frame clears the stall; a
refused key cancels the probe (a key that never reached the game is not evidence
of a stall). A confirmed stall jumps toward the **closest recorded target**
(`_nearest_route_target_x`: left-most / right-most / rope of the patrolled
layers, with the route target and then the last walked side as fallbacks), then
re-arms patrol from the nearest recorded floor (`_nearest_recorded_floor`) after
waiting for the landing (`_landing_floor_after_rescue_jump`). A confirmed stall is
never answered with Alt+Down, and the unresolved-floor recovery runs the same
walk probe before its first chord. Because the window is now two seconds, the
probe also fires for a long attack animation, a buff or a knockback; that is
accepted on purpose, since the probe aborts and only costs a pause — and after an
aborted probe the detector stays quiet for `RESCUE_PROBE_BACKOFF_SECONDS = 15`, so a
stationary fight cannot cost a probe (and an attack block) every two seconds.

**The timer is retired (v1.3.35).** A scheduled sweep over
`rescue_check_interval_seconds` no longer proposes a rescue (operator, 2026-08-15:
"retire this feature"): it could block the attacks and walk a character that the two
immediate detections above had already handled, or that had recovered by itself minutes
earlier. That branch now only clears the bookkeeping (`_rescue_stuck_frames`,
`_rescue_max_stuck`, `_rescue_off_route_*`) so the counters cannot describe a run that is
minutes old; every confirmed stall still goes through the same probe and the same
climb/jump recovery.

### Floor resolution (v1.2.290)

`detect_layer_by_world_y` clamps each recorded world band around its own anchor
to just under half the distance to the nearest other floor, so a saved band
cannot contain another floor's anchor; a reading between two floors matches
none. The layer-resync counter tolerates a blank detection frame
(`LAYER DEBUG: now on none`) instead of restarting, the flicker guard accepts a
floor whose arrival band contains the marker, and a completed up jump arms the
resync so the new floor is accepted on its first detection.

**A landing row belongs to its floor, not to the floor below (v1.2.302).** The
strict band stays strict - climb arrival, rope attachment and fall
reconciliation must not be fooled by a marker in mid-air - but the *settled*
resolver allows `LAYER_LANDED_Y_GRACE = 0.030` (3.4 marker rows) below a band,
and `_landing_floor_cap` honours the same grace. Before that, a character whose
up jump landed on the stair row `y=0.750` while layer2's band ended at
`0.726684` was refused by every path: the nearest-floor fallback answered layer2,
the cap demoted the (correct) world-Y answer to layer1, the two alternated frame
by frame and the 4-frame floor confirmation could never complete - 11 s of
standing still plus two self-rescue probes in the 00:12 log. The nearest real
floor is 0.0584 away, so the grace cannot reach it.

**Support points are part of the envelope (v1.2.302).** `_layer_point_ys` - in
both `patrol_control.py` and `movement_worker.py` - now includes every
`support_points[*].y` beside `left_most_pos` / `rope_pos` / `right_most_pos`, so
`_recalculate_layer_band` spans them and `record_support_point` saves a widened
band in the same action (deletion recalcs it back). The axis editor labels such a
point 低 (extends the lower edge), 高 (extends the upper edge) or 支 (inside the
envelope, counted but no new edge). Jump points, skill points and flower points
stay actions and never move a band.

## Concurrency rules

1. **Capture is shared.** Do not add an independent high-frequency capture loop without coordinating it with `capture_worker.py`.
2. **Directions are serialized.** Only the input boundary can change held left/right/up/down state.
3. **Finite motions are atomic.** Queue finite corrective motions through the arbiter; do not use the arbiter for routine walking.
4. **Focus is a guard, not a background loop.** Window verification happens before an action that needs the game, not as continuous UI-stealing polling.
5. **Workers communicate intent, not raw state mutations.** A worker may request a motion or alert; it must not independently overwrite another worker’s session state.
6. **Release is mandatory.** Stop, focus loss, and worker failure must clear every held key through the shared sender. Stop Patrol clears the automation gate and redraws its stopped state in the UI callback; the potentially slower sender scrub runs on `patrol-stop-cleanup` in the background. It never waits for the retired YOLO subprocess.
7. **Vendor boundaries remain intact.** Extend auto-lie behavior in the adapter layer, never by editing `autolie_api/`.
8. **Asset I/O goes through `image_io`.** Never call `cv2.imread`/`cv2.imwrite`/`cv2.VideoCapture` directly for a path that can contain non-ASCII characters (see *Asset I/O and non-ASCII paths*).
9. **Long-lived containers are bounded.** Anything appended per frame, per tick or per event needs a `maxlen`, a trim, or an eviction rule (see *Memory discipline*).

## Asset I/O and non-ASCII paths

The reconnect workflow — and the lie drills, the minimap reference and the 循环 recorder —
all read bundled assets from `recording-assets\`, which lives under the install folder. An
install folder may be Chinese (`D:\蛇夫G\助手\…`), and OpenCV's file API cannot open such a
path: every page signature then reported "missing" and the reconnect ran blind on preset
coordinates.

The boundary is therefore `image_io`, and nothing else:

* `read_image` → `np.fromfile` + `cv2.imdecode`, `save_reference` → `cv2.imencode` +
  `Path.write_bytes`; cv2 only ever sees bytes, never a path;
* `VideoCapture` copies a non-ASCII source to a temporary ASCII path and deletes the copy on
  `release()`; `VideoWriter` writes to a temporary ASCII path and moves the result onto the
  target, so an MP4 still lands in a Chinese `screenshots\`;
* `np.load` covers the channel-template `.npz` (Python-level I/O);
* `application_root()` resolves the runtime folder for a source tree, a Nuitka build and an
  extraction nested one level down, and `_login_reference_paths()` walks that folder plus
  its parents looking for `recording-assets\`, so the folder's own name never matters.

`work/reconnect_chinese_assets_check.py` (46/46) pins this: four field-style Chinese
folders, a Chinese screenshot name, an MP4 round trip, a simulated frozen run resolving
`ROOT`/`ASSETS_DIR` in `蛇夫G EXE 版`, and a control proving plain `cv2.imread` returns
`None` on the same paths.

## Memory discipline

A capture loop at 5 fps allocates and frees a 1366×768×3 frame five times a second, so a
rising working set is normal up to the point where the allocator stops returning pages.
What must never happen is a container that grows per frame, per tick or per event, so each
long-lived buffer is bounded explicitly:

| Buffer | Bound |
| --- | --- |
| `CapturedFrameBus` | `_latest` only; one slot per subscriber queue |
| `_RecordBuffer` behind `AsyncBatchLogHandler` | `capacity`, oldest INFO evicted, section markers kept |
| `UiLogHandler` | `queue(maxsize=…)` + `deque(maxlen=history)` |
| running-log panel | `del self._log_display_lines[:-8]` |
| `_ui_poll_trace_steps` | rebuilt per poll |
| lie / 循环 recorders | streamed to disk, `max_frames` |
| marker sizes, minimap box history, arbiter `_pending`/`_queued`, undo history | `deque(maxlen=…)`, ten snapshots |

Measured (`work/frame_path_memory_check.py`): the per-frame chain retains 54.6 bytes/frame
over the first 1500 frames and 0.6 bytes/frame over the next 2000 — retention does not scale
with iterations. `work/memory_leak_scan.py` is the static companion: it reports every
`self.<attr> = []`/`deque()` that is later appended to, so a new unbounded buffer shows up in
review instead of in a field report.

`auto_restart_worker` samples **system** memory (98 % threshold), not the assistant's own
working set, so a slow leak of a few MB per hour is not covered by it; the way to identify
one is the per-process working set over time, plus which feature was running.

## Packaging and release surfaces

Three surfaces come out of this repository, and all must behave the same way for
the operator:

- `release/HoneyChatInstaller.exe` - the separate bootstrap installer built by
  `installer/build_installer.ps1` (`--windows-console-mode=disable`). It is never
  part of an app update manifest. It keeps no activation field in its window, and
  the licensed profile rules above decide whether it authenticates silently. From
  `v1.2.292` it carries no download address: `build_installer.ps1` ships the same
  `update_core.py` + `lanzou_source.py` the app uses and the link comes from the
  activation server.
- `release/HoneyChat-<version>.zip` — the normal package: Python sources
  plus data, installed into `.venv` by `安装.bat`. `startup_probe.py` owns its
  hidden-launch failure path: it records the traceback to
  `assistant-launch-error.log`/`error.log`, and when the failure is a
  `ModuleNotFoundError` for a *third-party* module it runs `安装.bat` once and
  restarts the assistant in a fresh process (guarded by an environment flag, so
  it cannot loop). A missing local module is a damaged package, not an
  installable requirement, and is only reported.
- `release/HoneyChat-release-<version>.zip` — the standalone package built
  by `build_protected_release.ps1`: the same staged layout with the Python
  sources compiled by Nuitka into `HoneyChat.exe`. It contains no source,
  so `安装.bat` is absent and its launcher is generated from code points rather
  than Chinese literals.

Four rules keep the standalone package from drifting away from the normal one:

1. **Data parity is mechanical.** The build mirrors every non-source file of the
   staged normal package 1:1 instead of carrying a hand-written include list. A
   partial list is how `hotkey.json`, `system_config.json` and `timer.json`
   disappeared once, and the packaged app then started with
   `hotkey config unavailable` and no hotkey bindings.
2. **Dynamic imports must be named.** Nuitka sees only static `import`
   statements; `importlib.import_module("mouse_aim_controller")` in
   `api_lie_video.py` is invisible to it and is therefore passed explicitly with
   `--include-module`. Any new dynamic import needs the same treatment.
3. **The build must prove the result.** After compiling, the build starts the
   packaged executable once and refuses to publish when it cannot import a
   bundled module. Imports happen before the single-instance guard, so an
   immediate clean exit means "another instance is running", not a failure.
4. **Launcher behaviour is part of the package.** The standalone launcher is a
   hidden `wscript` that starts the executable with the `runas` verb, matching
   the normal package: at a different privilege level from the game, Windows
   silently drops injected keys. The executable is compiled with
   `--windows-console-mode=hide`, so no console window appears, while a console
   launched by the operator (the diagnostic launcher) still shows output.

The frozen package cannot host a feature that starts a *separate* Python
interpreter: `ui_worker.py` launches `yolo-detection/live_view.py` through
`sys.executable`, which inside the executable is the assistant itself. Such a
feature needs a bundled interpreter or must be compiled in; the YOLO panel is
hidden meanwhile. External binaries (ffmpeg in `lie_video_tools.py`) are
unaffected.

Operator-facing text rule: status and refusal hints are Chinese, including
every reason printed under **图层校准与巡逻**, while text that only reaches a log
file or a developer stays English so a traceback keeps its searchable wording.

## Release discipline

`VERSION` is the release source of truth. A behavior change is packaged with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\release_now.ps1 -SkipTests
```

The script creates the `release/HoneyChat-<version>.zip` package and removes
the prior ZIP. The standalone package is built from that staged package
afterwards with the same version:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_protected_release.ps1 -Version X.Y.Z
```

The order matters: `release_now.ps1` prunes `HoneyChat-*.zip`, which also
matches the standalone package name. Field runs are the normal verification
path. Do not run broad unit-test suites unless the operator specifically requests
them.

### Delivery: two repositories, two remotes (one push is not a push)

This workspace holds **two Git repositories**, and each has **two remotes**, so a
change is delivered only when all four remote branches carry it:

| Repository | Working copy | GitHub repositories |
| --- | --- | --- |
| Client (desktop app) | this workspace root | `forbestop22/maple-assistant`, `lonkudo/maple-assistant` |
| Server (activation service + operator console) | `activation_service/` (its own `.git`) | `forbestop22/maple-assistant-server`, `lonkudo/maple-assistant-server` |

Each remote needs its own account key under `~/.ssh`, selected explicitly through
`GIT_SSH_COMMAND`; a default identity is never assumed:

| Key | Pushes |
| --- | --- |
| `~/.ssh/forbestop22_key` | the `forbestop22` mirror of **both** repositories |
| `~/.ssh/lonkudo_key` | the `lonkudo` (canonical) copy of **both** repositories |

`git push origin` is deliberately not used: the client's `origin` carries two push
URLs (lonkudo + forbestop22) that need *different* keys, and the server's `origin`
is an HTTPS URL that would prompt for a token instead of using the key. Push the
explicit SSH URL per key, and verify every remote afterwards with `ls-remote`.

Client-only changes still push the server repository when the released client
depends on a new endpoint — server first, then the client package. The server
repository ignores `operator_console/node_modules/` and
`static/operator_console/`, so the built console bundle is produced **on the
server** (`npm ci && npm run build`), never shipped through Git.

For a component-level guide, start with the source modules named above, then follow their constructor wiring in `assistant.py`. This preserves the intended direction of dependency: UI and workers depend on coordinator-provided interfaces; they do not depend directly on one another.

## 本地测谎 backend, the CT partner service, and `ct_card` (v1.2.307+)

### Two backends behind one 测谎 selection

`ui_worker` owns a three-way group (`AUTOLIE_BACKEND_OFF/CLOUD/LOCAL`) whose radios are
the **author** of the long-standing armed boolean `_api_auto_lie_var`; every disarm path
(quota exhausted, server ban, 测谎 unticked, licence refusal) also resets the group, so
the two can never disagree. The effective mode is `_auto_lie_backend_mode()`.

The pass itself is the same worker either way — `api_lie_test.ApiLieTestWorker` (live
lie window) and `api_lie_video.VideoDrillWorker` (测试API) only receive a different
`backend_opener`, which returns `(client, note, mimic)`:

| Mode | Opener | Billing |
| --- | --- | --- |
| 云端测谎 | `assistant.open_prepared_auto_lie_backend` (vendor `autolie_api` WS) | licence-heartbeat key + 测谎次数 |
| 本地测谎 | `assistant._local_lie_opener` → `local_lie_backend.open_local_lie_backend` | the CT service's own CT_IN card and WS quota |

### `local_lie_backend.py` — protocol adapter

The partner API is HTTP (`/v1/health`, `/v1/session`, `/v1/frame`, `/v1/close`); the
drills speak one small client protocol (`send_frame_rtf1`, `send_frame_base64`,
`poll_results`, `end_round`, `close`, `_pending`, plus two optional attributes the drills
ask for). `LocalLieClient` maps one onto the other and translates answers into the vendor
`frame_result` shape (`ok`→`success`, `ms`→`timing_ms`, `x`/`y` unchanged as protocol-ROI
pixels).

Two rules there are load-bearing:

* a frame the service cannot resolve publishes **no answer** (or `hold_prev` once a point
  is known). Passing an `ok:false` answer with null coordinates straight through crashed
  the drill with `ValueError: frame_result carries no x/y`;
* HTTP failures become `ConnectionError`, which is what makes the drills treat a dead or
  restarted service as "backend interrupted" instead of hanging.

The **picture** is backend-owned (v1.3.8). The cloud RoiTrack protocol wants the
372×248 slot, while the CT service documents the `lie3main` big picture (745×496 — its own
reference client and `test_files/replay_main_5fps` frames are that size). So the client
exposes

* `build_frame(...)` — crop the lie ROI, fit the 1.5 aspect, scale to **745×496**, JPEG q90;
* `protocol_caps = False` — the cloud byte caps do not apply to a loopback service that
  takes raw JPEG/PNG.

Both drills call `getattr(client, "build_frame", None) or build_slot_frame` and gate
`check_caps` on `protocol_caps`, so the cloud path is byte-identical to before. The
returned `RoiGeometry` keeps its meaning: the answer is read in the 372×248 space and
mapped through the crop, and a resize to 745×496 does not change that because
`745/372 = 2.0027` and `496/248 = 2` (`scale_x = content_w / 372`).

### Lie-pass frame rate: 7 fps local, 5 fps cloud (v1.3.73)

`frame_standard` is the vendor's declared cadence and its contract is the integer
range 3..7 (`POST /v1/session`), so a 本地测谎 pass asks for **7** while a 云端测谎
pass stays at **5**: `assistant.LOCAL_LIE_FEED_FPS` / `CLOUD_LIE_FEED_FPS` feed
`ApiLieTestWorker(fps=...)`, and everything the pass does with that number is
derived from it - the send interval (`1/fps`), `frame_interval_sec`, the
`feed_frames = round(active_seconds × fps)` budget and the `frame_standard` in the
session request (`local_lie_backend` clamps to 3..7 as a second line of defence).
`Rtf1BurstSession` keeps one in-flight window per standard
(`IN_FLIGHT_LIMITS = {3: 2, 4: 3, 5: 3, 6: 4, 7: 4}`), so a faster standard gets a
wider window rather than a longer queue.

The frames themselves come from the SHARED capture bus, so the rate must be real:
the pass raises `lie_capture_event` on start (which makes
`CaptureWorker.active_interval()` return `lie_interval`) and clears it on stop,
and `make_api_auto_lie_worker()` calls `capture_worker.set_lie_interval()`
before each pass - `1/7 s` for local, the ordinary `args.interval` for cloud - and
again on stop, so the boost is scoped to one pass and the 0.20 s cadence returns
by itself.  Two invariants keep that safe: `set_lie_interval()` can only make the
capture FASTER than normal (`min(value, self.interval)`), and no frame-counted
logic can be mis-timed by it - a pass pauses patrol, and the stall probe, the
climb watchdog and the layer confirmations all return early while
`patrol_enabled` is false.  The HUD crop keeps its own wall-clock
`status_capture_interval` (0.20 s) gate, so only the full-client capture rate
changes during the boost.

### `local_lie_service.py` — lifecycle and activation

* discovery: `CT_Lie3_KR_partner_api_DML\` next to the program files. The binary is
  **renamed by the vendor on almost every build** (`TaskBroker0a5a.exe` → `AppHostd83e.exe`
  → `HostSvc3da4.exe`), so `_binary_names()` reads `data\build_profile.json` →
  `client_exe_stem` first and then globs `TaskBroker*`/`AppHost*`/`HostSvc*`/any `*.exe`;
* `ensure_started()` probes health, normalises a template WS key, restores a remembered CT
  card the package config lost, launches the packaged launcher hidden, waits for 8765, and
  records the service PIDs whose executable lives inside that folder;
* `stop_started_service()` terminates **only** those PIDs (a hand-launched instance is
  never touched); `set_busy_probe()` keeps a key refresh from restarting the service
  under a live pass;
* the lock guarding `_state` is a **`RLock`**: the failure paths used to call
  `has_online_card()` (which takes the same lock) from inside their own `with _lock`
  block, so one failed start deadlocked the caller while holding the lock and froze every
  later probe, hint and supervisor iteration;
* the config is read through an encoding chain (UTF-8-sig/UTF-8/GBK/CP936/Latin-1) and
  written as **ASCII-only** JSON without a BOM, so the vendor's locale reader and ours
  agree. A document that cannot be parsed is never overwritten. Unknown keys survive every
  write (`vm_pierce_*`, `lie3_ort_ep`, `lie3_client_infer_mode`, `lie3_http_ws_fallback`);
* WS key policy: the vendor's own `build_profile.json` key is never replaced by the
  activation-server key (it handshakes successfully); a *placeholder* key is replaced by
  the package's own; the activation key is used only by a package that ships none;
* `report_local_pass()` posts to `api/v1/local-lie-events` from a background thread.
  Its reply callback only queues the additive usage document; `UiWorker` consumes the
  latest reply on the Tk thread and repaints the header, never touching widgets from
  the network thread.
* start policy (v1.3.35): selecting 本地测谎 arms the supervisor, which waits up to
  `CARD_REPLY_WAIT_SECONDS = 30` for a validated reply **of this session** to deliver
  the CT card before it launches anything (panel: `本地测谎: 等待授权信息`). The
  reply path `note_online_card()` re-enters `supervisor_set_active()`, so the arriving
  card starts the service immediately; `apply_online_card()` calls `note_online_card()`
  before every early return, because a config that already carried the same card made
  the later call a no-op and the panel sat on 等待授权信息 until the radio was toggled.
  If no reply arrives, a daemon re-check (`_schedule_card_wait_expiry`) starts the
  service with the card already in the config and logs it, so an offline install still
  works.
* start budget and retries (v1.3.35): `START_WAIT_SECONDS = 90` covers the first start
  after an update (339 MB of vendor files being scanned, card validation, WS
  handshake); a failed attempt retries after `START_RETRY_FAST_SECONDS = 3` — the
  vendor's own start is a coin flip over its hard-coded WS candidate list, so a
  transient failure is expected — and `MAX_AUTO_START_ATTEMPTS = 8` attempts later the
  supervisor gives up and leaves `启动失败` instead of looping `启动中`. The attempt
  counter and the card wait are per-selection state and reset on a new selection, a new
  card, or a service that answers. A launcher-script exit is not a failure (WScript may
  hand off while the vendor process still boots); when the vendor process itself is
  gone, `VENDOR_GONE_GRACE_SECONDS = 6` later the start fails at once and
  `_vendor_log_reason()` quotes the vendor's own last `[ERROR]`/`[WARNING]` line from
  `data\logs\client.log`. A new launch clears the `card_rejected` latch, so a staged
  retry is not reported as a permanent refusal.
* `normalize_roi_track_servers()` (v1.3.35) trims the vendor's `roi_track_servers` pool
  in both `data\build_profile.json` and `_internal\CT\data\build_profile.json` to the
  live deployment (`_live_endpoint_host()`): the shipped pool listed the retired
  `221.10.121.69:44444` beside the live `117.50.223.113:8888`, and nothing should point
  at a host that no longer exists. `package_local_service.ps1` applies the same trim at
  build time. It does **not** change the vendor's startup gate: that gate probes a
  candidate list compiled into the vendor binary (with both profile copies trimmed its
  log still says `锁定 221+117 共 2 WS 口`), so a start still depends on
  `117.50.223.113:8888` completing the WS handshake. Only the vendor or the deployment
  can change what the gate probes.

`licensing._with_server_device()` is the single entry point for server-driven state: it
stores `auto_lie.secret_key`, forwards the device document's `ct_card` to
`apply_online_card()`, and refreshes the WS key through `sync_product_key()`. A
`usage`-only reply (the local-lie accounting call) is explicitly **not** a licence
document and never changes the card decision.

**Process identity (v1.3.63).** Stopping the vendor is the only code path in the app
that terminates a process, so the identity of "the service" is now established before
anything is ever killed:

* `find_service_root()` has exactly two candidates (`…\CT_Lie3_KR_partner_api_DML\…`
  and its parent) and a folder only qualifies when it holds the package's launcher or
  an executable that is not this program. The old third candidate was the install root,
  and `BINARY_PATTERNS` ends with `*.exe` — so a package that did not ship the vendor
  folder (`release_now.ps1` need not ship it) made the assistant's own
  `HoneyChat.exe` the "service binary", and a start attempt launched a second copy of
  the assistant;
* `_own_image_names()` (the frozen exe names, the source interpreter names, and
  `sys.executable`) is subtracted in `_binary_names()` and `_service_pids()`, and
  `_service_pids()` also drops its own pid. `_pid_is_service_binary()` requires the
  executable path to start with the service folder, so a pid is never resolved from an
  image name; when neither the pywin32 sweep nor the `psutil` sweep yields a verified
  pid, `stop_started_service()` kills nothing and says so. The machine-wide
  `taskkill /F /PID` by image name is gone — that call targeted the assistant's own
  image whenever the recorded folder was wrong, and it is indistinguishable from a
  flash close (no traceback, no WER event, no dump);
* `_state["root"]` is written as the **service** folder. `supervisor_set_active()`
  receives the assistant folder from its callers (`note_online_card()` passes
  `install_root()`), and it used to store that value with `started_by_app=True` — the
  stop then verified pids against the assistant's own directory. It now resolves the
  service folder first, stores `""` and claims no ownership when the package is absent,
  and only records ownership when that folder exists;
* the stop loop refuses its own pid even if a caller ever hands it one, and
  `instance_state.terminate()` does the same (a takeover that names its own pid would
  kill the instance running the takeover);
* ownership survives restarts through `work\local-lie-owner.json` (adopt or leave
  alone), which is why a service the assistant launched in a previous session is
  stopped again while a hand-launched one is never touched. The stop waits
  `SERVICE_STOP_WAIT_SECONDS = 6` for the vendor to really exit, or the next start
  collides on 8765 (the vendor binary is single-instance), and the closing log line
  reports `folder=…, pids=…, this pid=…` so the next field log is self-explanatory.

### Console windows never appear (v1.3.73)

The assistant is a GUI program whose helpers are console programs (Tesseract for
Chinese OCR, `tasklist`/`taskkill`, the PowerShell CIM reads behind the device
fingerprint, the update helper, the startup probe).  Every spawn therefore passes
`CREATE_NO_WINDOW`, and `console_hide.apply_console_policy()` runs early in
`main()`: it hides the console inherited from a launcher (`GetConsoleWindow` +
`SW_HIDE`) and then sweeps visible console windows (`ConsoleWindowClass` /
`PseudoConsoleWindow`) whose owning process command line names this installation -
an unrelated `cmd` window is never touched.  `HONEYCHAT_KEEP_CONSOLE=1` (also
accepted under its old name `MOONECLIPSE_KEEP_CONSOLE`) disables the whole
policy, and the diagnostic launchers 诊断启动.bat / diagnose_start.bat set it, so
their window still stays up to show a startup error.

### Single-instance ownership and takeover (v1.3.63)

`instance_state.py` is the only writer of `work\instance.json` (pid, exe, root,
version, started) and `work\instance.beat`; `ui_worker` refreshes the beat from its poll
(`BEAT_INTERVAL_SECONDS = 2`), so a beat age is a direct measure of whether the Tk loop
still runs. A launch that cannot take the singleton mutex decides from that record and
from the process itself, never from a prompt:

* an owner whose beat is older than `STALLED_TAKEOVER_SECONDS = 120` is stalled — the
  usual cause is Tk blocked inside a native modal that ended up behind the game;
* an owner with a modal dialog nobody can see is stalled after
  `UNSEEN_DIALOG_SECONDS = 10`, and an owner whose main window ignores a `WM_NULL` ping
  is stalled after `UNRESPONSIVE_WINDOW_SECONDS = 5` (`SMTO_ABORTIFHUNG`);
* with no record at all (an instance started by an older build) the candidates come
  from the process table and the verdict from the process itself:
  `NO_WINDOW_TAKEOVER_SECONDS = 120` without any window, or a window that does not
  answer;
* a responding main window always means live work and is never interrupted. The
  takeover terminates the stalled pid and writes one line to `work\single-instance.log`
  with no prompt at all; a duplicate launch that is NOT a takeover exits with its own
  line and, because the hidden launcher has no console to print into, one explanatory
  `MessageBoxW` (`HoneyChat 已经在运行。…`), which is what an update restart used to
  look like.

Every ctypes prototype this module uses is declared with explicit `argtypes`/`restype`
(HANDLE-sized), because the default `c_int` return truncates 64-bit handles and turned
"the owner is alive" into "OpenProcess failed".

### Crash evidence and unclean exits (v1.3.63)

An intermittent "it closed by itself" has no trace by default: a native fault writes a
`faulthandler` dump only when there is one, an external termination writes nothing at
all, and the next launch rewrites `work\assistant.log`. Three recorders therefore run in
every build, all observational (none of them can fail a start):

* `crash_reporter.install_fatal_handler()` arms `faulthandler` on
  `work\crash_report.log` (line buffered, append-only) and writes a
  `fatal-signal handler armed | pid=…` line, so the absence of a dump is itself
  information;
* `crash_reporter.install_run_marker(version=…)` writes `work\run-marker.json`
  (`pid`, `started`, `version`, `exe`, `clean=false`) and reports the PREVIOUS run when
  its marker was never stamped by `mark_clean_shutdown()`: one line in
  `work\unclean-exits.log` with the time, the old pid/start/version and the last
  non-empty line of that run's `assistant.log` — usually the exact work in progress.
  This is what makes flash closes countable instead of anecdotal;
* `crash_reporter.enable_local_dumps()` sets
  `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<image>`
  (`DumpFolder = <root>\work\dumps`, `DumpType = 1`, `DumpCount = 3`) so a native fault
  leaves a minidump that names the faulting module. It needs the elevation the launcher
  already requests, and a refusal is silently ignored.

`ui_hang_watchdog.UiHangWatchdog` covers the other half: the Tk poll kicks a one-shot
`faulthandler.dump_traceback_later(3.5, exit=False)` on every iteration, so a stalled
loop writes all thread stacks to `work\ui_hang_trace.log` BEFORE Windows' own 5 s
"not responding" test (an Application Hang kills the process without a Python
traceback). `exit=False` is deliberate: it observes, it never terminates.

Reading the result: no `Application Error`/`Hang` event, no dump, no dump-armed
traceback and no `unclean-exits.log` entry means the process was terminated rather than
crashed. That signature — `assistant.log` stopping mid-line while the native recorders
stay silent — is what identified the local-lie stop path as the killer of the 2026-11-19
flash close.

All of these files are in the log-cleanup keep list (`work\run-marker.json` is a
`.json`, which that cleaner never touches), so the evidence survives the next launch.

### 本地测谎 access: one precedence list (v1.3.8)

`current_card()` decides the greyed/bold state of the 本地测谎 radio and the start gate:

1. a reply that ended in `note_card_absent()` (`card_denied`) wins outright — a card
   cached in the service config is **ignored**, the radio is disabled, a saved selection
   falls back to 关闭, and a service this app started is stopped;
2. otherwise the in-memory card from the last reply;
3. otherwise the card already written in `data\ct_login_config.json` — the service
   validates that file itself, so this keeps a working install usable in the window
   before the first reply of a session.

`ui_worker._sync_local_lie_radio()` runs on every poll tick and applies the verdict only
on change; `card_known()` reports "decided" for both cases so a cardless reply really
greys and a silent one does not.

The grey is explicit: `Greyed.TRadiobutton` pins the foreground to `#a0a0a0` and the
label becomes `本地测谎（未开通）`, because a disabled ttk radio keeps the theme's normal
text colour (`SystemWindowText`) under this build and read as "not greyed". The hint
repaint gate watches the ACCESS state as well as the service note - gating it on the note
alone meant a greying radio whose note was `""` never repainted the sentence at all.

The panel line carries the short form `本地测谎未开通`, **once**: `hint_text()` returns it
while 本地测谎 is the supervisor's target, and `_refresh_panel_hints()` only adds it when
that note does not already contain it. The 1.3.9 build printed both the prefixed service
sentence and a longer copy on the same line.

`_sync_local_lie_radio()` changes three things and nothing else: the widget `state`
(`LOCAL_LIE_GREYED_STATE = "disabled"`, i.e. not clickable), the look
(`Greyed.TRadiobutton` at `#a0a0a0`, label `本地测谎（未开通）`) and, indirectly, the armed
boolean - withdrawn while no card is known, restored through
`_api_auto_lie_backend_changed()` when one arrives. The **group variable is never
assigned**: forcing 关闭 read as "the assistant switched me to 关闭" and was the operator's
first complaint about this state. Both facts are pinned by the harness (24/24). The panel
line carries the short form `本地测谎未开通`, once.

### Server contract (repo `activation_service`)

* `ActivationCode.ct_card` — `CharField(max_length=30, null=True, blank=True)`, operator
  CRUD through `issue-codes` (`ct_card`), `code_action/ct_card` and the Django admin;
  returned by `services.device_summary()` as `ct_card`.
* **a device may hold several active codes**, so `device_summary(state, *, code=None)`
  takes the code a request authenticated with (v1.3.8): `services.validate()` passes the
  record it looked up by `license_id`. Before that it always answered with
  `active_codes[0]` (earliest expiry), so a heartbeat authenticated by code B could be
  told code A's card — the operator cleared the card the manager showed and the desktop
  kept receiving the other code's card, which looked like a cache. There is no cache: the
  card is read live per request.
* `POST console/api/devices/<equipment_id>/clear-ct-cards` — clears `ct_card` on **every**
  active code of one device (audited, returns the cleared count), so an operator cannot
  clear the wrong row.
* `LocalLieServiceEvent` — one row per local pass (`event_id` pk, `fingerprint_hash`,
  `license_id`, `ct_card`, `outcome` pending/success/failed/aborted, `frames`,
  `latency_ms`, `detail`, `occurred_at/recorded_at/finalized_at`), migration `0019`.
* `POST api/v1/local-lie-events` — idempotent per `event_id`, charges nothing;
  `GET console/api/local-lie/stats` — `total/success/failed/aborted/pending/
  average_latency_ms/cards[]`.

`device_summary()` additionally derives local-device lifetime, today, and yesterday
triples from `LocalLieServiceEvent`, keyed by the authenticated fingerprint. They are
returned through the established `device` document and the compact
`autolie_fingerprint_usage` reply. Therefore a three-hour heartbeat and an immediate
local-pass acknowledgement use one server-authoritative counter source; no separate
client polling endpoint exists. `LicenseStatus` retains cloud and local triples
separately, and `_render_lie_usage()` selects one only for presentation: 云端测谎 shows
the cloud remaining/unsettled value, while 本地测谎 displays `剩余, 无限` with its local
today/yesterday totals.

### Packaging

`package_local_service.ps1` copies the service into a release (launchers, `TaskBroker*.exe`,
`_internal`, `modes\tw_jingdian`, `data\ct_login_config.json`, reference images) and
excludes `test_files`, runtime `data\logs`/`data\license`, `__pycache__` and a stale
`AppHost*.exe`. It also injects the machine's saved CT_IN code into the **bundled** config
(the repository copy stays clean) so a fresh install can validate the card. Both
`build_release.ps1` and `build_protected_release.ps1` call it.

### How `ct_card` travels, and why it is the start gate

```
activation code row (ct_card, max 30, nullable)          ← operator: console CT 卡 column
   → services.device_summary(state, code=record):     "ct_card": the AUTHENTICATED code's card, or ""
   → services.validate() success: ActivationResult(…, device=device_summary(state, code=record), …)
   → api._response():            data["device"] = result.device        (whole dict)
   → client licensing._with_server_device(): device["ct_card"]
   → local_lie_service.apply_online_card(card) → writes partner_license_code
   → supervisor_set_active(本地测谎) → ensure_started() → /v1/health
```

`device_summary()` uses the code the request authenticated with, or - where no code is
known (ban/expiry/failure paths) - `_active_codes_for_fingerprint(...)[0]`, so:

* the card must be on the code **bound to this fingerprint** that the client holds;
* a revoked or expired code contributes nothing (the device document says `""`);
* a device with no bound active code also gets `""`.

Empty card ⇒ `supervisor_set_active(True)` only records the wish (log
`本地测谎 selected, but the licence server has not delivered a CT card yet`) and the panel
shows `本机未开通本地测谎服务`. A card that arrived but does not make the service listen sets
`card_rejected` and the panel shows `本地测谎启动失败`. A reply that **withdraws** a card sets
`card_denied`, which outranks the cached config card (see the precedence list above).
That is why the client never starts the service blindly: `licensing._with_server_device()`
also logs a WARNING when an accepted reply carries no `ct_card`, naming the three ways to
set it.

### Shutdown rules (v1.3.8)

Closing the dashboard is the one place that owns the shutdown: it sets the shared stop
event **before** destroying the window, so the 循环 countdown, both message channels and
the capture loop observe it immediately. Supporting rules:

* `CountdownWorker._fire_and_reset()` dispatches nothing when the stop event is set — a
  fire that races the close used to push one more 循环提醒 to 钉钉 from an app the operator
  had already closed;
* `DingTalkNotifier.notify()/_deliver()` and `TelegramNotifier.notify()` drop events once
  stopping (a queued alert is not sent from a closing process);
* a restored 循环 whose saved `timer.json` deadline already expired is disarmed instead of
  being re-armed for a full interval by the startup `_countdown_on_change()`;
* `assistant._force_exit_if_a_thread_is_stuck()` runs last, after every log writer is
  closed and the single-instance mutex released: a non-daemon `capture_worker` wedged in a
  Win32 call can otherwise keep the process (and the mutex) alive after the window is gone.

### Console surface (server repo)

* `CodesView` — CT 卡（本地测谎） column: inline input + 保存 → `codes/<id>/ct_card`
  (`api.setCodeCard`); empty clears the card.
* `LocalLieView` / dashboard panel — 本地测谎 usage from `console/api/local-lie/stats`:
  total / success / failed / pending, average latency, usage per CT card. Usage only, no
  quota charge.
* Deployment: `git pull` → `manage.py migrate` (migration `0019`) → restart the worker →
  `cd operator_console && npm ci && npm run build` (the bundle is built on the server, it
  is not in Git). Skipping the build is what leaves the manager site without the field.
