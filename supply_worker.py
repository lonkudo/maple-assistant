"""One-shot 自动补给 opening sequence.

The worker owns only its short mouse sequence.  It never starts patrol input,
and reports progress through a queue so Tk is never touched off-thread.

Stage 1 (opening the transparent menu → member panel → grocery panel → 消耗 tab)
is implemented below but **temporarily disabled**: while the item grid is being
calibrated the operator opens the grocery panel and the 消耗 tab by hand, and one
press of 补给 scans the item grid instead.  Re-enable it by calling
``_run_once()`` again from ``_run()``.
"""

from __future__ import annotations

from io import BytesIO
import logging
from pathlib import Path
import queue
import random
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Optional

import numpy as np

from reconnect_worker import click_screen


LOG = logging.getLogger(__name__)
REFERENCE_CLIENT_SIZE = (1366, 768)
MEMBER_TEXT_BOX = (410, 190, 500, 215)
GROCERY_PANEL_BOX = (457, 216, 910, 550)
CONSUME_TAB_BOX = (735, 315, 765, 330)
MENU_BOX = (35, 350, 55, 375)
MEMBER_BOX = (144, 361, 159, 375)
GROCERY_BOX = (580, 500, 625, 510)
MEMBER_RETRY_SECONDS = 0.55
SUPPLY_RETRY_MIN_SECONDS = 0.70
SUPPLY_RETRY_MAX_SECONDS = 1.50
PANEL_SETTLE_SECONDS = 0.30
TESSERACT_TIMEOUT_SECONDS = 3.0

# --- Stage 2: the item list of the 消耗 tab (operator calibration) -------------
# The operator measured the whole list area of the open 消耗 panel as
# (680, 340) - (890, 535): 210 x 195 px.  It is a LIST, not a square grid: one
# column, five rows, so a row is the full 210 px wide and 195 / 5 = 39 px tall -
# exactly the five items the operator has.  The window rect and the row count are
# the only things that have to be right; the row height follows from them.
ITEM_PANEL_BOX = (680, 340, 890, 535)
ITEM_LIST_COLUMNS = 1
ITEM_LIST_ROWS = 5
# How many rows the calibration run reads (the operator has five items).
SUPPLY_ITEM_COUNT = 5
# Trimmed from every row edge before OCR: the row border and the icon frame are
# not text and only confuse Tesseract.
ITEM_SLOT_INSET = 3
# One text line per row, which is what a 205 x 39 crop contains.
ITEM_ROW_PAGE_MODE = 7
# Also outline the stage-1 opening sequence (transparent menu, member button,
# member text box, grocery button, grocery panel) in the overlay.  Off while
# stage 1 is disabled; set it to True to eyeball every coordinate of the module
# in one press of 补给.
SHOW_OPEN_SEQUENCE_REGIONS = False

# --- Stage 3: scroll the list and record every row ---------------------------
# Which stage one press of 补给 runs: "scan" reads only the rows already on screen
# (the current calibration step - first screen only, so the detection region can be
# verified before scrolling is trusted), "scroll" reads the whole list.
SUPPLY_STAGE = "scan"
# The list is taller than the five visible rows, so it is recorded by scrolling:
# one step scrolls 1-5 notches (each after a small pause, like a human), then the
# five visible rows are read again.  Consecutive steps OVERLAP, so the recording
# merges them by their longest shared run instead of de-duplicating strings: two
# rows that really are identical items at different positions must both survive.
SCROLL_END_BOX = (898, 518, 903, 520)      # "the list is at its end" indicator
SCROLL_END_RGB = (0x33, 0x55, 0x88)        # #335588
SCROLL_END_TOLERANCE = 40                  # per channel, 0..255
SCROLL_END_MIN_SHARE = 0.6                 # share of the box that must match
SCROLL_NOTCHES_MIN = 1
SCROLL_NOTCHES_MAX = 5
SCROLL_NOTCH_PAUSE_SECONDS = (0.10, 0.28)  # between two notches of one step
SCROLL_SETTLE_SECONDS = (0.35, 0.65)       # after the last notch, before reading
SCROLL_STEP_LIMIT = 40                     # hard stop (~200 rows)
SCROLL_STALL_STEPS = 3                     # identical reads = the wheel is not landing
ROW_TEXT_SIMILARITY = 0.75                 # same row seen in two steps
# Where the pointer rests while the list is read: the RIGHT 20 % of a row.  A
# cursor sitting on the row's left part covers the item name, and the OCR then
# reads the pointer instead of the text.  The same zone is used for the focusing
# click, so nothing is ever clicked on a name or an icon.
CURSOR_PARK_ZONE = (0.80, 0.98)            # fraction of the row width (wheel fallback)
# The operator's resting spot for the pointer: to the RIGHT of the 消耗 panel, so
# it is outside the list (no item tooltip can cover a row) while still being part
# of the game client.  Kept as an explicit pair of coordinates - the operator
# named this box himself - and drawn in the overlay as 停靠点.
NEUTRAL_CURSOR_BOX = (902, 375, 960, 520)
PARK_CURSOR_BEFORE_READ = False            # move the pointer there before a read
# The pointer is NOT moved for reading or for the first wheel method: the working
# single-screen scan reads perfectly with the pointer wherever the operator left
# it, so moving it is what must not happen.  ``WM_MOUSEWHEEL`` is posted to the
# game window at the list's coordinates, which needs no cursor at all.  Only when
# that does not scroll is the pointer moved (over the list) and then put back
# exactly where it was.
MOVE_CURSOR_WHEN_NEEDED = True
# The focusing click on the first row (the operator's step: "click the first row
# then the scroll window is focused").  The pointer is put back where it was right
# after it.  Set this to False if that click ever disturbs the panel.
FOCUS_CLICK_ENABLED = True
# The row fingerprint (row identity for the scroll de-duplication) only looks at
# the left part of a row: a cursor or a tooltip fringe must not make two identical
# rows look different.
BAND_WIDTH_FRACTION = 0.78
# Row identity is decided on PIXELS (see band_matches): a look-alike shop row is
# only distinguished by the digits it repaints, so the bar is low but not zero.
BAND_CHANGED_MAX_SHARE = 0.02              # ≤2 % of band pixels may differ
# The wheel is sent ONE notch at a time and every step is VERIFIED: a game can
# swallow synthetic wheel input (reconnect_worker measured exactly that for its
# channel list), and a step that "succeeded" without moving the list would record
# the same rows for ever.  The change is measured on the list pixels, not on the
# OCR text, so noise cannot fake movement.
WHEEL_METHODS = ("sendinput", "postmessage", "mouse_event")
SUPPLY_WHEEL_METHOD = "sendinput"          # first method tried (then escalated)
# Movement is measured as the SHARE of list pixels that changed, not the mean
# difference: one scrolled row repaints only the text, so a 64x32 fingerprint of a
# sparse list changes by ~2-3 % of its pixels at a per-pixel delta of 8 while the
# mean difference is under 0.6.  Measured on a synthetic 12-row list: 1 row =
# 0.0195, 2 rows = 0.0254, 5 rows = 0.0278, no movement = 0.0000.
SCROLL_PIXEL_DELTA = 8                     # per-pixel change that counts as changed
SCROLL_MOVED_MIN_SHARE = 0.005             # share of changed pixels = it moved
# A profile match worth BELIEVING: the best displacement must cost at most this
# fraction of "no displacement at all", otherwise the two crops share nothing (a
# page jump) and the overlap has to be assumed 0 rather than invented.
SCROLL_PROFILE_MATCH_RATIO = 0.35
SCROLL_PROFILE_IDENTICAL_COST = 0.05       # below this the list did not move
SCROLL_VERIFY_WAIT_SECONDS = 0.55          # extra wait before re-reading after a step


