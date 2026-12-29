"""测试api: the live API drill behind the panel button.

What one press does, at 5 fps for a few seconds:

1. brings the game window forward (so the capture is the game, not the desktop),
2. screenshots the whole client,
3. converts it with the real converter - crop the precise ROI (310,118,745,496), resize to
   372x248, JPEG quality 90, base64 (``autolie_api.intergration``),
4. connects with our WebSocket client (``autolie_api.ws_client``) and sends the frame,
5. reads the ``frame_result`` and maps the answer back to crop / client / screen pixels,
6. writes an annotated frame (ROI box + the answered position) so the operator can look at it,
7. reports every step to the panel and, at the end, a summary plus ``round_end``.

Backend choice: with a ``product_key`` configured it talks to the real service (probing the
ports from ``autolie_api/ip_port.txt``); with no key it starts the local mimic
(``autolie_api.mock_backend``) so the whole chain can be exercised without a key and without a
network.  The panel always says which one is in use.
"""

from __future__ import annotations

import json
import logging
import queue
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import cv2

from autolie_api.connect import BackendError, open_backend
from autolie_api.intergration import (
    JPEG_QUALITY,
    ServerPoint,
    build_slot_frame,
    check_caps,
    lie_roi_box,
    parse_server_point,
)
from autolie_api.logs import RunLog
from image_io import save_screenshot
from lie_roi_geometry import resolve_lie_roi_box
from rtf1_burst import Rtf1BurstSession
from target_smoothing import AdaptiveTargetSmoother

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent

DEFAULT_FPS = 5.0
DEFAULT_SECONDS = 5.0
# AWAIT_SECOND_WINDOW, shared with the video drill (``api_lie_video.AWAIT_SECOND_WINDOW_SEC``): the lie
# event fires the moment the window's HUD square is on screen, but the window's real content needs a
# moment before it is there - measured on the operator's clip, the first 16 frames were one frozen image
# and the service answered ``abandon_frame_hold`` for every one of them, its content only appearing
# ~3.2 s in.  The AUTOMATIC pass therefore runs the drill's workflow: connect first, wait this long
# WITHOUT building or sending a frame, then start the picture push.  0.0 keeps the old immediate-feed
# behaviour for the offline single-shot drill.
DEFAULT_AWAIT_SECONDS = 0.0
# How often an annotated frame is written while the drill runs (so it does not fill the disk).
CAPTURE_EVERY_SECONDS = 1.0
# A full negotiated RTF1 window is normal brief back-pressure.  It is not a
# failed capture and must not produce one "buffer full" message per 5-fps
# tick.  The measured service inference time is tens of milliseconds; if it
# has returned nothing for this long, stop before its 10-second no-frame idle
# timeout closes the WebSocket underneath us.
FRAME_RESULT_STALL_SECONDS = 2.5
BACKPRESSURE_REPORT_SECONDS = 1.0
TEST_KEY = "LIE-LOCAL-TEST"
MIMIC_NOTE = "本地模拟后端"

# A live automatic pass starts its cursor introduction while the backend is
# connecting.  The first server answer is deliberately held until this short
# sequence has finished; it must never replace the introduction target halfway
# through the visible movement.
AUTO_LIE_ENTRY_DELAY_MIN_SECONDS = 1.0
AUTO_LIE_ENTRY_DELAY_MAX_SECONDS = 2.0
AUTO_LIE_ENTRY_EDGE_TIMEOUT_SECONDS = 1.25
AUTO_LIE_ENTRY_CENTER_TIMEOUT_SECONDS = 1.25
AUTO_LIE_ENTRY_REFRESH_SECONDS = 0.05
AUTO_LIE_ENTRY_SETTLE_PX = 5.0


@dataclass
class TestStats:
    frames: int = 0
    results: int = 0
    holds: int = 0
    failures: int = 0
    bytes_sent: int = 0
    deltas_px: list[float] = field(default_factory=list)
    last_screen: Optional[tuple[float, float]] = None
    quota_left: Optional[int] = None

    def describe(self) -> str:
        average = (sum(self.deltas_px) / len(self.deltas_px)) if self.deltas_px else 0.0
        return (f"frames={self.frames} results={self.results} holds={self.holds} "
                f"failures={self.failures} sent={self.bytes_sent / 1024:.0f} KB "
                f"quota_left={self.quota_left} "
                f"answer_to_screen_delta={average:.1f}px")


