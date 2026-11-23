"""Persistent, click-through region overlay for 自动补给 calibration.

The rectangles are drawn over the GAME window so the operator can see exactly
which pixels a procedure looks at before it is trusted with a decision.  Two
rules come from the existing overlays in this project (``startup_splash`` and
``screen_blinker``):

* **Never take a click or the focus.**  Every window is created with
  ``WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT`` and
  ``WS_EX_TOPMOST`` is re-asserted, so the game keeps the keyboard and the mouse
  passes straight through the outline.
* **No message loop of our own.**  Each border and label is a plain ``STATIC``
  window; there is no WndProc, so nothing can crash the app or swallow a game
  message.  ``screen_blinker._flash_detection_regions`` proved this shape in the
  field.

The overlay stays up until ``hide()`` or its own lifetime expires, which is what
"draw the detection area" needs: a flash is too short to compare coordinates.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import threading
import time
from typing import Any, Iterable, Optional, Sequence

LOG = logging.getLogger(__name__)

# Window styles (user32 / winuser.h).
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SS_LEFT = 0x0000
SS_NOPREFIX = 0x0080

BORDER_PIXELS = 3
LABEL_HEIGHT = 16
DEFAULT_SECONDS = 30.0

# Colour per role (BGR, as COLORREF).  Bright against both the dark game client
# and its bright panels.
COLOR_PANEL = 0x00FFFF   # cyan
COLOR_SLOT = 0x00E000   # green
COLOR_TAB = 0xFF00FF    # magenta
COLOR_END_MARK = 0xFFFF00  # yellow: the "list is at its end" indicator
COLOR_PARK = 0xC0C0C0    # grey: where the pointer waits while rows are read
COLOR_STAGE1 = 0x00A5FF  # orange: the opening sequence (see SHOW_OPEN_SEQUENCE_REGIONS)
COLOR_TEXT = 0x000000   # black label text on a white bar


def _colorref(hex_rgb: int) -> int:
    """0xRRGGBB -> COLORREF (0x00BBGGRR)."""

    red = (hex_rgb >> 16) & 0xFF
    green = (hex_rgb >> 8) & 0xFF
    blue = hex_rgb & 0xFF
    return red | (green << 8) | (blue << 16)


def client_pixel_to_screen(
    window_rect: tuple[int, int, int, int],
    image_size: tuple[int, int],
    x: float, y: float,
) -> tuple[int, int]:
    """Map a captured-client pixel to a screen pixel.

    ``window_rect`` is the screen rectangle of the captured client and
    ``image_size`` the size of the capture, so a client whose screenshot is
    scaled (or a client area that is smaller than its window frame) still maps
    correctly.  Identical to ``screen_blinker._capture_pixel_to_screen`` on
    purpose: two overlays must never disagree about where a box is.
    """

    left, top, right, bottom = (int(value) for value in window_rect)
    image_width, image_height = (max(1, int(value)) for value in image_size)
    return (
        round(left + float(x) * (right - left) / image_width),
        round(top + float(y) * (bottom - top) / image_height),
    )


class SupplyOverlay:
    """Own one persistent region overlay; safe to call from the Tk thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: list[tuple[int, int]] = []   # (hwnd, brush)
        self._close = threading.Event()

    def show(
        self, regions: Iterable[tuple[str, tuple[int, int, int, int], int]],
        *, seconds: float = DEFAULT_SECONDS,
        window_rect: Optional[tuple[int, int, int, int]] = None,
        image_size: Optional[tuple[int, int]] = None,
    ) -> bool:
        """Draw ``(label, box, colour)`` regions in screen space.

        ``box`` is in captured-client pixels when ``window_rect``/``image_size``
        are given, and in screen pixels otherwise.  A previous overlay is closed
        first, so repeated presses never stack outlines on top of each other.
        """

        converted: list[tuple[str, tuple[int, int, int, int], int]] = []
        for label, box, color in regions:
            left, top, right, bottom = (int(value) for value in box)
            if window_rect is not None and image_size is not None:
                x1, y1 = client_pixel_to_screen(window_rect, image_size, left, top)
                x2, y2 = client_pixel_to_screen(window_rect, image_size, right, bottom)
            else:
                x1, y1, x2, y2 = left, top, right, bottom
            if x2 <= x1 or y2 <= y1:
                continue
            converted.append((str(label), (x1, y1, x2, y2), int(color)))
        if not converted:
            LOG.warning("supply overlay: no drawable region")
            return False
        self.hide()
        self._close.clear()
        thread = threading.Thread(
            target=self._run, args=(tuple(converted), max(0.0, float(seconds))),
            name="supply-overlay", daemon=True,
        )
        thread.start()
        return True

    def hide(self) -> None:
        """Close the overlay (idempotent, safe from any thread)."""

        self._close.set()
        with self._lock:
            windows = self._windows
            self._windows = []
        if not windows:
            return
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            for hwnd, brush in windows:
                try:
                    user32.DestroyWindow(wintypes.HWND(hwnd))
                except Exception:  # noqa: BLE001 - a destroyed window is fine
                    pass
                if brush:
                    try:
                        gdi32.DeleteObject(wintypes.HGDIOBJ(brush))
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001 - hiding must never raise
            LOG.debug("supply overlay: hide failed", exc_info=True)

    # --- internals ---------------------------------------------------------
    def _create_static(
        self, user32: Any, instance: Any, x: int, y: int, width: int, height: int,
        colour: int, text: Optional[str] = None,
    ) -> tuple[int, int]:
        """Create one solid or labelled STATIC window; returns (hwnd, brush)."""

        gdi32 = ctypes.windll.gdi32
        if text:
            style = WS_POPUP | SS_LEFT | SS_NOPREFIX
            brush = 0
        else:
            style = WS_POPUP
            brush = gdi32.CreateSolidBrush(wintypes.COLORREF(colour))
        hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
            "STATIC", text, style,
            x, y, max(1, int(width)), max(1, int(height)),
            None, None, instance, None,
        )
        if not hwnd:
            if brush:
                gdi32.DeleteObject(wintypes.HGDIOBJ(brush))
            return (0, 0)
        return (int(hwnd), int(brush))

    def _paint(self, user32: Any, hwnd: int, brush: int) -> None:
        """Fill a brush window, so the outline is visible immediately."""

        rect = wintypes.RECT()
        hdc = user32.GetDC(wintypes.HWND(hwnd))
        if not hdc:
            return
        try:
            user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect))
            user32.FillRect(ctypes.c_void_p(hdc), ctypes.byref(rect),
                            wintypes.HBRUSH(brush))
        finally:
            user32.ReleaseDC(wintypes.HWND(hwnd), ctypes.c_void_p(hdc))

    def _run(
        self, regions: Sequence[tuple[str, tuple[int, int, int, int], int]],
        seconds: float,
    ) -> None:
        if not hasattr(ctypes, "windll"):
            LOG.warning("supply overlay requires Windows")
            return
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.CreateWindowExW.argtypes = (
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                wintypes.HINSTANCE, wintypes.LPVOID,
            )
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.SetWindowPos.argtypes = (
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            )
            user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
            user32.DestroyWindow.argtypes = (wintypes.HWND,)
            user32.GetDC.argtypes = (wintypes.HWND,)
            user32.GetDC.restype = ctypes.c_void_p
            user32.GetClientRect.argtypes = (
                wintypes.HWND, ctypes.POINTER(wintypes.RECT),
            )
            user32.ReleaseDC.argtypes = (wintypes.HWND, ctypes.c_void_p)
            ctypes.windll.gdi32.CreateSolidBrush.argtypes = (wintypes.COLORREF,)
            ctypes.windll.gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
            instance = kernel32.GetModuleHandleW(None)

            created: list[tuple[int, int]] = []
            for label, (left, top, right, bottom), color in regions:
                border = _colorref(color)
                for x, y, width, height in (
                    (left, top, right - left, BORDER_PIXELS),
                    (left, bottom - BORDER_PIXELS, right - left, BORDER_PIXELS),
                    (left, top, BORDER_PIXELS, bottom - top),
                    (right - BORDER_PIXELS, top, BORDER_PIXELS, bottom - top),
                ):
                    hwnd, brush = self._create_static(
                        user32, instance, x, y, width, height, border,
                    )
                    if hwnd:
                        created.append((hwnd, brush))
                if label:
                    label_hwnd, label_brush = self._create_static(
                        user32, instance, left,
                        max(0, top - LABEL_HEIGHT), max(40, min(240, right - left)),
                        LABEL_HEIGHT, 0xFFFFFF, text=f" {label} ",
                    )
                    if label_hwnd:
                        created.append((label_hwnd, label_brush))
            if not created:
                LOG.warning("supply overlay: no window could be created")
                return
            with self._lock:
                self._windows = created
                cancelled = self._close.is_set()
            if cancelled:
                self.hide()
                return
            for hwnd, brush in created:
                user32.SetWindowPos(
                    wintypes.HWND(hwnd), wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0,
                    SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
                user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)
                if brush:
                    self._paint(user32, hwnd, brush)
            LOG.info(
                "supply overlay: %d region(s) drawn for %.0fs", len(regions), seconds,
            )
            deadline = time.monotonic() + seconds if seconds > 0 else None
            while not self._close.wait(0.25):
                if deadline is not None and time.monotonic() >= deadline:
                    break
                # Re-assert topmost: a fullscreen game or another topmost window
                # would otherwise repaint over the outline.
                for hwnd, _brush in created:
                    try:
                        user32.SetWindowPos(
                            wintypes.HWND(hwnd), wintypes.HWND(HWND_TOPMOST),
                            0, 0, 0, 0,
                            SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
                        )
                    except Exception:  # noqa: BLE001 - a dead window ends its turn
                        pass
        except Exception:  # noqa: BLE001 - an overlay must never break the caller
            LOG.warning("supply overlay failed", exc_info=True)
        finally:
            self.hide()


__all__ = [
    "COLOR_PANEL", "COLOR_SLOT", "COLOR_STAGE1", "COLOR_TAB", "DEFAULT_SECONDS",
    "SupplyOverlay", "client_pixel_to_screen",
]