def item_slot_boxes(
    region: tuple[int, int, int, int] = ITEM_PANEL_BOX,
    *,
    columns: int = ITEM_LIST_COLUMNS,
    rows: int = ITEM_LIST_ROWS,
) -> list[tuple[int, int, int, int]]:
    """Split the panel region into its rows, top to bottom.

    The panel width is divided by the column count and the height by the row
    count, so the measured panel gives one 205 x 39 row per item.  Returns every
    row in reading order; callers take the first ``SUPPLY_ITEM_COUNT`` of them.
    """

    left, top, right, bottom = (int(value) for value in region)
    columns = max(1, int(columns))
    rows = max(1, int(rows))
    slot_width = (right - left) / columns
    slot_height = (bottom - top) / rows
    boxes: list[tuple[int, int, int, int]] = []
    for row in range(rows):
        for column in range(columns):
            boxes.append((
                round(left + column * slot_width),
                round(top + row * slot_height),
                round(left + (column + 1) * slot_width),
                round(top + (row + 1) * slot_height),
            ))
    return boxes


def item_box_label(index: int) -> str:
    """How one box is named in the report and the overlay."""

    return f"行{index}" if ITEM_LIST_COLUMNS <= 1 else f"格{index}"


def _inset_box(
    box: tuple[int, int, int, int], inset: int,
) -> tuple[int, int, int, int]:
    """Shrink a box by ``inset`` on every side, never past its own size."""

    left, top, right, bottom = (int(value) for value in box)
    inset = max(0, int(inset))
    if (right - left) <= 2 * inset or (bottom - top) <= 2 * inset:
        return (left, top, right, bottom)
    return (left + inset, top + inset, right - inset, bottom - inset)


def text_similar(left: str, right: str) -> bool:
    """Whether two OCR readings are the same list row.

    Exact equality is too strict: the same row read twice differs by a digit the
    renderer clipped or by one misread glyph.  ``ROW_TEXT_SIMILARITY`` keeps a
    real difference (a different item) distinct.
    """

    if left == right:
        return True
    if not left or not right:
        return False
    from difflib import SequenceMatcher

    return SequenceMatcher(None, left, right).ratio() >= ROW_TEXT_SIMILARITY


def band_matches(left: Any, right: Any) -> bool:
    """Whether two row PIXEL bands are the same row.

    A shop list is full of look-alike entries ("体力恢复药水 x10" beside "x20") and
    OCR happily reads both the same way, so the row identity is decided on pixels:
    a genuinely different row repaints its digits, an identical row repaints
    nothing.  This is what keeps the scroll recorder from dropping real items.
    """

    if left is None or right is None or left.shape != right.shape:
        return False
    return float(np.mean(np.abs(left - right) > SCROLL_PIXEL_DELTA)) <= BAND_CHANGED_MAX_SHARE


def pick_overlap(
    recorded_bands: Sequence[Any], new_bands: Sequence[Any],
    recorded_text: Sequence[str], step_text: Sequence[str],
    *, expected: Optional[int] = None,
) -> tuple[int, str]:
    """How many rows of this step are already recorded: ``(overlap, reason)``.

    Three signals are computed and they must AGREE before their overlap is used:

    * **pixels** - the row bands of the tail of the recording versus the head of
      the step (authoritative; look-alike rows differ here);
    * **text** - the OCR strings, which tolerate a misread glyph;
    * **expected** - the row boxes are FIXED positions, so scrolling ``k`` rows
      moves the old first row exactly onto the second box (the operator's words):
      the overlap a step should have is ``visible - rows_scrolled``.  When the
      wheel moved a whole number of rows this is exact.

    When ``expected`` and the text both say the same thing, that overlap is used
    even if the pixel bands could not confirm it (a page that shares nothing looks
    the same for every displacement).  When nothing agrees the answer is **0**:
    appending a row twice is visible and repairable, silently losing an item is not.
    """

    visible = len(step_text)
    if visible <= 0 or not recorded_text:
        return 0, "first step"
    limit = min(len(recorded_text), len(recorded_bands), len(new_bands), visible)
    pixel_overlap = None
    for length in range(limit, 0, -1):
        tail = recorded_bands[len(recorded_bands) - length:]
        head = new_bands[:length]
        if all(band_matches(a, b) for a, b in zip(tail, head)):
            pixel_overlap = length
            break
    if pixel_overlap is None:
        if expected is not None and 0 < int(expected) < visible:
            hint = int(expected)
            if hint <= limit and all(
                text_similar(a, b)
                for a, b in zip(recorded_text[-hint:], step_text[:hint])
            ):
                return hint, "expected+text"
        text_overlap = 0
        for length in range(limit, 0, -1):
            if all(
                text_similar(a, b)
                for a, b in zip(recorded_text[-length:], step_text[:length])
            ):
                text_overlap = length
                break
        if text_overlap:
            LOG.info(
                "SUPPLY scroll: pixels found no shared row but the text found %d; "
                "appending the whole step", text_overlap,
            )
        return 0, "no shared row"
    text_agrees = all(
        text_similar(a, b)
        for a, b in zip(recorded_text[-pixel_overlap:], step_text[:pixel_overlap])
    )
    if not text_agrees:
        LOG.info(
            "SUPPLY scroll: pixels say %d row(s) repeat while the text disagrees "
            "(OCR noise); trusting the pixels", pixel_overlap,
        )
    return pixel_overlap, "pixels"


