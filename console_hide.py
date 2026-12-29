"""Keep command windows off the operator's desktop.

The assistant is a GUI program, but several things around it are console
programs: Chinese OCR (``tesseract.exe``, one spawn per item slot), ``tasklist`` /
``taskkill``, the CIM reads behind the device fingerprint, the update helper and
the startup probe.  Every one of them used to flash a black window - and a supply
run flashes one per slot.

Two layers close that:

* every spawn passes ``CREATE_NO_WINDOW`` (see ``supply_worker._read_chinese``,
  ``local_lie_service``, ``licensing``, ``update_manager``, ``startup_probe``);
  that is the actual fix, because a window that is never created cannot blink;
* this module cleans up what is already on the desktop: the console the app was
  started from (a ``.bat``, a debugger, a terminal) and console windows whose
  process command line belongs to this installation, which is what an earlier
  build or a half-finished update helper leaves behind.

``TWISTEDGRAVITY_KEEP_CONSOLE=1`` disables both, and the diagnostic launchers set it:
``诊断启动.bat`` exists to keep a window open long enough to read a startup error.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
from typing import Optional

LOG = logging.getLogger(__name__)

KEEP_CONSOLE_ENV = "TWISTEDGRAVITY_KEEP_CONSOLE"
# The pre-rename name keeps working: a launcher or shortcut made for the old
# product name must still be able to keep its diagnostic console visible.
LEGACY_KEEP_CONSOLE_ENV = "MOONECLIPSE_KEEP_CONSOLE"
SW_HIDE = 0
_CONSOLE_CLASSES = ("consolewindowclass", "pseudoconsolewindow")


def keep_console_requested() -> bool:
    """Whether the launcher asked for its console window to stay visible."""

    for name in (KEEP_CONSOLE_ENV, "HONEYCHAT_KEEP_CONSOLE", LEGACY_KEEP_CONSOLE_ENV):
        if str(os.environ.get(name, "")).strip() not in ("", "0"):
            return True
    return False


def hide_window(hwnd: int) -> bool:
    """Hide one window by handle; never raises."""

    try:
        return bool(ctypes.windll.user32.ShowWindow(wintypes.HWND(int(hwnd)), SW_HIDE))
    except Exception:  # noqa: BLE001 - hiding is best effort
        return False


def own_console_hwnd() -> int:
    """The console window this process was started from, or 0."""

    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        return int(kernel32.GetConsoleWindow() or 0)
    except Exception:  # noqa: BLE001 - a GUI launch has no console at all
        return 0


def hide_own_console() -> bool:
    """Hide the console this process inherited from its launcher."""

    hwnd = own_console_hwnd()
    if not hwnd:
        return False
    if keep_console_requested():
        LOG.info("console: kept visible (%s is set)", KEEP_CONSOLE_ENV)
        return False
    if hide_window(hwnd):
        LOG.info("console: the launcher's command window was hidden")
        return True
    return False


def _console_windows() -> list[tuple[int, int]]:
    """Every visible console window as ``(hwnd, pid)``."""

    results: list[tuple[int, int]] = []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM,
        )
        user32.GetClassNameW.argtypes = (
            wintypes.HWND, wintypes.LPWSTR, ctypes.c_int,
        )
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        )

        def collect(hwnd: int, _param: int) -> bool:
            try:
                if not user32.IsWindowVisible(wintypes.HWND(hwnd)):
                    return True
                buffer = ctypes.create_unicode_buffer(256)
                if not user32.GetClassNameW(wintypes.HWND(hwnd), buffer, 256):
                    return True
                if buffer.value.casefold() not in _CONSOLE_CLASSES:
                    return True
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(
                    wintypes.HWND(hwnd), ctypes.byref(pid),
                )
                if pid.value:
                    results.append((int(hwnd), int(pid.value)))
            except Exception:  # noqa: BLE001 - one bad window changes nothing
                pass
            return True

        callback = WNDENUMPROC(collect)
        user32.EnumWindows(callback, 0)
        return results
    except Exception:  # noqa: BLE001 - a non-Windows host has no consoles
        return []


def _looks_like_ours(pid: int, roots: tuple[str, ...]) -> bool:
    """Whether ``pid`` runs a command line that belongs to this installation."""

    try:
        import psutil

        process = psutil.Process(int(pid))
        line = " ".join(process.cmdline() or ()).casefold()
    except Exception:  # noqa: BLE001 - another user's process cannot be read
        return False
    if not line:
        return False
    for root in roots:
        if root and root in line:
            return True
    return (
        "twistedgravity" in line or "honeychat" in line or "mooneclipse" in line or "todohelper" in line
    )


def hide_stray_consoles(install_root: Optional[Path | str] = None) -> int:
    """Hide console windows left behind by this installation.

    Only a window whose process command line names this installation (or the
    product) is touched: an unrelated cmd window of the operator stays exactly
    where it is.
    """

    if keep_console_requested():
        return 0
    root = str(Path(install_root) if install_root is not None else Path("")).casefold()
    if not root:
        try:
            from runtime_paths import application_root

            root = str(application_root()).casefold()
        except Exception:  # noqa: BLE001 - no root means "match by product name"
            root = ""
    roots = (root,) if root else ()
    own = os.getpid()
    hidden = 0
    for hwnd, pid in _console_windows():
        if pid == own:
            continue
        if not _looks_like_ours(pid, roots):
            continue
        if hide_window(hwnd):
            hidden += 1
            LOG.info("console: hid stray command window %s (pid=%s)", hwnd, pid)
    return hidden


def apply_console_policy(install_root: Optional[Path | str] = None) -> None:
    """Startup entry point: hide the launcher console and any stray ones."""

    try:
        hide_own_console()
    except Exception:  # noqa: BLE001 - never fail a launch over a console window
        LOG.debug("console: hiding the launcher console failed", exc_info=True)
    try:
        hide_stray_consoles(install_root)
    except Exception:  # noqa: BLE001
        LOG.debug("console: stray console sweep failed", exc_info=True)


__all__ = [
    "KEEP_CONSOLE_ENV", "apply_console_policy", "hide_own_console",
    "hide_stray_consoles", "hide_window", "keep_console_requested",
    "own_console_hwnd",
]
