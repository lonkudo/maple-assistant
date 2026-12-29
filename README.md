# HoneyChat

TodoHelper is a Windows desktop companion for recorded minimap patrols. It combines a compact Chinese interface, shared screen capture, map-aware movement, configurable attacks and consumables, alerts, recovery tools, and optional quick-message/trade helpers.

The assistant is designed around one principle: **automation must be observable, interruptible, and safe to stop**. Patrol input is disarmed until a patrol is explicitly started, and every worker uses the same foreground-window safeguards.

## Cursor trajectory and current packages

The current application is **TwistedGravity**. The normal ZIP is named `TwistedGravity-<version>.zip`, and the standalone ZIP is `TwistedGravity-release-<version>.zip`. The standalone package includes its runtime and does not require a separate Python installation; the normal package uses Python 3.11.

The auto-lie controls offer **新轨迹**, selected by default for new configurations. With it enabled, the live pass and local-video test use the ABCurves cursor controller and filter small target changes. Disabling it selects the earlier linear tracking. **摇参数** rolls bounded trajectory settings; hover over it to see the current values. Settings apply to the next live pass or video test and last for the current application session. The selected trajectory setting is saved. The final success-dialog confirmation uses its separate click path.

The video test displays a cursor-path replay after playback; close its window when finished. Local-service testing establishes a fresh handshake after video selection.