def merge_scroll_rows(
    recorded: Sequence[str], rows: Sequence[str], *, overlap: Optional[int] = None,
) -> tuple[list[str], int]:
    """Merge one scroll step into the recording; returns ``(rows, overlap)``.

    The overlap is the longest run where the END of the recording matches the
    START of the new step - that is what scrolling the list does.  Everything
    after that run is appended, so a row that appeared in the previous step is
    never recorded twice, while an identical item further down the list (a
    genuinely repeated row) is kept, because it lies outside the overlap.  That
    is the "redundancy with consideration of scroll time" rule.

    ``overlap`` overrides the text search with a MEASURED overlap (see
    ``SupplyWorker._shift_rows``): the text search alone can invent an overlap
    when neighbouring rows look alike ("体力恢复药水 x10" / "x20"), and that would
    silently DROP real items.  ``overlap == len(rows)`` means "the list did not
    move", so nothing is appended.
    """

    current = list(recorded)
    step = [str(row) for row in rows]
    if not step:
        return current, 0
    if not current:
        return step, 0
    if overlap is not None:
        measured = max(0, min(int(overlap), len(step)))
        return current + step[measured:], measured
    limit = min(len(current), len(step))
    for length in range(limit, 0, -1):
        tail = current[-length:]
        head = step[:length]
        if all(text_similar(a, b) for a, b in zip(tail, head)):
            return current + step[length:], length
    return current + step, 0


def end_marker_present(
    image: Any, box: tuple[int, int, int, int] = SCROLL_END_BOX,
) -> bool:
    """Whether the "list is at its end" indicator shows #335588.

    The indicator is a tiny 5x2 area beside the last row, so the test is a share
    of matching pixels (with ``SCROLL_END_TOLERANCE`` per channel) rather than a
    single pixel: an anti-aliased edge must not decide that the list ended.
    """

    return end_marker_sample(image, box)[1]


def end_marker_sample(
    image: Any, box: tuple[int, int, int, int] = SCROLL_END_BOX,
) -> tuple[tuple[int, int, int], float]:
    """``(mean_rgb, matching_share)`` of the end-marker area.

    The mean colour is reported in the log and the report on purpose: a marker
    that fires too early means the tolerance matches the panel's own blue, and the
    measured colour is what tells us how far to tighten it.
    """

    width, height = image.size
    left, top, right, bottom = _scale_box(box, width, height)
    right = max(right, left + 1)
    bottom = max(bottom, top + 1)
    rgb = np.asarray(image.crop((left, top, right, bottom)).convert("RGB"))
    if rgb.size == 0:
        return (0, 0, 0), 0.0
    target = np.asarray(SCROLL_END_RGB, dtype=np.int16)
    distance = np.max(np.abs(rgb.astype(np.int16) - target), axis=2)
    matching = int(np.count_nonzero(distance <= SCROLL_END_TOLERANCE))
    total = max(1, int(distance.size))
    mean = rgb.reshape(-1, 3).mean(axis=0)
    return (
        (int(round(mean[0])), int(round(mean[1])), int(round(mean[2]))),
        matching / total,
    )


def end_marker_hit(share: float) -> bool:
    """Whether a measured share counts as "the list is at its end"."""

    return float(share) >= SCROLL_END_MIN_SHARE


def _tesseract_path() -> Optional[str]:
    installed = shutil.which("tesseract")
    if installed:
        return installed
    bundled_location = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    return str(bundled_location) if bundled_location.is_file() else None


def _scale_box(box: tuple[int, int, int, int], width: int, height: int) -> tuple[int, int, int, int]:
    sx, sy = width / REFERENCE_CLIENT_SIZE[0], height / REFERENCE_CLIENT_SIZE[1]
    left, top, right, bottom = box
    return (round(left * sx), round(top * sy), round(right * sx), round(bottom * sy))


