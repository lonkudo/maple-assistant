"""测试api (video): play a video, send it to the real backend at 5 fps, aim and draw on it.

The drill the 测试api button runs:

    pick a video -> open a window showing it (1366x768 preset, focused) -> for every 200 ms:
        read the frame -> crop the ROI (310,118,745,496) -> 372x248 -> jpeg90 -> base64
        -> RTF1 WebSocket binary packet -> frame_result -> map the answer into our pixels
        -> move the real cursor to it (inside the window's picture only)
        -> draw the ROI, the answer and the aim on the frame -> show it -> log the frame
    ... until the run length is reached, then round_end + summary + logs.

The preview deliberately preserves the source video's native pixel size.  The window hands the drill
the **screen rectangle the picture actually occupies** (`widget_image_region`), and `RoiGeometry`
maps source pixels onto it linearly - so `to_screen()` is the real cursor position and a
`MouseAimController` created for that source size moves the cursor onto the same pixel.

Everything goes into one run folder (autolie_api.logs.RunLog): connection.log, detection.jsonl,
summary.json, frames/.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from image_io import VideoCapture as SafeVideoCapture

from autolie_api.connect import BackendError, open_backend
from autolie_api.intergration import (
    JPEG_QUALITY,
    build_slot_frame,
    check_caps,
    lie_roi_box,
    parse_server_point,
)
from autolie_api.logs import RunLog
from autolie_api.mock_backend import detect_bright_blob
from lie_roi_geometry import resolve_lie_roi_box
from target_smoothing import AdaptiveTargetSmoother

LOG = logging.getLogger("api_auto_lie")
ROOT = Path(__file__).resolve().parent


def aim_module():
    """The ``mouse_aim_controller`` module (公共入口: the automatic api pass uses it too).

    The automatic 自动过测谎 pass executes the API's answer with the same controller the video drill
    uses, so it needs the same import dance.
    """

    return _aim_module()


def _aim_module():
    """Import ``mouse_aim_controller`` in either layout -> the module.

    The release copies ``target_tracker/mouse_aim_controller.py`` to the package root; the repository
    keeps it inside ``target_tracker/``.  Importing it plainly therefore worked only in the built
    package, and the video drill failed with `No module named 'mouse_aim_controller'` when it ran from
    the repository (measured: the operator's local run - "it can't open video now").
    """

    import importlib
    import sys

    ensure_aim_path()
    try:
        return importlib.import_module("mouse_aim_controller")
    except ImportError:
        pass
    try:
        return importlib.import_module("target_tracker.mouse_aim_controller")
    except ImportError:
        tracker_package = ROOT / "target_tracker"
        if (tracker_package / "__init__.py").is_file():
            raise
        # A plain folder without __init__.py: import it as a top-level module by path.
        sys.path.insert(0, str(tracker_package))
        return importlib.import_module("mouse_aim_controller")


def ensure_aim_path() -> None:
    """Put the bundled ``target_tracker`` folder on sys.path for mouse_aim_controller.

    The app already does this for the local lie pass, but the video drill must work when it is
    driven on its own too (a standalone harness): without the path the aim import raises, the
    drill silently runs without moving the mouse, and the cursor reads come back None.
    """

    import sys

    tracker = ROOT / "target_tracker"
    if tracker.is_dir() and str(tracker) not in sys.path:
        sys.path.insert(0, str(tracker))

DEFAULT_FPS = 5.0
# Temporary experiment: probe local service once per second during video tests.
LOCAL_HEALTH_PROBE_EXPERIMENT = False
DEFAULT_SECONDS = 30.0
# AWAIT_SECOND_WINDOW: after the lie popup is triggered the *real* lie window (the second window)
# needs a moment before its content is on screen.  Frames sent before that carry the previous
# screen (measured on the operator's clip: the first 16 frames were one frozen image and the
# service answered abandon_frame_hold for every one of them; its real content only appeared ~3.2 s
# in), so feeding starts only after this wait - and the session is opened only then, because
# 2.7.0 §4.1 kicks a session that stays 10 s without a valid frame.
AWAIT_SECOND_WINDOW_SEC = 3.0
# The service's own limit (measured handshake_ack: idle_no_frame_sec = 10); we stay a step under it.
IDLE_NO_FRAME_SEC = 10.0
IDLE_SAFE_SECONDS = IDLE_NO_FRAME_SEC - 2.0
# A video drill keeps its source pixels intact.  ``build_slot_frame`` derives
# the protocol's fixed 372x248 ROI from whichever client/video size it gets,
# so 1080x768 recordings do not need to be enlarged to 1366x768 first.
ROI_CLIENT = (1366, 768)
ANNOTATED_EVERY_SECONDS = 2.0
CLIP = "api_lie_video"


# --------------------------------------------------------------------------------- window
class VideoDrillWindow:
    """The Tk window that shows the video.  All methods must run on the UI thread."""

    def __init__(self, root: Any, title: str, *, on_close: Optional[Callable[[], None]] = None,
                 on_toggle_mouse: Optional[Callable[[bool], None]] = None,
                 on_toggle_pause: Optional[Callable[[bool], None]] = None) -> None:
        import tkinter as tk
        from PIL import Image, ImageTk

        self._tk = tk
        self._Image = Image
        self._ImageTk = ImageTk
        self.top = tk.Toplevel(root)
        self.top.title(title)
        self.top.configure(bg="#171717")
        self.top.protocol("WM_DELETE_WINDOW", lambda: self._request_close(on_close))
        self.label = tk.Label(self.top, bg="#171717", fg="white",
                              text="正在打开视频……", font=("Microsoft YaHei UI", 13))
        self.label.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        controls = tk.Frame(self.top, bg="#242424")
        controls.pack(fill=tk.X)
        self.pause_button = tk.Button(controls, text="暂停（空格）", width=14,
                                      command=self._toggle_pause)
        self.pause_button.pack(side=tk.LEFT, padx=6, pady=6)
        self.mouse_button = tk.Button(controls, text="鼠标跟随：开（F8）", width=20,
                                      command=self._toggle_mouse)
        self.mouse_button.pack(side=tk.LEFT, padx=4, pady=6)
        tk.Button(controls, text="退出（Esc）", width=12,
                  command=lambda: self._request_close(on_close)).pack(side=tk.LEFT, padx=4)
        self.status = tk.StringVar(value="准备中……")
        tk.Label(controls, textvariable=self.status, anchor="w", bg="#242424", fg="white",
                 justify="left").pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        self._photo = None
        self._image_size = (0, 0)
        self._on_toggle_mouse = on_toggle_mouse
        self._on_toggle_pause = on_toggle_pause
        self._paused = False
        self._mouse_on = True
        self._native_size_applied = False
        self.top.bind("<Escape>", lambda _event: self._request_close(on_close))
        self.top.bind("q", lambda _event: self._request_close(on_close))
        self.top.bind("<space>", lambda _event: self._toggle_pause())
        self.top.bind("m", lambda _event: self._toggle_mouse())
        self.focus()

    # ---- lifecycle
    def focus(self) -> None:
        """Bring the window forward and give it focus, so mouse input belongs to it."""

        try:
            self.top.deiconify()
            self.top.lift()
            self.top.attributes("-topmost", True)
            self.top.focus_force()
        except Exception:
            LOG.debug("video window focus failed", exc_info=True)

    def is_focused(self) -> bool:
        """True while this window owns the keyboard focus inside our application."""

        try:
            return self.top.focus_displayof() is not None
        except Exception:
            return False

    def _request_close(self, callback: Optional[Callable[[], None]]) -> None:
        try:
            self.top.attributes("-topmost", False)
        except Exception:
            pass
        if callback is not None:
            callback()
        self.close()

    def close(self) -> None:
        try:
            self.top.destroy()
        except Exception:
            LOG.debug("video window already closed", exc_info=True)

    @property
    def is_open(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except Exception:
            return False

    # ---- display
    def update_frame(self, frame_bgr: np.ndarray, hud: str = "") -> None:
        """Show one frame at its native source size.

        The viewer window may be smaller than the video on compact displays,
        but the image itself must never be resampled to fit that window: the
        visual target, API ROI and cursor mapping all stay in the video's own
        pixel space.
        """

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = self._Image.fromarray(rgb)
        self._image_size = image.size
        self._photo = self._ImageTk.PhotoImage(image)
        self.label.configure(image=self._photo, text="")
        if not self._native_size_applied:
            # Request the video's real dimensions once.  Windows may clip a
            # very large viewer to the desktop, but Tk must never resample the
            # picture merely to make it fit the viewer's current size.
            self.top.update_idletasks()
            self.top.geometry(f"{self.top.winfo_reqwidth()}x{self.top.winfo_reqheight()}")
            self._native_size_applied = True
        if hud:
            self.status.set(hud)

    def image_region(self) -> Optional[tuple[int, int, int, int]]:
        """The screen rectangle the picture occupies (None while it is not displayed)."""

        widget_image_region = _aim_module().widget_image_region

        width, height = self._image_size
        if width <= 0 or height <= 0:
            return None
        return widget_image_region(self.label, width, height)

    def set_status(self, text: str) -> None:
        try:
            self.status.set(text)
        except Exception:
            LOG.debug("video window status update failed", exc_info=True)

    def replay_cursor_trace(self, points, source_size):
        """Animate recorded cursor positions at their original timing; never move the mouse."""
        width, height = source_size
        width, height = max(1, int(width)), max(1, int(height))
        canvas = np.zeros((height, width, 3), dtype=np.uint8)
        self.pause_button.configure(state="disabled")
        self.mouse_button.configure(state="disabled")
        if not points:
            self.update_frame(canvas, "没有可回放的光标轨迹；按 Esc 关闭")
            return
        start = time.monotonic()
        first_time = points[0][0]
        index = 0
        previous = None

        def tick():
            nonlocal index, previous
            if not self.is_open:
                return
            elapsed = time.monotonic() - start
            while index < len(points) and points[index][0] - first_time <= elapsed:
                _, x, y = points[index]
                point = (max(0, min(width - 1, int(round(x * width)))),
                         max(0, min(height - 1, int(round(y * height)))))
                if previous is None:
                    cv2.circle(canvas, point, 2, (0, 0, 255), -1)
                else:
                    cv2.line(canvas, previous, point, (0, 0, 255), 2, cv2.LINE_AA)
                previous = point
                index += 1
            finished = index >= len(points)
            self.update_frame(canvas, "光标轨迹回放完成；按 Esc 关闭" if finished else "正在回放光标轨迹；按 Esc 关闭")
            if not finished:
                self.top.after(16, tick)
        tick()

    def set_mouse_enabled(self, enabled: bool) -> None:
        self._mouse_on = bool(enabled)
        try:
            self.mouse_button.configure(
                text=f"鼠标跟随：{'开' if self._mouse_on else '关'}（F8）")
        except Exception:
            LOG.debug("mouse button update failed", exc_info=True)

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        try:
            self.pause_button.configure(text="继续（空格）" if self._paused else "暂停（空格）")
        except Exception:
            LOG.debug("pause button update failed", exc_info=True)

    # ---- buttons
    def _toggle_pause(self) -> None:
        self.set_paused(not self._paused)
        if self._on_toggle_pause is not None:
            self._on_toggle_pause(self._paused)

    def _toggle_mouse(self) -> None:
        self.set_mouse_enabled(not self._mouse_on)
        if self._on_toggle_mouse is not None:
            self._on_toggle_mouse(self._mouse_on)


# --------------------------------------------------------------------------------- worker
class VideoDrillWorker(threading.Thread):
    """Play a video to the backend at 5 fps and aim on it.  One drill = one thread."""

    def __init__(
        self,
        *,
        video: Path,
        results: "queue.Queue[tuple[str, str]]",
        display: "queue.Queue[tuple[np.ndarray, str]]",
        stop_event: threading.Event,
        key: str = "",
        host: str = "",
        ports: tuple[int, ...] = (),
        seconds: float = DEFAULT_SECONDS,
        fps: float = DEFAULT_FPS,
        transport: str = "rtf1",
        use_mimic: bool = False,
        loop_video: bool = False,          # the operator's rule: if the video ends, it ends
        aim_enabled: bool = True,
        await_seconds: float = AWAIT_SECOND_WINDOW_SEC,
        log_folder: Optional[Path] = None,
        window_title: str = "",
        backend_opener: Optional[Callable[[Any], tuple[Any, str, Any]]] = None,
        local_health_experiment: bool = False,
    ) -> None:
        super().__init__(name="api-lie-video", daemon=True)
        self.video = Path(video)
        self.results = results
        self.display = display
        self.stop_event = stop_event
        self.key = str(key or "")
        self.host = str(host or "").strip()
        self.ports = tuple(int(port) for port in ports)
        self.seconds = max(1.0, float(seconds))
        self.fps = max(1.0, float(fps))
        # RTF1 keeps the JPEG as bytes inside one binary WebSocket message.
        # Base64 remains available only for an explicitly requested legacy run.
        self.transport = "rtf1" if str(transport).lower() == "rtf1" else "base64"
        self.use_mimic = bool(use_mimic)
        self.loop_video = bool(loop_video)
        self.aim_enabled = bool(aim_enabled)
        self.new_trajectory_enabled = True
        from trajectory_settings import DEFAULTS
        self.trajectory_settings = dict(DEFAULTS)
        self.await_seconds = max(0.0, float(await_seconds))
        self.window_title = str(window_title)
        self.log_folder = Path(log_folder) if log_folder is not None else None
        # 本地测谎: the same drill pointed at the CT partner API on 127.0.0.1:8765.
        # The opener returns ``(client, note, mimic)`` exactly like the vendor
        # ``open_backend`` session, so the drill body is backend-agnostic; None
        # keeps the cloud WebSocket path.
        self.backend_opener = backend_opener
        self.local_health_experiment = bool(local_health_experiment)

        self.stats: dict[str, Any] = {}
        self.log: Optional[RunLog] = None
        # set by the UI on every displayed frame: the picture's rectangle on screen
        self.image_rect: Optional[tuple[int, int, int, int]] = None
        self.paused = threading.Event()
        self.mouse_enabled = threading.Event()
        self.mouse_enabled.set()
        self._aim: Any = None
        self._target_smoother = AdaptiveTargetSmoother()
        self._suspended: list = []
        self.restore_cursor = True
        self._cursor_origin: Optional[tuple[float, float]] = None
        self._trace_lock = threading.Lock()
        self._cursor_trace = []
        self._trace_recording = True
        # Filled from the video header before the aiming session starts.  The
        # 1366x768 preset is only a safe fallback for malformed video files.
        self._source_size: tuple[int, int] = ROI_CLIENT
        self._stop_request = threading.Event()
        self._lock = threading.Lock()
        self._running = False

    # ---- control
    def request_stop(self) -> None:
        self._stop_request.set()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.paused.set()
        else:
            self.paused.clear()

    def set_mouse_enabled(self, enabled: bool) -> None:
        if enabled:
            self.mouse_enabled.set()
        else:
            self.mouse_enabled.clear()
        if self._aim is not None:
            try:
                self._aim.set_enabled(bool(enabled))
            except Exception:
                LOG.debug("aim enable failed", exc_info=True)

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def _report(self, state: str, detail: str = "") -> None:
        if state == "failed":
            LOG.error("api video drill failed: %s", detail or "(no detail)")
        else:
            LOG.info("api video drill %s%s", state, f": {detail}" if detail else "")
        try:
            self.results.put_nowait((state, detail))
        except queue.Full:
            LOG.warning("api video drill result dropped: %s", state)

    def _show(self, frame: np.ndarray, hud: str) -> None:
        try:
            while True:
                self.display.get_nowait()          # keep only the newest frame
        except queue.Empty:
            pass
        try:
            self.display.put_nowait((frame, hud))
        except queue.Full:
            pass

    # ---- the aim
    def _start_aim(self) -> None:
        if not self.aim_enabled:
            return
        ensure_aim_path()
        try:
            _aim = _aim_module()
            MouseAimController, claim_cursor = _aim.MouseAimController, _aim.claim_cursor
            self._target_smoother = AdaptiveTargetSmoother(deadband=self.trajectory_settings["filter_deadband"], near_weight=self.trajectory_settings["near_weight"])

            self._aim = MouseAimController(self._source_size[0], self._source_size[1],
                                           dead_band_px=self.trajectory_settings["video_deadband"] if self.new_trajectory_enabled else 6.0, confidence_threshold=0.0,
                                           max_speed_px_s=self.trajectory_settings["video_speed"] if self.new_trajectory_enabled else 2000.0,
                                           target_stale_seconds=1.0,
                                           motion_profile="abcurves" if self.new_trajectory_enabled else "linear",
                                           on_cursor_moved=self._record_cursor,
                                           target_delay_max_seconds=self.trajectory_settings["delay_ms"] / 1000.0 if self.new_trajectory_enabled else 0.0,
                                           trajectory_settings=self.trajectory_settings)
            self._suspended = claim_cursor(self._aim)
            self._aim.set_enabled(True, silent=True)
            self._report("aim", "鼠标跟随已开启（F8 关闭，鼠标只会在视频画面内移动）")
        except Exception:
            LOG.exception("api video drill: could not start the aim controller")
            self._aim = None

    def _stop_aim(self) -> None:
        if self._aim is None:
            return
        try:
            self._aim.close()
        except Exception:
            LOG.debug("aim close failed", exc_info=True)
        ensure_aim_path()
        try:
            release_cursor = _aim_module().release_cursor

            release_cursor(self._suspended)
        except Exception:
            LOG.debug("cursor release failed", exc_info=True)
        self._aim = None

    def _record_cursor(self, x, y, timestamp):
        rect = self.image_rect
        if not self._trace_recording or not self._usable_rect(rect):
            return
        left, top, right, bottom = rect
        nx, ny = (x - left) / (right - left), (y - top) / (bottom - top)
        if 0 <= nx <= 1 and 0 <= ny <= 1:
            with self._trace_lock:
                self._cursor_trace.append((float(timestamp), nx, ny))

    def cursor_trace_snapshot(self):
        with self._trace_lock:
            return list(self._cursor_trace), self._source_size

    @staticmethod
    def _usable_rect(rect: Optional[tuple[int, int, int, int]]) -> bool:
        """A picture rectangle we are willing to aim into.

        On the first ticks the Tk label may not be laid out yet and reports something like
        (-368, -255, 998, 513); aiming there flings the cursor to the wrong place (measured: one
        frame with a 753 px error).  A plausible rect is at least 400x300 and starts at x >= 0.
        """

        if rect is None:
            return False
        left, top, right, bottom = (int(value) for value in rect)
        return (right - left) >= 400 and (bottom - top) >= 300 and left >= 0 and top >= 0

    def _push_aim(self, client_x: float, client_y: float) -> None:
        if self._aim is None or not self.mouse_enabled.is_set():
            return
        rect = self.image_rect
        if not self._usable_rect(rect):
            return
        try:
            self._aim.set_region(*rect)
            smooth_x, smooth_y = (self._target_smoother.update(client_x, client_y)
                                  if self.new_trajectory_enabled else (client_x, client_y))
            self._aim.push_target(smooth_x, smooth_y, 1.0, "api")
        except Exception:
            LOG.debug("aim push failed", exc_info=True)

    @staticmethod
    def _cursor() -> Optional[tuple[float, float]]:
        """The real cursor position, through the aim module's own reader."""

        ensure_aim_path()
        try:
            read_cursor = _aim_module().read_cursor

            return read_cursor()
        except Exception:
            LOG.debug("cursor read failed", exc_info=True)
            return None

    # ---- drawing
    @staticmethod
    def _annotate(frame: np.ndarray, geometry, point, frame_id: int, hud: str) -> np.ndarray:
        canvas = frame.copy()
        left, top, width, height = geometry.box
        cv2.rectangle(canvas, (left, top), (left + width, top + height), (255, 255, 0), 2)
        if point is not None and point.x is not None and point.y is not None:
            cx, cy = point.to_client(geometry)
            cv2.drawMarker(canvas, (int(round(cx)), int(round(cy))), (0, 0, 255),
                           cv2.MARKER_CROSS, 30, 2)
            cv2.circle(canvas, (int(round(cx)), int(round(cy))), 14, (0, 0, 255), 1)
            aim = point.to_crop(geometry)
            ax, ay = int(round(left + aim[0])), int(round(top + aim[1]))
            cv2.circle(canvas, (ax, ay), 4, (0, 255, 0), -1)
        for index, line in enumerate(hud.split("\n")):
            origin = (left, max(20, top - 12) + index * 20)
            cv2.putText(canvas, line, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 4,
                        cv2.LINE_AA)
            cv2.putText(canvas, line, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1,
                        cv2.LINE_AA)
        return canvas

    # ---- the run
    def _await_ticks(self, total_ticks: int) -> int:
        """How many ticks to play without feeding, i.e. the AWAIT_SECOND_WINDOW wait.

        The session is already open while we wait, and 2.7.0 §4.1 kicks a session that stays
        ``idle_no_frame_sec`` (10 s) without a valid frame - so a wait that big would get us
        disconnected before the first frame.  Such a value is clamped to just under the limit and
        the clamp is recorded in the run log instead of failing silently.
        """

        wanted = max(0, int(round(self.await_seconds * self.fps)))
        if wanted >= total_ticks:
            wanted = max(0, total_ticks - 1)          # always leave at least one frame to feed
        limit = int(IDLE_SAFE_SECONDS * self.fps)
        if wanted > limit:
            if self.log is not None:
                self.log.connection("await clamped to stay inside the idle rule",
                                    asked_seconds=self.await_seconds,
                                    used_seconds=round(limit / self.fps, 1),
                                    idle_no_frame_sec=IDLE_NO_FRAME_SEC)
            wanted = limit
        return wanted

    def run(self) -> None:
        with self._lock:
            if self._running:
                self._report("failed", "测试已在运行")
                return
            self._running = True
        self._stop_request.clear()
        health_stop = threading.Event()
        health_thread = None
        # Unicode-safe: cv2.VideoCapture cannot open a Chinese install path.
        capture = SafeVideoCapture(self.video)
        client = None
        mimic = None
        self.log = RunLog(name=CLIP, folder=self.log_folder)
        log = self.log
        log.connection("video drill start", video=str(self.video), fps=self.fps,
                       seconds=self.seconds, loop_video=self.loop_video,
                       window=self.window_title or "(tk window)")
        try:
            if not capture.isOpened():
                log.connection("video could not be opened")
                self._report("failed", f"无法打开视频 {self.video.name}")
                return
            video_fps = capture.get(cv2.CAP_PROP_FPS) or 0.0
            total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            if source_width > 0 and source_height > 0:
                self._source_size = (source_width, source_height)
            playback_fps = max(1.0, float(video_fps) if video_fps else self.fps)
            log.connection("video info", fps=round(video_fps, 3), frames=total_frames,
                           duration_sec=(round(total_frames / video_fps, 1)
                                         if video_fps else None),
                           source_size=self._source_size)
            self._report("video", f"{self.video.name} · {total_frames} 帧 @ {video_fps:.1f} fps")
            interval = 1.0 / self.fps
            # The whole drill is the 时长 (30s by default) and the AWAIT_SECOND_WINDOW wait is part
            # of it: the lie event has just fired, we connect at once, wait for the second window,
            # then feed until the run is over (or until the video ends, whichever comes first).
            total_ticks = max(1, int(round(self.seconds * self.fps)))
            clip_capped = False
            if not self.loop_video and total_frames > 0:
                # The upload is sampled at 5 fps, but the preview follows the
                # source recording's clock.  A 30-fps recording must not
                # visibly play at one sixth of its natural speed.
                source_ticks = max(
                    1, int(round((total_frames / playback_fps) * self.fps))
                )
                capped = min(total_ticks, source_ticks)
                clip_capped = capped < total_ticks
                total_ticks = capped
            await_ticks = self._await_ticks(total_ticks)
            feed_ticks = max(1, total_ticks - await_ticks)

            # Connect FIRST, while the second window is still coming up, so the handshake and the
            # session are ready the moment there is something to send.  2.7.0 §4.1 gives a session
            # 10s without a valid frame, so the wait is clamped below that (see _await_ticks).
            handshake_started = time.perf_counter()
            try:
                client, note, mimic = self._open(log)
            except BackendError as exc:
                log.connection("backend unavailable", error=str(exc))
                log.summary({"outcome": "failed", "error": str(exc)})
                self._report("failed", str(exc))
                return
            handshake_ms = (time.perf_counter() - handshake_started) * 1000.0
            log.connection(
                "handshake ready before visual settle",
                transport=self.transport,
                handshake_ms=round(handshake_ms),
                no_frames_before_await=True,
            )
            self._report("backend", note)
            if self.local_health_experiment and LOCAL_HEALTH_PROBE_EXPERIMENT:
                def probe_health() -> None:
                    from local_lie_backend import probe_local_lie_service
                    LOG.info("local video health experiment started: 1 probe/second")
                    while not health_stop.is_set():
                        started_at = time.monotonic()
                        ok, detail = probe_local_lie_service(timeout=0.8)
                        LOG.info("local video health experiment: ok=%s elapsed=%.3fs %s",
                                 ok, time.monotonic() - started_at, detail)
                        health_stop.wait(max(0.0, 1.0 - (time.monotonic() - started_at)))
                    LOG.info("local video health experiment stopped")
                health_thread = threading.Thread(target=probe_health, name="local-video-health-experiment", daemon=True)
                health_thread.start()
            if self.aim_enabled:
                self._cursor_origin = self._cursor()
            self._start_aim()

            plan = (f"RTF1 握手已建立，先等 {self.await_seconds:.1f} 秒（第二个窗口）再上传 "
                    f"{feed_ticks} 帧 @ {self.fps:.0f} fps（{feed_ticks / self.fps:.0f} 秒）"
                    if await_ticks else
                    f"连接已建立，{feed_ticks} 帧 @ {self.fps:.0f} fps（{self.seconds:.0f} 秒）")
            roi_box = None
            roi_source = "preset"
            self._report("start", f"{plan}，ROI={lie_roi_box(*self._source_size)}")
            sent = answered = holds = misses = 0
            last_quota = None
            loops = 0
            deltas: list[float] = []
            truth_deltas: list[float] = []
            timings: list[float] = []
            started = time.perf_counter()
            playback_started = started
            next_tick = started
            source_frame_index = -1
            current_source_frame = None
            last_annotated = 0.0
            consecutive_misses = 0
            previous_screen: Optional[tuple[float, float]] = None
            round_frame_id = 0          # 2.7.0 §3: restarts at 1 for every round
            rounds = 1
            reconnects = 0
            ended_reason = "run finished"
            first_window_seen = False
            first_window_streak = 0
            missing_streak = 0
            disappear_at = None
            feed_started = False
            for tick in range(1, total_ticks + 1):
                if self._stop_request.is_set() or self.stop_event.is_set():
                    ended_reason = "stopped by the operator"
                    self._report("stopped", f"第 {tick} 帧前收到停止请求")
                    break
                next_tick += interval
                delay = next_tick - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                while self.paused.is_set() and not self._stop_request.is_set():
                    time.sleep(0.05)
                desired_source_index = int(
                    max(0.0, time.perf_counter() - playback_started) * playback_fps
                )
                if total_frames > 0 and self.loop_video:
                    desired_source_index %= total_frames
                    if desired_source_index < source_frame_index:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        source_frame_index = -1
                        loops += 1
                        log.connection("video looped", loop=loops, at_frame=tick)
                if total_frames > 0 and not self.loop_video and desired_source_index >= total_frames:
                    ended_reason = "video ended"
                    self._report("video-end", f"视频已结束（第 {tick} 帧），不循环")
                    break
                ok = True
                frame = current_source_frame
                while source_frame_index < desired_source_index:
                    ok, current_source_frame = capture.read()
                    source_frame_index += 1
                    if not ok:
                        break
                    frame = current_source_frame
                if not ok:
                    if not self.loop_video:
                        ended_reason = "video ended"
                        self._report("video-end", f"视频已结束（第 {tick} 帧），不循环")
                        break
                    loops += 1
                    capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    source_frame_index = -1
                    log.connection("video looped", loop=loops, at_frame=tick)
                    ok, current_source_frame = capture.read()
                    source_frame_index = 0
                    frame = current_source_frame
                    if not ok:
                        ended_reason = "video ended"
                        self._report("video-end", "视频无法继续读取")
                        break
                # Keep the original recording dimensions.  The shared ROI
                # geometry explicitly supports 1080x768 and other presets;
                # scaling here made the player visibly shrink the video and
                # put its displayed coordinate space out of sync with input.
                client_bgr = frame
                if roi_box is None or roi_source != "red-border":
                    candidate_box, candidate_source = resolve_lie_roi_box(client_bgr)
                    if roi_box is None or candidate_source == "red-border":
                        roi_box, roi_source = candidate_box, candidate_source
                        if candidate_source == "red-border":
                            self._report("roi", f"已锁定红色测谎区域 ROI={roi_box}")
                if not feed_started:
                    from lie_detector_worker import detect_lie_square
                    from PIL import Image
                    found = detect_lie_square(Image.fromarray(cv2.cvtColor(client_bgr, cv2.COLOR_BGR2RGB)))
                    first_window_streak = first_window_streak + 1 if found else 0
                    if first_window_streak >= 3 and not first_window_seen:
                        first_window_seen = True
                        self._report("first-window", "已检测到第一个窗口，等待消失")
                        log.connection("first window detected", tick=tick)
                    if first_window_seen:
                        missing_streak = 0 if found else missing_streak + 1
                        if missing_streak >= 2 and disappear_at is None:
                            disappear_at = time.perf_counter()
                            self._report("first-window", "第一个窗口已消失，等待 0.5 秒")
                            log.connection("first window disappeared", tick=tick)
                    elapsed = time.perf_counter() - started
                    if (disappear_at is not None and time.perf_counter() - disappear_at >= 0.5) or elapsed >= 6.0:
                        feed_started = True
                        if disappear_at is None:
                            log.connection("first window fallback", seconds=6.0)
                            self._report("first-window", "未确认窗口消失，6 秒后继续")
                    else:
                        hud = "已检测第一个窗口 · 等待消失" if first_window_seen else "正在检测第一个窗口"
                        self._show(client_bgr, hud)
                        continue
                if client is None:
                    # a reconnect that could not be rebuilt left us without a session: open one now
                    try:
                        client, note, mimic = self._open(log)
                    except BackendError as exc:
                        log.connection("backend unavailable", error=str(exc))
                        log.summary({"outcome": "failed", "error": str(exc)})
                        self._report("failed", str(exc))
                        break
                    self._report("backend", note)
                    if self.aim_enabled and self._cursor_origin is None:
                        self._cursor_origin = self._cursor()
                    self._start_aim()
                frame_id = round_frame_id + 1
                if round_frame_id == 0:
                    log.connection("feeding starts", after_await_seconds=self.await_seconds,
                                   at_tick=tick, feed_ticks=feed_ticks,
                                   since_start=round(time.perf_counter() - started, 2))
                round_frame_id += 1
                # Same rule as the single-frame drill: the backend owns the picture
                # format (cloud = 372x248 slot + caps, 本地测谎 = lie3main + no caps).
                build_frame = getattr(client, "build_frame", None) or build_slot_frame
                built = build_frame(client_bgr, roi_box, frame_id=round_frame_id,
                                     interval_sec=interval, window_rect=self.image_rect,
                                     quality=JPEG_QUALITY)
                if getattr(client, "protocol_caps", True):
                    caps_ok, caps_reason = check_caps(built)
                else:
                    caps_ok, caps_reason = True, ""
                if not caps_ok:
                    # keep §3 intact: a skipped frame must not leave a hole in the sequence
                    round_frame_id -= 1
                    misses += 1
                    log.detection({"frame_id": frame_id, "caps_ok": False,
                                   "caps_reason": caps_reason})
                    self._report("frame", f"{frame_id}: 超过协议上限（{caps_reason}）")
                    continue
                cursor_before = self._cursor()
                settled_delta = None
                if cursor_before is not None and previous_screen is not None:
                    settled_delta = (((cursor_before[0] - previous_screen[0]) ** 2
                                      + (cursor_before[1] - previous_screen[1]) ** 2) ** 0.5)
                    deltas.append(settled_delta)   # how well the cursor reached the last answer
                try:
                    if self.transport == "rtf1":
                        client.send_frame_rtf1(
                            round_frame_id, built.jpeg, frame_interval_sec=interval,
                        )
                    else:
                        client.send_frame_base64(
                            built.jpeg, frame_interval_sec=interval,
                            frame_id=round_frame_id,
                        )
                except (ConnectionError, ConnectionResetError, BrokenPipeError, OSError) as exc:
                    # the service reset the connection mid-round (WinError 10054 in the field):
                    # log it, open a new session and keep going instead of dying
                    log.connection("connection lost while sending", frame_id=frame_id,
                                   round_frame_id=round_frame_id, error=str(exc))
                    outcome = self._reconnect(log, client, mimic, str(exc))
                    if outcome is None:
                        break
                    client, mimic, note = outcome
                    reconnects += 1
                    rounds += 1
                    round_frame_id = 0
                    log.connection("reconnected", rounds=rounds, note=note)
                    self._report("reconnect", f"已重连（第 {rounds} 轮）：{note}")
                    continue
                sent += 1
                # Playback must never wait for the network.  The previous
                # request/response sequence waited up to 1.5 seconds here,
                # turning a normal recording into roughly one displayed frame
                # per second whenever the backend was busy.  Poll only what
                # is already ready; the next upload tick will collect a late
                # response.  The source-video clock above remains real time.
                try:
                    ready_answers = client.poll_results(timeout=0.001)
                    # ``poll_results`` retains replies for the synchronous
                    # compatibility API.  This worker owns the session and
                    # handles them immediately, so release that tiny cache.
                    for ready_answer in ready_answers:
                        try:
                            client._pending.pop(int(ready_answer.get("frame_id")), None)
                        except (AttributeError, TypeError, ValueError):
                            pass
                    answer = ready_answers[-1] if ready_answers else None
                except (ConnectionError, ConnectionResetError, BrokenPipeError, OSError) as exc:
                    log.connection("connection lost while reading", frame_id=frame_id,
                                   error=str(exc))
                    outcome = self._reconnect(log, client, mimic, str(exc))
                    if outcome is None:
                        break
                    client, mimic, note = outcome
                    reconnects += 1
                    rounds += 1
                    round_frame_id = 0
                    log.connection("reconnected", rounds=rounds, note=note)
                    self._report("reconnect", f"已重连（第 {rounds} 轮）：{note}")
                    continue
                if answer is None:
                    # A missing *immediate* response is normal in a pipelined
                    # WebSocket stream, not a failed frame.  Keep playing and
                    # show the current source frame at its natural speed.
                    log.detection({"frame_id": frame_id, "jpeg_bytes": built.byte_size,
                                   "answered": False, "awaiting_result": True})
                    self._show(
                        self._annotate(client_bgr, built.geometry, None, frame_id,
                                       f"frame {frame_id}  TRACKING"),
                        f"帧 {frame_id}/{feed_ticks}：传输中…",
                    )
                    continue
                consecutive_misses = 0
                answered += 1
                point = parse_server_point(answer)
                if point.quota_left is not None:
                    last_quota = point.quota_left
                if point.is_hold():
                    holds += 1
                client_xy = point.to_client(built.geometry)
                screen_xy = point.to_screen(built.geometry)
                if point.timing_ms is not None:
                    timings.append(float(point.timing_ms))
                self._push_aim(client_xy[0], client_xy[1])
                previous_screen = screen_xy
                cursor_after = self._cursor()
                delta = None
                if cursor_after is not None and screen_xy is not None:
                    delta = ((cursor_after[0] - screen_xy[0]) ** 2
                             + (cursor_after[1] - screen_xy[1]) ** 2) ** 0.5
                box_left, box_top, box_w, box_h = built.geometry.box
                roi_crop = client_bgr[box_top:box_top + box_h, box_left:box_left + box_w]
                blob = detect_bright_blob(roi_crop)      # local diagnostic, not our answer
                blob_slot = None
                if blob is not None:
                    # the crop is 745x496 (lie3main); the answer is in the 372x248 slot
                    blob_slot = (blob[0] / max(1e-6, built.geometry.scale_x),
                                 blob[1] / max(1e-6, built.geometry.scale_y))
                truth = None
                if blob_slot is not None and point.x is not None:
                    truth = (((point.x - blob_slot[0]) ** 2
                              + (point.y - blob_slot[1]) ** 2) ** 0.5)
                    truth_deltas.append(truth)
                hud = (f"frame {frame_id}  fid={point.frame_id}  {point.decision}\n"
                       f"slot ({point.x:.1f},{point.y:.1f})  client ({client_xy[0]:.0f},"
                       f"{client_xy[1]:.0f})  screen ({screen_xy[0]:.0f},{screen_xy[1]:.0f})\n"
                       f"{point.timing_ms or 0:.0f} ms  quota {point.quota_left}  "
                       f"cursor {('%.0fpx' % settled_delta) if settled_delta is not None else '-'}")
                annotated = self._annotate(client_bgr, built.geometry, point, frame_id, hud)
                self._show(annotated, f"帧 {frame_id}/{feed_ticks} · {point.decision} · "
                                      f"{point.timing_ms or 0:.0f} ms · quota {point.quota_left} · "
                                      f"光标偏差 "
                                      f"{('%.0fpx' % settled_delta) if settled_delta is not None else '-'}")
                log.detection({
                    "frame_id": frame_id, "jpeg_bytes": built.byte_size,
                    "base64_chars": built.base64_chars, "answered": True,
                    "x": point.x, "y": point.y, "x_main": point.x_main, "y_main": point.y_main,
                    "decision": point.decision, "api_ok": point.api_ok,
                    "api_skip_reason": point.api_skip_reason, "timing_ms": point.timing_ms,
                    "quota_left": point.quota_left, "seconds_left": point.seconds_left,
                    "round_active": point.round_active, "mode": point.mode,
                    "spaces_agree": point.cross_check_spaces(),
                    "within_slot": point.within_slot(),
                    "client_x": round(client_xy[0], 1), "client_y": round(client_xy[1], 1),
                    "screen_x": round(screen_xy[0], 1), "screen_y": round(screen_xy[1], 1),
                    "cursor_before": cursor_before, "cursor_after": cursor_after,
                    "answer_to_cursor_px": round(delta, 1) if delta is not None else None,
                    "settled_cursor_px": (round(settled_delta, 1)
                                          if settled_delta is not None else None),
                    "bright_blob_slot": ([round(blob_slot[0], 1), round(blob_slot[1], 1)]
                                         if blob_slot else None),
                    "bright_blob_crop": ([round(blob[0], 1), round(blob[1], 1)]
                                         if blob else None),
                    "blob_vs_answer_px": round(truth, 1) if truth is not None else None,
                    "image_rect": list(self.image_rect) if self.image_rect else None,
                })
                line = (f"{frame_id}: {built.byte_size / 1024:.0f}KB "
                        f"slot=({point.x:.0f},{point.y:.0f}) "
                        f"client=({client_xy[0]:.0f},{client_xy[1]:.0f}) "
                        f"{point.decision}")
                if point.is_hold():
                    line += " hold"
                if point.timing_ms:
                    line += f" {point.timing_ms:.0f}ms"
                if point.quota_left is not None:
                    line += f" quota={point.quota_left}"
                self._report("frame", line)
                now = time.perf_counter()
                if now - last_annotated >= ANNOTATED_EVERY_SECONDS or frame_id == feed_ticks:
                    last_annotated = now
                    path = log.save_frame(annotated, frame_id)
                    if path is not None:
                        self._report("capture", str(path))

            elapsed = time.perf_counter() - started
            if ended_reason == "run finished" and clip_capped:
                # the clip held fewer frames than the run asked for: it ended, so we ended
                ended_reason = "video ended"
                log.connection("video ended before the run did", ticks=total_ticks,
                               feed_ticks=feed_ticks)
            try:
                ended = client.end_round()
                log.connection("round_end sent",
                               ack=ended if ended else "no ack (server closed the socket)")
            except Exception as exc:
                log.connection("round_end failed", error=str(exc))
            def mean(values: list[float]) -> Optional[float]:
                return round(sum(values) / len(values), 1) if values else None

            summary = {
                "outcome": "done",
                "ended_because": ended_reason,
                "video": str(self.video),
                "run_seconds": round(elapsed, 2),
                "whole_process_seconds": round(elapsed, 2),
                "ticks": feed_ticks,
                "total_ticks": total_ticks,
                "await_seconds": self.await_seconds,
                "skipped_before_feeding": await_ticks,
                "feeding_seconds": round(feed_ticks / self.fps, 1),
                "image_transport": self.transport,
                "handshake_before_feed": True,
                "handshake_ms": round(handshake_ms),
                "sent": sent, "answered": answered, "holds": holds, "misses": misses,
                "video_loops": loops,
                "rounds": rounds, "reconnects": reconnects,
                "throughput_fps": round(sent / elapsed, 2) if elapsed else None,
                "quota_left": last_quota,
                "server_timing_ms": {"mean": mean(timings),
                                     "max": (round(max(timings), 1) if timings else None)},
                "cursor_vs_answer_px": {"mean": mean(deltas), "max": (round(max(deltas), 1)
                                                                     if deltas else None)},
                "blob_vs_answer_px": {"mean": mean(truth_deltas),
                                      "max": (round(max(truth_deltas), 1)
                                              if truth_deltas else None)},
                "aim_enabled": self.aim_enabled and self._aim is not None,
            }
            log.summary(summary)
            self._report("logs", str(log.folder))
            self._trace_recording = False
            self._report("done", f"sent={sent} answered={answered} holds={holds} "
                                 f"rounds={rounds} reconnects={reconnects} "
                                 f"misses={misses} loops={loops} "
                                 f"server_mean={summary['server_timing_ms']['mean']}ms "
                                 f"cursor_delta={summary['cursor_vs_answer_px']['mean']}px")
        except Exception as exc:
            LOG.exception("api video drill crashed")
            try:
                log.connection("crash", error=f"{type(exc).__name__}: {exc}")
                log.summary({"outcome": "crashed", "error": str(exc)})
            finally:
                pass
            self._report("failed", f"{type(exc).__name__}: {exc}")
        finally:
            self._trace_recording = False
            health_stop.set()
            if health_thread is not None:
                health_thread.join(timeout=1.0)
            if self.restore_cursor and self._cursor_origin is not None and self._aim is not None:
                try:
                    self._aim.set_region(0, 0, 4000, 4000)
                    self._aim.push_target(*self._cursor_origin)
                    time.sleep(0.45)          # let the controller walk the cursor back
                    log.connection("cursor restored", to=list(self._cursor_origin))
                except Exception:
                    LOG.debug("cursor restore failed", exc_info=True)
            self._stop_aim()
            if client is not None:
                try:
                    client.close()
                except Exception:
                    LOG.debug("client close failed", exc_info=True)
            if mimic is not None:
                try:
                    mimic.stop()
                except Exception:
                    LOG.debug("mimic stop failed", exc_info=True)
            capture.release()
            log.close()
            with self._lock:
                self._running = False

    def _reconnect(self, log: RunLog, client, mimic, reason: str):
        """Rebuild the session after the service dropped it.

        The real service does reset a connection mid-round, so the drill has to survive it. Returns
        ``(client, mimic, note)`` on success, or ``None`` when a new session could not be built (the
        caller then stops with a message in the panel and in ``connection.log``).
        """

        self._report("reconnect", f"连接中断（{reason}）→ 正在重连")
        try:
            client.close()
        except Exception:
            LOG.debug("old client close failed", exc_info=True)
        if mimic is not None:
            try:
                mimic.stop()
            except Exception:
                LOG.debug("old mimic stop failed", exc_info=True)
        try:
            new_client, note, new_mimic = self._open(log)
        except BackendError as exc:
            log.connection("reconnect failed", error=str(exc))
            self._report("failed", f"重连失败：{exc}")
            return None
        return new_client, new_mimic, note

    def _open(self, log: RunLog):
        if self.backend_opener is not None:
            return self.backend_opener(log)
        session = open_backend(key=self.key, host=self.host, ports=self.ports,
                              transport=self.transport, frame_standard=self.fps,
                              use_mimic=self.use_mimic, log=log,
                              health=False,
                              client_info="maple_assistant_video")
        return session.client, session.note, session.mimic


__all__ = ["DEFAULT_FPS", "DEFAULT_SECONDS", "ROI_CLIENT", "VideoDrillWindow",
           "VideoDrillWorker", "ensure_aim_path"]