class ApiLieTestWorker(threading.Thread):
    """One drill per press; the panel drains :attr:`results` for progress text."""

    def __init__(
        self,
        *,
        results: "queue.Queue[tuple[str, str]]",
        stop_event: threading.Event,
        window_title: str = "",
        key: str = "",
        host: str = "",
        ports: Sequence[int] = (),
        transport: str = "base64",
        fps: float = DEFAULT_FPS,
        duration: float = DEFAULT_SECONDS,
        # Ticks to run WITHOUT feeding, i.e. the AWAIT_SECOND_WINDOW wait for the real lie window (see
        # DEFAULT_AWAIT_SECONDS).  It is part of ``duration``, exactly like the drill's 时长.
        await_seconds: float = DEFAULT_AWAIT_SECONDS,
        key_sender: Any = None,
        capture_fn: Optional[Callable[[], Any]] = None,
        client_size_fn: Optional[Callable[[], Optional[tuple[int, int]]]] = None,
        out_dir: Optional[Path] = None,
        use_mimic: bool = False,
        aim_enabled: bool = False,
        aim_overlay: Optional[Callable[[int, int], None]] = None,
        on_capture_start: Optional[Callable[[], None]] = None,
        on_capture_stop: Optional[Callable[[], None]] = None,
        on_backend_ready: Optional[Callable[[], Optional[str]]] = None,
        backend_opener: Optional[Callable[[RunLog], tuple[Any, str, Any]]] = None,
        outcome_controlled: bool = False,
        on_feed_started: Optional[Callable[[], None]] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(name="api-lie-test", daemon=True)
        self.results = results
        self.stop_event = stop_event
        self.window_title = str(window_title)
        self.key = str(key or "").strip()
        self.host = str(host or "").strip()
        self.ports = tuple(int(port) for port in ports)
        self.transport = str(transport or "base64").lower()
        self.fps = max(1.0, float(fps))
        self.duration = max(1.0, float(duration))
        self.await_seconds = max(0.0, float(await_seconds))
        # Automatic live takeover can anchor this wait to the detector's
        # timestamp.  Standalone/video drills leave it unset and retain the
        # ordinary "wait after handshake" behaviour.
        self._feed_start_deadline: Optional[float] = None
        self.key_sender = key_sender
        self._capture_fn = capture_fn
        self._client_size_fn = client_size_fn
        self._out_dir = Path(out_dir) if out_dir is not None else ROOT / "work" / "api_test"
        # True = always the local mimic (tests, offline drills): never resolve a real key.
        self.use_mimic = bool(use_mimic)
        # EXECUTE the answer with the mouse.  The vendor protocol doc: "鼠标/执行层一般用 x / y
        # （372×248 协议 ROI）" - the returned point is meant to be driven into the client, which is what
        # the video drill does with MouseAimController.  The automatic pass used to only MEASURE the
        # answer (it logged screen=(x, y) and nothing else), so it never took control of the lie test -
        # the operator's report through v1.0.32: "autolie_api failed again, it doesn't take control".
        # Off by default so a test or an offline drill never grabs the real cursor; the assistant turns
        # it on for the automatic pass.
        self.aim_enabled = bool(aim_enabled)
        self.new_trajectory_enabled = True
        from trajectory_settings import DEFAULTS
        self.trajectory_settings = dict(DEFAULTS)
        # Draw the aim while the pass runs (the video drill draws it in its own window; here it is an
        # overlay crosshair on the game at the answered SCREEN point).
        self.aim_overlay = aim_overlay
        self._on_capture_start = on_capture_start
        self._on_capture_stop = on_capture_stop
        self._on_backend_ready = on_backend_ready
        # Automatic live passes end on a confirmed game outcome (or on the
        # service closing the round), rather than an arbitrary frame count.
        # Standalone drills retain their bounded-duration behaviour.
        self.outcome_controlled = bool(outcome_controlled)
        self._on_feed_started = on_feed_started
        self._requested_terminal_outcome: Optional[str] = None
        self.terminal_outcome: Optional[str] = None
        self.transport_closed = False
        # Lets the UI distinguish a remote close after real frame streaming
        # (continue visual outcome detection) from one before the game pass
        # ever became active (show the ordinary backend failure instead).
        self.feed_started = False
        self._outcome_capture_retained = False
        # The automatic pass supplies a UI-start probe cache here.  Keeping
        # this optional preserves the standalone drill's normal probe path.
        self._backend_opener = backend_opener
        self._aim: Any = None
        self._aim_suspended: Any = None
        # Only automatic live passes call ``prepare_auto_lie_mouse_entry``.
        # Standalone drills retain their direct API-answer behaviour.
        self._auto_lie_entry_cancel = threading.Event()
        self._auto_lie_entry_thread: Optional[threading.Thread] = None
        self._auto_lie_entry_lock = threading.Lock()
        self._auto_lie_entry_active = False
        self._auto_lie_entry_ready = True
        self._auto_lie_entry_pending_target: Optional[tuple[float, float]] = None
        self._auto_lie_entry_first_target_buffered = False
        self._target_smoother = AdaptiveTargetSmoother()
        self._sleep = sleep
        self._stop_request = threading.Event()
        self._lock = threading.Lock()
        self._running = False
        self.stats = TestStats()
        self.backend_note = ""
        self.key_source = ""
        self.log_folder = None
        self.accounting_event_id: Optional[str] = None
        # The UI may click the game's completion button only after a complete
        # frame-feed round.  A transport failure must leave that dialog alone.
        self.completed_successfully = False

    # ------------------------------------------------------------------ control
    def request_stop(self) -> None:
        self._stop_request.set()

    def request_terminal_outcome(self, outcome: str) -> bool:
        """Ask the streaming worker to end the round after a visual outcome."""

        if outcome not in {"success", "failed_marker_missing"}:
            raise ValueError(f"unsupported lie outcome: {outcome}")
        with self._lock:
            if self._requested_terminal_outcome is not None:
                return False
            self._requested_terminal_outcome = outcome
            self.terminal_outcome = outcome
            return True

    def release_outcome_capture(self) -> None:
        """Release the shared frame stream retained after a remote close."""

        with self._lock:
            if not self._outcome_capture_retained:
                return
            self._outcome_capture_retained = False
        if self._on_capture_stop is not None:
            try:
                self._on_capture_stop()
            except Exception:
                LOG.warning("api test: could not release retained outcome capture", exc_info=True)

    def set_on_backend_ready(self, callback: Optional[Callable[[], Optional[str]]]) -> None:
        """Install the non-blocking handshake lifecycle hook before start."""

        self._on_backend_ready = callback

    def set_feed_start_from_detection(self, detected_at: float) -> None:
        """Start feeding at ``detected_at + await_seconds``, never later on purpose."""

        self._feed_start_deadline = float(detected_at) + self.await_seconds

    def _sleep_or_stop(self, seconds: float) -> bool:
        """Wait for a visual settle period, but let Esc end it immediately."""

        if seconds <= 0:
            return not (self._stop_request.is_set() or self.stop_event.is_set())
        if self._sleep is not time.sleep:
            self._sleep(float(seconds))
            return not (self._stop_request.is_set() or self.stop_event.is_set())
        deadline = time.monotonic() + float(seconds)
        while True:
            if self._stop_request.is_set() or self.stop_event.is_set():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            self._stop_request.wait(min(0.05, remaining))

    def set_key(self, key: str) -> None:
        """The panel's 密钥 button: an empty key means "use the local mimic"."""

        self.key = str(key or "").strip()

    def set_seconds(self, seconds: float) -> None:
        self.duration = max(1.0, min(60.0, float(seconds)))

    def _await_ticks(self, total_ticks: int, log: Optional[RunLog] = None) -> int:
        """How many ticks to run WITHOUT feeding: the AWAIT_SECOND_WINDOW wait.

        Identical rule to the video drill (``api_lie_video.VideoDrillWorker._await_ticks``): the session
        is already open while we wait, and 2.7.0 §4.1 kicks a session that stays ``idle_no_frame_sec``
        (10 s) without a valid frame, so a wait that big is clamped to just under that limit and the
        clamp is recorded in the run log instead of failing silently.
        """

        wanted = max(0, int(round(self.await_seconds * self.fps)))
        if wanted >= total_ticks:
            wanted = max(0, total_ticks - 1)          # always leave at least one frame to feed
        try:
            from api_lie_video import IDLE_NO_FRAME_SEC, IDLE_SAFE_SECONDS
        except Exception:                             # pragma: no cover - constants only
            return wanted
        limit = int(IDLE_SAFE_SECONDS * self.fps)
        if wanted > limit:
            if log is not None:
                log.connection("await clamped to stay inside the idle rule",
                               asked_seconds=self.await_seconds,
                               used_seconds=round(limit / self.fps, 1),
                               idle_no_frame_sec=IDLE_NO_FRAME_SEC)
            wanted = limit
        return wanted

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def _report(self, state: str, detail: str = "") -> None:
        if state == "failed":
            LOG.error("api test failed: %s", detail or "(no detail)")
        else:
            LOG.info("api test %s%s", state, f": {detail}" if detail else "")
        try:
            self.results.put_nowait((state, detail))
        except queue.Full:
            LOG.warning("api test result dropped: %s", state)

    # ------------------------------------------------------------------ plumbing
    def _capture(self):
        """One screenshot of the whole game window -> (BGR, screen rect)."""

        if self._capture_fn is not None:
            frame, rect = self._capture_fn()
            return frame, rect
        try:
            from capture_worker import capture_window

            image, rect = capture_window(self.window_title)
        except Exception:
            LOG.warning("api test: capture failed", exc_info=True)
            return None, (0, 0, 0, 0)
        import numpy as np

        return np.asarray(image)[:, :, ::-1].copy(), rect

    def _prepare_window(self) -> bool:
        sender = self.key_sender
        if sender is None:
            return True
        try:
            selected = sender.select_window()
        except Exception:
            LOG.exception("api test: window selection failed")
            self._report("failed", "选中游戏窗口时出错（详见 error.log）")
            return False
        if selected is False:
            self._report("failed", f"找不到游戏窗口 {self.window_title or '(title)'}")
            return False
        return True

    # ------------------------------------------------------------------ the mouse execution
    def _start_aim(self, image_width: int, image_height: int) -> None:
        """Own the cursor for this pass, so the API's answer is EXECUTED in the client."""

        if not self.aim_enabled or self._aim is not None:
            return
        try:
            from api_lie_video import aim_module, ensure_aim_path

            self._target_smoother = AdaptiveTargetSmoother(deadband=self.trajectory_settings["filter_deadband"], near_weight=self.trajectory_settings["near_weight"])
            ensure_aim_path()
            _aim = aim_module()
            self._aim = _aim.MouseAimController(
                int(image_width), int(image_height),
                # The automatic pass has already converted its API reply to a
                # physical screen point.  Follow it at 120 Hz with a bounded
                # accelerate/brake profile instead of the former one-hop cursor
                # jump.  A 2px settle band keeps an answered point still.
                max_speed_px_s=self.trajectory_settings["live_speed"] if self.new_trajectory_enabled else 2400.0,
                dead_band_px=self.trajectory_settings["live_deadband"] if self.new_trajectory_enabled else 2.0,
                confidence_threshold=0.0,
                target_stale_seconds=1.0,
                # MOTION IS LINEAR (operator 2026-11-23: "motion back to original
                # version, motion use linear").  The "human" profile and all of
                # its jitter/pause logic stay in MouseAimController - it is simply
                # not requested any more, so the cursor follows the original
                # bounded accelerate/brake path again.
                motion_profile="abcurves" if self.new_trajectory_enabled else "linear",
                target_delay_max_seconds=self.trajectory_settings["delay_ms"] / 1000.0 if self.new_trajectory_enabled else 0.0,
                trajectory_settings=self.trajectory_settings,
                acceleration_px_s2=9000.0,
                deceleration_px_s2=10000.0,
            )
            self._aim_suspended = _aim.claim_cursor(self._aim)
            self._aim.set_enabled(True, silent=True)
            LOG.warning("api test: 鼠标执行已开启 - the API's answer is driven into the client "
                        "(captured image %dx%d)", image_width, image_height)
            self._report("aim", "鼠标执行已开启：按 API 返回的坐标移动鼠标")
        except Exception:
            LOG.exception("api test: the mouse aim could not be started")
            self._aim = None

    @staticmethod
    def _capture_point_to_screen(
        window_rect: object,
        image_width: int,
        image_height: int,
        client_x: float,
        client_y: float,
    ) -> tuple[float, float] | None:
        """Convert a captured-client pixel into one physical desktop point.

        GDI's bitmap dimensions and Windows' client rectangle are normally the
        same.  On a DPI-virtualised process they may differ, however.  Keep the
        v1.2.104 proportional mapping, but calculate it once so the cursor,
        overlay and log cannot disagree about the target.
        """

        if not isinstance(window_rect, tuple) or len(window_rect) != 4:
            return None
        left, top, right, bottom = (float(value) for value in window_rect)
        width = right - left
        height = bottom - top
        if width <= 0.0 or height <= 0.0 or image_width <= 0 or image_height <= 0:
            return None
        return (
            left + float(client_x) * width / float(image_width),
            top + float(client_y) * height / float(image_height),
        )

    def _push_aim(
        self,
        screen_x: float,
        screen_y: float,
    ) -> None:
        """Follow an API target after the optional live-pass introduction."""

        if not self.aim_enabled:
            return
        with self._auto_lie_entry_lock:
            if self.new_trajectory_enabled:
                screen_x, screen_y = self._target_smoother.update(screen_x, screen_y)
            if self._auto_lie_entry_active and not self._auto_lie_entry_ready:
                # The first result can arrive while the cursor is still moving
                # through the selected edge/centre path.  Keep only the latest
                # point: older 5-fps answers must never be replayed afterwards.
                self._auto_lie_entry_pending_target = (
                    float(screen_x), float(screen_y),
                )
                if not self._auto_lie_entry_first_target_buffered:
                    self._auto_lie_entry_first_target_buffered = True
                    LOG.info(
                        "api test: first API mouse target buffered until "
                        "the human entry path reaches its centre point"
                    )
                return
        self._push_aim_target(float(screen_x), float(screen_y), state="api")

    def _push_aim_target(self, screen_x: float, screen_y: float, *, state: str) -> None:
        """Send one already DPI-scaled physical point to the smooth controller."""

        if not self.aim_enabled:
            return
        if self._aim is None:
            # The controller still needs nominal dimensions at construction,
            # even though this automatic path now supplies physical points.
            self._start_aim(1, 1)
        if self._aim is None:
            return
        try:
            # Do not remap a physical point through a client rectangle again.
            # The dedicated auto-lie profile follows it smoothly; each fresh
            # server answer replaces the prior target before the next 120 Hz
            # movement tick, so an obsolete path is never completed.
            self._aim.push_screen_target(
                float(screen_x), float(screen_y), 1.0, state, immediate=False
            )
        except Exception:
            LOG.debug("api test: the aim push failed", exc_info=True)

    @staticmethod
    def _valid_screen_rect(value: object) -> Optional[tuple[float, float, float, float]]:
        """Normalize a captured client rectangle without assuming 1366x768."""

        if not isinstance(value, tuple) or len(value) != 4:
            return None
        try:
            left, top, right, bottom = (float(part) for part in value)
        except (TypeError, ValueError):
            return None
        if right - left < 40.0 or bottom - top < 40.0:
            return None
        return left, top, right, bottom

    def prepare_auto_lie_mouse_entry(self, window_rect: object) -> bool:
        """Start the one-off human cursor entry for an automatic live pass.

        This is intentionally callable before ``Thread.start()``.  The UI
        invokes it immediately after the grey-square event is accepted, while
        this worker's backend handshake is still pending.  It owns the same
        controller later used for server answers, so no second controller can
        fight for the cursor during the hand-off.
        """

        if not self.aim_enabled:
            return False
        rect = self._valid_screen_rect(window_rect)
        if rect is None:
            LOG.info("api test: auto-lie mouse entry skipped; no usable client rectangle")
            return False
        with self._auto_lie_entry_lock:
            if self._auto_lie_entry_active:
                return True
            self._auto_lie_entry_active = True
            self._auto_lie_entry_ready = False
            self._auto_lie_entry_pending_target = None
            self._auto_lie_entry_first_target_buffered = False
            self._auto_lie_entry_cancel.clear()
        # Physical screen targets do not need capture dimensions.  Starting
        # with 1x1 only satisfies the controller constructor and claims the
        # exclusive cursor before the connection handshake begins.
        self._start_aim(1, 1)
        if self._aim is None:
            with self._auto_lie_entry_lock:
                self._auto_lie_entry_active = False
                self._auto_lie_entry_ready = True
            return False
        thread = threading.Thread(
            target=self._run_auto_lie_mouse_entry,
            args=(rect,),
            name="auto-lie-mouse-entry",
            daemon=True,
        )
        self._auto_lie_entry_thread = thread
        thread.start()
        return True

    def _run_auto_lie_mouse_entry(
        self,
        rect: tuple[float, float, float, float],
    ) -> None:
        """Delay, enter via a random edge, then hold in the central 20% square."""

        left, top, right, bottom = rect
        width, height = right - left, bottom - top
        rng = random.SystemRandom()
        inset = min(18.0, max(5.0, min(width, height) * 0.015))
        span_x_low, span_x_high = left + inset, right - inset
        span_y_low, span_y_high = top + inset, bottom - inset
        edge = rng.choice(("top", "right", "bottom", "left"))
        if edge == "top":
            edge_target = (rng.uniform(span_x_low, span_x_high), top + inset)
        elif edge == "right":
            edge_target = (right - inset, rng.uniform(span_y_low, span_y_high))
        elif edge == "bottom":
            edge_target = (rng.uniform(span_x_low, span_x_high), bottom - inset)
        else:
            edge_target = (left + inset, rng.uniform(span_y_low, span_y_high))
        centre_target = (
            rng.uniform(left + width * 0.40, left + width * 0.60),
            rng.uniform(top + height * 0.40, top + height * 0.60),
        )
        delay = rng.uniform(
            AUTO_LIE_ENTRY_DELAY_MIN_SECONDS,
            AUTO_LIE_ENTRY_DELAY_MAX_SECONDS,
        )
        LOG.info(
            "api test: auto-lie human mouse entry prepared: delay=%.2fs "
            "edge=%s edge_target=(%.0f,%.0f) centre_target=(%.0f,%.0f)",
            delay, edge, edge_target[0], edge_target[1],
            centre_target[0], centre_target[1],
        )
        try:
            if self._auto_lie_entry_cancel.wait(delay):
                return
            self._drive_auto_lie_entry_target(
                edge_target, "auto-lie-entry-edge", AUTO_LIE_ENTRY_EDGE_TIMEOUT_SECONDS,
            )
            if self._auto_lie_entry_cancel.is_set():
                return
            self._drive_auto_lie_entry_target(
                centre_target, "auto-lie-entry-centre", AUTO_LIE_ENTRY_CENTER_TIMEOUT_SECONDS,
            )
        finally:
            with self._auto_lie_entry_lock:
                self._auto_lie_entry_ready = True
                self._auto_lie_entry_active = False
                pending = self._auto_lie_entry_pending_target
                self._auto_lie_entry_pending_target = None
            if not self._auto_lie_entry_cancel.is_set() and pending is not None:
                LOG.info("api test: applying buffered first API mouse target after entry path")
                self._push_aim_target(pending[0], pending[1], state="api")

    def _drive_auto_lie_entry_target(
        self,
        target: tuple[float, float],
        state: str,
        timeout: float,
    ) -> None:
        """Keep an entry target fresh until reached or its short bounded timeout."""

        deadline = time.monotonic() + max(0.1, float(timeout))
        while not self._auto_lie_entry_cancel.is_set():
            self._push_aim_target(target[0], target[1], state=state)
            cursor = None
            try:
                cursor = self._aim._read_cursor() if self._aim is not None else None
            except Exception:
                pass
            if cursor is not None:
                dx, dy = target[0] - cursor[0], target[1] - cursor[1]
                if (dx * dx + dy * dy) ** 0.5 <= AUTO_LIE_ENTRY_SETTLE_PX:
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                LOG.info("api test: %s timed out; advancing entry path", state)
                return
            self._auto_lie_entry_cancel.wait(
                min(AUTO_LIE_ENTRY_REFRESH_SECONDS, remaining)
            )

    def _stop_aim(self) -> None:
        self._auto_lie_entry_cancel.set()
        if self._aim is None:
            return
        try:
            self._aim.close()
        except Exception:
            LOG.debug("api test: aim close failed", exc_info=True)
        try:
            from api_lie_video import aim_module, ensure_aim_path

            ensure_aim_path()
            aim_module().release_cursor(self._aim_suspended)
        except Exception:
            LOG.debug("api test: cursor release failed", exc_info=True)
        self._aim = None
        self._aim_suspended = None

    def _open_backend(self, log=None):
        """Build the connection through the shared step (probe -> choose port -> handshake).

        Returns ``(client, note, mimic)``; raises :class:`BackendError` with a panel-ready
        message.  Everything attempted lands in the connection log.
        """

        if self._backend_opener is not None:
            return self._backend_opener(log)
        session = open_backend(
            key=self.key,
            host=self.host,
            ports=self.ports,
            transport=self.transport,
            frame_standard=self.fps,
            use_mimic=self.use_mimic,
            log=log,
            client_info="maple_assistant_test",
        )
        self.key_source = session.key_source
        return session.client, session.note, session.mimic

    # ------------------------------------------------------------------ the drill
    def run(self) -> None:
        with self._lock:
            if self._running:
                self._report("failed", "测试已在运行")
                return
            self._running = True
        self._stop_request.clear()
        self.completed_successfully = False
        self.transport_closed = False
        self.feed_started = False
        with self._lock:
            self._requested_terminal_outcome = None
            self.terminal_outcome = None
            self._outcome_capture_retained = False
        if self._on_capture_start is not None:
            try:
                self._on_capture_start()
            except Exception:
                LOG.warning("api test: could not enable shared capture", exc_info=True)
        client = None
        mimic = None
        log = RunLog(name="apitest_drill")
        self.log_folder = log.folder
        try:
            self.stats = TestStats()
            if not self._prepare_window():
                return
            self._report("backend", "正在连接后端…")
            log.connection("drill start", window=self.window_title or "(none)",
                           fps=self.fps, seconds=self.duration, transport=self.transport,
                           await_seconds=self.await_seconds)
            # Connect FIRST, exactly like the video drill: the handshake and the session are ready while
            # the lie window is still coming up, so the picture push starts the instant its content is
            # there.  The wait is clamped below the service's idle_no_frame_sec (see _await_ticks).
            try:
                client, note, mimic = self._open_backend(log)
            except BackendError as exc:
                log.connection("backend unavailable", error=str(exc))
                log.summary({"outcome": "failed", "error": str(exc)})
                log.close()
                self._report("failed", str(exc))
                return
            self.backend_note = str(note)
            self._report("backend", f"{note}")
            # The desktop accounting lifecycle starts at a ready WebSocket
            # handshake, before visual settle / the first RTF1 upload.  The
            # callback only persists and queues background work; it never
            # touches the live capture or cursor path.
            if self._on_backend_ready is not None:
                try:
                    self.accounting_event_id = self._on_backend_ready()
                except Exception:
                    LOG.warning("api test: handshake accounting setup failed", exc_info=True)

            # Open the socket before capturing the first image.  The shared
            # capture is already enabled, so this leaves the full visual
            # settle period available for endpoint connection/handshake.
            image, rect = self._capture()
            if image is None:
                self._report("failed", "无法截取游戏窗口")
                return
            # The red game border becomes visible only after the second
            # window finishes appearing.  Start with its safe preset box,
            # then replace it with the measured border immediately before
            # the first actual upload.
            box, roi_source = resolve_lie_roi_box(image)

            interval = 1.0 / self.fps
            active_seconds = max(interval, self.duration - self.await_seconds)
            feed_frames = max(1, int(round(active_seconds * self.fps)))
            # Automatic live takeover overlaps connection/handshake with the
            # visual settle period.  Its absolute deadline was calculated
            # from the detector timestamp, so a fast handshake waits only the
            # remainder and a slow handshake starts feeding immediately.  A
            # standalone drill has no absolute deadline and keeps its normal
            # post-handshake wait.
            now = time.monotonic()
            settle_deadline = (
                self._feed_start_deadline
                if self._feed_start_deadline is not None
                else now + self.await_seconds
            )
            remaining_settle = settle_deadline - now
            if self.outcome_controlled:
                # The first-stage detector already confirmed the grey square.
                # Two absent samples guard against a single missed capture.
                from lie_detector_worker import detect_lie_square
                from PIL import Image
                fallback = max(now, (self._feed_start_deadline or now) - self.await_seconds + 6.0)
                missing = 0
                LOG.info("auto-lie: first window confirmed; watching for disappearance")
                while time.monotonic() < fallback:
                    if self._stop_request.is_set() or self.stop_event.is_set() or self._requested_terminal_outcome:
                        return
                    current, _rect = self._capture()
                    if current is not None:
                        found = detect_lie_square(Image.fromarray(cv2.cvtColor(current, cv2.COLOR_BGR2RGB)))
                        missing = 0 if found else missing + 1
                        if missing >= 2:
                            LOG.info("auto-lie: first window disappeared; waiting 0.5s")
                            if not self._sleep_or_stop(0.5):
                                return
                            break
                    if not self._sleep_or_stop(0.2):
                        return
                else:
                    LOG.warning("auto-lie: first-window disappearance not confirmed; 6s fallback")
                remaining_settle = 0.0
            await_ticks = max(0, int(round(max(0.0, remaining_settle) * self.fps)))
            if self.outcome_controlled:
                if remaining_settle > 0:
                    plan = (
                        f"连接已建立；距测谎窗口出现满 {self.await_seconds:.1f} 秒"
                        f"还有 {remaining_settle:.1f} 秒，届时立即上传；"
                        "将在上传开始 10 秒后等待游戏成功/失败结果"
                    )
                else:
                    plan = (
                        f"连接已建立时已超过测谎窗口出现后 {self.await_seconds:.1f} 秒"
                        f"（已晚 {-remaining_settle:.1f} 秒）；现在立即上传；"
                        "将在上传开始 10 秒后等待游戏成功/失败结果"
                    )
            elif remaining_settle > 0:
                plan = (f"连接已建立，等待第二个窗口剩余 {remaining_settle:.1f} 秒后立即上传 "
                        f"{feed_frames} 帧 @ {self.fps:.0f} fps（{active_seconds:.0f} 秒）")
            else:
                late = -remaining_settle
                plan = (f"连接在第二个窗口等待期后才完成（晚 {late:.1f} 秒）；现在立即上传 "
                        f"{feed_frames} 帧 @ {self.fps:.0f} fps")
            self._report("start", f"{plan}，ROI={box}（{roi_source}）")
            # The cursor is claimed as soon as the session exists (the drill does the same), so the pass
            # owns the mouse before the window is even readable.
            if self.aim_enabled and self._aim is None:
                self._start_aim(image.shape[1], image.shape[0])
            if remaining_settle > 0:
                if not self._sleep_or_stop(remaining_settle):
                    self._report("stopped", "等待测谎窗口时收到停止请求")
                    return
            started = time.perf_counter()
            self.feed_started = True
            if self._on_feed_started is not None:
                try:
                    self._on_feed_started()
                except Exception:
                    LOG.warning("api test: feed-start callback failed", exc_info=True)
            self._report("feed_started", "数据推送已开始；10 秒后开始判断测谎结果")
            # The first upload is due now.  Later frames use the normal 5-fps
            # cadence; do not add an unnecessary first 200 ms tick.
            next_at = started - interval
            last_capture_saved = 0.0
            burst = Rtf1BurstSession(self.fps)
            next_frame_id = 1
            backpressure_since: Optional[float] = None
            last_backpressure_report = 0.0

            def process_burst_results() -> None:
                """Process every server answer already readable; never block capture."""

                nonlocal last_capture_saved
                for result in burst.poll(client):
                    frame_id = result.frame_id
                    frame, captured_image, captured_rect = result.context
                    answer = result.answer
                    point = parse_server_point(answer)
                    self.stats.results += 1
                    if point.quota_left is not None:
                        self.stats.quota_left = point.quota_left
                    log.detection({
                        "frame_id": frame_id, "jpeg_bytes": frame.byte_size,
                        "transport": "rtf1", "x": point.x, "y": point.y,
                        "x_main": point.x_main, "y_main": point.y_main,
                        "decision": point.decision, "api_ok": point.api_ok,
                        "api_skip_reason": point.api_skip_reason,
                        "timing_ms": point.timing_ms, "quota_left": point.quota_left,
                        "seconds_left": point.seconds_left,
                        "round_active": point.round_active,
                    })
                    line = f"{frame_id}: {frame.byte_size / 1024:.0f}KB RTF1"
                    if point.is_hold():
                        self.stats.holds += 1
                        line += " hold"
                    if point.x is not None and point.y is not None:
                        client_xy = point.to_client(frame.geometry)
                        screen_xy = self._capture_point_to_screen(
                            captured_rect,
                            captured_image.shape[1],
                            captured_image.shape[0],
                            client_xy[0],
                            client_xy[1],
                        )
                        if screen_xy is not None:
                            self._push_aim(screen_xy[0], screen_xy[1])
                        if self.aim_overlay is not None and screen_xy is not None:
                            try:
                                self.aim_overlay(int(round(screen_xy[0])),
                                                 int(round(screen_xy[1])))
                            except Exception:
                                LOG.debug("api test: the aim overlay failed", exc_info=True)
                        self.stats.last_screen = screen_xy
                        line += f" slot=({point.x:.0f},{point.y:.0f}) "
                        if screen_xy is None:
                            line += "screen=unavailable"
                        else:
                            line += f"screen=({screen_xy[0]:.0f},{screen_xy[1]:.0f})"
                    line += f" {point.decision}"
                    if point.timing_ms is not None:
                        line += f" {point.timing_ms:.0f}ms"
                    if point.quota_left is not None:
                        line += f" quota={point.quota_left}"
                    self._report("frame", line)
                    now = time.perf_counter()
                    if now - last_capture_saved >= CAPTURE_EVERY_SECONDS:
                        last_capture_saved = now
                        path = self._save_annotated(captured_image, frame.geometry, point,
                                                    frame_id, log)
                        if path is not None:
                            self._report("capture", str(path))
            tick = 0
            local_recovery_used = False
            while self.outcome_controlled or tick < feed_frames:
                tick += 1
                if self._stop_request.is_set() or self.stop_event.is_set():
                    self._report("stopped", f"第 {tick} 帧前收到停止请求")
                    break
                with self._lock:
                    requested_outcome = self._requested_terminal_outcome
                if requested_outcome:
                    self._report("outcome", requested_outcome)
                    break
                next_at += interval
                delay = next_at - time.perf_counter()
                if delay > 0:
                    if not self._sleep_or_stop(delay):
                        self._report("stopped", f"第 {tick} 帧前收到停止请求")
                        break
                process_burst_results()
                # Keep the server's advertised window full, but do not build
                # and repeatedly reject a new JPEG while it is draining.  A
                # frame ID must remain contiguous, so the next accepted
                # upload keeps the same ID.
                if not burst.has_capacity:
                    now = time.perf_counter()
                    if backpressure_since is None:
                        backpressure_since = now
                    stalled_for = now - backpressure_since
                    if stalled_for >= FRAME_RESULT_STALL_SECONDS:
                        raise ConnectionError(
                            "RTF1 后端 %.1f 秒未返回帧结果，已中止本次接管"
                            % stalled_for
                        )
                    if now - last_backpressure_report >= BACKPRESSURE_REPORT_SECONDS:
                        self._report(
                            "frame",
                            f"RTF1 队列已满，等待后端返回（{burst.pending_count}/"
                            f"{burst.max_in_flight}）",
                        )
                        last_backpressure_report = now
                    continue
                backpressure_since = None
                image, rect = self._capture()
                if image is None:
                    self.stats.failures += 1
                    self._report("failed", "截取游戏窗口失败")
                    break
                if roi_source != "red-border":
                    measured_box, measured_source = resolve_lie_roi_box(image)
                    if measured_source == "red-border":
                        box, roi_source = measured_box, measured_source
                        self._report("roi", f"已锁定红色测谎区域 ROI={box}")
                # The backend decides what picture it wants: the cloud protocol
                # needs the 372x248 slot, the local CT service documents the
                # lie3main big picture (745x496) and takes raw JPEG/PNG, so its
                # own byte caps do not apply either.
                build_frame = getattr(client, "build_frame", None) or build_slot_frame
                frame = build_frame(image, box, frame_id=next_frame_id,
                                    interval_sec=interval, window_rect=rect,
                                    quality=JPEG_QUALITY)
                if getattr(client, "protocol_caps", True):
                    ok, reason = check_caps(frame)
                    if not ok:
                        self.stats.failures += 1
                        self._report("frame", f"{next_frame_id}: 超过协议上限（{reason}）")
                        continue
                try:
                    submitted = burst.submit(client, frame_id=next_frame_id, jpeg=frame.jpeg,
                                             frame_interval_sec=interval,
                                             context=(frame, image, rect))
                except ConnectionError as exc:
                    # Only the local HTTP backend supports this recovery. A failed
                    # POST may have reached the server, so retry with a fresh
                    # capture instead of replaying the possibly processed image.
                    if not (self.outcome_controlled and self._backend_opener
                            and not getattr(client, "protocol_caps", True)
                            and not local_recovery_used):
                        raise
                    local_recovery_used = True
                    LOG.warning("local live takeover: frame request failed; retrying same session once: %s", exc)
                    self._report("reconnect", "本地测谎连接中断，正在重试当前会话")
                    if self._stop_request.is_set() or self.stop_event.is_set() or self._requested_terminal_outcome:
                        break
                    retry_image, retry_rect = self._capture()
                    if retry_image is None:
                        raise ConnectionError("local live recovery: capture unavailable") from exc
                    retry_frame = build_frame(retry_image, box, frame_id=next_frame_id,
                                              interval_sec=interval, window_rect=retry_rect,
                                              quality=JPEG_QUALITY)
                    try:
                        submitted = burst.submit(client, frame_id=next_frame_id, jpeg=retry_frame.jpeg,
                                                 frame_interval_sec=interval,
                                                 context=(retry_frame, retry_image, retry_rect))
                        LOG.info("local live takeover: same session recovered")
                    except ConnectionError:
                        if self._stop_request.is_set() or self.stop_event.is_set() or self._requested_terminal_outcome:
                            break
                        LOG.warning("local live takeover: same-session retry failed; rebuilding session")
                        self._report("reconnect", "当前会话重试失败，正在重建本地测谎会话")
                        client.close()
                        client = None
                        try:
                            client, note, mimic = self._open_backend(log)
                        except Exception as rebuild_exc:
                            raise ConnectionError(f"local session rebuild failed: {rebuild_exc}") from rebuild_exc
                        if self._stop_request.is_set() or self.stop_event.is_set() or self._requested_terminal_outcome:
                            break
                        burst.discard()
                        burst = Rtf1BurstSession(self.fps)
                        next_frame_id = 1
                        backpressure_since = None
                        next_at = time.perf_counter()
                        LOG.info("local live takeover: new session ready; resuming with next live frame")
                        self._report("reconnect", "本地测谎会话已重建")
                        continue
                if not submitted:
                    # This should only be possible if the negotiated window
                    # changed between the capacity check and send.  Keep the
                    # frame ID intact and let the next tick drain it.
                    continue
                self.stats.frames += 1
                self.stats.bytes_sent += frame.byte_size
                next_frame_id += 1
                # Evidence for a pass whose backend never answers: the frame we
                # SENT, throttled, saved with the ROI box.  Without this a backend
                # that returns nothing (the local service does that for a picture
                # it cannot recognise) left no screenshot at all - the operator's
                # "why no screenshot of auto lie?".
                sent_at = time.perf_counter()
                if sent_at - last_capture_saved >= CAPTURE_EVERY_SECONDS:
                    last_capture_saved = sent_at
                    path = self._save_annotated(image, frame.geometry, None,
                                               frame.frame_id, log)
                    if path is not None:
                        self._report("capture", str(path))

            # End the frame feed, then drain the bounded server window before
            # finishing the round.  The same worker remains the socket owner.
            drain_deadline = time.perf_counter() + max(1.5, interval * 4)
            while burst.pending_count and time.perf_counter() < drain_deadline:
                process_burst_results()
                if burst.pending_count:
                    time.sleep(0.02)
            if burst.pending_count:
                self.stats.failures += burst.pending_count
                self._report("frame", f"RTF1 结束时仍有 {burst.pending_count} 帧未回包")
                burst.discard()

            try:
                ended = client.end_round()
                LOG.info("api test: round_end -> %s", ended)
            except Exception:
                LOG.debug("api test: round_end failed", exc_info=True)
            log.summary({"outcome": "done", "backend": self.backend_note,
                         "await_seconds": self.await_seconds,
                         "skipped_before_feeding": await_ticks,
                         "stats": self.stats.describe(),
                         "quota_left": self.stats.quota_left,
                         "last_screen": self.stats.last_screen})
            log.close()
            self.completed_successfully = (
                not self.outcome_controlled
                or self.terminal_outcome == "success"
            )
            self._report("logs", str(log.folder))
            self._report("done", self.stats.describe())
        except ConnectionError as exc:
            # A server-side close is a failed takeover, not a completed lie
            # window.  In particular, do not let the caller press the game's
            # completion button merely because this thread has ended.
            LOG.warning("api test backend connection interrupted: %s", exc)
            try:
                log.connection("connection interrupted", error=str(exc))
                log.summary({"outcome": "connection_interrupted", "error": str(exc)})
            finally:
                log.close()
            self.transport_closed = True
            if self.outcome_controlled:
                self._report("transport_closed", f"后端主动关闭连接：{exc}")
            else:
                self._report("failed", f"后端连接中断：{exc}")
        except Exception as exc:
            LOG.exception("api test crashed")
            try:
                log.connection("crash", error=f"{type(exc).__name__}: {exc}")
                log.summary({"outcome": "crashed", "error": str(exc)})
            finally:
                log.close()
            self._report("failed", f"{type(exc).__name__}: {exc}")
        finally:
            try:
                log.close()
            except Exception:
                LOG.debug("api test: log close failed", exc_info=True)
            self._stop_aim()
            try:
                if client is not None:
                    client.close()
            except Exception:
                LOG.debug("api test: close failed", exc_info=True)
            try:
                if mimic is not None:
                    mimic.stop()
            except Exception:
                LOG.debug("api test: mimic stop failed", exc_info=True)
            retain_capture = (
                self.outcome_controlled
                and self.transport_closed
                and self.terminal_outcome is None
            )
            if retain_capture:
                with self._lock:
                    self._outcome_capture_retained = True
                LOG.info("api test: retaining shared capture for visual outcome after remote close")
            elif self._on_capture_stop is not None:
                try:
                    self._on_capture_stop()
                except Exception:
                    LOG.warning("api test: could not release shared capture", exc_info=True)
            with self._lock:
                self._running = False

    def _save_annotated(self, image, geometry, point: ServerPoint, frame_id: int,
                        log=None) -> Optional[Path]:
        """The frame with the ROI box and the answered position drawn on it.

        Written into the run folder (``frames/``) when a log is given, so one drill is one
        self-contained folder.
        """

        canvas = image.copy()
        left, top, width, height = geometry.box
        cv2.rectangle(canvas, (left, top), (left + width, top + height), (0, 255, 255), 2)
        if point is not None and point.x is not None and point.y is not None:
            client_xy = point.to_client(geometry)
            cv2.drawMarker(canvas, (int(round(client_xy[0])), int(round(client_xy[1]))),
                           (0, 0, 255), cv2.MARKER_CROSS, 26, 2)
        label = f"api test frame {frame_id}"
        if point is not None and point.x is not None:
            label += f"  slot({point.x:.0f},{point.y:.0f}) {point.decision}"
        elif point is not None:
            # The backend answered without a point: say so on the evidence itself,
            # that is what the operator needs to see in the saved picture.
            label += f"  no point ({point.decision or 'no result'})"
        cv2.putText(canvas, label, (left, max(24, top - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(canvas, label, (left, max(24, top - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (0, 255, 255), 2, cv2.LINE_AA)
        if log is not None:
            return log.save_frame(canvas, frame_id)
        return save_screenshot(self._out_dir / f"api_test_{frame_id:04d}",
                               canvas, quality=95)


__all__ = ["ApiLieTestWorker", "TestStats", "DEFAULT_FPS", "DEFAULT_SECONDS"]