ABCurves code and models are by Optima Manent, under the MIT License; the bundled dataset notice identifies the CC BY 4.0 terms. See [ABCurves](https://github.com/optima-manent/ABCurves) and `abcurves_models/LICENSE` and `abcurves_models/DATASET_LICENSE.md`.

## Install and start

Two packages are published for each version:

| Package | Audience | Start |
| --- | --- | --- |
| `HoneyChat-<version>.zip` | normal package, needs a Python environment | extract, run `安装.bat` once, then `启动助手.bat` |
| `HoneyChat-release-<version>.zip` | standalone package, no Python installation | extract, run `启动助手.bat` |

Normal package:

1. Extract the newest `HoneyChat-<version>.zip` to a normal writable folder.
2. Run `安装.bat` once. Approve the single Windows permission prompt when requested.
3. Run `启动助手.bat`.

TodoHelper has one product edition. Licenses no longer select NORMAL or NP:
the server issues one unified license type and the desktop does not gate
features by an edition label. Legacy signed NORMAL/NP documents remain valid
only for compatibility.

The operator's `HoneyChat` installer (`installer/HoneyChatInstaller.exe`)
does both steps at once: it asks for the activation code when the chosen folder
is new, validates it, downloads the newest package, and — after extracting — binds
the code to this PC and writes the signed `auth.json` into the install root plus
the code into `助手配置\license_settings.json`. The client therefore opens already
authorized; the same code does not have to be entered a second time. If that
round trip fails (server unreachable, code already bound to another machine) the
installation still completes and the completion dialog says to press 激活授权 with
the same code. The machine's own hardware signals are read first, behind an 8 s
readiness wait, and a `device_not_ready` verdict no longer refuses the write: the
installer writes the server-signed document and the desktop re-verifies it on its
first start.

Standalone package:

1. Extract the whole `HoneyChat-release-<version>.zip` folder — the executable needs the files beside it, so running `HoneyChat.exe` alone is not supported.
2. Run `启动助手.bat` and approve the Windows permission prompt. The launcher is hidden and requests administrator rights, because the assistant must run at the same privilege level as the game or Windows silently drops injected keys.
3. If the assistant does not appear, run `诊断启动.bat` (`diagnose_start.bat`); it keeps its console window open and prints the startup error.

The standalone package starts no console window and needs no `安装.bat`: it carries its own Python runtime, the complete data layout of the normal package (configurations, assets, model weights), and the same `user_config.json` behavior. It ships no application source, so features that must start a *separate* Python interpreter cannot work there — the YOLO detector panel is the known case, and it stays hidden.

If a required library is missing, the normal package repairs itself: the hidden launcher writes the traceback to `assistant-launch-error.log`, runs `安装.bat` once automatically, and starts the assistant again in a fresh process. A failed automatic install leaves the log and a message box instead of a silent start.

The update icon in the title bar turns green when the activation server announces a newer version; hovering shows that version's 更新说明, and clicking opens the **更新** window (v1.3.50). That window lists every version the operator offers — the announced one first — with its 更新说明, and each row has **仅下载保存** (the ZIP is downloaded into `<root>\版本` and kept) and **下载并安装** (the supervisor installs that copy; the library copy stays). An older version can be listed and installed on purpose: the picked version is the authority, not the newest, and a rollback row does not light the title-bar icon. The download comes from that version's 更新链接 record (netdisk share); the archive is verified before anything is unpacked. A fixed packaged helper (`todohelper_update.ps1`) waits for the current process to exit, clears any other assistant instance that still holds the packaged files or the single-instance mutex, installs the ZIP, preserves `user_config.json`, removes the consumed ZIP, and restarts the app through `HoneyChat.exe`, then `launch_assistant.vbs`, then `启动助手.bat`, retrying once and logging the PID it started. It is the same reusable process for normal and standalone releases; no update-specific script is generated. Normal and EXE packages only replace their own format. **导入配置** is deliberately separate from package updates: it validates the selected JSON, stops patrol, atomically replaces the live configuration in a background task, then redraws the user-owned panels in the current assistant. The status line shows `↻ 正在刷新导入配置…` while this happens; it does not need a manual restart.

### Current release behavior (v1.3.65 – v1.3.73)

- **The product is named HoneyChat.** `MoonEclipse` was replaced everywhere the
  operator or Windows sees it: the window title, `HoneyChat.exe`,
  `HoneyChatInstaller.exe`, `启动助手.bat` / `launch_assistant.vbs` / `安装.bat`,
  the single-instance mutex, `single-instance.log`, the log banner and the
  packaging scripts (zips are `HoneyChat-<version>.zip` /
  `HoneyChat-release-<version>.zip`).  The OLD names stay in every *recognition*
  list - `package_format`, `ARCHIVE_ENTRY_POINTS`, `IMAGE_NAME_PREFIXES`, the
  assistant process sweep, the local-lie "own image" guard, the update package
  regex and `MOONECLIPSE_KEEP_CONSOLE` - so an installation made before the
  rename is still recognised, still updatable, and a diagnostic launcher made
  for the old name still keeps its console.  The stored map-recording format id
  `mooneclipse-map` is deliberately unchanged: existing recordings carry it.
- **范围桩 has a configurable 范围.**  Its own row (延时回桩 leads it, then the
  范围桩 tick and `范围`) carries a numeric field that shows thousandths of the
  normalised minimap X: **15 … 200 in steps of 5**, i.e. ±0.015 … ±0.200.  The
  default is **45 = ±0.045** (it was a hard-coded ±0.030).  The bounds live in
  `movement_worker` (`STATIONARY_ATTACK_BLUR_ZONE_MIN/MAX`) and the panel reads
  them from there, so the field can never offer a value the worker would clamp.
  The worker keeps the value as an instance field (`set_stationary_blur_zone()`
  drops a pending per-leg offset target), so a change applies to the next
  correction without a restart.  The caption and the number grey out together
  with the tick outside 站桩/双桩, like every other gated row.
- **组合攻击 has an order mode: 顺序 / 乱序.**  It is an ENUM CELL, not a
  drop-down and not a row of radio buttons: the cell shows the active option and
  **left click advances, right click goes back** (wheel does the same), the way
  the numeric cells next to it step.  `乱序` shuffles the order of ONE round -
  the three runs keep their own 次 counts, only which run plays first/second/
  third changes, and a new shuffle is drawn when the next round starts.  The
  value is stored as `combo_attack_order` (0 = 顺序, 1 = 乱序) and reaches the
  scheduler through `ComboAttackPlan.configure(..., order=)`.
- **本地测谎 is fed at 7 fps while a pass runs.**  The vendor's `frame_standard`
  contract is 3…7, so a local pass now asks for **7** and the SHARED capture is
  boosted to `1/7 s` for exactly that pass: `capture_worker.set_lie_interval()`
  + the existing `lie_capture_event`, which the pass raises on start and clears
  on stop, at which point the ordinary 0.20 s (5 fps) cadence returns.  Cloud
  passes are untouched (still 5 fps, no 3…7 contract).  Nothing frame-counted
  can be mis-timed by the boost: the pass pauses patrol, and the stall/climb/
  layer watchdogs all bail out on `not patrol_enabled`; the HUD crop keeps its
  own wall-clock 0.20 s gate, so only the full-client capture rate changes.
- **The lie detector is back to the v1.3.65/v1.3.67 behaviour.**  One sighting of
  the grey `#c9ced0` block (tolerance ±14) is the alarm; the experimental
  "谎言探测仪 dialog signature" confirmation and its wider ±20 tolerance were
  removed again (they fired on map transitions and answered far more captchas
  than the character really saw).
- **No command windows.**  Every console child (Chinese OCR/Tesseract,
  `tasklist`, `taskkill`, the CIM reads behind the device fingerprint, the
  update helper, the startup probe) is spawned with `CREATE_NO_WINDOW`, and
  `console_hide.apply_console_policy()` at startup hides the console inherited
  from a launcher plus any stray console window whose command line belongs to
  this installation.  `HONEYCHAT_KEEP_CONSOLE=1` (set by 诊断启动.bat /
  diagnose_start.bat) keeps the diagnostic console.
- **补给 is hidden.**  `UiWorker.SUPPLY_BUTTON_VISIBLE = False`: the 附加功能
  panel no longer builds the button (the module, its worker and the calibration
  code stay in the tree).
- **The protected build's requirement check knows local namespace packages.**
  `target_tracker/` has no `__init__.py`, and the checker treated that as a
  missing pip requirement, tried to install a package with that name and failed
  the whole build.  It now recognises `foo.py`, `foo/__init__.py` and a folder
  of modules, and parses every file of the last shape.

### Current release behavior (v1.3.53 – v1.3.63)

- **Starting 本地测谎 can no longer take the assistant down with it.** Stopping the
  vendor service is the only path in the app that terminates a process, and it
  used to derive "the service" from whatever folder the state happened to hold.
  On the CT-card path `note_online_card()` calls
  `supervisor_set_active(True, install_root())`, and that function recorded the
  **assistant's own folder** as the service folder with `started_by_app=True`;
  `find_service_root()` additionally had a bare-install-root fallback while
  `BINARY_PATTERNS` ends with `*.exe`, and the stop's last resort ran
  `taskkill /F /PID` for every process whose IMAGE NAME matched. The result was a
  flash close with nothing to read: no `Application Error`/`Hang` event, no dump,
  no traceback, `assistant.log` ending on the licence-heartbeat line in the same
  second the CT card was written. Four rules now hold, and each is covered by the
  guard checks run against this build:
  * the install root is **never** a service folder (`find_service_root()` has no
    bare-root candidate; a folder must hold the vendor launcher or a non-app
    executable);
  * `_binary_names()` and `_service_pids()` exclude this program's own image names
    (`HoneyChat.exe`, `TodoHelper.exe`, `python.exe`, `pythonw.exe`,
    `sys.executable`) and the current pid;
  * every pid is verified by **executable path** (pywin32 sweep, then `psutil`), and
    nothing is killed by image name any more — no path-verified pid means nothing is
    killed and the log says so;
  * `instance_state.terminate()` refuses its own pid.
  `_state["root"]` now records the service folder (or `""` when the package is not
  installed), and the stop line carries `folder=…, pids=…, this pid=…`.
- **A stop only ever touches the vendor, and the vendor is only stopped when this
  app started it.** `work\local-lie-owner.json` survives restarts, so a service the
  assistant launched in an earlier session is adopted (managed) again instead of
  being abandoned as `external`; a service the operator started by hand has no
  marker and is never killed. The stop waits for the vendor to really exit
  (`SERVICE_STOP_WAIT_SECONDS = 6`) so the next start does not collide on 8765.
- **The installer waits for the authorisation instead of cancelling the install.**
  A missing licence is a new location, not a refusal: the installer asks the two
  customer steps (bind the licence here → the activation code) and, when either is
  dismissed, shows `等待授权完成…` in the status row and asks again after
  `AUTHORIZATION_WAIT_RETRY_SECONDS = 15 s`. The install continues by itself once a
  code works — no "已取消：没有绑定授权，本次不安装" dead end. A refused code (expired,
  bound elsewhere, invalid) takes the same route: wait, then ask again, and the
  `MAX_CODE_ATTEMPTS = 4` counter resets after each wait instead of ending the run.
  Closing the window ends the wait immediately (`WM_DELETE_WINDOW` sets `closed` and
  releases the parked question), instead of the question sitting for up to
  `CODE_REQUEST_TIMEOUT_SECONDS = 600`.
- **A launch that finds a stalled owner takes over silently** (see
  `instance_state.py`): `work\instance.json` + `work\instance.beat` are published and
  refreshed from the UI poll, so the next launch can tell a live instance from one
  whose UI is blocked, whose dialog landed behind the game, or that has no window at
  all. The takeover is one line in `work\single-instance.log` and never a prompt.
- **A death is countable now.** `work\run-marker.json` is written at startup and
  stamped clean at shutdown; a run that ends without that stamp appends one line to
  `work\unclean-exits.log` (time, version, old pid, and the last line of
  `assistant.log`, which is usually where it died). Native faults also get a
  minidump (`HKLM\…\LocalDumps\HoneyChat.exe` → `work\dumps`, `DumpType=1`,
  `DumpCount=3`) and the Tk watchdog (`UiHangWatchdog`, 3.5 s) dumps all threads to
  `work\ui_hang_trace.log` before Windows' own 5 s "not responding" test.
- **A skill cast no longer reads as "stuck on a rope".** `_skill_cast_in_flight()`
  freezes the self-rescue stall counter and its anchor instead of counting or
  resetting the run: the 18:42 log showed ten stationary frames during a cast that
  probed Left/Right against the arbiter's own motion and jumped the character off
  layer2.
- **Vertical movement is not "no progress".** The on-route stall check returns
  early while the arbiter owns a climb (`_movement_busy_now()`, return mode, rope,
  stair, jump), and off-route progress is judged on X plus a **monotone** vertical
  run (`OFF_ROUTE_MONOTONE_PROGRESS = 0.04`, `OFF_ROUTE_MONOTONE_STREAK = 3`,
  `OFF_ROUTE_STEP_EPSILON = 0.004`): a slow climb advances in one direction and
  counts, a rope bob flips sign every frame and does not.
- **The unresolved-floor ladder needs a real descent, not a bob.** `Alt+Down` is
  only accepted once `UNRESOLVED_FLOOR_DROP_FRAMES = 4` descending frames and
  `UNRESOLVED_FLOOR_SWEEP_FRAMES = 3` monotone frames have confirmed the fall; the
  Direction+Down edge hold likewise waits `UNRESOLVED_EDGE_DESCENT_FRAMES = 3`
  samples. Giving up is no longer permanent: after the last attempt the ladder
  retries once per `UNRESOLVED_DROP_RETRY_COOLDOWN_SECONDS = 30`, and the layer
  recovery owns the layer while it runs (`recovery_owns_layer()` pauses the attack
  worker) so a rescue never fights the chord sequence.
- **A rope escape is only cancelled by a real drop.**
  `DROP_ROPE_ESCAPE_MATERIAL_DESCENT = 0.08` replaces the old "any movement larger
  than the tiny-step window" rule: a character bouncing on a rope swings its marker
  0.04–0.07 per frame and used to clear the whole watch on the first bob, which made
  the escape unreachable.
- **A `left+down` chord is never split.** `_edge_chord_owns()` guards
  `_release_endpoint_walk()`, `_begin_endpoint_turn()` and the walk-direction
  switch, and `_start_reconnect_drop_edge_hold()` never splits a chord, because
  `force_key_up()` bypasses the input ledger: the field log showed
  `key-up forced=left reason=patrol endpoint reached` releasing the Left half while
  Down was still held.
- **The flower acceptance is asymmetric** (v1.3.59): a recorded 花 point accepts
  0.005 below and 0.015 above its Y, so the climb carries past the point instead of
  stopping one marker row under it. See the layer/flower section below.

### Current release behavior (v1.3.49 – v1.3.52)

- **A hidden start now says 启动中... while it loads.** `启动助手.bat` runs a
  hidden, elevated launcher, so until the dashboard exists the user sees nothing
  at all — worker imports, logging setup, the licence handshake and the whole Tk
  layout happen first. `startup_splash.py` paints a small rounded card in the
  top-left corner of the primary screen (background `#f3f3f3`, text `#00a4fa`,
  centred, no border), click-through, never activated, no taskbar entry, and
  `ui_worker` removes it the instant the window is mapped. Three `STARTUP:` log
  lines (`startup_timing.py`) report imports done / worker threads created /
  window shown, so a slow launch can be measured instead of guessed at. The hint
  is Win32-only on purpose: a first version used a Tk root in a background thread,
  which set `tkinter._default_root` and made the dashboard's first `StringVar`
  fail with `RuntimeError: main thread is not in main loop`. It is topmost and
  re-asserts that every 0.5 s (`WS_EX_TOPMOST` alone was covered by a desktop
  icon), and it paints itself on `WM_PAINT` because a layered window loses its
  surface when it is shown or re-positioned.
- **A layer switch no longer costs a second of standing still.** When the last
  patrol leg ends and the next phase is the rope, `_begin_endpoint_turn()` now
  releases the old walk key immediately instead of riding it past the recorded
  endpoint and then taking the *general* direction handoff — which waited out the
  whole attack animation (`max(1.0, attack_grace + 0.1)` = 1.3 s) before the new
  key could go down. That wait now uses only the remaining part of the current
  attack grace (`_attack_handoff_wait_seconds()`), so a handoff costs 0.05–1.25 s
  instead of always 1.3 s. Evidence: the 15:09 log held `route state:
  layer1.rope` for 4 s (`attack skipped: patrol direction handoff is active`) and
  drifted 0.11 past the endpoint before walking back.
- **A descent never presses Alt+Down on a marker that is still falling**
  (`DROP hold`), and a descent that begins with the marker already on the first
  layer is accepted on a settled marker instead of spending a chord there
  (`_descent_entry_on_first_layer`). The 12:32 field log pressed Down+Alt one
  capture after the 等死花 rope departure, on a character standing on layer1 —
  Alt is the game's jump key, so it read as a wrong jump.
- **The unresolved-floor recovery changes layer with Direction+Down.** The two
  side passes are `side+Down` chords (`drop_edge_left_down` / `_right_down`,
  reusing the reconnect respawn's `_start_reconnect_drop_edge_hold` with
  `source="unresolved"`), not plain walks: a character hanging on a rope ignores
  left/right entirely, and the Down half is what actually moves it. The 14:54 log
  sat frozen at `pos=(0.260000, 0.230392)` through both plain-walk passes.
- **等死花 belongs to 巡逻攻击** (see the mode section below): the recorded 花 point
  becomes the next route target for the final 10 s of its interval, the character
  proves it attached to the rope, waits there until the deadline and then leaves
  with Alt+Left. The 补药 row's hover hint says both jobs: `食用攻击药等补药，重置花模式，花的按键绑定到这里`.
- **增益 rows are tapped three times** (`motion_arbiter.buff_triple_tap`) while the
  two 时间药 rows (饲料 / 补药) stay single 150 ms taps, because those are consumed
  by the press. A single shorter 增益 press is dropped by the client often enough
  to lose a whole refresh.
- **The update window offers versions.** The update icon opens a list of the
  versions the operator has made available, each row offering 仅下载保存 (the ZIP
  stays in `<root>\版本`) or 下载并安装 (the supervisor installs that copy and the
  library copy is kept). The installer asks the same question in its 选择版本 step,
  and the server has a per-version 开放 switch, so an older version can be offered
  on purpose — the version the operator picks is the authority, not the newest.
- **The installer finishes its job again.** The selected-version flow kept a
  leftover `update_dir.rmdir()` from the old scratch-download design; the variable
  no longer existed, so the install aborted with `name 'update_dir' is not
  defined` **after** unpacking — before writing the activation and starting the
  first-install setup.
- **A cold start no longer reports 设备未就绪 for a machine that is perfectly
  valid.** The readiness wait before activation was budgeted at 8 s, but one
  read of the two WMI signals could spend up to 17 s inside it (`4 s timeout +
  0.4 s + 4 s` per signal), so the wait was really a single attempt: right after
  UAC, with Defender scanning the freshly extracted installer, that attempt timed
  out and the customer was told to retry later — while the same PC authenticates
  normally a minute afterwards. Each attempt now reads every signal exactly once
  (so the budget buy several attempts — measured: 4 attempts inside a 3 s budget
  instead of one), the installer waits up to 20 s, and a still-not-ready device
  gets ONE more activation attempt after 5 s. The signal set and the hashing are
  unchanged, so fingerprints still match the client's.

### Current release behavior (v1.3.36 – v1.3.48)

- **The 测谎 alarm sounds on the FIRST matching scan — never on a run of
  frames.** v1.3.4x briefly delayed 声音/闪烁/消息 until two consecutive scans
  matched, to stop a 钉钉 `测谎警报` that arrived with no lie on screen on
  2026-11-15. That removed the alarm instead of the false alarm: the grey
  `#c9ced0` block is a *transitional paint*. The detector accepts a small ±14
  RGB-channel tolerance, so this first block may be slightly darker or lighter
  on another client. Replaying the diagnostic recordings
  (`screenshots/lie_*`, which start on the first sighting — the detector sees the
  game at 5 FPS) gives 142 frames with **exactly one** match: the next frame
  already shows the popup at ≈`#f3f4f7`, 46 grey levels above the target, so a
  second consecutive match never exists. Pushed through the real
  `LieDetectorWorker`, the two-scan version produced 0 alarms and 0 flashes for a
  real lie window; the shipped rule produces one. The alarm fires on the first
  sighting, at most once per window, and the first scan that no longer matches
  re-arms it, so the next lie window alerts again. Every scan is still forwarded
  to the recorder and the auto-pass, which keep their own confirmation. If a
  false 警报 ever needs filtering, gate on the 测谎 window or its contents — never
  on the number of consecutive grey-square frames.
- **Every start refusal caused by the game window reads one sentence:**
  `无法开始: 检测不到游戏窗口`. It replaces the paragraph that used to be pasted
  into the status line (`无法开始: 游戏窗口选择失败: 无法自动选择当前游戏窗口：expected
  exactly one visible game window containing …`) and the separate
  `无法开始: 输入未武装（游戏窗口未就绪或焦点丢失），请重试。`. The status line is
  narrow and the operator needs one recognisable sentence; the cause — no window,
  several windows, a title-scan timeout, a refused foreground, a failed window
  enumeration, or input that could not be armed — still goes to `assistant.log`
  as `START PATROL refused: …`. The hint line itself wraps at 440 px and the left
  column is 460 px wide, so such a sentence stays on one 17 px line instead of
  splitting over two.
- **Hover hints name the action, not the mechanism.** 导入配置 and 导出配置 both
  read `导入/导出 地图和其他配置`; 导入地图 lost its `；导入后停止巡逻` tail and now
  reads `只导入地图录制（地图/图层/绳索/跳点），不改其它设置`; the 药品 panel's
  饲料 checkbox explains `宠物食品` and 补药 explains `增加攻击药等`.
- **The 药品 panel is dense, and every number sits next to its label.** The panel
  frame is padded 4×3, the checkbox and key columns are sized to their text with
  no extra padding, rows sit 1 px apart, and `NumericValueRangeControl` gained an
  `align` option: the single-cell fields (HP/MP 阈值, the 饲料/补药/增益 intervals and
  小碎步后摇) use `align="w"`, which took the measured label→number gap from
  6–7 px down to 1 px. A model of those widgets measures the panel at 500×120 px
  before the work and 438×111 px after it, with no value clipped; the cells keep
  their width, so `600s`, `12.5m` and `55.5s` still display completely. A min~max
  pair stays centred, because left-hugging one cell of a pair moves the blank into
  the middle of the expression.
- **小碎步 counts in half seconds above a 2 s floor.** The cadence steps 0.5 s from
  2.0 s to 60.0 s, so `2.0s` … `60.0s` are all reachable and readable, and one
  click still moves 50 steps at a time.

### Current release behavior (v1.3.26 – v1.3.35)

- **The installer activates a fresh PC like the desktop does.** `auth.json` is
  seeded with the typed code and the server-issued device code, so the app opens
  on 授权码 / 设备 instead of 未设置; `cim_identity.dat` is sealed at install
  time; the entitlement is verified locally before it is written; and a
  `BOUND_CODE` reply runs the desktop's two-phase 更换授权 instead of
  dead-ending the install.  The machine's two hardware signals are read first,
  with an 8 s readiness wait, and a `device_not_ready` verdict no longer refuses
  the write: the installer writes the server-signed document anyway and the
  desktop re-verifies it on first start.
- **被撞反击 is live in 巡逻攻击 as well as 站桩/双桩**, and layer bands are a
  symmetric 0.02 (`LAYER_BAND_VERSION` 4) instead of the 0.003 up / 0.0015 down
  hairline: a marker drawn one minimap row high or low on the floor the
  character is standing on stays inside that floor's band, so 开始巡逻 no longer
  refuses with 不属于任何已录制楼层.
- **站桩 recovery is measured in the marker's own rows and columns.** The
  diamond is drawn at whole minimap pixels, so X can only advance one column at a
  time (`1 / analysis_width`: 0.007692 on the operator's 130 px canvas,
  0.006849 on the earlier 146 px one) and Y one row (`1 / analysis_height`).  The
  resting window around a 桩 is therefore built from whole columns: ±0.015
  shifted toward the selected facing by 0.0075, with each side forced to at least
  one column, and the facing turn point snapped to 1.05 columns.  Before that the
  near side was 0.0075 — narrower than the 0.007692 column — so the accepted
  column could never be reached, the correction walked forever, and the X-stall
  hand-over fired a false `jump left` on a one-column offset (17:49 log).
- **A 桩 row one to five rows below is the same platform.** The drop needs
  `STATIONARY_Y_DROP_MIN_ROWS` (6 rows): an Alt+Down on a shorter gap falls
  through the platform (the 10:13 log turned a 3-row gap into a 14-row fall onto
  layer1), so the character attacks from its row instead.  A 桩 above earns one
  Alt per attempt, a real gap below earns Alt+Down, a motion that closes fewer
  than 2 rows means "still on a rope" and after two of those one lateral
  rope-rescue jump (at most 3, 1 s apart) leaves the rope.  The episode is capped
  at 6 motions.
- **The X correction hands the frame over instead of rewriting the same step.**
  Three queued corrections that leave the marker on the same column open an 8 s
  hand-over window in which the 桩 Y rule owns the decision (the 09:51 log spent
  15 s on one column, correcting and attacking); when that episode is spent the
  worker pauses 15 s and then starts one fresh bounded attempt, instead of
  standing still for good.  A marker within 3 columns of its anchor never earns
  that lateral jump: the offset is the diamond's own quantisation, and jumping it
  knocked the character off its row (17:49: a 0.0077 offset, marker y 0.536458 →
  0.463542, which restarted the whole return churn).
- **范围桩** is the optional wide resting window (checkbox on the 延时回桩 row,
  站桩 / 双桩 only).  It widens the half-window from 0.015 to 0.03, so a
  knockback of one or two columns is simply "still at the 桩" and is not walked
  back; each leg that really needs a walk draws ONE offset goal within ±0.03 of
  the anchor and keeps it until the marker is accepted, so the character does not
  return to the identical spot every time.  The window's centre always stays the
  real anchor — centring it on the per-leg offset made the settled verdict random
  from frame to frame (the 14:16 log drew 15 different targets in 4 s while the
  marker sat still).
- **延时回桩 is a 1.0–2.0 s movement-only pause and now covers a knockback
  return as well as the 定时巡逻 circuit's return.**  No input gate is raised for
  it, so the fixed cadence, buffs, potions and 小碎步 keep running (raising the
  shared motion event, as the first build did, stopped all of them for the whole
  delay).
- **The attack gate and the movement decision now use one window.** The
  AttackWorker is blocked by `stationary_recovery_active`, which
  `_stationary_off_anchor_exclusive()` sets from the very
  `_stationary_anchor_x_accepted()` test that decides `attack [steady]`.  A
  symmetric 0.030 approach range used to be 0.0075 wider on the facing-far side,
  so a marker the decision called settled kept the attacks blocked
  (`attack skipped: movement recovery/action input is active` for six seconds in
  the 16:22 log).
- **The world-Y clock can no longer drift into another floor.** The two shift
  estimators (reference and incremental) must agree within 0.35 diamond
  (`ESTIMATOR_AGREEMENT_DIAMONDS`) before one may replace the other — the old
  1.50 / 0.75 allowed a switch more than two floors apart — `reanchor_world_y()`
  refuses a correction larger than one floor and logs the refusal, and a
  cruising drift watch gives up (origin marked untrusted) after 2 re-anchors
  inside 20 s.  The 11:24 log re-anchored +1.647 and then −1.602 while the
  character stood still, which made every floor reading unresolved.
- **The five-minute self-rescue sweep is retired** (operator: "retire this
  feature").  Only the two immediate detections run — a patrol leg with no X
  progress and a stationary marker that matches no recorded band — each still
  verified by the left/right probe; the timer no longer probes a run it had
  already handled, and after a probe that proved the character can move the
  detector stays quiet for 15 s.
- **An update restart can no longer be blocked by a second instance.** The
  packaged helper enumerates every assistant instance (process names plus the
  `startup_probe.py` command lines under the install root), waits for the
  calling PID with a two-minute budget, stops the rest, waits up to 10 s for
  none to remain, retries a locked file for 20 s, launches `HoneyChat.exe` →
  `launch_assistant.vbs` → `start_assistant.bat` / `启动助手.bat` with
  `-PassThru`, judges that PID (the old single name scan reported "no HoneyChat
  process" while the app was alive), retries the launch once, and reports a real
  failure in a popup that closes by itself.  A second instance held
  `Local\TodoHelper.Singleton.v1`, so the fresh copy exited silently — that is
  what "restart always failed" looked like.
- **本地测谎 starts on this session's card and says only whether it works.**
  Selecting 本地测谎 waits up to 30 s for a validated licence reply to deliver the
  CT card (`等待授权信息` while it waits) instead of starting on a card an earlier
  session left behind.  The vendor is launched through its own wrapper (a launcher
  exit is not a failure), a vendor process that dies is reported at once, and a
  launch that is still booting never counts as a failed attempt.  Eight failed
  attempts retry every 3 s; after that the panel reads **`本地测谎：启动失败`** and
  the supervisor keeps watching at a 60 s cadence, so a deployment that recovers
  is adopted without toggling the radio.  The vendor's own reason (`coordinates
  cloud handshake failed` and the like) is a developer sentence and stays in
  `assistant.log`; this build ships to clients, so the panel never appends it.
  The vendor's startup gate probes a candidate list compiled into its binary
  (the retired `221.10.121.69:44444` included), so a start still depends on
  `117.50.223.113:8888` answering — the packaged `roi_track_servers` trim only
  keeps the declared deployment consistent.
- **A 本地测谎 test run needs a listening service.** `测试API` refuses with
  `本地测谎启动中，请稍后再试` while the panel says 正在启动，还未成功, and with
  `本地测谎服务未就绪，请启动后重试` while it says 等待授权信息 or 启动失败, instead
  of opening a video against a backend that cannot answer.
- **The panel hint line carries one 本地测谎 sentence, replaced rather than
  appended.** The base text a label carries is remembered and the older
  wordings are stripped as a whole, so a one-shot 钉钉 note can no longer grow
  the line past its slot (the operator's "overflow hint") or print the service
  state twice.
- **`teach-assets/1.jpg` left the package.** The teaching viewer names its pages
  in natural filename order, so the remaining pages still open in order.

### Current release behavior (v1.3.24)

- **The header names and separates its two measurement backends.** With 云端测谎
  selected it reads `云端测谎 (剩余, N)` or `云端测谎 (未清算, N)` and continues to
  show the cloud service's daily totals. With 本地测谎 selected it instead reads
  `本地测谎 (剩余, 无限)` and shows that device's local CT-service totals for today
  and yesterday. The statistics are authorization-server data, not a client-side
  counter: a heartbeat refreshes both sets, while each local pending/final pass
  reply refreshes the selected local line immediately.
- **The 自动测谎 row can no longer show a backend while the feature is off.**
  Field report: the panel looked like 云端测谎 was selected although it was
  actually off, and every lie window was ignored.  The radio group and the armed
  flag are two views of one selection, and three paths let them disagree: the
  settings-restore path forced the group to 云端测谎 for a disarmed selection, the
  **测谎 off** switch disarmed the flag but left the group on its backend, and the
  save path rewrote 关闭 as 云端测谎, losing a 本地测谎 choice.  All of them now go
  through `auto_lie_radio_value(armed, saved_backend)`: disarmed always shows
  **关闭**, and an armed selection with no saved backend still means 云端测谎 (what
  every version before the backend split ran), so an existing `user_config.json`
  keeps its exact behaviour.

### Current release behavior (v1.3.23)

- **A slow first start of the local 测谎 service is no longer reported as a
  failure.** The first start after a package update is slow — the update has just
  copied 339 MB of vendor files that Windows Defender is scanning, and the service
  validates its monthly card at `117:8004` and completes a WS handshake before it
  opens 8765 — and the old code turned that timeout into `启动失败` plus a latched
  `card_rejected`, so the panel stayed wrong until the app was restarted. The start
  now keeps the launcher handle: a launch that is still alive reads
  `本地测谎服务: 正在启动…`, a launch that **exits** is a real failure reported with
  its exit code, and `card_rejected` is set only in that case.
- **One launcher at a time.** The supervisor's 10 s retry used to spawn a second
  `HostSvc3da4.exe` while the first was still booting; the vendor binary is a
  single-instance service, so the two collided on 8765 and neither ever listened.
  A start now refuses to launch while a launcher of this app is alive.
- **An instance from the previous app run is waited for, not raced.** If a process
  of the service folder is still alive while 8765 is quiet, the start waits up to
  `STALE_SERVICE_GRACE_SECONDS = 8` and adopts it as `external` when it answers —
  without ever killing it, because a service the operator started by hand must keep
  running.

### Current release behavior (v1.3.17 – v1.3.22)

- **The drug panel split into 时间药 and 增益.** The six timed rows are now
  `饲料` / `补药` (time drugs) plus `增益 1..4` (casts). A time drug is consumed by
  the press, so it is tapped **once** (150 ms) and never through `MotionArbiter`;
  `time_drug_worker.py` owns those two rows. The four 增益 rows keep
  `buff_scheduler.py` and are now **double-tapped** (150 ms + 80 ms release +
  150 ms, `BUFF_TAP_HOLD_SECONDS` / `BUFF_DOUBLE_TAP_GAP_SECONDS`), because a
  single press is dropped by the client often enough to lose a whole refresh.
  `饲料` also stays a single tap. Storage field names are unchanged
  (`buff1`…`buff6`), so an old `user_config.json` keeps every key, interval and
  enable and only the labels moved; the panel keeps its previous width.
  `补药` still drives the 死花模式 flower-to-flower cadence.
- **The deployment table lists only the ports that really serve, and the preflight
  probes every usable port in one batch.** WebSocket: `117.50.223.113` 8001, 8003,
  8007, 8009, 8010, 8013 and the 8888 dispatcher. 8002, 8011 and 8012 answer the
  HTTP sync service only (a WebSocket upgrade there is always `404`), so they are
  no longer counted as workers, and 8888 is double-bound (about a third of its
  connections reach the HTTP service, so a failed probe is simply skipped).
- **The vendor's Chinese integration notes no longer ship.** `使用说明.txt` and
  `同行对接使用说明.txt` are excluded from both packages by
  `package_local_service.ps1`; nothing reads them at runtime.
- **Online authorization can no longer freeze the header.** The heartbeat round is
  exception-guarded and always publishes a verdict, the result is applied after the
  `正在验证在线授权…` indicator is cleared, and a 75 s watchdog
  (`LICENSE_PENDING_WATCHDOG_SECONDS`) resolves a check that never answers into a
  retryable failure with a working `↻`.
- **Turn-over attacks resumed.** The direction-handoff gate is released as soon as
  the turn's own inputs are down (neutral gap + post-send guard), instead of being
  held until the 1.2 s attack-animation window expired — that alone cost every turn
  a full second without attacks. The swallowed-reverse repair now watches X without
  holding the gate.
- **The stall detector judges the axis that can move.** A horizontal patrol leg is
  judged on **X only** (the marker's Y flickers across a band edge and used to reset
  the run), rope/climb/jump/stair/return stages accept **Y**, and drop stages —
  chord, fall and the stand between chords — are skipped outright rather than
  measured. After a probe proves the character can move, the detector pauses for
  `RESCUE_PROBE_BACKOFF_SECONDS = 15` instead of probing (and blocking attacks)
  every two seconds. The window the app really uses comes from
  `system_config.json` (`rope_calibration.rescue_stuck_frames`, now **8 → 10 frames
  ≈ 2.0 s**; the code default was being overridden by the shipped file, which still
  carried 20 → 25 frames ≈ 5 s).
- **Release tooling.** The compiled endpoint table now really recompiles when its
  source is newer: the build script referenced an undefined interpreter and Nuitka's
  stderr aborted the script under `$ErrorActionPreference = "Stop"`.

### Current release behavior (v1.3.16)

- **增益 (periodic buffs) left the HP/MP worker.** The five → six `饲料 / 增益1..5` rows
  used to be driven by `StatusWorker`, the worker that reads the bottom HUD bar and
  drinks potions, so a buff only fired when a status frame arrived and a cast was judged
  by an HP/MP delta. A buff that does not touch HP/MP was therefore reported as "did not
  cast" on every refresh while the buff was fine. `buff_scheduler.py` now owns the
  schedule: one thread, one lock, a 100 ms tick, no HP/MP dependency, no dependency on
  the HUD capture. Delivery still goes through `MotionArbiter` (safe-stage gate,
  attack-animation window, one key at a time), the tap holds the key **200 ms**
  (`BUFF_TAP_HOLD_SECONDS`), and 宠物食品 plus the 死花 flower-point 增益1 stay direct taps.
- **增益5 is a sixth row (`buff6`).** Bound with the same key button, interval spinner
  (5–600 s) and 使用 checkbox; saved as `buff6_key` / `buff6_interval` / `buff6_enabled`,
  unbound (`-`) and disabled by default like 增益4.
- **The attack-animation window is 1.2 s.** `attack_grace_seconds` was a hard-coded
  0.73 s, which expired while a longer attack animation was still playing, so a buff or
  jump key pressed at that moment was silently discarded by the client. It is now 1.2 s
  (the operator's measured preflight-clear time), configurable per map profile as
  `attack_grace_seconds`, and it also governs the opposite-direction press before an
  endpoint turn (previously capped at a fixed 1.0 s).
- **随机休息 (random rest).** New option next to the attack-mode radios, available only
  in 巡逻攻击 / 站桩攻击 / 双桩模式: every **75–120 min** (redrawn after each break) the
  character stops moving and stops attacking for **3–15 s** (also redrawn), then continues
  on the same patrol leg. Patrol stays enabled, nothing re-anchors, potions and the buff
  schedule keep working, and the rest frames are excluded from the stall detector. Hint
  in the panel: `每75m~120m 休息3s~15s`. Saved as `random_rest_enabled`.
- **Stuck detection reacts in 2 s.** `rescue_stuck_frames` default is 8 (was 20; the value
  is a legacy 4 fps frame count, `ceil(v × 1.25)` frames on the current 5 fps stream):
  20 → 5.0 s, 8 → **2.0 s** of no X/Y movement before the rescue probe. The probe is
  unchanged and still aborts a false stall, so a shorter window costs a ~1 s pause rather
  than a drop or restart.
- **A restored or re-installed PC keeps its licence.** The online binding now stores the
  per-signal device digests (`windows`/`firmware`/`board`, one-way) beside the composite
  fingerprint and accepts a request when at least `minimum_matches = 2` of them agree. A
  system restore (rolled-back `MachineGuid`) or a PC that could only read two signals no
  longer answers `该授权码已绑定到另一台设备`; the code re-anchors to the new composite and the
  device row — equipment id, counters, memo, ban — follows the PC. Old clients are
  unaffected: they send no digests, receive documents without the new field, and keep the
  exact-composite rule.
- **The installer authorizes the installation.** After extracting the package the
  installer calls `/api/v1/activate` with the same identity, writes the signed
  `auth.json` into the install root and records the code in
  `助手配置\license_settings.json`, so the client opens already licensed instead of asking
  for the same code again. A failed round trip never fails the install; the completion
  dialog then says to press 激活授权 with the same code.

### Current release behavior (v1.3.8)

- **本地测谎 follows the 2026-11 CT package.** The vendor rebuilds renamed the service
  binary (`AppHostd83e.exe` → `HostSvc3da4.exe`), so discovery now reads
  `data\build_profile.json` → `client_exe_stem` and falls back to any `*.exe` beside the
  launchers; a hand-named glob no longer decides whether 本地测谎 can start.
- **The local backend sends the picture its own documentation asks for.** The CT service
  documents the `lie3main` big picture (745×496) and its reference client and replay
  frames are that size, so `LocalLieClient.build_frame()` crops the lie ROI, scales it to
  745×496 and posts it; the cloud byte caps do not apply to a loopback service. The
  answer is still in the 372×248 protocol space, so the aim geometry is unchanged
  (`745/372 = 2.0027`, `496/248 = 2`).
- **A withdrawn CT card greys the radio out of reach.** The licence reply is
  authoritative: a reply without `ct_card` stops a service this app started and
  **ignores a card cached in `data\ct_login_config.json`**. The 本地测谎 radio is then
  `state=disabled` (not clickable) and painted with the grey `Greyed.TRadiobutton` style,
  labelled `本地测谎（未开通）`; the group variable is never assigned, so it is not silently
  switched to 关闭, and the armed boolean is withdrawn so no lie window tries a backend
  that cannot serve it. The greying is **re-asserted on every tick** (a settings apply in
  this dashboard re-enables the row's widgets, which left a clickable greyed radio), and
  测试本地测谎 is disabled by the same gate - hidden drills included. A card-bearing reply
  makes both selectable again and re-arms the same selection. The 图层校准与巡逻 hint line says just `本地测谎未开通`, once, with the
  reason left to the radio label and its tooltip. The cached card
  only decides in the window before the first reply of a session, and
  `ensure_started()` rewrites it when a replaced package reset the file.
- **A start that fails no longer freezes the local backend.** `ensure_started()` called
  `has_online_card()` from inside its own non-reentrant lock, so any failed start (no
  card, licence refused, cold start) deadlocked the caller while holding the lock — every
  later probe, hint and supervisor iteration stopped. The lock is re-entrant and the card
  is read outside it now.
- **The CT service config survives us.** The 2026-11 drop ships
  `data\ct_login_config.json` in GBK with Chinese placeholders; the reader accepts
  UTF-8/UTF-8-BOM/GBK/CP936 and the writer emits ASCII-only JSON, so a write keeps every
  key we never read (`vm_pierce_*`, `lie3_ort_ep`, `lie3_http_ws_fallback`, …). A document
  that cannot be parsed is never overwritten. The vendor's own `ws_product_key`
  (`LIE-PLANET-001`) is never replaced by the activation-server key — it handshakes
  successfully — and a *placeholder* key is replaced by the package's own.
- **钉钉/循环 stop with the app.** Closing the window now sets the shared stop event
  itself (the countdown, both message channels and the capture loop observe it before the
  window disappears), a fire that races the shutdown dispatches nothing, the notifiers
  drop events once stopping, and a restored 循环 whose saved deadline already expired is
  disarmed instead of re-armed for a full interval. A non-daemon worker that refuses to
  stop can no longer keep the process alive holding the single-instance mutex.
- **Drop-to-route walks on the far edge only after two Alt+Down chords fail**
  (`right` when the marker is left of centre, `left` otherwise), and every descent starts
  by trying Alt+Down again — the behaviour from v1.3.5–v1.3.7 kept intact.

### Current release behavior (v1.2.2)

- The application is branded **TodoHelper**: its visible title, standalone executable, launchers, installer, and release ZIPs use that name. The configured game-window title remains independent and is unchanged.
- The first TodoHelper EXE release must be installed by extracting it normally. Once installed, later TodoHelper EXE ZIPs can be applied with the in-app update icon through the same persistent helper.
- A manual start of **站桩攻击** is always a fresh session. It records a new temporary anchor and clears the previous runtime pickup, route-return, climb, and pending-route state. Automatic reconnect/auto-lie resumes deliberately retain the current temporary anchor instead.

### Current release behavior (v1.2.20 – v1.2.21)

- **Layer identity for a one-supporter layer.** A layer may record a single supporter; its one-sided band is now `[y, y + small_gap]` with `small_gap` one marker row instead of the fixed 0.002 (0.28 px), so the floor the character is walking can be recognised. See *Layer bands and one-supporter layers*.
- **Recorded jump points fire once per leg**, not once per entry: a landing, a walk back over the same spot, or a climb past the same row no longer re-arms the point, and a climb may use one at most once per pass. See *Directional jump points*.
- **A return climb confirms the floor it actually reaches**, including a recorded floor outside the patrol range, and tolerates the character's own jump arc just above the platform instead of restarting the rope grab forever. See *Returning to the route from a lower floor*.
- **A floor that never recorded a rope no longer borrows the legacy profile-wide `rope.x`**: its own recorded jump point is used as the rope approach, and when it has neither, the return stands still and logs what is missing instead of walking off the platform.

### Current release behavior (v1.2.52 – v1.2.54)

- **Reconnect drop recovery is reconnect-only.** If an automatic reconnect starts above the recorded route and three ordinary drop attempts produce no downward Y progress, it tries a five-second left edge walk, then (only if that also fails) a five-second right edge walk. Any confirmed downward movement immediately returns it to the ordinary drop-to-route flow. A manual start and a reconnect that does not need to drop never enter this fallback.
- **World selection is a guarded double-click sequence.** The selected world row (for example 蘑菇仔) receives a double-click, a 0.5-second wait, then a second double-click only if the world page is still visible. If the first double-click has already opened the channel page, the second gesture is skipped so it cannot click a channel accidentally. The obsolete single-click and Enter confirmation fallback are not used for this step.
- **After automatic lie handling, the assistant clicks the measured confirmation point** rather than sending Enter. The 1080×768 point is `(630, 428)`; other layouts use the 1366×768 reference point `(800, 472)` scaled by client width. The game is focused before this click, and patrol resumes only after the click attempt completes.

### Current release behavior (v1.2.78 – v1.2.88)

- **A return drop recognises the patrol floor it landed on even when the marker reads outside that floor's recorded band.** The drop used to end only on a strict band match over the patrol floors, so a character standing on the patrol floor whose recorded points sit elsewhere on the same platform kept sending Alt+Down. The landing now also accepts the at/below-bottom-floor and bounded nearest-floor answers ordinary patrol uses, once an Alt+Down chord has really moved the marker down and the reading has held for two settled frames. The world-Y tracker is never used for the landing. See *Dropping back into the route from a higher floor*.
- **The map canvas (the yellow marker/patrol rectangle) is measured from the captured minimap, never estimated from the minimap window.** The old fallback derived the canvas from the outer frame's proportions (a fixed header height and bottom offset), and when the inner border was unreadable it widened the region back to the whole minimap window. It is now the border rectangle nested directly inside the window's border, measured per frame; an unreadable frame reuses the canvas measured earlier in the session, and when none exists the yellow rectangle is not drawn at all instead of covering the window. See *The map canvas and the detection overlay*.

### Current release behavior (v1.2.104)

This release carries the changes below: the channel-change proof, the 频道 field
that follows it, the narrower red-marker colour family, the hit reaction
**被撞反击**, 多等 entered in seconds, and the map re-anchor that precedes a
resumed patrol.

- **A channel change is proven by the map reloading, not by a time budget.** The
  yellow marker must go away (`OTHER_PLAYER_SWITCH_RELOAD_FRAMES` captures — the
  client's loading screen hides the whole minimap) and then come back on the new
  channel; that disappearance and return *is* the success test. The old
  twelve-second evidence budget, which also required four clean or two occupied
  captures before it would answer, is gone: the field log of 2026-10-03 shows
  three attempts on channel 41 all answering *no loading screen* and spending
  13 s per attempt on a verdict that came from a timer instead of from the map.
  A marker that stays visible for `OTHER_PLAYER_SWITCH_RELOAD_IDLE_FRAMES`
  (about five seconds of captures) means the change never started, so the same
  target is planned again immediately.
- **The 频道 field follows a *proven* change.** The channel is committed once the
  map has reloaded onto it — not when the menu keys were merely sent, which is how
  the field showed `41` while the character had not been confirmed to leave `29`.
  It is committed whether or not the new channel has another player; somebody
  being there only decides the next action (switch on to the next channel of the
  route, or resume patrol on an empty one).
- **The other player's red marker is recognised by colour, not by size or shape.**
  The marker keeps its own shape rule (the client's 2×2 block, a diamond when the
  block is drawn rotated), and the colour family now requires red to dominate
  *blue* eight to one (`RED_MIN_RED_BLUE_RATIO`) instead of three to one. The
  operator's own picture of a map with nobody on it (`red_markder_missing.jpg`, a
  150%-scaled desktop capture) measures the reds that used to pass: a magenta-red
  UI red of `(203, 0, 32)`, where red is only about 6× its blue, and pinkish glyph
  reds of `(209, 29, 36)` and `(192, 5, 44)` (about 5× and 4×). Every shade the
  client draws the marker in — `(255,0,0)`, `(227,0,0)`, `(200,0,0)`,
  `(190,20,20)` — sits at 9.5× or more, so the narrower ratio keeps the marker
  while the pink and magenta reds that used to register as another player do not.
  See *Switching channel when another player is present*.
- **被撞反击 answers a confirmed hit with its own attack key.** The HP bar, not
  a timer, is the trigger. Stationary mode replaces the next approved normal,
  tiny-step, or return-walk attack slot without adding a second movement. On
  patrol, a clear knockback keeps the short reaction step; when normal walking
  masks the displacement (< 0.003 X), the hit-frame X is retained and the short
  step returns toward that saved position before tapping the counterattack key.
  The three-frame cooldown prevents one damage animation from stacking reactions.
  See *被撞反击 (hit reaction)*.
- **多等 is entered in seconds.** The other-player channel switch waits the
  configured number of **seconds** (0–1200) after a proven need to leave, which is
  what makes the last-minute 组队 hand-over possible; the old field stored whole
  minutes. A configuration written before this change is migrated on load
  (`player_channel_wait_minutes` × 60), so an existing five-minute preference does
  not silently become a five-second one. See *Switching channel when another player
  is present*.
- **A resumed patrol starts from a freshly anchored map session.** After a proven
  channel change onto an empty channel, the coordinator re-runs the same
  map/layer preparation the reconnect path uses before the patrol is handed back,
  so a character that spawns above the recorded range drops back into the route
  first instead of walking horizontally with stale layer state. If that
  preparation cannot be completed, the patrol stays stopped and the log says so.
  See *Switching channel when another player is present*.

### Current release behavior (v1.2.105 – v1.2.112)

These releases harden the two event paths that must never steal a beat from the
operator: the 被撞反击 reaction and the automatic lie pass.

- **被撞反击 replaces an approved attack beat instead of adding a movement.** A
  shared, one-use `AttackSlot` (`attack_slot.py`) is created by the coordinator and
  held by both the cadence worker and the movement worker. In 站桩攻击 a confirmed
  hit only puts its bound key into that slot; the next attack beat that was going
  to happen anyway — the fixed cadence, the anchor correction that carries the
  stationary return, or 小碎步's middle attack — spends it instead of the default
  key. The character therefore never receives a second movement transaction for
  one hit, which is what used to fight the anchor correction. An unconsumed hit is
  retained (a second hit does not overwrite the first) and is consumed exactly
  once.
- **The cooldown belongs to the HP drop, not to the arbiter's execution.** The
  three-frame window (`COUNTERATTACK_COOLDOWN_FRAMES`) starts when the HP fall is
  decided, so a damage animation that lowers HP across adjacent reads produces one
  reaction rather than a row of delayed ones.
- **A hit is answered on the spot, from published marker history.** The HP bar and
  the minimap are analysed on independent threads, so the reaction is resolved from
  the marker samples the movement worker has already published: the matching
  capture sequence, or — when the two threads landed a fraction of a capture apart
  — the nearest sample within `COUNTERATTACK_MARKER_SEQUENCE_TOLERANCE` (2
  captures), logged as `被撞反击: HP frame … used nearby minimap frame …`.
- **A knockback hidden by ordinary walking is still answered.** When the marker
  moved less than 0.003 in X at the hit frame, the lookback of four captures
  (`COUNTERATTACK_IMPACT_LOOKBACK_FRAMES`) is searched for motion *against* the
  planned patrol direction — the push the character was walking into. When that is
  found, the reaction steps the other way; when it is not, the reaction still
  happens, carrying the hit-frame X so `perform_counterattack()` can step back
  toward the saved position before tapping its key, or tap the key alone
  (`direction="none"`) when the marker has not moved a whole minimap column.
- **A far stationary return re-arms its direction after about 0.6 seconds without
  progress.** A 站桩 return that walks a long way back to its 桩 sends an ordinary
  held direction; when a hit reaction or a cast makes the game ignore that
  key-down, the hold used to be renewed invisibly while stationary recovery
  suppressed every later attack. After
  `STATIONARY_RETURN_REARM_NO_PROGRESS_FRAMES` (3 captures, about 0.6 seconds) with
  the marker not closing on the anchor, the hold is released and the direction is
  armed again.
- **The RTF1 pass waits for the server instead of discarding frames.** A full
  negotiated window is brief back-pressure, not a failure: the pass stops capturing
  while the window drains, keeps the next `frame_id` intact (frame IDs must stay
  contiguous), and reports `RTF1 队列已满，等待后端返回（n/max）` once per second.
  Silence longer than `FRAME_RESULT_STALL_SECONDS` (2.5 s) aborts the pass before
  the service's own ten-second no-frame timeout can close the socket underneath
  it.
- **A server-close is not a visual verdict.** Once feeding starts, the UI watches
  from 10 through 40 seconds for two consecutive 40×40 blue success-box matches
  or the black-room missing-marker failure. A closed socket leaves that observer
  running. If it is still visually unresolved at 40 seconds, the pass is recorded
  as success without clicking a fixed confirmation point; patrol resumes and the
  old detector square is ignored until it clears, after which the next real lie
  window can arm normally.
- **The drill moves the cursor to the same physical point as its overlay.** The
  answer point is pushed in desktop pixels
  (`MouseAimController.push_screen_target`) with `immediate=True`, so it is neither
  re-mapped through the client rectangle — DPI virtualization can make a captured
  bitmap and Windows' logical client size differ — nor filtered by the viewer's
  dead band and speed limit.
- **A finite auto-lie balance always beats the unlimited marker.** The desktop
  state treats a numeric `remaining_auto_lie_count` as authoritative, clears a
  finite balance only when the server sends null for it, and trusts
  `remaining_auto_lie_unlimited` only together with that null. A just-activated
  limited grant therefore shows its number immediately instead of 无限 until the
  next restart, and the usage line prints the count before the marker.
- **设备未就绪 is a local device state, not a server answer.** The authorization
  line no longer prints 设备：等待服务器返回 beside 设备未就绪，稍后重试, and clicking the
  设备码 shows （已复制） for 1.5 s before re-rendering from the authoritative status, so
  a heartbeat that arrives inside that second is not replaced by stale caption
  text.

### Current release behavior (v1.2.160 – v1.2.163)

- **A focus loss pauses the patrol; it does not end it.** `focus_worker.py` releases
  the held direction keys and clears the automation gate the moment the game stops
  being foreground, and re-opens it by itself when the game is focused again —
  whether the gap lasted a tenth of a second or an hour. Only a manual **停止巡逻**
  ends a run. The pause is reported once per episode (`AUTOMATION PAUSED`,
  `AUTOMATION RESUMED`); the previous "terminal stop after the grace window" no
  longer exists, and neither does the `on_focus_lost` callback that implemented it.
- **An unresponsive game is not a focus loss.** When the client hangs, Windows hands
  the foreground to a DWM *ghost* stand-in (class `Ghost`, owned by `dwm.exe`, title
  = the game's title plus a localized "not responding" suffix). A lag spike therefore
  used to satisfy "the game is not foreground" and stopped the patrol after 2.5 s.
  The foreground predicate now accepts that stand-in when its title is this window's
  own title plus that suffix, and it never excuses an unrelated window: a real
  focus thief, another window's ghost, or a vanished game window still count as a
  loss. A hang is reported once (`foreground: the game window is not responding …`).

### Current release behavior (v1.2.290 – v1.2.292)

- **The download link lives on the server, not in the installer.** The activation
  console has a new **更新链接** panel holding one row per version (版本号 /
  更新说明 / 下载链接 + optional 备用链接, one row marked 当前). The installer asks
  the server at run time and no longer carries any address; `installer_mirrors.json`
  beside the EXE stays as a manual fallback. Publishing a release is therefore:
  upload the ZIP to the netdisk, then fill one row - no new installer build.
- **The update icon appears in the title bar.** The heartbeat answers with the
  newest version only (`release: {"version": …}`, or nothing when the operator has
  published nothing). A strictly newer version turns the caption's release icon
  **green**; the notes and link are fetched once per version and cached in
  `update_info.json` next to `VERSION`, so a skipped update still shows the icon
  after a restart and the installed build deletes the file. Hovering shows the
  version and 更新说明; clicking downloads into `update\`, verifies the archive's
  own `VERSION`, and installs after the assistant exits (then it restarts).
- **The installer never asks for a code twice.** The launch window has no
  activation field. An existing installation's code comes from its own profile:
  the selected root's `助手配置` first, then the older build's
  `<selected>\app\助手配置`, then the shared `<parent>\助手配置` a ZIP-extracted
  package fell back to (e.g. `Desktop\助手配置` for
  `Desktop\HoneyChat-release-1.2.274(2)`); that document is silently copied to
  the selected root (`installer: copied the activation profile … -> …`) so the
  installed app keeps its activation, and the shared parent copy is left alone.
  The code is taken from `license_settings.json` when the
  app stored the typed code, otherwise from the authenticated document's
  `_local.activation_code` (the `MAL-…` server code); only a folder with no
  profile opens the **首次安装需要授权码** window. Deriving a token from the
  signed document was tried and reverted - the server answers **设备未授权** for
  it.
- **An update is the whole package, not a patch.** The installer downloads the
  complete netdisk archive and unpacks it over the selected folder: there is no
  install marker file and no per-file diff, and `助手配置` is never overwritten by
  the package's defaults. A folder counts as an existing installation when it has
  the executable or a `VERSION` file, the legacy `app\` layout, or any profile
  file - so a folder unzipped from a release ZIP is updated in place instead of
  being called a new location. The legacy `app\` tree is removed only after every
  one of its config files is confirmed at the root.
- **Each layer starts on its nearest leg.** On entry the route takes the closer
  of the two recorded edges (a leg already reached is consumed at once), walks
  the other edge, then the layer's way-up phase: its recorded rope, or the up
  jump point when no rope was recorded. The order survives a split-part index
  change; a layer with neither rope nor up point keeps repeating its own legs.
- **The up jump point is a jump, not a rope.** It owns an `up` phase that only
  walks to the point (`near_target=False`, no Up hold, no climb) and fires only
  in that phase or through the dwell rule - never from the left/right or rope
  legs. A completed jump accepts the next floor immediately and the old floor's
  route waits `JUMP_UP_LANDING_WAIT_SECONDS` for the layer change instead of
  running its legs on the new floor.
- **The dwell trigger is reusable and bounded.** A point the character stays
  inside fires after more than three captured frames, again while standing (the
  dwell counter restarts on fire and the 0.4 s refire cooldown still applies),
  up to `JUMP_POINT_DWELL_MAX_ATTEMPTS = 3` per leg; the entry trigger keeps its
  once-per-leg rule.
- **A stalled character is jumped off, not dropped.** The self-rescue presses
  Left and Right for two captured frames each; no X movement on either side is
  a rope stall, so it jumps toward the CLOSEST recorded target (left-most,
  right-most, or rope of the patrolled layers) and then re-arms patrol from the
  nearest recorded floor. A refused key cancels the probe instead of confirming
  a stall, and a confirmed stall is never answered with Alt+Down - the
  unresolved-floor recovery probes the walk before its first chord for the same
  reason.
- **The next floor is recognised.** The flicker guard accepts a floor whose
  arrival band contains the marker, a blank detection frame no longer resets the
  layer-resync counter, and a completed up jump arms the resync.
- **World-Y bands are narrowed to the floor gap.** A saved band may no longer
  contain another floor's anchor: each band is clamped around its own anchor to
  just under half the distance to the nearest other floor, so a stair-height
  difference stays two bands and a reading between them matches none.
- **A horizontal leg keeps its recorded edge.** An out-of-span up jump point no
  longer stretches the left/right leg, so the walk cannot jump away before the
  other leg runs.
- **The launcher shows no console.** `start_assistant.bat` and `启动助手.bat`
  start `wscript` detached, so the cmd window closes before the UAC prompt
  instead of hanging around the confirmation.

### Current release behavior (v1.2.278 – v1.2.280)

- **An unresolved floor changes layer instead of walking it.** When the marker
  matches no recorded band and is farther than the nearest-floor allowance from
  every recorded row for four settled frames, TodoHelper presses Alt+Down. After
  two chords that produce no downward progress it walks toward the nearer outer
  side (X > 0.5 → left, X < 0.5 → right) for 5 s to find a drop edge, then tries
  the opposite side; a descent during either walk resumes Alt+Down immediately.
  The recovery is bounded (3 edge cycles or 12 chords) and yields to every other
  vertical owner — a return, the planned descent to the first layer, an attached
  climb, a jump-point Up claim, the reconnect drop recovery, a pickup leg, or a
  pending reconnect route check (`UNRESOLVED FLOOR: layer change deferred while …`
  names the owner). It resets on Start Patrol and whenever the marker resolves.
- **The landing floor is recognised over every recorded floor.** The bounded
  nearest-floor answer now considers all recorded floors, not only the patrol
  range: with a single-floor range (`patrol_start_layer = patrol_end_layer`) the
  floor a descent is heading to was not even a candidate, so a marker standing
  0.0104 from layer1 was refused as `0.1248 away from layer2`. The per-frame
  resolver's fallback uses the same set.
- **The world-Y origin is only taken from the marker.** 自动重连 respawns the
  character in mid-air, so the scroll-compensated world Y is untrusted
  (`WORLD-Y: the scroll-compensated value is not trustworthy (…)`) until the
  marker itself confirms a standing floor. The post-reconnect route check
  re-anchors only on marker/bottom evidence, and a world-only answer may decide
  the route but never re-anchor itself.
- **A jump-point Up claim can no longer outlive its jump.** A claim that produces
  no settled landing, no rope handoff and no rising marker is released after 3 s
  (`JUMP POINT: released a N.Ns Up claim that never produced a landing`); every
  forced key release drops the claim together with the key, a new Start Patrol
  cannot inherit it, and the stale-session handoff after a fall accepts two
  downward frames when the settled reading is strictly inside the lower floor's
  band.
- **No patrol-start grace on rope jumps.** The three-second "do not jump onto the
  rope the character happens to start next to" hold is gone: standing inside the
  rope band means that jump is the wanted action, and the hold cost three seconds
  of every Start Patrol at a rope while attack stayed blocked. The stair-jump
  stall detector keeps its own start grace.
- **The reconnect drop recovery walks an edge after two stalled chords** (was
  three) and yields to the unresolved-floor recovery unless a `drop-to-route`
  return is actually running.
- **Five timed buffs, and a stated post-tap window.** A buff tap holds the key
  200 ms, then reserves a 1.0 s quiet window
  (`motion arbiter executed buff:<key> (lock 1.00s)`) during which no other motion
  and no attack can run; the timer restarts only after it. The cast check compares
  HP/MP 2.5 s after the tap, so a buff that moves neither bar always reports
  `no HP/MP change within 2.5s after the tap`.
- **The movement log states why it is idle.** A held frame prints its own reason
  (`action=wait (unresolved floor; waiting for the Alt+Down layer change)`), and a
  rope-zone target prints as `target=0.188596*` instead of `----`.

### Current release behavior (v1.2.252)

- **Customers can securely解绑 a counting-mode authorization from their own
  device.** The authorization line now has **解绑** after **备注**. It asks for
  confirmation, sends the locally stored original authorization code and the
  local fingerprint only through the certificate-pinned activation service,
  then shows a Chinese success or failure dialog. On success the client copies
  the original code, deletes its local signed entitlement, clears the in-memory
  auto-lie credential, and immediately locks all automation on that computer.
  The code remains usable for activation on the replacement device.
- **Unlimited-mode codes cannot be self-unbound.** The server returns
  `测谎未结算，请联系管理员结算后解绑。` even when the unsettled count is zero;
  settlement is an operator-controlled boundary. The server allows at most two
  successful customer unbinds per equipment per GMT+8 calendar day. A rejected
  request never copies the code or locks the current desktop.
- **Automatic-lie capacity selection is fast and distributed.**
  `auto_lie_backend.py` holds the live deployment in `endpoints_protected.py`
  (shipped compiled): WebSocket `117.50.223.113` ports **8001, 8003, 8007, 8009,
  8010, 8013 and the 8888 dispatcher**. Ports 8002, 8011 and 8012 answer the HTTP
  sync service only — a WebSocket upgrade there is always `404` — so they are kept
  in the HTTP list instead of costing a preflight slot, and 8888 is double-bound
  (about a third of its connections land on the HTTP service, so a refused probe is
  simply skipped). The startup preflight probes **every** usable port in one
  concurrent batch and accepts the instance with the highest `slots_left`, breaking
  ties by arrival order; it does not wait for slower siblings. The winning probe is
  only a capacity observation, not a reservation, so the live pass always creates a
  fresh authenticated connection and may fail over through the rest of the same
  shuffled order if its handshake fails. The old `fingerprint % 3` assignment is
  gone, so a device is not pinned to one worker or host.
- **All automatic-lie logging lives in `auto_lie.log`.** The credential lines, the
  durable event-accounting lines, and the connection trace of the accounting
  request used to be written to the licensing connection log
  (`server_client.log`); `server_client.log` now carries licensing only, and the
  lie-events request's connect/pin/completed lines follow the feature into
  `auto_lie.log` (`pinned_tls.post_json(..., logger=…)`).
- **The credential can never appear in a log file.** A `CredentialRedactionFilter`
  is attached to every file handler (assistant trace, licensing connection,
  auto-lie, and the in-app running log). It rewrites the live credential *and* the
  vendor's masked preview of it (`mask_key`, which shows the key's first six and
  last four characters) to `(credential hidden)`, in the formatted message and in
  any argument.
- **The credential is fetched by the heartbeat and then kept.** It is not dropped
  before a heartbeat request, so a licensed device with passes left always holds
  its credential for the whole round trip. It is cleared on a failed heartbeat
  (transport, TLS, or device-not-ready), on a verdict that the license is expired
  or revoked, and when the server withholds it (an empty `auto_lie.secret_key`,
  which is what a device with no passes left receives). A **successful** heartbeat
  never clears it, and a reply that does not mention `auto_lie` at all leaves the
  held credential alone — silence is not a verdict. Whenever a heartbeat clears
  it, **自动过测谎** is unselected and greyed until a later heartbeat reports
  otherwise.
- **No lie window asks for a heartbeat.** The heartbeat is sent at application
  startup, on its own schedule (three hours after an accepted one, and at the
  GMT+8 midnight roll-over), after a failure, and when the operator presses the
  caption **↻** refresh (which does a heartbeat as well as refreshing the
  remaining-time line). A window that arrives before the credential does is
  reported nowhere and simply answered by hand — no per-window request, no log
  hint, no extra licensing round trips.
- **The 测试API button is hidden again.** The video drill itself is untouched in
  `api_lie_video.py`; uncommenting three statements in `ui_worker.py` puts the
  button back.
- **站桩攻击 correction tuning.** The arbiter step lock is **0.60 s** and is shared
  with 被撞反击, so it — not the 0.30 s re-request interval — is the effective
  spacing between repeated corrections; the near correction hold is **0.11 s**; the
  final approach band is **±0.030 X**. The pre-emptive wait for an in-flight attack
  before the first return key after a knockback is **gone**: a swallowed key is
  caught by the three-capture progress watch instead, so the character starts
  walking back immediately.

### Current release behavior (v1.2.293 - v1.2.302)

- **The runtime log is one patrol run.** `work\assistant.log` is rewritten at
  every Start Patrol (`start_patrol_log_document`): version, the current
  recording, then that run's lines. The reset travels through the log writer's
  queue as a section marker, so the cut is order-exact, and the 2 MB rotation is
  gone - a long run is never chopped and no history accumulates across runs. The
  运行日志 button copies that one file.
- **Potions survive an unreadable HUD.** A failed status read no longer stops
  eating: the last readable ratio is latched and the cooldown-limited potion
  attempt keeps running while the bars cannot be measured (the 23:13 field log
  had 32 s with no potion at MP 4-27%).
- **The 站桩 return walk can climb.** The automatic blocked-walk Alt hop now also
  runs in the return walk (it only ran in the `.left-most`/`.right-most`
  phases), and the no-progress re-arm never releases the walk direction while a
  jump point holds Up or the stair-jump worker is active - the 23:32 loop of
  "jump point -> land on the same row -> no X progress -> jump point".
- **A landing row belongs to its floor.** `LAYER_LANDED_Y_GRACE` is 0.030 (3.4
  marker rows) and the landing cap honours it, so a character standing a stair
  or two below a recorded band still identifies that floor instead of the world
  signal being demoted to the floor below (the 00:12 log stood still 11 s at the
  y=0.750 landing row).
- **低 / 高 / 支 support points are part of the layer band.** `support_points` now
  feed the envelope in both `patrol_control` and `movement_worker`, and
  `record_support_point` recalculates and saves the band immediately; deleting a
  supporter shrinks it again. Jump points and skill points still never move a
  band.
- **An update cannot close the app for a package it cannot install.** The
  archive's package root must carry the entry point of THIS installation
  (`HoneyChat.exe` for the standalone, `assistant.py` for the source layout);
  the mismatch is refused while the window is open, naming the ZIP that is
  required. `extract_package_helper` then runs the helper from the downloaded
  package, so a helper fix applies to the update that introduces it.
- **A failed install still brings the app back.** `todohelper_update.ps1` logs
  `INSTALL FAILED`, restarts anyway (executable first - no UAC - then the
  launcher, then a batch file), waits up to two minutes for the exit, confirms
  the new PID, and never copies `user_config.json`, `auth.json` or
  `cim_identity.dat` over the live files (the package ships its own
  `助手配置\user_config.json` template).
- **钉钉消息 (DingTalk) alerts.** 附加功能 gains a **消息** selection in the 提醒
  row followed by the **钉钉消息** button (→ 钉钉已设置 once a webhook is stored)
  and a **设备名** button (→ 名称已设置). The webhook may be a group robot
  (`oapi.dingtalk.com/robot/send?access_token=…`) or a 连接器 flow
  (`connector.dingtalk.com/webhook/…`); every message contains the keyword
  `HoneyChat`, is sent off the UI thread, coalesces the same event for 10 s,
  and pushes 掉线 / 测谎 / 循环 when 消息 is selected. Docs live in the tooltips;
  the panel hint line carries only one short state such as `钉钉消息: 已开启`.
- **定时下机 (timed log-off).** A selection next to 清理内存 with three
  `NumericValueRangeControl` clock fields (maximum 12:00:00) that count down by
  themselves, like 循环's 剩余. When the time is reached it runs the log-off half
  of 清理内存 (`trigger_logoff`: 下线消息 then Esc/Up/Enter/Enter) and stops - no
  launcher, no login, no reconnect - and 自动重连 is ticked off first so it cannot
  race the log-off.

## Configuration

Two configuration files keep personal settings separate from shipped defaults:

| File | Purpose |
| --- | --- |
| `user_config.json` | Your keys, layers, patrol route, alerts, quick messages, and personal settings. |
| `system_config.json` | Application defaults and internal behavior settings. |

Use **导入配置** and **导出配置** in the running-log panel to move your personal configuration between installations. Import validates the selected JSON, stops patrol, replaces `user_config.json` atomically, and refreshes the current assistant without restarting it. Export writes `桌面\\助手配置\\新配置.json`. Import and export actions are recorded in the log. If **重置录制** cannot replace an inaccessible configuration carried over from an older release, the UI shows `配置版本与当前助手版本不匹配，请重新录制以后导出新配置。` rather than exposing a raw Windows access-denied error.

## Licensing and activation service

The desktop package verifies signed licenses locally using only an Ed25519
public key. The separate `maple-assistant-server` repository owns activation
records, device bindings, expiry calculation, and every server private key.
It must never be copied into a desktop release.

Server-issued activation codes are exactly 256 characters long (`MAL-` plus
252 cryptographically random hexadecimal characters). The server retains only
their SHA-256 hashes, binds one code to one device on first activation, and
starts a time-limited expiry then. An individual code can bind to only one
device, and a device holds exactly **one current code**: activating a new code
detaches the earlier binding, while that earlier code keeps its expiry and its
own remaining auto-lie balance, so it can be rebound later without a new grant.
The remaining balance therefore belongs to the code and travels with it; the
device row is only the aggregate the desktop is shown. Ten failed activations
for one fingerprint within 24 hours ban that fingerprint.

That fingerprint ban is the only ban the client endpoints apply. The source-IP
ban is a separate and independent policy owned by the operator website
(`/forbestop/` and `/console/api/`); `/api/v1/activate`, `/api/v1/validate`, and
`/api/v1/lie-events` never count, clear, or enforce an IP ban. A customer's
failed attempts therefore cannot ban the public address that other customers
share, and an address banned on the website never blocks activation or a
heartbeat. Neither ban can be cleared by the other, and the website policy is
inert until its reverse-proxy address header is configured on the server side.

**"Same device" is decided by signals, not by one opaque hash.** The device
composite is a SHA-256 over the readable subset of three signals —
`windows` (registry `MachineGuid`), `firmware` (SMBIOS UUID) and `board`
(baseboard serial) — and it legitimately changes for the same hardware: a system
restore or disk-image rollback reverts `MachineGuid`, and a PC still bringing WMI
online reports only two of the three. The server therefore stores the one-way
digest of each signal beside the composite (`ActivationCode.binding_components`,
`binding_minimum_matches = 2`) and accepts a request when **at least two
digests still agree**; the binding then re-anchors to the composite the request
actually reported. The device row — equipment id, counters, memo, ban — is moved
to the new composite in the same transaction, so one physical PC keeps one
equipment id. Consequences worth knowing:

- A restored PC keeps working; it no longer answers `该授权码已绑定到另一台设备` and no
  longer needs an operator unbind.
- A code bound to a genuinely different machine is still refused, and a wrong
  code still bans after ten attempts. A refusal caused only by the device check
  never spends that failure budget, which is what used to ban a customer's own
  restored PC within 24 hours.
- Issued documents carry a `machine_binding` block (`components`,
  `minimum_matches`) so the desktop can verify "still my device" offline; the
  client's local check uses it when present and the composite equality rule when
  it is absent.
- Rows bound before this rule have no digests and keep exact-composite matching
  until their device reports signals again (first successful heartbeat).

The activation address is built into the desktop client:
`https://211.149.169.194:8443`. Customers enter only their activation code;
they never enter or choose a server address. Before the activation request body
is sent, the client verifies the public certificate pin in
`activation_server_pin.json`. There is no HTTP fallback.

The server uses `LICENSE_SIGNING_PRIVATE_KEY` only to sign successful license
responses. It is a Base64url-encoded 32-byte Ed25519 private key stored only
in the server environment. The matching public key is packaged in
`license_public_key.json` with each desktop release. Changing the server
private key therefore requires a matching client public-key release; a private
key can never be reconstructed from its public key.

`server_client.log` records safe activation diagnostics: connection start,
certificate-pin outcome, HTTP result, and local acceptance/refusal category.
It never records an activation code, hardware fingerprint, token, or secret.
Automatic lie handling is deliberately *not* in this file: its credential,
accounting and connection lines go to `auto_lie.log` (see *Current release
behavior (v1.2.160 – v1.2.163)*). The linked-node icon in **运行日志** copies
`server_client.log` to the clipboard.

Immediately after a Windows restart, firmware or motherboard CIM/WMI signals
can temporarily be unavailable. This is reported as **设备未就绪，稍后重试** and
is distinct from **激活验证失败**, which means the certificate-pinned request to
the activation service could not be completed. Technical categories remain in
`server_client.log`; neither the raw fingerprint nor a secret is logged.

The most recently submitted code and its validation result are stored in the
`license` section of `user_config.json`. The signed `auth.json` document is
the actual local entitlement, kept in the selected install root's `助手配置`
(`HONEYCHAT_CONFIG_DIR` when the launcher sets it). Installed copies the
operator upgrades with the separate installer never retype the code: the
installer reads it from that profile (see *Current release behavior
(v1.2.290 – v1.2.291)*). A verified rejected replacement code immediately
locks automation and removes that signed document, so the rejected state also
persists after restart. A connection, TLS, or server-configuration failure is
reported separately and does not erase a previously saved entitlement.

After a successful online activation or heartbeat, the server may include the
auto-lie credential in that already pinned, authenticated response. The client
keeps it only in process memory, refreshes it on the three-hour heartbeat, and
destroys it when the application exits. It is never written to
`user_config.json`, `license.json`, a release ZIP, or a client log — a redaction
filter enforces the last of those even against a masked preview. The credential
remains separate from both signed-license validation and the vendor WebSocket
adapter.

The credential is delivered by the reply and then held; it is *not* discarded
before a request is sent. It is cleared by a failed heartbeat, by a verdict that
the license expired or was revoked, and by the server withholding it (an empty
`auto_lie.secret_key`, which is what a device with no passes left receives). A
successful heartbeat never clears it, and a reply that does not mention
`auto_lie` leaves it alone. **自动过测谎** is unselected and greyed whenever a
heartbeat clears it. Heartbeats themselves are sent only at application startup,
on their own three-hour/midnight schedule, after a failure, and from the caption
**↻** — never because a lie window appeared.

Each successful heartbeat also returns the server-issued eight-character
**设备码**. The authorization line always displays that code (and left-clicking
it copies it). The client preserves the online device state across ordinary
local signature checks, so a routine UI permission check cannot erase it.
When the automatic API WebSocket handshake is ready, the client first stores a
UUID in its durable local outbox, then asynchronously reports `STARTED` after a
random 0–30 second spread. It reports terminal success after marker recovery,
or `failed_marker_missing` only when the character is verified in the black
room. Both terminal reports use their own 0–30 second spread and never block
the live capture or cursor workflow. A normal application close queues success
for any still-pending event and gives the sender at most 500 ms; an unsent row
remains in the outbox for the next start. During a pending event, the server
returns all three counters: `total` has increased while `success` and `failed`
retain their previous values.

The response's additive `autolie_fingerprint_usage` object updates the same
authorization line at once with total, success, failure, and remaining usage.
A numeric remaining balance is authoritative: it replaces the previous value even
when an earlier answer left the unlimited marker behind, and the marker itself is
believed only when the response carries a null count *and* its unlimited flag. A
just-activated limited grant therefore shows its number immediately rather than
无限, and the usage line prints the count before the marker.
The server treats an unfinalized row as success only after a two-minute
server-time grace period at that device's next heartbeat, or after ten minutes
through the stale-row cleanup. Both rules use server receipt time, so a fresh
delayed report cannot be inferred complete early.

The operator console shows an activation code's **设备绑定** as this public
equipment ID rather than a fingerprint fragment. A device memo is a shared,
bounded label: the desktop stores it in `user_config.json`, accepts only
Chinese/English letters, digits, spaces, `_`, and `-` (at most 24 characters),
and asynchronously syncs the same value to the bound device through the
pinned activation service. It is not included in a signed license document.

The same row also contains **解绑**. This is a customer self-service endpoint,
not an operator-console action: `POST /api/v1/device-unbind` authenticates with
the original authorization code plus the device fingerprint, never logs the
plaintext code, and detaches only that currently bound code. It is available
only when `auto_lie_unlimited_mode` is false. The per-device local-day counter
limits successful calls to two; its day boundary uses the activation server's
`Asia/Shanghai` timezone. A success deliberately deletes only the desktop's
local signed document: `user_config.json` retains the code so it can be copied
and used to activate the new device.

An activation code has either **counting** or **unsettled** auto-lie mode.
Counting mode consumes its remaining balance. Unsettled mode leaves the balance
unlimited and increments the code's unsettled counter for each auto-lie start.
The device console exposes mode switch and settlement actions: settlement resets
the unsettled counter and its current usage-window totals, while switching from
counting to unsettled begins a new zeroed window. The desktop keeps the daily
and yesterday counters visible and renders the primary value as either
`测谎 (剩余, N)` or `测谎 (未清算, N)`.

On the console's **授权码** page, the `授权码 / 设备码` search accepts either an
eight-character equipment ID or the original 256-character activation code.
For an activation-code lookup, the browser sends the value in an authenticated
POST body; the server normalizes and hashes it using the activation algorithm,
then finds the matching stored digest and displays its authorization ID. The
plaintext is neither stored, returned, audited, nor put into the request URL.

### Server deployment, updates, and client compatibility

The server lives in the separate `maple-assistant-server` repository. A remote
server agent should work there only; it must not copy desktop code, release
ZIPs, `license.json`, activation inventories, or any private key into that
repository. Its authoritative update guide is that repository's `README.md`.

For a normal server update, commit and push the server repository, then on the
server pull the exact commit, load its `.env`, install changed requirements,
run Django migrations, and restart Gunicorn only after migrations succeed.
Keep the previous deployed commit available for rollback. Check the pinned
`/api/v1/validate` endpoint and `/forbestop/` after every restart; never test a
production update by changing a customer's client endpoint.

The v1.2.252 self-unbind endpoint requires migration
`licensing.0015_fingerprint_self_unbind_limit` before the new desktop client is
used. It adds only the per-fingerprint `self_unbind_day` and
`self_unbind_count` rate-limit fields; it does not alter activation codes,
existing bindings, entitlement periods, or auto-lie balances.

The v1.2.292 更新链接 feature requires migration
`licensing.0018_release_update` (one new table: version, release notes, download
link, current flag) and the rebuilt operator console assets. It adds the
`/api/v1/update/info` endpoint, an optional `release` object on `/api/v1/validate`
and `/api/v1/installer/session`, and makes a missing server-side release manifest
non-fatal for the installer. Nothing existing is altered, and a server that has no
release row simply answers `release: null`, which every client treats as "no
update". The runbook is `activation_service/DEPLOY_UPDATE_LINK.md`.

**Existing clients remain compatible only when the server preserves all of
these contracts:** the same HTTPS address and TLS key/pin, the same
`LICENSE_SIGNING_PRIVATE_KEY`, the existing PostgreSQL data, and the existing
versioned `/api/v1/activate` and `/api/v1/validate` response fields. New
response fields must be additive and optional. In particular, an older client
ignores the optional `auto_lie` response object; it must never be made a
requirement for license validation.

If a new server deployment fails, roll back the server code while retaining the
database, TLS key, and signing key. The desktop application validates online
immediately at launch, so a newly started client becomes grey and locked while
the service is unavailable. A client already running from a successful
validation remains active only until its next three-hour heartbeat; a failed
heartbeat locks automation. Therefore restore the compatible server promptly
rather than asking customers to replace their client files. Do not roll back
the database schema by hand; prefer an additive migration followed by a code
rollback that still understands the newer schema.

### Server-agent instruction: auto-lie lifecycle deployment

The server agent must deploy the client lifecycle support together: pull the
server commit, load the existing `.env`, run `python manage.py migrate`, then
restart Gunicorn. This applies migrations `0007_lie_event_lifecycle`,
`0009_lie_event_pending_index`, `0010_activationcode_auto_lie_quota`,
`0011_code_owned_autolie_quota`, and `0012_one_current_code_per_equipment`.
The last two move remaining auto-lie quota ownership to the currently bound
activation code and enforce one current activation code per equipment. Do not
replace the database, TLS key, signing key, or auto-lie secret.

Before restarting, the server agent must back up PostgreSQL and verify the
migration plan against production:

```bash
cd /path/to/maple-assistant-server
. .venv/bin/activate
set -a; . ./.env; set +a
python manage.py showmigrations licensing
python manage.py migrate --plan
python manage.py migrate
sudo systemctl restart maple-assistant-server
```

Then confirm `/api/v1/validate` and `/forbestop/` through the existing pinned
HTTPS endpoint. If a rollback is needed, roll back only the application commit
while retaining the migrated database and all existing keys; these migrations
are additive and the previous compatible server must understand the result.

Install one server-side periodic command, not one job per device. Run it every
five minutes with the ten-minute cutoff:

```bash
cd /path/to/maple-assistant-server
. .venv/bin/activate
set -a; . ./.env; set +a
python manage.py settle_stale_lie_events --minutes 10
```

The scheduler selects only indexed rows still marked `pending` whose
server-side `recorded_at` is at least ten minutes old. It settles each row and
device independently; it cannot create, scan, or settle events the client has
not yet reported.

## Interface layout

The interface calculates each main column from its widest supported content when it is created, then keeps that column width fixed for the rest of the session. Switching attack modes only enables or disables the controls already reserved in the layout; it does not repack rows or resize either column. The window height remains adjustable and is allowed to grow or shrink as content such as quick-message rows changes.

Every hint shown to the operator is Chinese, including the refusal reasons printed under **图层校准与巡逻** — a failed recording names the cause in Chinese (for example 最上层无法录制绳索点, 该楼层尚未录制, 未找到游戏窗口, 巡逻启动时未检测到黄色角色标记) instead of mixing an English reason into a Chinese prefix. Messages that only reach the log or a developer remain English on purpose, so a traceback can be searched for by its original wording.

## Auto reconnect assets and Chinese install paths

Auto reconnect is asset driven: the page signatures (`page_login_connect_target.jpg`,
`page_world_grid1/2_target.jpg`, `page_channel_grid1/2_target.jpg`) fix which window is on
screen, `login_page_target.jpg` is the login page's colour reference, and
`channel_number_templates_<size>.npz` recognises channel digits. All of them live in
`recording-assets\`, which both packages ship (normal package: `HoneyChat\recording-assets\`;
standalone: `recording-assets\` beside `HoneyChat.exe`).

A Chinese install folder (`D:\蛇夫G\助手\…`) used to break this, because OpenCV's own file
calls cannot open a non-ASCII path — every signature reported "missing" and the reconnect
then ran blind on preset coordinates. The rule every asset path follows now:

| Asset kind | Read/written through | Why it works under a Chinese folder |
| --- | --- | --- |
| images (`*.jpg`, `*.png`) | `image_io.read_image` / `save_reference` (`np.fromfile` + `cv2.imdecode`, `cv2.imencode` + `write_bytes`) | Python's Unicode-aware I/O does the file work; cv2 only sees bytes |
| channel templates (`*.npz`) | `np.load` | also Python-level I/O |
| video (测试api / 循环 MP4) | `image_io.VideoCapture` / `VideoWriter` | a non-ASCII source is copied to a temporary ASCII path, and the MP4 is moved back on release |
| the asset folder itself | `application_root()` plus the parent walk in `_login_reference_paths()` | finds `recording-assets\` for a source tree, a Nuitka build and a nested extraction |

Measured with `work/reconnect_chinese_assets_check.py` (46/46) inside four field-style
folders (`蛇夫G`, `助手`, `测试 中文路径`, `D盘 副本`): every loader returns its data, a
screenshot writes to `中文截图 名称.jpg` and reads back, an `中文 录像.mp4` round-trips, and a
simulated frozen run resolves `ROOT`/`ASSETS_DIR` inside `蛇夫G EXE 版`. A control in the same
check shows plain `cv2.imread` returning `None` on those paths, so the reader is what saves
it — never add a direct `cv2.imread`/`cv2.VideoCapture` call for a path that can contain
non-ASCII characters.

Two template assets are optional and a missing one is tolerated: `login_connect_target.jpg`
(the exact-art route for the 连接 button) is **not** shipped, so that route stays inactive and
reconnect uses the preset coordinates; `offline_prompt_square.png` ships with the release
even though the source tree keeps it outside `recording-assets\`.

## Recording a map

Record each map before enabling a route:

1. Record the **left endpoint** of the lowest layer.
2. Record its rope point when the layer has a rope.
3. Record the **right endpoint**.
4. Optionally record directional jump points with `Ctrl+D` (left) or `Ctrl+F` (right).
5. When a map has disconnected patrol areas, record each vertical **split point** with `Ctrl+S`.
   The UI draws it as a wave line through every layer; splits divide the map into left-to-right
   patrol parts.
6. Add the layer above it and repeat.
7. Select the patrol start and end layers.

Layers are stored from bottom to top. A patrol route can cover any contiguous range; a map does not need exactly three layers.

Each layer's row has an axis band beside its name. **Right-click the axis** to open its point menu (添加最左 / 添加绳索 / 添加最右 / 添加左跳 / 添加右跳 / 添加花点); the menu is only available while patrol is stopped, because recording is locked while it runs. Left-clicking does not open the point menu; it only follows normal layer/marker selection behavior.

### Split patrol and skill points

Split points are global vertical boundaries, not extra layers. They divide every recorded layer
into left-to-right parts. A part may omit a layer entirely: that layer is simply skipped in that
part when it has no recorded support point. For each available layer, the assistant chooses the
nearer endpoint as the first endpoint on entry; later passes keep that chosen left/right sequence.
The **巡逻 N 次** menu on the layer row controls how many endpoint traversals finish before the
next available layer or part begins (default: 1).

`Ctrl+E` records a skill point. After pressing it, press one permitted attack key to bind the
skill; passing the point releases that key. `Ctrl+G` records a flower point on the selected rope
layer. The point menu displays separate `花1`, `花2`, … labels even when their X values are the
same, because their distinct Y positions are meaningful.

The minimap detector first finds the actual map border and calculates marker coordinates relative to that border. A broad search rectangle may help locate a map, but it is never saved as map geometry. This matters when the minimap size changes between maps or when the UI temporarily covers part of the game window.

Inside that border the detector also measures the **map canvas** — the map panel's own inner rectangle, below the minimap header and above its footer. It is measured from the captured pixels: the canvas is the border rectangle nested directly inside the window's border, inset on every side, and it is never a fixed height, a fixed bottom offset, or a proportion of the window, because the game does not rescale this HUD uniformly between client widths. A frame whose inner border cannot be read (map artwork covering it) reuses the canvas measured earlier in the same session; when nothing has been measured yet for that client size, no canvas is claimed at all. See *The map canvas and the detection overlay*.

At patrol start, the assistant focuses the game, uses the recorded minimap geometry, identifies the current layer, and either starts that layer’s route or begins the recorded return path. The selected layer is visible in the UI, and optional minimap overlays can show the recorded layer bands for inspection.

### The map canvas and the detection overlay

The startup detection overlay flashes three regions, and only the first is the minimap window itself:

| Colour | Region | Source |
| --- | --- | --- |
| Green | the minimap window | the measured outer border |
| Yellow | the map canvas: the marker and patrol analysis region | the measured inner border |
| Blue | the HP/MP status capture area | fixed HUD geometry |

The yellow rectangle is the canvas the assistant actually reads the character marker from, so it must not wander into the minimap header or footer. It is resolved in this order:

1. the separate inner-border detector's own measurement (including its held previous result);
2. an inner contour the outer minimap pass already found;
3. the pixel measurement described below;
4. the canvas measured earlier in the same session — a few pixels of frame-to-frame jitter keep the remembered box, so the coordinate frame does not shift while the character stands still;
5. otherwise **no yellow rectangle is drawn at all**, and the log says so. Enlarging it back to the whole minimap window is never an option: a rectangle that claims the window (or the broad search region) as the map canvas is worse than no rectangle.

The pixel measurement (`minimap_detector._measure_inner_canvas`) takes the detected window from the same frame, finds its border contour tree, and accepts the largest rectangle nested directly inside that border which is inset on every side, at least half the window's width, at least 15% of its height and at least 20% of its area. Rectangles nested deeper are map artwork or a panel drawn inside the canvas, and adopting one would cut the character marker out of the analysis region. A faint border and a border broken by artwork are covered by two further passes over the same crop; the plain pass is preferred because closing an edge map can merge the canvas with the artwork.

The log states which branch produced the rectangle, once per distinct outcome: `INNER CANVAS: measured (6, 90, 188, 238)`, `INNER CANVAS: reused (6, 90, 188, 238) (this frame's inner border is not readable)`, or `INNER CANVAS: not measurable and none remembered; the analysis region stays the detected minimap window and no yellow marker region is drawn`.

Everything above is display and analysis geometry. The overlay rectangles are converted from capture pixels to screen pixels only for painting (`screen_blinker._capture_pixel_to_screen`), and the logical window rectangle used by game input and the auto-lie cursor workflow is unchanged.

### Directional jump points

A jump point is a locked X/Y record on one layer. `Ctrl+D` records a **left jump** and `Ctrl+F` records a **right jump**; points are sorted by X and can be removed but not edited. During ordinary patrol, a point fires only while travelling in its recorded direction. During an active rope climb, either directional point can fire when the live marker matches it.

Matching keeps the horizontal window tight (±0.010 minimap units) and allows a wider vertical window (±0.020) so a rope approach can still meet the point. The resulting motion holds the recorded horizontal direction, presses jump, and holds Up until three later marker samples show that Y has settled on a horizontal platform.

A point fires **once per leg**, not once per entry (v1.2.20). A leg is one directional traversal of one route floor, identified by the Start Patrol pass, the route floor, and the route phase; walking the same leg again is the same leg. Leaving the X/Y window no longer re-arms the point, because that window is deliberately loose — a landing, a walk back over the same spot, or a climb past the same row re-enters it at once, which is how a 右跳 that had already mounted the rope at layer2 fired the same 右跳 again on another run and threw the character off the rope it had just grabbed. A climb may use a point at most once per pass, and a 0.4 s refire cooldown absorbs a marker flickering across the zone edge. A new leg, or a new Start Patrol, arms every point again.

The running log states all of it: `JUMP POINT pass 5 started (…): recorded points re-armed (start patrol)`, `JUMP POINT fired: layer1[0] is now used for leg pass=5 floor=0 phase=right`, and `JUMP POINT suppressed: layer2[0] right jump - already fired on this leg` (or `… already used in this pass (climb)`) when the guard is what stopped a second jump.

At patrol start, all recorded points are displayed together for five seconds: blue bars for endpoints, a yellow up arrow for a rope, and thin green directional arrows for jump points. These overlays are diagnostic only and never participate in movement decisions.

When a jump point holds Up into a rope climb, the climb's own Up hold and gate are left alone (v1.2.21): the jump-point session releases only its own key claim, so a settled landing Y cannot un-gate attacks or 小碎步 while the character is still attached to the rope.

The Up claim a point takes is itself bounded (v1.2.280). Its normal exits are a settled landing on a higher floor, a rope handoff, or a climb state that still owns Up; a point that fires and **fails** — the character comes back down on its departure floor — reaches none of them, so a claim that produces no landing, no handoff and no rising marker is released after `JUMP_POINT_SESSION_MAX_SECONDS` (3 s) with `JUMP POINT: released a N.Ns Up claim that never produced a landing`. Every forced key release drops the claim together with the key, because `_release_stuck_keys()` — the path used by a Start Patrol, a confirmed fall, and the global `INPUT RESET` — forgets the claim in the same breath as it releases Up; a new movement pass cannot inherit the previous pass's claim either. Without those rules a dead claim outlived its jump and replaced every later climb with `action=wait (recorded directional jump point owns Up; waiting for landing)`.

After a fall, a stale session is handed over as soon as two downward marker frames *and* a settled reading strictly inside the lower floor's band prove a landing (`_track_fall`); ordinary fall recovery keeps its own three-frame requirement, so a normal jump arc never loses its Up claim.

### Layer bands and one-supporter layers

A layer may legitimately record a single supporter — a rope point only, or a left-most or right-most endpoint only. Such a layer keeps the one-sided band `[y, y + small_gap]`, and `small_gap` is now `max(y_tolerance / 3, 1 / analysis_height)`: one marker row (`0.007143` on the 114×140 minimap), never less (v1.2.20). The old fixed `0.002` is 0.28 px, smaller than the marker's own one-pixel quantisation, so it could only match a reading that landed on the recorded row exactly — a character walking that very floor read `matches no band`. Jump points never widen or shift a band; they are not patrol supporters.

The same rule lives in both `movement_worker.py` and `patrol_control.py`, and the startup line says which shape produced each band: `LAYER BAND: layer1 y=(0.753571, 0.760714) width=0.007143 (single supporter: [y, y + small_gap])`.

A one-row band is a reference row, not the whole floor: on a floor whose canvas Y changes along its length (a bench or stepped platform), readings away from the recorded row still match no band, and the floor is identified through the scroll-compensated world-Y band instead. A layer with one supporter has one route phase, so it can only repeat that single point; a floor that must be patrolled end to end needs its endpoints recorded.

**Low / high support points widen the band (v1.2.302).** A recorded support point
is the operator's statement "this row is still this floor" - a ditch, a bench, or
the stair row a jump lands on. It now belongs to the layer's envelope: the saved
`layer_band` spans `min - LAYER_BAND_EDGE_REACH .. max + LAYER_BAND_EDGE_REACH`
over the three route endpoints **and** every `support_points` entry, and
`record_support_point` recalculates and saves the band in the same action. On the
axis editor the point is labelled 低 (below the envelope), 高 (above it) or 支
(inside it); 低/高 extend the band, 支 leaves the edges alone but still counts as
a supporter. Jump points and skill points remain actions and never move a band.
Deleting a supporter recalculates the band again, so the envelope always matches
what is recorded.

## Patrol, movement, and combat

### Patrol safety

- Movement is sent only while the selected game window is safely foregrounded.
- Left, right, up, and down are serialized. Direction switches release the old direction before arming the new one.
- Patrol, rope return, recovery, small-step, buffs, and special motions use coordinated input ownership so a stale key cannot keep the character moving.
- Every vertical claim is released together with the physical key. A climb or jump-point claim that outlived its key press is what replaced later climbs with `action=wait`: a forced key release now drops the claim (`_forget_up_claims`), a new movement pass cannot inherit one, and a jump-point claim that never produced a landing is bounded to 3 s.
- A queued buff is not discarded merely because a short stationary return temporarily owns the movement stage. It remains queued until that return settles; only an actual Stop Patrol clears queued buff motions.
- If patrol has no recorded route, the assistant remains in a safe stand-still state and combat functions can still operate.

At a patrol endpoint, TodoHelper performs a movement-owned turnover. As soon as
the marker reaches the left-most or right-most arrival band, it releases the
old direction, reserves a 100 ms neutral input interval, then sends the one
opposite direction selected by the next route phase. Attack input is blocked
through that neutral interval and a 60 ms post-send guard. The reverse key is
sent immediately after the neutral interval even if a prior attack is still
animating, so a turnover never waits through an attack cadence. If that first
key-down is swallowed, the first capture after the prior attack ends becomes
the X baseline; on the following 5-FPS capture, no reverse movement of at
least 0.003 X causes exactly one fresh reverse-key re-arm (20 ms key-up gap).
The hold manager preserves that reverse hold until this verdict, and no second
attack may enter the handoff. This keeps endpoint turns responsive while
preventing attack, jump, or stale walk input from swallowing the reverse.

**Leaving an endpoint for the rope is the same handoff (v1.3.51).** The last
patrol leg can end with the next phase being the rope rather than the opposite
direction. That case used to fall through to the general direction switch, which
waited out the whole attack animation (`max(1.0, attack_grace + 0.1)` = 1.3 s)
before the new key, while the old key was still held and carried the character
0.11 past the recorded endpoint. `_begin_endpoint_turn()` now releases the walk
immediately whenever the next phase has no horizontal direction of its own, and
`_attack_handoff_wait_seconds()` shortens the remaining wait to the *remaining*
part of the current attack grace (0.05–1.25 s instead of always 1.3 s), so the
next frame simply walks to the rope. Logged as `endpoint handoff: released …
at recorded edge; the rope phase picks its own direction`.

### Returning to the route from a lower floor

A return climb heads for the recorded floor directly above the floor it is climbing from, capped at the bottom of the patrol range — not for the next route layer, which sits one floor too high while the character is below the range (v1.2.21). The arrival test uses that floor's band widened by one marker row on both sides.

While the character is already attached to a rope, TodoHelper also watches the
raw minimap position. If both X and Y remain unchanged for four fresh captures
away from a confirmed platform arrival, it treats the climb as stuck (for
example, an Up hold released during a focus interruption) and restarts it with
an `Alt+Left` climb jump. The rule does not run during next-layer arrival
confirmation, where an unchanged marker is expected while stepping off the
rope.

A recorded floor **outside** the patrol range that the climb has climbed up to is a real arrival, not a stall: the return rebases on it (`RETURN TO ROUTE: still on layer2 outside range; climbing back`) and continues from that floor's own rope. This is what ends the loop where the character stood on layer2 at the platform top, world Y stopped advancing, and the climb detector released Up and re-jumped forever.

A frame in which no recorded floor matches while a climb owns Up is the character's own jump arc just above the platform row, not evidence against the arrival: up to three consecutive such frames are tolerated and the arrival confirmation survives them (`CLIMB_ARRIVAL_BLANK_FRAMES_TOLERATED`). Four or more still restart the climb.

A floor without a recorded rope no longer inherits the legacy profile-wide `rope.x`. The climb target is that floor's own recorded rope, or — when there is none — its recorded jump point nearest that legacy X, which is the operator's own way onto the rope: `ROPE TARGET: layer2 has no recorded rope; using its recorded jump point x=0.469298 as the rope approach`. The legacy `rope.x` walked the character to a rope that floor never recorded (on layer2 it went off the platform and dropped to layer1). When a floor has neither a rope nor a jump point, the return stands still and logs it instead of walking to the legacy X.

A recorded rope is exact: its saved normalised X/Y is used as the climb target without canvas, diamond-size, preset, or smoothing projection. This prevents an unstable live minimap measurement from moving a correctly recorded rope sideways into an unreachable air-rope target. Record the rope directly under the real rope; the assistant uses that same position.

A return is still a return: the patrol range selected in the layer panel decides which floors may be patrolled, and an out-of-range floor can only ever be used as the way home. A floor used as a waypoint needs its rope — or at least the jump point that mounts it — recorded.

### Dropping back into the route from a higher floor

A return drop (a reconnect or a fall that left the character above the patrol range) ends only when the landing floor is recognised, and it is recognised from the marker:

- The marker's own recorded band is direct evidence and is accepted immediately, exactly as before.
- A landing away from the recorded row matches no band at all — the operator's own map: layer1's points were saved at 0.676829 while the character stands at 0.713415 further down the same platform. The same marker-only answers ordinary patrol already uses resolve it: first the bottom recorded floor when the marker reads at or below its band (nothing is recorded lower, so the descent cannot continue; `_finish_return` then either patrols that floor or climbs back when the patrol range starts above it), then the bounded nearest recorded floor over **every recorded floor** — not only the patrol range, because a single-floor range would otherwise leave the floor the descent is aimed at out of the question (v1.2.280).
- Both relaxed answers need real drop evidence first: at least one Alt+Down chord actually sent, and the marker moved down by at least `RECONNECT_DROP_Y_PROGRESS` (0.015, one and a half marker rows) from where the descent began. They also need the reading to be **settled**: a character falling *through* the floor sweeps the marker down the minimap (the 14:38 log ran 0.372 → 0.397 → 0.409 → 0.445 → 0.482, about 0.027 per frame) and must never be read as a landing. The answer must hold for two consecutive settled frames (`DROP_ARRIVAL_CONFIRM_FRAMES`).
- The scroll-compensated world-Y tracker is deliberately **never** consulted for the landing: at a fresh start above the route its origin is anchored to the route's *top* floor while the character is still above it, so it would end the drop before the first Alt+Down chord. Since v1.2.280 the same distrust applies globally after 自动重连: the world-Y origin is re-taken only from a marker-confirmed floor.

The drop itself is bounded the same way a standing character's layer change is (v1.2.280): two Alt+Down chords without downward progress send the character to the nearer outer edge (X > 0.5 → left, X < 0.5 → right) to look for a drop edge, then the opposite one, and the recovery abandons after three cycles or a 30-second window. Since v1.3.51 those two edge passes are **Direction+Down** chords (`drop_edge_left_down` / `drop_edge_right_down`, the reconnect respawn's own hold), not plain walks: a character that a walk cannot move — hanging on a rope — is freed by the Down half, and the 14:54 log sat frozen at `pos=(0.260000, 0.230392)` through a plain-walk pass on each side. A marker that matches no recorded floor at all is handled by the unresolved-floor recovery below.

No chord is spent on a marker that is still falling (v1.3.51): every planned-descent drop (`drop-to-first`, the return drop, the split/timed circuits) waits for the settled reading the rest of the layer logic already requires and logs `DROP hold: marker y=… is not a settled reading yet`. And when the descent is *entered* with the marker already inside the first layer's band — the 等死花 rope departure lands there — `_descent_entry_on_first_layer` accepts that settled marker without the mandatory first chord, because there is nothing under the character to drop through and the chord's Alt is the game's jump key.

The landing evidence belongs to one descent. It is cleared on a fresh patrol start and once the return mode ends, and it survives a frame in which the marker is momentarily lost so one missing reading cannot restart the measured descent. The log names the floor and the evidence: `DROP TO ROUTE: accepting layer3 as the landing floor (marker y=0.408000 matches no patrol-floor band; the drop moved the marker 0.078000 down and the reading held for 2 frames); restarting patrol`.

### Unresolved floor (no recorded layer matches)

A marker that matches no recorded band and is farther than the nearest-floor allowance (`LAYER_NEAREST_FLOOR_MAX_DISTANCE`, 0.05) from every recorded row leaves the worker with no floor at all: the route has no target, the 站桩 recovery refuses to act (`marker outside anchor layer band`), and the character would simply walk a platform nobody recorded. The 17:46 field log is that state — `action=right` while every frame was refused as `0.1284 away from layer2`.

The floor is therefore changed deliberately (v1.2.280), with the reconnect respawn's own shape:

- Alt+Down repeatedly while the character stands still. Each chord is assessed once `drop_retry_seconds` (1.5 s) has passed; a descent of at least `RECONNECT_DROP_Y_PROGRESS` (0.015) clears the stall count, so a real multi-floor descent keeps dropping.
- After two chords without downward progress, hold the nearer outer side for `UNRESOLVED_EDGE_HOLD_SECONDS` (5 s): **X > 0.5 → left, X < 0.5 → right**, the same rule the reconnect respawn uses. That side's platform edge is the one the character is closest to. Since v1.3.51 the side is pressed as the **Direction+Down** chord (`drop_edge_left_down` / `drop_edge_right_down`, the reconnect recovery's own hold, `source="unresolved"`), never as a plain walk: left/right do nothing on a rope, while the Down half still moves the character (the 14:54 log was frozen at `pos=(0.260000, 0.230392)` through both plain-walk passes). A descent during the hold returns straight to Alt+Down.
- The opposite side is held next. If neither edge descends, the chords resume; after `UNRESOLVED_DROP_MAX_EDGE_CYCLES` (3) cycles or `UNRESOLVED_DROP_MAX_ATTEMPTS` (12) chords the recovery stops and logs why, instead of hopping on one spot forever.
- Four settled frames are required before the first chord (a falling marker sweeps the minimap and is never "settled"), and the recovery yields to every other vertical owner: a return, the planned descent to the first layer, an attached climb, a jump-point Up claim, the reconnect drop recovery (only while its `drop-to-route` return is actually running), a pickup leg, or a pending post-reconnect route check. The log names the owner once per change: `UNRESOLVED FLOOR: layer change deferred while the drop-to-route return is over` / `… while an attached climb holds Up`.
- The moment the marker resolves, everything resets and normal routing resumes: `UNRESOLVED FLOOR: the marker resolved as layer1 after 2 layer-change attempt(s); resuming normal routing`. A fresh Start Patrol also resets it.

A reading that is merely *between* two bands but within the nearest-floor allowance of a recorded row is a marker alias, not a foreign floor, and never starts a drop.

### Attack modes

**巡逻攻击** performs the configured attack key at its selected fixed interval. **小碎步** is an optional timed motion with its own interval.

**小碎步** is an atomic left/right correction. Its first and return directions are each held for 100 ms, with one attack between them. The configurable **后摇** is the post-attack quiet period before the return direction: it is a single `0.20–5.00 s` direct-value field in 0.05 s steps and defaults to 0.70 s. The cadence field works in **half seconds above a 2 s floor** (`2.0 s` to `60.0 s` in 0.5 s steps, one click moving 50 steps at a time), so every reachable value — `2.0s` … `60.0s` — is also fully readable in its cell. The configured `每 … s` cadence starts only after the complete pair finishes, including 后摇 and the return release; it never starts when the pair is merely queued, so the motion’s own duration cannot make consecutive 小碎步 appear too frequent.

**站桩攻击** captures the character’s current location each time patrol starts. It is independent of recorded map layers and uses that temporary position only for its own local recovery. **跳打**, **小碎步**, and **朝向** are available in this mode. 朝向 can be left, right, or 双向; 双向 flips the required facing every 80 settled minimap frames through a short atomic facing tap. Patrol start itself does not issue a facing tap.

The attack-delivery choice is **站打**, **跳打**, **蓄力**, or **不打**. 站打 taps the configured attack key, 跳打 performs the established jump-then-attack sequence, and 蓄力 holds the configured key for a random inclusive value between its two displayed seconds values before releasing it. During a charge, ordinary patrol Left/Right can still run, but other action-key motions wait; HP/MP recovery can interrupt the hold. Selecting 不打, or setting the attack key to `-`, suppresses normal attack output. **跳反打** is available only with 跳打 and only while ordinary patrol owns a continuous Left/Right hold: after Alt it briefly releases that held direction, taps the opposite direction for 45 ms, waits 10 ms, taps the attack key, and restores the original patrol hold. Its adjacent **0–100%** field is sampled once for each eligible jump: `0%` stays ordinary 跳打 and `100%` applies 跳反打 every time. Stationary, climb, drop, and endpoint-turn states fall back to ordinary 跳打 instead.

**随机折返** is available in 巡逻模式. Its **0–100%** value is the greatest inward turn distance for each patrol leg. On a left leg the worker samples a percentage in that inclusive span and turns at `left-most + layer-width × sample`; on a right leg it turns at `right-most − layer-width × sample`. One target is retained for the full leg, so minimap frames cannot re-roll the destination while walking.

**死花模式** is separate from combat patrol and sends only buffs plus HP/MP items. With
**重置花** unchecked it never moves, regardless of recorded flower points. With **重置花**
enabled, one flower point means attach to the rope, buff there, then leave the rope for the reset
circuit before returning. Two or more flower points mean climb between their distinct Y positions
and refresh Buff1 at each timer boundary. Normal attack controls and 小碎步 are unavailable in
this mode.

**等死花** is the same control row when **巡逻攻击** is selected, but it is a separate
ordinary-patrol schedule rather than 死花模式. The character continues its normal walk-and-attack
route until the final **10 seconds** of the inclusive displayed interval. It then targets the
recorded 花 point's X, proves that it attached to the rope, moves to that point's Y, and attacks
there until the deadline. At the deadline it arms the following interval immediately, leaves the
rope with the established departure jump, and hands the descent back to the normal patrol loop.
The deadline is therefore not reset by a buff, a flower event, or a successful landing. A 花 point
is a private rope waypoint, not a floor: after attachment is proven, one marker Y sample within
`±0.010` of its recorded Y releases Up and starts the hold; it never waits for normal two-frame
layer confirmation. A layer containing only a 花 point is legal for the 等死花 startup check and
does not need 最左/最右 or to be recognised as a patrol layer.

**定时休息** is available in 巡逻攻击, 站桩攻击 and 双桩模式 (greyed out elsewhere). It
uses two direct values: `每 N 分，休息 N 分`; each actual duration has a one-sided 0–5% random
extension. Record a pink `休` point with Ctrl+H. When the interval expires, the movement worker
takes private ownership of the route, climbs to that recorded rope point, and begins the rest only
after rope attachment and the point's Y are verified. During the rest both movement and attacks
pause; buffs and potions remain independent. At the end it uses the same bounded rope-departure
jump as 等死花, then hands the next normal patrol round back to the route. A 休-only layer is valid
while 定时休息 is enabled: its recorded Y supports layer recognition but it does not add a patrol
edge.

**空打** is an EXP-progress safety alert. The status worker compares a small visual fingerprint of
the EXP-number area every 10 seconds. Three unchanged comparisons (30 seconds) raise the alert and
pause **both** attack cadence and movement input; held walk/climb/drop keys are released by the
movement worker. A later EXP change resumes the same patrol automatically, without re-anchoring or
requiring Start Patrol.

Numeric settings use the shared compact direct-value control rather than a slider. Hover enlarges a
value; the mouse wheel changes it by one configured step; left-click changes it by ten steps upward;
right-click changes it by ten steps downward. Range controls enforce their ordered inclusive bounds.
The fixed **attack interval** remains a `0.20–30.00s` range with `0.05s` precision, so `0.25s`
remains `0.25s` rather than being rounded to `0.3s`.

HP and MP potions have priority over ordinary combat actions. The six timed rows are two **时间药** and four **增益**: `饲料` (`buff1`) and `补药` (`buff2`) are consumed by the press, so `time_drug_worker.py` taps each one **once** for 150 ms and never through the motion arbiter; `增益 1..4` (`buff3`…`buff6`) belong to `buff_scheduler.py` and are **double-tapped** (150 ms + 80 ms + 150 ms) through `MotionArbiter.request_buff()`, because a single press is often dropped. Both workers run a 100 ms tick that is independent of the HUD capture, so a row no longer stops when the status bar stops being readable, and a refused key keeps its timer due so the dose is retried instead of skipped for a whole interval. The storage fields keep their historical names (`buff1`…`buff6`), so an existing `user_config.json` needs no migration. `补药` also drives the 死花模式 flower cadence.

### 被撞反击 (hit reaction)

**被撞反击** is an event reaction, not a cadence: it is a checkbox with its own
**攻击键** binding on the 巡逻攻击 row (stored as `counterattack_enabled` and
`counterattack_key` in `fixed_attack_settings.json`, the key defaults to `ctrl`).
It works in both 巡逻攻击 and 站桩攻击 while patrol input is armed, and switching the
attack mode off disables it with the rest of the combat controls.

Turning **被撞反击** off is final for pending work as well: TodoHelper removes
unstarted reactions waiting for an arbiter or marker sample and clears an
unspent stationary replacement slot. It never interrupts a key hold that is
already physically in progress, but it cannot reserve a later movement or
replace a later normal attack after the checkbox has been cleared.

1. **The HP bar is the trigger.** `status_worker.py` owns the reading: only an
   action-grade sample (confidence at or above the action threshold) that is
   *lower* than the previous action-grade sample counts as a hit. A one-frame bar
   wobble in a weak read therefore cannot press a direction key.
2. **The hit-frame X is retained.** Status and minimap analyses run on independent
   threads, so the reaction uses the marker X recorded for that exact capture
   sequence in a twelve-sample window. In stationary mode this only replaces the
   next existing attack slot with the bound counterattack key; it adds no step.
3. **Patrol returns toward a compensated hit before attacking.** A clear X
   displacement keeps the existing 0.10 s step against the knockback. When patrol
   movement masks the displacement (< 0.003 X), the later reaction instead steps
   toward the saved hit X, then taps the bound key in the same atomic motion.
4. **It never overlaps anything else.** The reaction is queued through
   `motion_arbiter.py` as its own motion type, so it cannot run during a climb,
   drop, stair jump, buff, 小碎步, or an anchor correction; the step releases the
   ordinary walk hold first. Only one reaction may be queued at a time, so the
   several frames of one hit produce one reaction rather than a queue of delayed
   walks. The tap is also registered as an attack, so the fixed cadence does not
   add a second beat on top of it.
5. **In 站桩攻击 the reaction owns no movement at all.** The hit is placed into the
   shared one-use `AttackSlot` (`attack_slot.py`), and the next approved beat —
   the fixed cadence, the anchor correction that carries the stationary return,
   or 小碎步's middle attack — spends that key instead of its own. Nothing is
   queued behind a correction, and an unconsumed hit is kept until a beat uses it.

The three-frame cooldown begins when the HP fall is decided, preventing the four-frame game invincibility sequence from producing repeated reactions. The log names each outcome:
`被撞反击 queued as next stationary attack slot: HP 4210->4188 frame=81234 key=ctrl`,
`被撞反击 queued immediately: HP 4210->4188 frame=81234 compensated walk left (Δx=+0.000595) -> right + ctrl`,
`被撞反击: returning toward hit X 0.469048 from 0.462000 -> right`,
`被撞反击 executed: attack only + ctrl`, and
`被撞反击 skipped: HP-drop cooldown through frame 81237 (current 81235)`.

The hover hint on the checkbox is the operator-facing warning: 建议在怪物少的地图使用，否则频繁被撞影响正常输出。

### Position correction while standing

站桩攻击 holds the recorded spot with one atomic motion per correction: a short direction hold — the tiny step inside the inner band, a longer walk when the character is further out — followed immediately by one attack. The attack belongs to the correction, so a correction can never be the moment a beat is lost; corrections repeat until the marker is back inside its resting window, which is ±0.015 around the 桩 shifted 0.0075 toward the selected facing, with each side forced to be at least one marker **column** wide (the diamond quantises X to whole minimap pixels — see the v1.3.26 – v1.3.35 section). The correction target itself is always the real 桩. Spacing comes from the arbiter's own correction reservation (**0.60 s**, shared with 被撞反击) rather than from the shorter 0.30 s re-request interval, and that spacing only separates the corrections — it never creates a gap in which a beat is skipped. A drift is always walked back: the character never settles a pixel or two away from its 桩. Outside the last ±0.030X the character walks at normal speed, and only that final stretch uses the short, attack-carrying correction.

**范围桩** (its own row, 站桩 / 双桩 only) widens that resting window to the configured 范围 (±0.045 by default, 0.015–0.200), and each leg that genuinely needs a walk draws one offset goal inside it instead of returning to the identical spot. A knockback of one or two columns is then simply "still at the 桩" and is not answered with a walk. The window's centre remains the real anchor. When the corrections cannot move the marker at all — a rope — the decision hands the next frames to the 桩 Y rule and then pauses, instead of sending the same step and its attack for ever.

When a normal return walk starts outside the final approach band, it first waits
for an already-running attack animation to finish. Sending its initial Left or
Right during that animation can be ignored by the game; the old hold manager
then kept extending a direction the game had never accepted, while return
protection suppressed every later attack. The clean-tick gate prevents that
stationary-return freeze without changing the ordinary walking path.

That gate covers the first key-down of a far return only. A key-down swallowed
later in the same walk — a hit reaction or a cast can consume it — is caught by
the progress watch instead: after `STATIONARY_RETURN_REARM_NO_PROGRESS_FRAMES` (3
captures, about 0.6 seconds at 5 FPS) in which the marker does not close on the
temporary anchor, the walk hold is released and the same direction is armed
again (`STATIONARY RETURN walk made no X progress toward anchor for 3 frames
(distance=…); releasing and re-arming left`). A direction that is really walking
keeps its hold: 0.001 X of progress restarts the watch.

Two related rules protect that motion:

- While the optional **小碎步** pair is queued or running, nothing is queued behind it. The pair deliberately steps away from and back to the selected 朝向 and sets the facing itself when it finishes, so a correction or facing tap queued during it used to land as an extra step (and an extra attack) immediately after 小碎步.
- The **朝向** tap is a 30 ms turn. It is long enough for the game to turn the character and short enough to stay inside the anchor band; a longer hold walks the character out of the band, and the correction that answers it turns the character back — the face/walk twitch.

### 定时巡逻 (stand-still timed route)

**定时巡逻** is available in 站桩模式 and 双桩模式. When its timer fires from a settled 桩, it borrows the selected recorded patrol route, patrols every route layer exactly once with the normal rope/jump/drop logic, then returns to the anchor layer and the nearest valid 桩. It sends no `Z` pickup input while moving. Its inclusive random interval is displayed in minutes (`每 … m`, 1.0m to 30.0m); persisted configuration and the movement worker continue to use seconds.

**延时回桩** is available only in 站桩模式 and 双桩模式. After a 定时巡逻 circuit reaches the return layer and chooses its nearest valid 桩, it pauses movement for one random `1.0–2.0 s` delay before starting that return. A plain knockback that leaves the marker outside its resting window earns the same delay, so the character stands still for a moment before it walks back. This delay owns no input gate: normal attacks, buffs, and HP/MP items continue during it, and 小碎步 keeps its own cadence.

## Alerts and recovery

The additional-functions panel can enable sound, screen flash, Telegram messages, disconnect alerts, lie-detection alerts, timer alarms, and other-player channel switching.

### 钉钉消息 (DingTalk notifications)

The 提醒 row of 附加功能 is `声音 / 闪烁 / 消息 / 钉钉消息 / 设备名`. **消息** is the
single selection that arms message pushes; **钉钉消息** stores the webhook
(click → `请输入 webhook 链接：`) and shows **钉钉已设置** once one is saved - an
empty answer clears it. Two webhook kinds are accepted:

| Kind | URL |
| --- | --- |
| group robot (自定义机器人) | `https://oapi.dingtalk.com/robot/send?access_token=…` |
| 连接器 flow (webhook 触发) | `https://connector.dingtalk.com/webhook/flow/…` |

Saving a webhook sends one test message immediately, so "saved" and "delivered"
are never confused. **设备名** stores the device name that appears in every
message (button → **名称已设置**; empty clears it).

While **消息** is selected the three key events are pushed - **掉线**, **测谎**,
**循环** - each as one compact line in the Telegram style, with the keyword
DingTalk's 关键字 security requires:

```
HoneyChat Dev-PC 掉线 时间 2026-11-08 13:24:47
```

The send runs on its own thread (a slow or unreachable DingTalk server can never
stall the assistant), the same event is coalesced for 10 s so a flapping session
cannot burn the robot's 20-per-minute budget, and a rejected message explains
itself (`310000` keyword/sign mismatch, `130101` rate limit, `300001`/`300005`
bad token, `555 webhook not found` unpublished flow). The panel hint line under
**图层校准与巡逻** carries one short state only, e.g. `钉钉消息: 已开启`; how to
configure the robot is in the row tooltips, not in the status line.

### 定时下机 (timed log-off)

The row also holds **定时下机** next to **清理内存**, followed by three numeric
clock fields (`hours : minutes : seconds`, maximum `12:00:00`). The fields are
the countdown: while the selection is on they tick down like 循环's 剩余, so no
extra sentence is needed.

When the time is reached it performs the log-off half of 清理内存 - the optional
**下线消息**, then `Esc / Up / Enter / Enter` - and **stops there**: no launcher,
no login, no reconnect, and the patrol is stopped first. **自动重连** is ticked
off just before the log-off starts, so the disconnect the log-off causes cannot
start a reconnect of its own. Failures are stated once on the shared hint line
(`定时下机: 清理内存未接入`, `触发下线失败`, `下线流程已在运行`), and the setting
(`timed_logout_enabled` / `timed_logout_seconds`) is part of the configuration
and restored at the next start.

### Patrol self-rescue probe

Self-rescue is guarded so a normal attack animation cannot be mistaken for a
genuine movement stall. After 8 consecutive near-unchanged minimap captures
(`rescue_stuck_frames` in `system_config.json`, a legacy 4 fps count =
`ceil(8 × 1.25) = 10` frames, about **two seconds** at the shared 5 FPS cadence),
the movement worker blocks attacks for 2.0 seconds
(`rescue_probe_attack_block_seconds`) and performs a bounded probe: two sampled
frames of Right, then two sampled frames of Left (`RESCUE_STALL_PROBE_FRAMES = 2`,
`RESCUE_STALL_PROBE_FRAME_SECONDS = 0.20`). If the live marker moves by at least
0.006 X during either nudge, the character is not stuck and no drop/restart is
attempted; the detector then pauses for `RESCUE_PROBE_BACKOFF_SECONDS = 15` so a
stationary fight cannot make it probe — and block its own attacks — every two
seconds.

**Which axis counts is decided per stage.** A plain horizontal patrol leg is
measured on **X only**: the minimap marker's Y flickers across a layer-band edge
while the character walks, and a Y-aware test read that flicker as movement and
reset the run, so the stall could never be detected. A rope climb, a stair/jump
point, a jump grab, a return leg and 跳打 in the air are measured on **Y** as well,
because there X stands still by design. Drop stages — the Alt+Down chord, the fall
after it and the stand on the platform between chords — are skipped outright: a
fixed X there is not a stall. 站桩攻击, the 死花等待 for its `补药` cadence, a
scheduled 随机休息 break and an active YOLO attack (`attack_state.json`) never
count, and neither does a frame that is not commanding a walk at all.

The probe owns only movement input; it does **not** stop the shared patrol
controller. Capture and marker tracking continue normally, while ordinary
route input yields to the probe for at most 1.8 seconds. Therefore a rejected
probe does not show `巡逻已停止`, does not enter `patrol-paused`, and does not
turn a normal attack handoff into a misleading `wait` action. Only a confirmed
stuck condition can proceed to the existing recovery path.

The old five-minute sweep over `rescue_check_interval_seconds` is retired
(operator: "retire this feature"). It could probe — blocking the attacks and
walking the character left and right — for a run the immediate detections had
already handled, or minutes after the character had recovered by itself. The
only detections now are the two immediate ones above, and the timer survives
only to bound their bookkeeping window.

Every optional alert control has a hover explanation: **循环** raises an alarm
when its remaining time reaches zero; **声音** plays the dingdong sound;
**闪烁** flashes the screen red for machines without usable audio; **消息** sends
a Telegram notification; **自动重连** reconnects after a verified disconnect;
and **自动测谎** hands the mouse to the automatic lie workflow and consumes one
lie-detection use even if it is interrupted with Esc. Leave 自动测谎 off when
manual lie handling is intended.

The compact **循环** controls use an integer interval of `1–300m` and three
independently editable `HH:mm:ss` remaining-time values. Editing a clock part moves the live
deadline without stopping the countdown. **清理内存** is available in the panel: at 98% system
memory it optionally sends the configured offline message, signs out, and hands the game to the
normal reconnect workflow.

When a lie window is detected, TodoHelper targets the first frame upload for
**three seconds after that detection**, not three seconds after the WebSocket
handshake. Connection, capacity preflight, and the formal handshake happen in
parallel with the game's transition; if they finish late, frame upload starts
immediately rather than abandoning the pass. It first uses the safe preset ROI,
then detects and locks the dialog's native dark-red (`#db231b`) border as soon as
that border is visible. This keeps the sent crop tied to the real playfield on
both 1366×768 and 1080×768 clients instead of assuming a fixed minimap-size
rectangle while the dialog is still animating in. A newly recreated game window
is classified by its process identity, not its HWND alone: a replacement inside
the same running game process receives a short five-second surface-settle guard,
while a genuinely new process keeps the 30-second white/black login guard.
Neither guard changes the **自动测谎** selection. That selection is mouse-only,
so global Space/Enter input cannot accidentally toggle it while a stalled game
briefly leaves the dashboard foreground.

Telegram uses one bot token per TodoHelper configuration, but multiple helpers
may use the same token and send to the same chat. Give each helper a distinct
**设备名称** through its normal left-click setting dialog so alerts identify the
originating machine. The token button shows **已设置** when configured. Network
delivery first uses the Windows system HTTP proxy, then probes the usual local
HTTP proxy ports (`7890`, `7891`, `7897`, `1080`, `10808`, `10809`, `8888`,
`8889`), and finally tries a direct Telegram connection. Therefore a local
Clash/Mihomo/V2Ray/ShadowSocks-style HTTP proxy is sufficient; no proxy setting
is required inside TodoHelper.

The book icon in the title bar opens the lightweight teaching viewer. It loads
the JPG pages in `teach-assets/` on demand, in natural filename order; the
release builder copies that folder unchanged into every normal and standalone
package.

Disconnect handling deliberately avoids treating every missing minimap marker as a disconnect. At the shared 5 FPS capture rate, the marker must be absent for 50 samples (about ten seconds), **and** the current frame must show either the login-page evidence or the dedicated offline prompt. The prompt check remains valid when the prompt covers the login background. In minimap-less zones, monitoring pauses after the absence threshold and resumes when the marker returns; it does not repeatedly reconnect or stop patrol merely because a minimap is hidden.

Automatic reconnect begins only after this verified offline event. It dismisses the offline prompt when present, reaches the login screen, opens the chosen world with the guarded double-click sequence, selects the target channel, and waits for sustained marker recovery before patrol can resume.

**自动重开** is a separate 30-second system-memory guard. When enabled and Windows memory use reaches 98%, it sends the optional **重开消息**, signs the character out, and waits until the old game process has completely exited before using the existing `launcher3.0` launcher window. While the new client starts, the assistant restores its focus once per second and waits for the login-page detector before handing off to the normal reconnect workflow. Restart progress is shown in the 图层校准与逻辑 status line; its control and 重开消息 button are on their own line in 附加功能. The authorization header always displays the latest system-memory reading, refreshed on this same 30-second cadence whether 自动重开 is enabled or not.

### Switching channel when another player is present (有人换线)

With **有人换线** selected, a red diamond on the minimap counts as another player,
and the next capture must show it again before anything happens, so one hit flash
or a ragged terrain edge cannot start the workflow. This is the only part of the
assistant that changes channel by itself.

1. It stops the patrol and watches inside a three-minute presence window, sending
   the optional **求让消息** at a random 30–60 second point in it. The other player
   leaving during that window ends the whole workflow — no message is spoken into
   an empty channel, and the patrol is handed back.
2. If the player is still there, it waits the configured **多等** time — entered in
   **seconds** on its own row (0–1200, default 300) — then runs the channel route:
   the recorded **房间码** turns the current channel into a deterministic next
   channel, and without a code the route is random. The row's hover hint is what
   waits for: 确定换线以后，再等 N 秒换线, which is how a 组队 pair leaves one after
   the other.
3. The change is proven by the client's own loading screen: the minimap and the
   yellow marker disappear, then the marker comes back on the new channel. That is
   the moment the 频道 field and the saved channel follow the change — whether or
   not somebody is on the new channel.
4. Another player on the new channel means the route switches on to the next
   channel; an empty one resumes the patrol — but only after the coordinator has
   re-anchored a fresh map/layer session, the same preparation the reconnect path
   uses, so a character that landed above the recorded range drops back into the
   route before any horizontal walking starts. If that preparation fails, the
   patrol stays stopped and the log states it. A route whose keys were swallowed
   (the marker never left its channel) plans the same target again, and after
   three such attempts on one target the route moves on.

The running log names each step: `player channel switch: the map went away for 2
capture(s) - the channel change is in progress; waiting for the marker to come
back`, `player channel switch: the marker is back on the new channel - the change
succeeded`, `player channel switch 3 done: the map reloaded onto channel 22 and it
has no other player; resuming patrol`, and `switch attempt 2 never left channel 29
(the marker stayed visible); 29 -> 50 is planned again`.

Esc cancels the workflow. A cancelled or failed workflow leaves the patrol stopped
and the character standing until **开始运行** is pressed; only a mission that became
unnecessary (the other player left) hands the patrol back on its own.

## Lie detection and automatic handling

The lie detector shares the normal 5 FPS capture cadence. Diagnostic evidence
recording does too: when a lie window, disconnect, or countdown is detected, the
recorder saves copies of those same shared frames as JPGs under `screenshots/`
and later creates its MP4. It does not open a second high-frequency game-capture
loop. Disk writes run in the background through a bounded queue; if they cannot
keep up, old diagnostic frames are dropped rather than delaying patrol, UI, or
automatic lie handling. When automatic lie handling is enabled:

1. Application startup performs a background, no-billing WebSocket probe: it walks the six service instances in a random order and caches the first that answers, together with the whole order for failover.
2. On a lie event, the assistant opens a fresh authenticated connection while the game completes its visual transition — on the cached instance first, moving to the next whenever a handshake fails.
3. The visual settle period is three seconds from event start.
4. Cursor-target frames are JPEG-quality-90 **RTF1** binary WebSocket packets:
   a compact JSON metadata section plus raw JPEG bytes, with no Base64 expansion.
   At 5 FPS, a bounded burst window keeps at most three frames in flight; one
   worker remains the sole WebSocket reader/writer and matches responses by `frame_id`.
5. A full window is back-pressure, not a failure. The pass stops capturing while
   the server returns frame results, keeps the next `frame_id` intact because the
   IDs must stay contiguous, and reports `RTF1 队列已满，等待后端返回（n/max）` once per
   second. Silence beyond `FRAME_RESULT_STALL_SECONDS` (2.5 s) aborts the pass
   before the service's ten-second no-frame timeout closes the socket, and the run
   is recorded as `connection_interrupted`.
6. The **测试API** video drill performs that same authenticated RTF1
   handshake at video start, waits the three-second visual-settle period without
   uploading, then records its handshake timing and transport in its run report.
   Its panel button is hidden (v1.2.163); the drill is unchanged in
   `api_lie_video.py` and comes back by uncommenting three statements in
   `ui_worker.py`.
7. The live pass is ended by the outcome rather than a fixed 15-second frame
   window. From ten seconds after feeding begins through the 40-second deadline,
   the assistant looks for two consecutive captures containing the blue 40×40
   success area at 90% coverage or more. A confirmed success stops the stream,
   clicks the measured confirmation point, and resumes the patrol.
8. Accounting follows that lifecycle, not the video: a pass reports `STARTED`
   once its handshake is ready. The failure outcome `failed_marker_missing` is
   written only when the character is really in the black room — the marker stays
   absent for fifteen fresh captures. Esc or closing the app leaves the event
   pending instead of inventing a failure; the manual **测试API** drill keeps its
   immediate-success accounting because it is an operator-run check rather than
   a live pass.
9. A server-closed WebSocket does not immediately end the result check. The
   assistant retains capture through the same 40-second window. If no visual
   success or black-room failure appears by that deadline, it records success by
   policy, resumes patrol, and does **not** send an unsafe fixed confirmation
   click. The detector then ignores the old square until it disappears, which
   prevents duplicate billing while allowing the next real lie window to start.

The alarm contract is deliberately one frame wide. `LieDetectorWorker` raises the
声音, the 闪烁 and the 消息 on the first scan that matches the grey `#c9ced0`
block, at most once per lie window, and the first scan that no longer matches
re-arms it. Scans that keep matching only keep feeding the diagnostic recorder and
the auto-pass workflow, which confirm on their own. Do not add a "N consecutive
scans" confirmation: the block is a transitional paint that matches on one frame
of a real window (measured: 1 of 142 frames in `screenshots/lie_20261111_123022`),
so such a gate silences real alarms instead of false ones.

The purple detection area and one-shot target indication are visual feedback only. They are not used as tracking input and do not block target chasing.

`autolie_api/` is vendor reference material. Do not edit files inside that directory.

## Quick messages and hotkeys

Quick messages are ordered by creation time. Click once to copy, double-click to send to the game, and hold for one second to edit or delete. Long messages are shortened with an ellipsis in the UI and display their full content in a tooltip.

| Hotkey | Action |
| --- | --- |
| `Ctrl+1` … `Ctrl+0` | Send quick messages in displayed order. |
| `Ctrl+Left` / `Ctrl+Right` | Record left / right endpoint. |
| `Ctrl+Up` | Record rope. |
| `Ctrl+D` / `Ctrl+F` | Record a left-moving / right-moving jump point. |
| `Ctrl+Down` | Select the next layer. |
| `Ctrl+Home` | Select the patrol start layer. |
| `Ctrl+Insert` / `Ctrl+Delete` | Add / delete the highest layer. |
| `Ctrl+[` / `Ctrl+]` | Adjust attack base interval. |
| `Ctrl+\`` | Start or stop patrol. |
| `Ctrl+Z` | Undo the most recent recorded/configuration change while patrol is stopped. Keeps up to 10 in-memory steps; it does not persist across restart. |

Hotkeys have cooldown and hold protection so a single held key does not repeatedly trigger actions.

## Logs and troubleshooting

The in-app running log is the first place to check. Critical unexpected errors
are also written to `error.log`. For an activation problem, use the linked-node
icon in **运行日志** to copy `server_client.log`; it contains the safe
client–server diagnostic trail.

`work\assistant.log` covers exactly the run you are looking at (v1.2.302): it is
rewritten at every Start Patrol with the version, the recording snapshot and then
that run's lines, and it no longer rotates, so the earlier part of a long run is
never dropped and nothing accumulates across runs. Attach that one file - it is
self-contained.

The evidence that must survive a restart is kept (everything else is cleared at
launch):

| File | What it answers |
| --- | --- |
| `work\crash_report.log` | Python exception dumps and the faulthandler "handler armed" line |
| `work\unclean-exits.log` | one line per run that ended without a clean shutdown: time, version, pid, and the LAST line of that run's `assistant.log` |
| `work\run-marker.json` | the marker behind that line (written at start, stamped clean at shutdown) |
| `work\dumps\` | a minidump of a native fault (`DumpType=1`, `DumpCount=3`) |
| `work\ui_hang_trace.log` | all-thread dump when the Tk thread stalls 3.5 s (before Windows' own 5 s verdict) |
| `work\single-instance.log` | a duplicate launch and a silent takeover of a stalled owner |
| `work\startup-error.log`, `assistant-launch-*.log`, `update-helper.log` | a launch or update that failed before the window existed |

A "it closed by itself" report is countable from `work\unclean-exits.log`: its last
log line names the exact work in progress. No Windows `Application Error`/`Hang`
event plus no entry there means the process was terminated rather than crashed —
which is what the local-lie stop rules above were fixed for.

For a failed patrol start, check in this order:

1. The correct game window can be focused.
2. The minimap border and yellow character marker are visible.
3. The relevant layer endpoints and rope point have been recorded.
4. The patrol start/end layer selection is valid.

The status line under **图层校准与巡逻** states the refusal reason in Chinese, so
repeat the step it names (record the missing point, walk onto the selected
floor, bring the game window forward) rather than only pressing 开始运行 again.

When the assistant itself does not start, use the launcher's own log:

| Package | Where the failure is recorded |
| --- | --- |
| normal | `assistant-launch-error.log`; a missing library is installed automatically once |
| standalone | run `诊断启动.bat` and read its console output |

If a hotkey does nothing, the log names the cause: an active IME can swallow the
`Ctrl` chords (`hotkey IME state: ON`), and the fix is printed with it — switch
the IME to 英数/半角英数, or set `"delivery": "hook"` in `hotkey.json`.

For a minimap-less area, return to a normal map before expecting patrol or disconnect monitoring to resume.

### Memory: what is bounded, and how to read a growth report

A patrol process churns a 1366×768×3 frame about five times a second, so its working set
rises quickly and then flattens. Everything long-lived inside the assistant is bounded:

| Buffer | Bound |
| --- | --- |
| shared capture bus | one frame per subscriber (`_latest`), never a history |
| log pipeline → disk (`AsyncBatchLogHandler`) | `_RecordBuffer.capacity`, oldest INFO line evicted; WARNING/ERROR kept |
| in-app running log | `queue(maxsize=300)` plus `deque(maxlen=500)` history |
| running-log panel | last 8 lines (`del self._log_display_lines[:-8]`) |
| UI poll trace | rebuilt every poll |
| 循环 / 测谎 recordings and MP4s | streamed to disk through `image_io.VideoWriter`, bounded by `max_frames` |
| marker sizes, minimap box history, arbiter queues, undo history | `deque(maxlen=…)` / ten snapshots |

A scan for containers that are only ever appended to (36 hits) found every one of them
either built once at UI construction or explicitly trimmed. The per-frame analysis chain
(`MinimapDetector.detect` → `analyze_minimap` → marker detection → `MapStructureTracker`)
was measured under `tracemalloc`: 54.6 bytes/frame over the first 1500 frames and **0.6
bytes/frame** over the next 2000, i.e. retention does not scale with iterations — freed
churn, not a leak.

So if Task Manager shows growth, look at *which* process:

* assistant climbing then flattening → allocation churn, expected;
* **`HostSvc3da4.exe`** (the local lie service, ONNX + DirectML) climbing → it is the vendor
  service's own arena, not the assistant;
* assistant climbing linearly and never flattening → a real leak, and the useful detail is
  the rate plus which feature ran (patrol only, lie passes, 自动重连).

`自动重开` reacts to **system** memory (98 %), not to the assistant's own working set, so it
will not fire for a leak that only grows slowly. Re-running
`work/memory_leak_scan.py` (static) and `work/frame_path_memory_check.py` (per-frame
retention) is the quickest way to re-check after a change.

### Runtime timing and diagnostic logs

The movement worker still evaluates every shared 5 FPS capture. Its readable
status log is diagnostic but bounded: an action, target, route, or resolved
layer change is written immediately; an X or Y movement of at least `0.003`
from the last emitted position is written immediately with `[moved]`; and a
truly unchanged state is sampled every three seconds with `[steady]`. Existing
stuck, no-progress, nearest-layer, and fallback warnings are never suppressed.
This keeps short knockbacks, oscillation, rope motion, and stationary-return
progress visible without writing five identical lines per second.

Ordinary cadence attacks keep release-grade ownership diagnostics in two lines
per attack rather than four:

```text
attack repetition: a; key-down=a owners=1
key-up=a owners=0; key hold complete=a actual_hold=0.078s
```

This preserves the press/release ordering, remaining owner count, and measured
hold duration needed to diagnose overlapping keys. Failed delivery, lost
focus, forced release, and ownership conflicts continue to log immediately.

Urgent Tk work is ordered as **pre-armed Stop Patrol → hotkey actions →
automatic-lie dispatch**. Heartbeat/accounting/channel/other-player and
reconnect result presentation runs afterward. Those handlers stay on Tk
because they update widgets, but their configuration or display work cannot
postpone a newly armed automatic-lie pass or the immediate Stop Patrol path.

For a delayed hotkey or automatic-lie start, search the main log for:

- `TK EVENT LOOP GAP:` — Tk began a scheduled poll late.
- `UI POLL timing: total=` — one complete poll took too long.
- `UI POLL timing: phase=` — the named poll substep exceeded its budget,
  including `prearmed-hotkey-stop`, `hotkey-actions`, and the two
  `auto-lie:` phases.
- `自动过测谎 timing: detector-to-UI-dequeue=` — direct detector-to-Tk delay.

When reporting a delay, include each matching line and roughly fifteen lines
before and after it so the preceding operation is visible.

## Development and releases

**Release policy: never create a release unless the operator explicitly says
to release it.** This applies to both the normal ZIP and the standalone EXE
ZIP; ordinary code changes remain in the workspace until a release is
requested. When requested, the normal release command is:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\release_now.ps1 -SkipTests
```

The release script advances `VERSION`, creates `release/HoneyChat-<version>.zip`, and removes the previous release ZIP. Field testing is the normal validation path; do not run broad unit-test suites unless specifically requested.

Pass `-Version X.Y.Z` to publish an exact version without advancing it, and `-Minor` / `-Major` to move the second or first part.

The standalone package is built from that staged normal package afterwards, with the same version:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_protected_release.ps1 -Version X.Y.Z
```

Run the two commands in that order: `release_now.ps1` prunes `HoneyChat-*.zip`, which also matches the standalone package name. The standalone build mirrors the staged package's data layout, installs any missing build requirement automatically, compiles from inside the staged package, refuses to publish an executable that cannot import a bundled module, and writes `release/HoneyChat-release-<version>.zip`.

EXE releases are a packaging operation, not a debugging pass. Run the reusable build quietly and report only completion and the ZIP path. Do not inspect or relay build/debug output unless the operator reports a failed launch or another field problem and asks for investigation.

### Release-to-Git mapping

Each shipped version is committed and marked with a Git tag in the form
`release/vX.Y.Z`. The tag is the authoritative mapping from a user-reported
version to its exact source snapshot; use `git show release/vX.Y.Z` when
investigating an older build. Tags are created after the release ZIP is built,
and must not be moved after publication.

A version stays untagged while its source and its built package differ. The first
`release/TodoHelper-1.2.112.zip` package was staged before
`COUNTERATTACK_COOLDOWN_FRAMES` was raised from 2 to 3, so `1.2.112` was left
untagged; both packages were then rebuilt from the commit this table tags —
`release/TodoHelper-1.2.112.zip` by `release_now.ps1` and
`release/TodoHelper-release-1.2.112.zip` by `build_protected_release.ps1`, in that
order, because the normal release prunes `HoneyChat-*.zip` and would otherwise
remove a standalone package built first. The `1.2.105` – `1.2.111` packages were
superseded and pruned, so their exact sources are not recoverable from a version
number alone.

| Release version | Git tag | Status |
| --- | --- | --- |
| `1.3.53` – `1.3.63` | — | The local-lie stop identity rules (never the assistant's own folder, image or pid; path-verified pids; the machine-wide `taskkill` by image name removed), the installer's authorisation wait instead of an aborted install, `instance_state.py` single-instance takeover, the crash/unclean-exit/minidump recorders, the asymmetric flower band, the unresolved-floor descent gates with a give-up cooldown, the self-rescue skill-cast and vertical-motion exclusions, the never-split Direction+Down chord, and the geometric up-jump paired band rule (`layers/layer_band` schema 6). **Untagged: built from an uncommitted working tree.** |
| `1.3.36` – `1.3.48` | — | The one-frame 测谎 alarm (restored after the two-scan confirmation silenced it), the 本地测谎 credential authority (`data/ct_login_config.json` is written before the vendor starts and scrubbed after every outcome, memory always wins over the file), `非正常运行` as the only 卡地图 report, the `异常` 下机, the 1.3.40 "walks to the right edge at start" fix, the compact 药品/定时巡逻/小碎步 rows with left-hugged numeric cells, and the single `无法开始: 检测不到游戏窗口` start hint. `1.3.47` is commit `806947f` and `1.3.48` is commit `c2f3b31`; the documentation below was written after that build and describes the same code. **Untagged: the intermediate builds were superseded and pruned.** |
| `1.3.27` – `1.3.35` | — | 站桩 recovery in the marker's own rows and columns, 范围桩, 延时回桩 `1.0–2.0 s`, the world-Y floor guard, the retired five-minute rescue sweep, the multi-instance relaunch helper, the installer readiness wait, and the 本地测谎 start policy. **Untagged: the source is the commit that carries this document; the intermediate builds `1.3.27` – `1.3.34` were superseded and pruned.** |
| `1.3.26` | — | Installer activation parity, 被撞反击 in 巡逻攻击, a healed 本地测谎 hint, and symmetric 0.02 layer bands. **Committed, untagged.** |
| `1.3.24` | — | The 自动测谎 radio group and its armed flag are one selection: a disarmed row always shows 关闭, a 测谎-off disarm can no longer leave 云端测谎 selected, and 关闭 no longer rewrites the saved backend. **No tag exists for this version, so the exact source of the built package is not recoverable.** |
| `1.3.23` | `release/v1.3.23` | The local 测谎 start distinguishes booting from refusal (booting reads 正在启动, a launcher exit reports its code), only one launcher at a time, and a leftover instance from the previous run is waited for instead of raced. |
| `1.3.22` | `release/v1.3.22` | 时间药 split (饲料 / 补药 one-tap rows, 增益 1..4 double-tap), the measured endpoint table with a whole-list preflight, guarded licence heartbeat with a 75 s pending watchdog, turn-over attacks no longer waiting out the animation window, the axis-aware stall detector with the shipped 2.0 s window, and release-tooling repairs. |
| `1.2.163` | — | 测试API button hidden again, and both auto-lie missing-credential hints removed. **Untagged: the working tree is not committed.** |
| `1.2.162` | — | Focus loss pauses instead of ending a patrol, a hung game's DWM ghost is not a focus loss, all automatic-lie logging moved to `auto_lie.log`, and the credential can never reach a log file. **Untagged.** |
| `1.2.161` | — | A 站桩 knockback starts walking back immediately: the pre-emptive wait for an in-flight attack before the first return key is gone. **Untagged.** |
| `1.2.160` | — | 站桩 tuning: the arbiter step lock is 0.60 s and shared with 被撞反击, the near correction hold is 0.11 s, and the final approach band is ±0.030 X. **Untagged.** |
| `1.2.112` | `release/v1.2.112` | 被撞反击 as an attack-slot replacement, RTF1 back-pressure, a failed pass that never clicks the lie dialog, and a finite balance that wins over the unlimited marker; normal and standalone EXE packages rebuilt from this commit. |
| `1.2.105` – `1.2.111` | — | Intermediate builds of the same work. |
| `1.2.104` | `release/v1.2.104` | Reload-proven channel switch, 被撞反击, 多等 in seconds, post-switch map re-anchor. |
| `1.2.103` | — | The lie credential survives a completed pass. |
| `1.2.96` | `release/v1.2.96` | Version-bump checkpoint commit only. |
| `1.2.95` | `release/v1.2.95` | Synchronized auto-lie usage and device status. |
| `1.1.65` | `release/v1.1.65` | Climb-aware jump-point triggering and compact arrows. |
| `1.1.69` | `release/v1.1.69` | First protected EXE package; corrected Tk runtime packaging. |
| `1.1.64` | `release/v1.1.64` | 64-bit native marker-canvas handle repair. |
| `1.1.63` | `release/v1.1.63` | Persistent patrol-marker shared-canvas repair. |
| `1.1.62` | `release/v1.1.62` | Atomic patrol-marker canvas release. |
| `1.1.61` | `release/v1.1.61` | Longer, reliable patrol-point marker overlay release. |
| `1.1.60` | `release/v1.1.60` | Directional patrol-point marker release. |
| `1.1.59` | `release/v1.1.59` | Patrol-attack naming and marker-overlay release. |
| `1.1.58` | `release/v1.1.58` | Directional jump-point rope-hold release. |
| `1.1.57` | `release/v1.1.57` | Jump-point rope-input timing release. |
| `1.1.56` | `release/v1.1.56` | Jump-point capture-grid tolerance release. |
| `1.1.55` | `release/v1.1.55` | Jump-point dispatch reliability release. |
| `1.1.54` | `release/v1.1.54` | Routine-log cleanup release. |
| `1.1.53` | `release/v1.1.53` | First durable release checkpoint. |

Releases before `1.1.53` were distributed as replace-in-place ZIPs without
matching Git checkpoints, so their exact historical source cannot be recovered
reliably from a version number alone.

### Push flow: two repositories × two remotes

This workspace contains **two Git repositories**, and each one is pushed to **two
GitHub remotes**. A change is delivered only when all four branches carry it —
pushing the client alone has already left the canonical copy one release behind.

| Repository | Working copy | Remotes on GitHub |
| --- | --- | --- |
| Client (desktop app) | this workspace root | `git@github.com:forbestop22/maple-assistant.git`, `git@github.com:lonkudo/maple-assistant.git` |
| Server (activation service + operator console) | `activation_service\` (nested `.git`) | `git@github.com:forbestop22/maple-assistant-server.git`, `git@github.com:lonkudo/maple-assistant-server.git` |

Both account keys live in `~/.ssh` and must be selected explicitly — a default
identity is never assumed:

| Key | Account | Pushes |
| --- | --- | --- |
| `~/.ssh/forbestop22_key` | `forbestop22` | the `forbestop22` mirror of **both** repositories |
| `~/.ssh/lonkudo_key` | `lonkudo` | the `lonkudo` (canonical) copy of **both** repositories |

Each private key sits beside its own `.pub` file, so the public half can be
re-registered without regenerating the pair. The key path must use forward
slashes: a Windows-style path is passed through `GIT_SSH_COMMAND` with its
backslashes stripped (`C:UsersSOTTES.ssh...`) and the push then fails with
`Permission denied (publickey)` even though the key is present.

The complete flow — commit in both repositories first, then push each one twice:

```powershell
$root   = "C:\Users\SOTTES\Documents\Codex\2026-08-12\skill-creator-c-users-sottes-codex-2"
$server = "$root\activation_service"
$keyDir = ($env:USERPROFILE -replace '\\','/') + "/.ssh"

# 1) client: canonical first, then the mirror
$env:GIT_SSH_COMMAND = "ssh -i `"$keyDir/lonkudo_key`" -o IdentitiesOnly=yes"
git -C $root push git@github.com:lonkudo/maple-assistant.git main
$env:GIT_SSH_COMMAND = "ssh -i `"$keyDir/forbestop22_key`" -o IdentitiesOnly=yes"
git -C $root push git@github.com:forbestop22/maple-assistant.git main

# 2) server: same two accounts, its own repository
$env:GIT_SSH_COMMAND = "ssh -i `"$keyDir/lonkudo_key`" -o IdentitiesOnly=yes"
git -C $server push git@github.com:lonkudo/maple-assistant-server.git main
$env:GIT_SSH_COMMAND = "ssh -i `"$keyDir/forbestop22_key`" -o IdentitiesOnly=yes"
git -C $server push git@github.com:forbestop22/maple-assistant-server.git main

# 3) the release tag, on both client remotes - name the ONE tag, never --tags:
#    a plain "git push <remote> --tags" walks every historical tag (and their LFS
#    objects) and can sit there for minutes.
git -C $root push git@github.com:lonkudo/maple-assistant.git refs/tags/release/vX.Y.Z
git -C $root push git@github.com:forbestop22/maple-assistant.git refs/tags/release/vX.Y.Z
```

Verify — every remote must report the same commit as `git rev-parse HEAD`:

```powershell
$local = (git -C $root rev-parse HEAD).Trim()
foreach ($pair in @(
        @{ key = "lonkudo_key";    url = "git@github.com:lonkudo/maple-assistant" },
        @{ key = "forbestop22_key"; url = "git@github.com:forbestop22/maple-assistant" })) {
    $env:GIT_SSH_COMMAND = "ssh -i `"$keyDir/$($pair.key)`" -o IdentitiesOnly=yes"
    $remote = ((git -C $root ls-remote "$($pair.url).git" refs/heads/main) -split "`t")[0]
    "{0,-22} {1}" -f $pair.key, $(if ($remote -eq $local) { "in sync $remote" } else { "STALE ($remote)" })
}
```

`git push origin` is **not** used here: on the client, `origin` has two push URLs
(lonkudo + forbestop22) that require *different* keys inside one command, and on
the server `origin` is an HTTPS URL that would ask for a token instead of using
`lonkudo_key`. Push the explicit SSH URL per key instead.

A release that depends on server behaviour must push the **server first**, then
the client package. The server repository ignores `operator_console/node_modules/`
and `static/operator_console/`, so the console bundle is built on the server
(`cd operator_console && npm ci && npm run build`) and never travels through Git.

`ssh -T` is the cheapest identity check before pushing:

```powershell
ssh -i "$keyDir/lonkudo_key" -o IdentitiesOnly=yes -T git@github.com   # Hi lonkudo!
ssh -i "$keyDir/forbestop22_key" -o IdentitiesOnly=yes -T git@github.com   # Hi forbestop22!
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for component ownership, data flow, and concurrency rules.

## 本地测谎 (local lie-detection backend)

`自动测谎` is a three-way selection, next to `自动重连`:

```
自动测谎  (关闭) (云端测谎) (本地测谎)  [测试API]
自动重连  [world ▾] 频道 [n]  [重连消息]
```

* **云端测谎** — unchanged: the vendor ROI-track WebSocket backend, billed with the
  licence-heartbeat credential.
* **本地测谎** — the packaged CT partner API on `http://127.0.0.1:8765`
  (`CT_Lie3_KR_partner_api_DML/`, bundled by `package_local_service.ps1`). It bills its
  own CT_IN card and WS quota, so no online 测谎密钥 and no cloud 测谎次数 are used.
* **关闭** — the old unticked checkbox.

The choice is persisted as `auto_lie_backend` (`cloud`/`local`) next to
`auto_lie_api_enabled`; an unknown value means `cloud`, so older configs behave exactly
as before.

### Activation comes from the server

The activation code carries a `ct_card` field on the licence server. It is returned in
the device document of every `activate`/`validate`/heartbeat reply, and
`local_lie_service.apply_online_card()` writes it into the service's
`data\ct_login_config.json` as `partner_license_code`. **There is nothing to type** —
the manual `激活测谎` button was removed for this reason. A card change restarts the
service (never under a live pass).

The reply is the authority, and the precedence is one list
(`local_lie_service.current_card()`):

1. a reply that arrived **without** `ct_card` wins outright — 本地测谎 is greyed, a saved
   selection falls back to 关闭, a service this app started is stopped, and a card cached
   in `data\ct_login_config.json` (written by an earlier session, or left behind by a
   replaced package) is **ignored**;
2. a later reply **with** a card clears that verdict and re-enables;
3. only before the first reply of a session does the card written in the config decide —
   which is what keeps a working install usable during the first seconds. If the package
   was replaced (its config ships an empty card) `ensure_started()` writes the remembered
   card back before launching.

Reply shapes that must not change the decision: a `usage`-only reply (the
`api/v1/local-lie-events` accounting call) is not a licence document and never withdraws
a card.

### Service lifecycle and the panel hint

* The app starts the service at launch when the folder ships and `8765` is not already
  listening (`local_lie_service.start_in_background`), and stops it at shutdown **only
  if the app started it** — a hand-launched instance survives.
* The state is shown on the `图层校准与巡逻` hint line as exactly one sentence, with
  no reason, retry cadence or other developer note appended (those go to
  `assistant.log`): `本地测谎: 等待授权信息` (selected, but no validated reply of
  this session has delivered the CT card yet), `本地测谎服务：正在启动，还未成功`,
  `本地测谎：启动失败`, or `本地测谎: 启动成功` (127.0.0.1:8765 answers).
* Selecting 本地测谎 waits up to 30 s for this session's validated heartbeat reply to
  deliver the CT card before it starts anything; a card sitting in the service config
  is used only when no reply arrives inside that window (an offline install), and the
  log says so. The start itself waits up to 90 s — the vendor validates its monthly
  card and handshakes the cloud before it binds 8765 — and a vendor process that exits
  is reported at once with the vendor's own reason. A failed attempt retries after 3 s,
  with a budget of 8 attempts before the panel settles on 启动失败.
* **A stop can only reach the vendor.** The service folder is resolved once
  (`find_service_root()` — the assistant's own folder is never a candidate) and both
  discovery and pid lookup exclude this program's image names and its own pid. Every
  pid is verified by executable path, so the stop can never target the assistant, an
  unrelated process, or a process that merely shares a file name; when nothing is
  path-verified, nothing is killed and the log records that. The stop line carries the
  folder, the pids and this process's own pid, so the next field log answers "what did
  it stop" without guessing. See `### Service lifecycle` under 本地测谎 in this file and
  `local_lie_service.py — lifecycle and activation` in `ARCHITECTURE.md`.

### Reporting

Each local pass is reported to `POST api/v1/local-lie-events` (`pending` when the
backend is ready, then `success`/`failed`). The server stores it in
`LocalLieServiceEvent` for statistics — no quota is charged. Cloud passes keep using
the durable `api/v1/lie-events` accounting queue, which local passes deliberately skip.
The local-event reply also carries additive device-local total/today/yesterday
counters. `local_lie_service.report_local_pass()` hands that reply to the Tk-owned
header queue, so no extra statistics poll is made after a local pass.

Local-service failure diagnostics are a separate, compact path. They are queued
only when a real lie window cannot initialize the selected local backend, or when
an active local pass ends before completion; background pre-start/retry failures
are deliberately not reported. The client takes the newest text log under the
resolved service `data\logs` directory, redacts card/key-like values, keeps at
most 2,048 UTF-8 bytes, and persists a small outbox record under
`work\local_lie_failure_reports.json`. Each row waits a random 0–30 seconds
before `POST /api/v1/local-lie-service-failure-report`; retries are durable and
carry no activation/fingerprint payload. The public equipment ID, failure type,
version and compact diagnostic text are stored in `LocalLieServiceFailureReport`.
The operator console's **本地异常** tab searches by equipment ID, paginates the
reports, expands the saved text, and offers a confirmed, audited clear-all action.

### The packaged service (2026-11 build)

| Item | Value |
| --- | --- |
| Service binary | `HostSvc3da4.exe` (declared in `data\build_profile.json` → `client_exe_stem`; **the vendor renames it on every build**) |
| Endpoints | `GET /v1/health`, `POST /v1/session` (`infer` dml/cpu, `frame_standard` 3–7), `POST /v1/frame` (raw JPEG/PNG bytes), `POST /v1/close` |
| Frame we send | the `lie3main` crop, scaled to **745×496** (its reference client and replay frames are that size); the answer stays in the 372×248 space |
| Local tracking | `_internal\ct_tw_jingdian_ws_track.py` + `ct_tw_jingdian_import_shim.py` — a package that lacks them answers every frame with `ModuleNotFoundError` (seen with a half-extracted zip) |
| Config | `data\ct_login_config.json`: UTF-8 in this drop, GBK in an earlier 2026-11 drop; the reader accepts both and the writer emits ASCII-only JSON |

### Notes

* `测试API` in 本地测谎 plays the chosen video against the local service and needs no
  key; a failed start now writes a WARNING to `work\assistant.log`, the reason on the
  panel hint and a message box (it used to fail silently).
* Only the `lie3main` view is recognised by the local model; other clips return no
  point, which the pass treats as "no answer" (never as a crash).
* The release bundles the service (≈341 MB, excluded items: `test_files`, runtime
  logs/licence state, a stale `AppHost*.exe`). `package_local_service.ps1` scrubs the CT
  card **and** a template `lie_product_key` from the bundled config (the service then uses
  its own `build_profile.json` key), reading the document in whatever code page it ships.
* The vendor build may log `CUDA 依赖未就绪: 未找到 cudart64_13.dll` — the CUDA execution
  provider is then unavailable and the ONNX session runs on CPU/DirectML. We ask for
  `infer=dml`; measured answers are 7–20 ms per frame on this machine.

### Troubleshooting: "本机未开通本地测谎服务"

The panel hint carries exactly one of these sentences:

| Hint | Meaning |
| --- | --- |
| `本地测谎: 等待授权信息` | 本地测谎 is selected, but no validated reply of this session has delivered a `CT_` card yet; nothing is started on a card an earlier session left behind |
| `本地测谎服务：正在启动，还未成功` | a launch is in flight (up to 90 s on the first start after an update) |
| `本地测谎：启动失败` | the vendor process refused, exited, or all 8 attempts failed — the panel says exactly this, and the vendor's own `data\logs\client.log` reason is quoted in `assistant.log` only |
| `本地测谎: 启动成功` | the service answers `/v1/health` on 8765 |
| `本地测谎未开通` | the licence reply carried **no** `CT_` card, so the 本地测谎 radio is greyed, not clickable (label `本地测谎（未开通）`) and the service is deliberately not started |
| *(nothing)* | the selection is 关闭 / 云端测谎 |

`本地测谎未开通` is almost always a **server-side** state, not a client bug — the client
reads `device.ct_card` from the heartbeat reply and starts the service the moment it
appears. Work through it in this order:

0. **"I cleared the card on the manager site and the desktop still gets one."**
   The heartbeat reply describes the fields of **one** activation code, and a device may
   hold several active codes. Until v1.3.8 the server answered with
   `device_summary(state)`, i.e. `active_codes[0]` — the code with the earliest expiry —
   instead of the code the request authenticated with, so clearing one row looked like it
   did nothing. Two ways to settle it:
   * deploy the fix (the reply now uses the authenticated code:
     `device_summary(state, code=record)`), then clear the card on the code the desktop
     actually holds, or
   * use the device action that clears **every** active code at once:
     `POST /console/api/devices/<equipment_id>/clear-ct-cards`.
   Verify the reply itself, without the app:
   `.venv\Scripts\python.exe work\ct_card_raw_reply.py` prints `device.ct_card`
   (`<empty>` means the card is gone).
1. `work\assistant.log`: is the heartbeat accepted but the CT card missing?
   ```
   license-heartbeat INFO license heartbeat accepted license_id=…
   local lie service INFO 本地测谎 selected, but the licence server has not delivered a CT card yet
   ```
   When the card arrives instead you see `local lie service: the CT card arrived; pre-starting the service`.
   When a reply withdraws a card you see `the licence reply carries no CT card - 本地测谎 is greyed`.
2. On the licence server, print the exact value the heartbeat would send — the device
   document only ships the card of the code **bound to that fingerprint** and not revoked/expired:
   ```bash
   python manage.py shell -c "from licensing.models import FingerprintSecurityState as F, ActivationCode as C; \
   from licensing.services import device_summary; \
   s = F.objects.get(fingerprint_hash='<64-hex>'); \
   print(repr(device_summary(s).get('ct_card'))); \
   print(list(C.objects.filter(fingerprint_hash=s.fingerprint_hash, is_revoked=False).values_list('id', 'ct_card')))"
   ```
   `''` → the card is on another code, or the bound code is revoked/expired. The second
   line lists every active code with its own card, which is what the old reply hid.
3. Check the reply itself (proves which build is answering):
   ```bash
   curl -s -X POST https://211.149.169.194:8443/api/v1/validate \
        -H "Content-Type: application/json" \
        -d '{"fingerprint":"<64-hex>","license_id":"<license id>"}'
   ```
   No `ct_card` inside `device` → the worker still runs the old code or has not been
   migrated: `git pull`, `python manage.py migrate` (migration `0019`), **restart the
   worker**, and rebuild the console (`cd operator_console && npm ci && npm run build`)
   so the CT 卡 column exists for editing at all.
4. The client only learns the card from a **reply**: after any server-side change,
   restart HoneyChat or press the caption ↻ refresh to force a heartbeat.

The same rule applies to 测试API in 本地测谎: `测试API` refuses with
`本地测谎启动中，请稍后再试` while the service is starting and with
`本地测谎服务未就绪，请启动后重试` while the panel says 等待授权信息 or 启动失败,
and a call that still reaches the transport without a listening service fails with
`http://127.0.0.1:8765 未就绪` and a message box — that is the card gate above, not the
drill.