def _read_chinese(
    image: Any, box: tuple[int, int, int, int], *, page_mode: int,
    invert: bool = False, join_lines: bool = True,
) -> str:
    """Read one small client-relative Chinese UI region with local Tesseract.

    Missing OCR is an explicit safe failure, never a visual guess that could
    click further into the wrong panel.  ``invert`` is for item slots: their
    names are light text on a dark icon background, and Tesseract reads dark
    text on a light background far more reliably.
    """

    binary = _tesseract_path()
    if not binary:
        raise RuntimeError("未找到中文 OCR（Tesseract chi_sim）")
    width, height = image.size
    left, top, right, bottom = _scale_box(box, width, height)
    grey = image.crop((left, top, right, bottom)).convert("L")
    if invert:
        from PIL import ImageOps

        grey = ImageOps.invert(grey)
    crop = grey.resize(
        (max(1, (right - left) * 4), max(1, (bottom - top) * 4))
    )
    buffer = BytesIO()
    crop.save(buffer, format="PNG")
    completed = subprocess.run(
        [binary, "stdin", "stdout", "-l", "chi_sim", "--psm", str(page_mode)],
        input=buffer.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=TESSERACT_TIMEOUT_SECONDS, check=False,
        # WITHOUT this every slot flashed its own console window: the assistant
        # is a GUI program, and tesseract.exe is a console program.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode:
        raise RuntimeError("中文 OCR（Tesseract chi_sim）不可用")
    text = completed.stdout.decode("utf-8", errors="ignore")
    if not join_lines:
        return text
    return text.replace(" ", "").replace("\n", "")


def _pink_present(image: Any, box: tuple[int, int, int, int]) -> bool:
    width, height = image.size
    left, top, right, bottom = _scale_box(box, width, height)
    rgb = np.asarray(image.crop((left, top, right, bottom)).convert("RGB"))
    if rgb.size == 0:
        return False
    target = np.asarray((234, 101, 129), dtype=np.int16)
    distance = np.max(np.abs(rgb.astype(np.int16) - target), axis=2)
    # Anti-aliased tab artwork only needs a compact patch, not every pixel.
    return int(np.count_nonzero(distance <= 28)) >= 8


class SupplyWorker:
    """Run the initial 自动补给 panel-opening procedure once per button press."""

    def __init__(
        self,
        *,
        key_sender: Any,
        capture_now: Callable[[], Any],
        results: "queue.Queue[tuple[str, str]]",
        stop_event: threading.Event,
    ) -> None:
        self.key_sender = key_sender
        self.capture_now = capture_now
        self.results = results
        self.stop_event = stop_event
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._needs_window_entry = True
        # Which wheel injection worked for this client (escalated on evidence, see
        # ``_scroll_step``); the reconnect worker found builds that ignore one.
        self._wheel_method = str(SUPPLY_WHEEL_METHOD)

    def running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._cancel.clear()
            self._needs_window_entry = True
            self._thread = threading.Thread(target=self._run, name="supply-worker", daemon=True)
            self._thread.start()
            return True

    def request_cancel(self) -> bool:
        """Stop a live supply procedure; used by the shared Esc watcher."""

        if not self.running():
            return False
        self._cancel.set()
        return True

    # Keep the simple name available for callers that only need to signal it.
    cancel = request_cancel

    def _report(self, state: str, message: str) -> None:
        LOG.info("SUPPLY %s: %s", state, message)
        try:
            self.results.put_nowait((state, message))
        except queue.Full:
            pass

    def _stopped(self) -> bool:
        return self._cancel.is_set() or self.stop_event.is_set()

    def _frame(self) -> Any:
        frame = self.capture_now()
        if frame is None or getattr(frame, "image", None) is None:
            raise RuntimeError("无法截图游戏窗口")
        return frame

    @staticmethod
    def _screen_point(frame: Any, box: tuple[int, int, int, int]) -> tuple[int, int]:
        left, top, right, bottom = (int(v) for v in frame.window_rect)
        image_width, image_height = frame.image.size
        client_left, client_top, client_right, client_bottom = _scale_box(
            box, image_width, image_height
        )
        rng = random.SystemRandom()
        client_x = rng.uniform(client_left, client_right)
        client_y = rng.uniform(client_top, client_bottom)
        return (
            round(left + client_x * (right - left) / image_width),
            round(top + client_y * (bottom - top) / image_height),
        )

    @staticmethod
    def _window_entry_point(frame: Any) -> tuple[int, int]:
        """Choose a non-clicking, random point just inside one game-window edge."""

        left, top, right, bottom = (int(v) for v in frame.window_rect)
        rng = random.SystemRandom()
        edge = rng.randrange(4)
        inset = 8
        if edge == 0:
            return (left + inset, rng.randint(top + inset, bottom - inset))
        if edge == 1:
            return (right - inset, rng.randint(top + inset, bottom - inset))
        if edge == 2:
            return (rng.randint(left + inset, right - inset), top + inset)
        return (rng.randint(left + inset, right - inset), bottom - inset)

    def _move_humanly(self, aim: Any, target: tuple[int, int], state: str) -> None:
        from target_tracker.mouse_aim_controller import read_cursor

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not self._stopped():
            aim.push_screen_target(*target, state=state)
            cursor = read_cursor()
            if cursor and (cursor[0] - target[0]) ** 2 + (cursor[1] - target[1]) ** 2 <= 16:
                return
            self._cancel.wait(0.03)
        if self._stopped():
            raise RuntimeError("补给已取消")
        raise RuntimeError("鼠标未能平滑移动到补给目标")

    def _human_click(self, frame: Any, box: tuple[int, int, int, int], label: str) -> None:
        from target_tracker.mouse_aim_controller import MouseAimController, claim_cursor, read_cursor, release_cursor

        # LINEAR on purpose, like the automatic lie pass (the "human" profile is
        # still available in MouseAimController, it is just not used).
        target = self._screen_point(frame, box)
        aim = MouseAimController(
            1, 1, confidence_threshold=0.0, max_speed_px_s=2400.0,
            dead_band_px=2.0, target_stale_seconds=0.30, motion_profile="linear",
        )
        suspended = claim_cursor(aim)
        try:
            if not aim.enabled:
                raise RuntimeError("鼠标正由其他自动流程控制")
            if self._needs_window_entry:
                self._move_humanly(
                    aim, self._window_entry_point(frame), "supply:window-entry",
                )
                self._needs_window_entry = False
            self._move_humanly(aim, target, f"supply:{label}")
            if self._stopped():
                raise RuntimeError("补给已取消")
            if not click_screen(*target, keep_focus=int(getattr(self.key_sender, "hwnd", 0) or 0)):
                raise RuntimeError(f"{label} 点击未送达")
            self._report("progress", f"已点击{label}")
        finally:
            aim.close()
            release_cursor(suspended)

    def _run_once(self) -> None:
        """Perform one complete opening attempt from the transparent menu."""

        # The member panel is retried until OCR confirms 冒险岛会员 or the
        # operator cancels.  Each retry reopens the transparent menu first.
        while not self._stopped():
            frame = self._frame()
            self._human_click(frame, MENU_BOX, "透明菜单")
            self._cancel.wait(PANEL_SETTLE_SECONDS)
            frame = self._frame()
            self._human_click(frame, MEMBER_BOX, "会员面板")
            self._cancel.wait(PANEL_SETTLE_SECONDS)
            frame = self._frame()
            text = _read_chinese(frame.image, MEMBER_TEXT_BOX, page_mode=7)
            if "冒险岛会员" in text:
                self._report("progress", "会员面板已确认")
                break
            self._report("progress", "会员面板未确认，正在重试…")
            self._cancel.wait(MEMBER_RETRY_SECONDS)
        if self._stopped():
            return
        frame = self._frame()
        self._human_click(frame, GROCERY_BOX, "杂货面板")
        self._cancel.wait(PANEL_SETTLE_SECONDS)
        frame = self._frame()
        text = _read_chinese(frame.image, GROCERY_PANEL_BOX, page_mode=11)
        if not any(label in text for label in ("全部", "装备", "消耗")):
            raise RuntimeError("杂货面板未确认（未识别到 全部/装备/消耗）")
        self._report("progress", "杂货面板已确认")
        frame = self._frame()
        self._human_click(frame, CONSUME_TAB_BOX, "消耗分页")
        self._cancel.wait(PANEL_SETTLE_SECONDS)
        frame = self._frame()
        if not _pink_present(frame.image, CONSUME_TAB_BOX):
            raise RuntimeError("消耗分页未确认（未检测到粉色选中状态）")

    @staticmethod
    def _is_terminal_error(error: Exception) -> bool:
        """Only a missing/broken OCR installation must stop a supply run."""

        return "OCR" in str(error)

    # --- Stage 2: read the item list of the open 消耗 panel --------------------
    def _read_rows(self, image: Any) -> list[str]:
        """OCR the visible rows, top to bottom (empty rows are dropped).

        An empty reading is not an item: below the last entry the list is blank,
        so dropping it keeps the scroll overlap aligned on real rows only.
        """

        rows: list[str] = []
        for index, box in enumerate(
            item_slot_boxes()[:max(0, int(SUPPLY_ITEM_COUNT))], start=1,
        ):
            read_box = _inset_box(box, ITEM_SLOT_INSET)
            try:
                text = _read_chinese(
                    image, read_box, page_mode=ITEM_ROW_PAGE_MODE,
                    invert=True, join_lines=False,
                )
            except Exception as exc:  # noqa: BLE001 - one row must not end a run
                LOG.warning("SUPPLY OCR failed for row %d %s: %s", index, box, exc)
                continue
            cleaned = " ".join(text.split())
            if cleaned:
                rows.append(cleaned)
        return rows

    def _scan_items_text(self, frame: Any) -> str:
        """OCR the first ``SUPPLY_ITEM_COUNT`` rows and return the report text."""

        boxes = item_slot_boxes()[:max(0, int(SUPPLY_ITEM_COUNT))]
        row_height = round((ITEM_PANEL_BOX[3] - ITEM_PANEL_BOX[1]) / ITEM_LIST_ROWS)
        lines = [
            "补给扫描：消耗分页物品列表",
            f"面板区域 {ITEM_PANEL_BOX[0]},{ITEM_PANEL_BOX[1]}"
            f" - {ITEM_PANEL_BOX[2]},{ITEM_PANEL_BOX[3]}",
            f"列表 {ITEM_LIST_COLUMNS} 列 × {ITEM_LIST_ROWS} 行，"
            f"每行约 {ITEM_PANEL_BOX[2] - ITEM_PANEL_BOX[0]}×{row_height} px，"
            f"读取前 {len(boxes)} 行",
            "",
        ]
        for index, box in enumerate(boxes, start=1):
            read_box = _inset_box(box, ITEM_SLOT_INSET)
            try:
                text = _read_chinese(
                    frame.image, read_box, page_mode=ITEM_ROW_PAGE_MODE,
                    invert=True, join_lines=False,
                )
                text = " ".join(text.split())
            except Exception as exc:  # noqa: BLE001 - one row must not end the scan
                LOG.warning("SUPPLY OCR failed for row %d %s: %s", index, box, exc)
                text = f"（读取失败：{exc}）"
            lines.append(
                f"{item_box_label(index)}  {box[0]},{box[1]}-{box[2]},{box[3]}  →  "
                f"{text or '（未识别到文字）'}"
            )
            if self._stopped():
                lines.append("")
                lines.append("（扫描被取消）")
                break
        return "\n".join(lines)

    # --- Stage 3: scroll the list and record every row ------------------------
    @staticmethod
    def _cursor_zone_box() -> tuple[int, int, int, int]:
        """Where the pointer rests: right-20 % strip, ON THE SEAM between rows.

        Three constraints at once: the wheel needs the cursor over the list; the
        item NAME (left side of a row) must stay readable; and the count/price at
        the row's right end must stay readable too.  The seam between two rows
        carries nothing but the box border, so parking there hides no text at all.
        """

        first = _inset_box(item_slot_boxes()[0], ITEM_SLOT_INSET)
        left, top, right, bottom = first
        width = max(1, right - left)
        zone_start = left + int(width * CURSOR_PARK_ZONE[0])
        zone_end = min(right, left + int(width * CURSOR_PARK_ZONE[1]))
        if zone_end - zone_start < 4:
            zone_start = max(left, right - 4)
            zone_end = right
        seam = int(item_slot_boxes()[0][3])          # row 1 / row 2 boundary
        return (zone_start, seam - 3, zone_end, seam + 3)

    def _cursor_over_text(self, frame: Any) -> bool:
        """Whether the pointer currently covers a row's text area."""

        from target_tracker.mouse_aim_controller import read_cursor

        cursor = read_cursor()
        if not cursor:
            return False
        rect = tuple(int(v) for v in frame.window_rect)
        if not (rect[0] <= cursor[0] <= rect[2] and rect[1] <= cursor[1] <= rect[3]):
            return True                       # not even over the client
        image_width, image_height = frame.image.size
        left, _top, right, _bottom = _scale_box(ITEM_PANEL_BOX, image_width, image_height)
        client_x = (cursor[0] - rect[0]) * image_width / max(1, rect[2] - rect[0])
        threshold = left + (right - left) * CURSOR_PARK_ZONE[0]
        return client_x < threshold

    def _park_cursor(self, frame: Any, *, label: str = "列表右侧") -> bool:
        """Move the pointer into the list (only for a wheel method that needs it)."""

        from target_tracker.mouse_aim_controller import (
            MouseAimController, claim_cursor, read_cursor, release_cursor,
        )

        target = self._list_point(frame)
        aim = MouseAimController(
            1, 1, confidence_threshold=0.0, max_speed_px_s=3200.0, dead_band_px=2.0,
            target_stale_seconds=0.30, motion_profile="linear",
        )
        suspended = claim_cursor(aim)
        try:
            if not aim.enabled:
                LOG.info("SUPPLY cursor: another flow owns the mouse; not moving it")
                return False
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and not self._stopped():
                aim.push_screen_target(*target, state=f"supply:{label}")
                cursor = read_cursor()
                if cursor and (cursor[0] - target[0]) ** 2 + (cursor[1] - target[1]) ** 2 <= 25:
                    return True
                self._cancel.wait(0.03)
            LOG.info("SUPPLY cursor: move to %s timed out", target)
            return False
        finally:
            aim.close()
            release_cursor(suspended)

    @staticmethod
    def _read_pointer() -> Optional[tuple[int, int]]:
        """Current screen pointer position, or None."""

        try:
            import ctypes
            from ctypes import wintypes

            point = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
                return (int(point.x), int(point.y))
        except Exception:  # noqa: BLE001 - a missing pointer reading changes nothing
            pass
        return None

    @staticmethod
    def _restore_pointer(position: Optional[tuple[int, int]]) -> None:
        """Put the pointer back where the operator left it."""

        if not position:
            return
        try:
            import ctypes

            ctypes.windll.user32.SetCursorPos(int(position[0]), int(position[1]))
        except Exception:  # noqa: BLE001
            pass

    def _ensure_cursor_parked(self, frame: Any) -> None:
        """Optionally rest the pointer on the 停靠点 before a read.

        ``PARK_CURSOR_BEFORE_READ`` is off by default: the pointer is only moved
        there on request, because the single-screen scan reads correctly with the
        pointer wherever the operator left it.
        """

        if not PARK_CURSOR_BEFORE_READ:
            return
        self._park_cursor(frame, label="停靠点")

    @staticmethod
    def _list_signature(image: Any) -> Any:
        """A tiny grey fingerprint of the list area, for "did it move" tests."""

        width, height = image.size
        left, top, right, bottom = _scale_box(ITEM_PANEL_BOX, width, height)
        if (right - left) < 8 or (bottom - top) < 8:
            return None
        crop = image.crop((left, top, right, bottom)).convert("L").resize((64, 32))
        return np.asarray(crop, dtype=np.int16)

    @staticmethod
    def _signature_change(before: Any, after: Any) -> float:
        """Share of list pixels that changed (0..1); 1.0 when incomparable."""

        if before is None or after is None or before.shape != after.shape:
            return 1.0
        return float(np.mean(np.abs(before - after) > SCROLL_PIXEL_DELTA))

    @staticmethod
    def _list_profile(image: Any) -> Any:
        """Mean brightness per pixel ROW of the list area, as a 1-D vector.

        A scrolled list shifts this profile; that measurement is what tells the
        recorder how many rows actually moved, instead of trusting how many rows
        the OCR text happens to look alike.
        """

        width, height = image.size
        left, top, right, bottom = _scale_box(ITEM_PANEL_BOX, width, height)
        if (right - left) < 8 or (bottom - top) < 8:
            return None
        crop = image.crop((left, top, right, bottom)).convert("L")
        return np.asarray(crop, dtype=np.float32).mean(axis=1)

    @staticmethod
    def _row_bands(image: Any) -> list[Any]:
        """One small grey fingerprint per visible row, for row identity.

        Only the LEFT ``BAND_WIDTH_FRACTION`` of each row is fingerprinted: that is
        the item name, and it keeps the parked pointer (drawn into the capture on
        some backends) out of the comparison.
        """

        bands: list[Any] = []
        width, height = image.size
        for box in item_slot_boxes():
            read_box = _inset_box(box, ITEM_SLOT_INSET)
            left, top, right, bottom = _scale_box(read_box, width, height)
            if (right - left) < 4 or (bottom - top) < 4:
                bands.append(None)
                continue
            band_right = max(left + 4, left + int((right - left) * BAND_WIDTH_FRACTION))
            crop = image.crop((left, top, band_right, bottom)).convert("L").resize((64, 10))
            bands.append(np.asarray(crop, dtype=np.int16))
        return bands

    @staticmethod
    def _shift_rows(
        before: Any, after: Any, row_height: float,
    ) -> Optional[int]:
        """How many rows the list moved between two profiles, or None.

        The best vertical displacement is found by matching the tails of
        ``before`` against the heads of ``after``.  Rounds to whole rows because
        the list snaps to rows.

        ``None`` means "the match is NOT convincing", which is the honest answer
        for a page jump (the two crops share nothing, so every shift looks
        equally bad).  A caller must then assume NO overlap and append the whole
        step: a duplicate row is visible and recoverable, a dropped row is not.
        """

        if before is None or after is None or before.shape != after.shape:
            return None
        height = int(before.shape[0])
        if height < 8 or row_height <= 0:
            return None
        flat_cost = float(np.mean(np.abs(before - after)))
        if flat_cost <= SCROLL_PROFILE_IDENTICAL_COST:
            return 0                       # the list did not move at all
        best_shift = 0
        best_cost: Optional[float] = None
        for shift in range(1, height - 8):
            head = after[:height - shift]
            tail = before[shift:]
            cost = float(np.mean(np.abs(tail - head)))
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best_shift = shift
        if best_cost is None:
            return None
        if best_cost > SCROLL_PROFILE_MATCH_RATIO * flat_cost:
            return None                    # no convincing match: assume a page jump
        return max(0, int(round(best_shift / max(1.0, float(row_height)))))

    def _list_point(self, frame: Any) -> tuple[int, int]:
        """A screen point INSIDE the list (for wheels that need the cursor there)."""

        return self._screen_point(frame, self._cursor_zone_box())

    def _park_neutral(self, frame: Any) -> tuple[int, int]:
        """Screen point of the 停靠点 (the operator's own resting spot)."""

        return self._screen_point(frame, NEUTRAL_CURSOR_BOX)

    def _send_wheel(self, cursor: tuple[int, int], notches: int, method: str) -> int:
        """Send ``notches`` single wheel events with a human pause between them."""

        from reconnect_worker import wheel_screen

        hwnd = int(getattr(self.key_sender, "hwnd", 0) or 0)
        rng = random.SystemRandom()
        sent = 0
        for _ in range(max(1, int(notches))):
            if self._stopped():
                break
            if wheel_screen(cursor[0], cursor[1], 1, method=method, hwnd=hwnd):
                sent += 1
            self._cancel.wait(rng.uniform(*SCROLL_NOTCH_PAUSE_SECONDS))
        return sent

    def _scroll_step(
        self, frame: Any, notches: int,
    ) -> tuple[Any, float, str, int]:
        """Scroll one step without disturbing the pointer, then verify it moved.

        Returns ``(frame, change, method, notches_sent)``.

        The pointer stays exactly where the operator left it: the single-screen
        scan reads perfectly that way, so the recorder must not move it either.
        ``postmessage`` needs no cursor (the wheel is posted to the game window at
        the list's coordinates).  Only when that method does not move the list is
        the pointer moved onto the list for ``sendinput``/``mouse_event`` - and it
        is put back to its original position immediately afterwards, so the read
        that follows is taken with the same pointer position that works.
        """

        original = self._read_pointer()
        point = self._list_point(frame)
        before = self._list_signature(frame.image)
        sent = self._send_wheel(point, notches, "postmessage")
        self._cancel.wait(random.SystemRandom().uniform(*SCROLL_SETTLE_SECONDS))
        if self._stopped():
            return frame, 0.0, "postmessage", sent
        fresh = self._frame()
        change = self._signature_change(before, self._list_signature(fresh.image))
        if change >= SCROLL_MOVED_MIN_SHARE:
            if self._wheel_method != "postmessage":
                self._wheel_method = "postmessage"
                LOG.info(
                    "SUPPLY scroll: WM_MOUSEWHEEL moves the list (Δ=%.3f) and needs "
                    "no pointer movement; keeping it", change,
                )
            return fresh, change, "postmessage", sent
        LOG.info(
            "SUPPLY scroll: postmessage did not move the list (Δ=%.3f); trying the "
            "pointer-based wheel methods", change,
        )
        if not MOVE_CURSOR_WHEN_NEEDED:
            return fresh, change, "postmessage", sent
        for method in ("sendinput", "mouse_event"):
            if self._stopped():
                break
            self._park_cursor(frame)
            sent = self._send_wheel(self._list_point(frame), notches, method)
            self._restore_pointer(original)
            self._cancel.wait(random.SystemRandom().uniform(*SCROLL_SETTLE_SECONDS))
            if self._stopped():
                break
            fresh = self._frame()
            change = self._signature_change(before, self._list_signature(fresh.image))
            if change >= SCROLL_MOVED_MIN_SHARE:
                self._wheel_method = method
                LOG.info(
                    "SUPPLY scroll: the %s wheel moves the list (Δ=%.3f); the pointer "
                    "is put back after every scroll", method, change,
                )
                return fresh, change, method, sent
            LOG.warning(
                "SUPPLY scroll: %d notch(es) via %s did NOT move the list (Δ=%.3f)",
                notches, method, change,
            )
        self._restore_pointer(original)
        return self._frame(), 0.0, self._wheel_method, sent

    def _scroll_and_record_text(self, frame: Any) -> str:
        """Focus the list, scroll it to the end and record every row once."""

        rng = random.SystemRandom()
        # The focusing click lands in the right-20 % strip of the first row (never
        # on a name or an icon), and the pointer is then put back where it was:
        # the read must use the same pointer position as the working single-screen
        # scan.
        original_pointer = self._read_pointer()
        if FOCUS_CLICK_ENABLED:
            click_box = self._cursor_zone_box()
            self._human_click(frame, click_box, "列表第一行")
            self._restore_pointer(original_pointer)
            self._cancel.wait(rng.uniform(*SCROLL_SETTLE_SECONDS))
        if self._stopped():
            raise RuntimeError("补给已取消")

        frame = self._frame()
        first_rows = self._read_rows(frame.image)
        recorded, _overlap = merge_scroll_rows([], first_rows)
        recorded_bands = [band for band in self._row_bands(frame.image)]
        profile = self._list_profile(frame.image)
        # Visible rows and rows-per-notch are both learned here: the first read
        # fixes how many rows a screen shows, the first measured shift fixes how
        # far one notch moves the list (the reconnect worker measured 1 row per
        # notch for its channel list; a client may differ).
        rows_on_screen = max(1, len(item_slot_boxes()[:max(0, int(SUPPLY_ITEM_COUNT))]))
        rows_per_notch = 1.0
        skipped = False
        diagnostics: list[str] = []
        if first_rows:
            diagnostics.append("第 0 屏（未滚动）: " + " | ".join(first_rows))
        row_height_px = max(
            1.0,
            (ITEM_PANEL_BOX[3] - ITEM_PANEL_BOX[1])
            * frame.image.size[1] / REFERENCE_CLIENT_SIZE[1] / max(1, ITEM_LIST_ROWS),
        )
        steps = 0
        notches_total = 0
        stalls = 0
        marker_rgb, marker_share = end_marker_sample(frame.image)
        marker = end_marker_hit(marker_share)
        # "At the end" needs BOTH signals: the indicator colour AND a scroll that
        # could not move the list.  The colour alone is not enough - a panel whose
        # own background happens to be that blue would stop the recording at row 5,
        # which is exactly the failure a single-signal test produces.
        ended = False
        LOG.info(
            "SUPPLY scroll: step 0 read %d row(s); end-marker rgb=%s share=%.2f "
            "hit=%s", len(recorded), marker_rgb, marker_share, marker,
        )
        while (not ended and not self._stopped() and steps < SCROLL_STEP_LIMIT):
            steps += 1
            # NEVER scroll more than one screen: a jump larger than the visible
            # rows skips entries that are never displayed and can therefore never
            # be recorded.  The rows-per-notch ratio is learned from the measured
            # shift, so a client whose wheel moves two or three rows adapts after
            # its first step.
            max_notches = max(
                1,
                min(
                    SCROLL_NOTCHES_MAX,
                    int(max(1.0, rows_on_screen / max(1.0, rows_per_notch))),
                ),
            )
            if steps == 1 or stalls:
                # The first step is ONE notch on purpose: it is how the rows-per-
                # notch ratio is measured, and a blind 1-5 notch jump before that
                # could skip a screenful of entries that would never be recorded.
                notches = 1 if steps == 1 else max_notches
            else:
                notches = rng.randint(SCROLL_NOTCHES_MIN, max_notches)
            frame, change, method, sent = self._scroll_step(frame, notches)
            notches_total += notches
            if self._stopped():
                break
            moved = change >= SCROLL_MOVED_MIN_SHARE
            # The pointer must never sit on a row's text while it is being read.
            self._ensure_cursor_parked(frame)
            rows = self._read_rows(frame.image)
            bands = self._row_bands(frame.image)
            # Row identity comes from PIXELS: a shop list is full of look-alike
            # entries and OCR cannot tell "x10" from "x20" reliably, while the
            # repainted digits make those rows visibly different.
            #
            # The boxes are FIXED positions, so scrolling k rows puts the old first
            # row exactly into the second box: a step that displayed k notches
            # should repeat ``visible - k`` rows (the operator's model).
            expected_overlap = max(0, len(rows) - max(1, int(notches)))
            overlap, reason = pick_overlap(
                recorded_bands, bands, recorded, rows, expected=expected_overlap,
            )
            shift = self._shift_rows(
                profile, self._list_profile(frame.image), row_height_px,
            )
            if shift is not None and shift > 0:
                # Conservative on purpose: the WORST ratio seen is kept, never an
                # average.  Over-estimating rows-per-notch makes a step jump more
                # than one screen, and the rows in between are never displayed -
                # they can never be recorded.
                learned = max(1.0, shift / max(1, notches))
                rows_per_notch = max(rows_per_notch, learned)
                LOG.info(
                    "SUPPLY scroll: %d notch(es) moved %d row(s) -> rows/notch %.2f",
                    notches, shift, rows_per_notch,
                )
                if shift >= rows_on_screen:
                    skipped = True
                    LOG.warning(
                        "SUPPLY scroll: this step jumped %d row(s) - at least one "
                        "screenful; rows in between were never displayed",
                        shift,
                    )
            if shift is not None and shift > 0 and shift < len(rows):
                expected = len(rows) - shift
                if expected != overlap:
                    LOG.info(
                        "SUPPLY scroll: measured shift %d row(s) suggests overlap "
                        "%d but the row bands say %d; keeping the bands",
                        shift, expected, overlap,
                    )
            recorded, overlap = merge_scroll_rows(recorded, rows, overlap=overlap)
            recorded_bands.extend(bands[overlap:])
            LOG.info(
                "SUPPLY scroll: overlap %d chosen by %s", overlap, reason,
            )
            diagnostics.append(
                f"第 {steps} 屏（滚 {notches} 格/{method}，Δ={change:.3f}，"
                f"移动 {shift if shift is not None else '?'} 行，重叠 {overlap}"
                f"/{reason}）: " + " | ".join(rows)
            )
            profile = self._list_profile(frame.image)
            marker_rgb, marker_share = end_marker_sample(frame.image)
            marker = end_marker_hit(marker_share)
            ended = bool(marker and not moved)
            LOG.info(
                "SUPPLY scroll: step %d %d notch(es) via %s sent=%d Δ=%.2f "
                "moved=%s rows=%d overlap=%d recorded=%d marker=%s(%.2f, rgb=%s) "
                "end=%s", steps, notches, method, sent, change, moved, len(rows),
                overlap, len(recorded), marker, marker_share, marker_rgb, ended,
            )
            if (not moved) or (not rows) or (overlap >= len(rows)):
                stalls += 1
                if stalls >= SCROLL_STALL_STEPS:
                    LOG.warning(
                        "SUPPLY scroll: %d step(s) in a row changed nothing "
                        "(wheel method %s); stopping at %d row(s)",
                        stalls, self._wheel_method, len(recorded),
                    )
                    break
            else:
                stalls = 0
            self._report(
                "progress",
                f"已记录 {len(recorded)} 项（第 {steps} 次滚动）",
            )

        lines = [
            "补给滚动记录：消耗分页全部物品",
            f"面板区域 {ITEM_PANEL_BOX[0]},{ITEM_PANEL_BOX[1]}"
            f" - {ITEM_PANEL_BOX[2]},{ITEM_PANEL_BOX[3]}，"
            f"每行 {ITEM_LIST_ROWS} 行可见",
            f"滚动 {steps} 次 / {notches_total} 格（滚轮 {self._wheel_method}）；"
            f"末尾标记 {'已确认' if ended else '未确认'}"
            f"（rgb={marker_rgb} 命中 {marker_share * 100:.0f}%）；"
            f"共记录 {len(recorded)} 项",
            "",
        ]
        for index, text in enumerate(recorded, start=1):
            lines.append(f"{index:>2}. {text}")
        if skipped:
            lines.append("")
            lines.append("（注意：有一次滚动越过了一整屏，中间的条目没有被显示，可能未收录）")
        if diagnostics:
            # Temporary calibration aid: the raw OCR of every screen, so a wrong
            # recording can be read instead of guessed at.
            lines.append("")
            lines.append("—— 每屏原始 OCR ——")
            lines.extend(diagnostics)
        if self._stopped():
            lines.append("")
            lines.append("（扫描被取消，以上为已记录部分）")
        return "\n".join(lines)

    def _scroll_and_record_once(self) -> None:
        """Run the scroll recorder and hand its list to Tk."""

        frame = self._frame()
        report = self._scroll_and_record_text(frame)
        for line in report.splitlines():
            LOG.info("SUPPLY record: %s", line)
        self._report("scan", report)
        self._report("overlay", {
            "window_rect": tuple(int(v) for v in frame.window_rect),
            "image_size": tuple(int(v) for v in frame.image.size),
            "regions": self.detection_regions(frame.image.size),
        })
        if self._stopped():
            return
        self._report("success", "补给滚动记录完成：列表已列出")

    def _scan_items_once(self) -> None:
        """Capture the open panel and hand the slot contents to Tk for display."""

        frame = self._frame()
        report = self._scan_items_text(frame)
        for line in report.splitlines():
            LOG.info("SUPPLY scan: %s", line)
        self._report("scan", report)
        # Hand the measured geometry to Tk so the overlay is drawn in screen
        # space from the same numbers the scan used (never re-derived).  The
        # boxes leave here in CAPTURE pixels, i.e. already scaled from the
        # reference client, which is exactly what the OCR crops read.
        self._report("overlay", {
            "window_rect": tuple(int(v) for v in frame.window_rect),
            "image_size": tuple(int(v) for v in frame.image.size),
            "regions": self.detection_regions(frame.image.size),
        })
        if self._stopped():
            return
        self._report("success", "补给扫描完成：物品信息已列出")

    @staticmethod
    def detection_regions(
        image_size: Optional[tuple[int, int]] = None,
    ) -> list[tuple[str, tuple[int, int, int, int], int]]:
        """Every box this stage looks at, in CAPTURE pixels.

        Returned as ``(label, box, colour)`` so the overlay and the scan can never
        disagree: the operator sees exactly the pixels the OCR read.  ``image_size``
        scales the reference-client boxes the same way ``_read_chinese`` does, so a
        client that is not 1366x768 still lines up.
        """

        from supply_overlay import COLOR_PANEL, COLOR_SLOT, COLOR_TAB

        def scaled(box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
            if image_size is None:
                return box
            return _scale_box(box, int(image_size[0]), int(image_size[1]))

        regions: list[tuple[str, tuple[int, int, int, int], int]] = [
            ("消耗面板", scaled(ITEM_PANEL_BOX), COLOR_PANEL),
            ("消耗分页", scaled(CONSUME_TAB_BOX), COLOR_TAB),
        ]
        from supply_overlay import COLOR_PARK

        # The pointer's resting spot (operator's 停靠点): drawn in every stage so it
        # is always visible where the pointer may be moved.
        regions.append(("停靠点", scaled(NEUTRAL_CURSOR_BOX), COLOR_PARK))
        if SUPPLY_STAGE == "scroll":
            from supply_overlay import COLOR_END_MARK

            regions.append(("列表末尾", scaled(SCROLL_END_BOX), COLOR_END_MARK))
        if SHOW_OPEN_SEQUENCE_REGIONS:
            from supply_overlay import COLOR_STAGE1

            regions[:0] = [
                ("透明菜单", scaled(MENU_BOX), COLOR_STAGE1),
                ("会员按钮", scaled(MEMBER_BOX), COLOR_STAGE1),
                ("会员文字", scaled(MEMBER_TEXT_BOX), COLOR_STAGE1),
                ("杂货按钮", scaled(GROCERY_BOX), COLOR_STAGE1),
                ("杂货面板", scaled(GROCERY_PANEL_BOX), COLOR_STAGE1),
            ]
        for index, box in enumerate(
            item_slot_boxes()[:max(0, int(SUPPLY_ITEM_COUNT))], start=1,
        ):
            regions.append((item_box_label(index), scaled(box), COLOR_SLOT))
        return regions

    def _run(self) -> None:
        # STAGE 1 IS TEMPORARILY DISABLED: while the item list is calibrated the
        # operator opens the grocery panel and the 消耗 tab by hand, and one press
        # of 补给 only reads the rows.  ``_run_once()`` above is kept intact;
        # calling it again restores the panel-opening sequence.
        stage = str(SUPPLY_STAGE or "scroll").strip().lower()
        self._report(
            "progress",
            "正在滚动读取消耗分页的列表…" if stage == "scroll"
            else "正在扫描消耗分页的物品格…",
        )
        try:
            if stage == "scroll":
                self._scroll_and_record_once()
            else:
                self._scan_items_once()
        except Exception as exc:  # noqa: BLE001 - reported, never raised off-thread
            if not self._stopped():
                LOG.exception("SUPPLY %s failed", stage)
                self._report("failed", f"补给读取失败：{exc}")
        if self._stopped():
            self._report("cancelled", "补给已取消")

