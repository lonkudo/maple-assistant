"""Thread-safe sequence planner for the optional 组合攻击 mode.

This module only decides which attack key belongs to the next eligible attack
beat.  It has no dependency on UI, movement, capture, or key delivery, so the
normal AttackWorker remains the sole owner of timing and input arbitration.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import random
import threading
from typing import Iterable, Optional

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ComboAttackSlot:
    """One consecutive run in a combo attack sequence."""

    minimum: int
    maximum: int
    key: Optional[str]

    @classmethod
    def from_value(cls, value: object) -> "ComboAttackSlot":
        """Make a safe slot from a persisted/UI mapping."""

        data = value if isinstance(value, dict) else {}
        try:
            minimum = int(data.get("min_count", 1))
        except (TypeError, ValueError):
            minimum = 1
        try:
            maximum = int(data.get("max_count", minimum))
        except (TypeError, ValueError):
            maximum = minimum
        minimum = max(0, min(999, minimum))
        maximum = max(0, min(999, maximum))
        if minimum > maximum:
            minimum, maximum = maximum, minimum
        raw_key = str(data.get("key", "-")).strip().casefold()
        key = None if raw_key in ("", "-", "none", "null") else raw_key
        return cls(minimum, maximum, key)


class ComboAttackPlan:
    """Advance three optional key runs without coupling to the attack clock.

    A key is returned once for every eligible attack beat.  A ``None`` key is
    a deliberate idle beat: the surrounding AttackWorker keeps its cadence,
    but does not send an input.  Equal bounds never call the random generator.

    **Order mode.**  ``order`` selects how a ROUND is played:

    * ``0`` (顺序, the default) - the three runs are played in the configured
      order, exactly as they always were;
    * ``1`` (乱序) - the order of ONE round is shuffled, and a new shuffle is
      drawn when the next round starts.  The run contents and their counts do
      not change: only which run comes first/second/third.

    Shuffling per round (not per beat) keeps each run's count intact, so a
    "3 + 2 + 1" plan still spends 3, 2 and 1 beats - it just may do them in a
    different order.
    """

    SLOT_COUNT = 3
    ORDER_SEQUENTIAL = 0
    ORDER_SHUFFLE = 1

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._enabled = False
        self._order_mode = self.ORDER_SEQUENTIAL
        self._slots = tuple(
            ComboAttackSlot(1, 1, None) for _ in range(self.SLOT_COUNT)
        )
        self._play_order = [0, 1, 2]        # slot indices, in the order played
        self._order_pos = 0
        self._remaining = 0

    def configure(
        self, enabled: bool, slots: Iterable[object], *,
        order: int = ORDER_SEQUENTIAL,
    ) -> None:
        normalized = [ComboAttackSlot.from_value(slot) for slot in slots]
        normalized = normalized[:self.SLOT_COUNT]
        while len(normalized) < self.SLOT_COUNT:
            normalized.append(ComboAttackSlot(1, 1, None))
        try:
            order_mode = int(order)
        except (TypeError, ValueError):
            order_mode = self.ORDER_SEQUENTIAL
        if order_mode != self.ORDER_SHUFFLE:
            order_mode = self.ORDER_SEQUENTIAL
        with self._lock:
            normalized_slots = tuple(normalized)
            if (self._enabled == bool(enabled)
                    and self._slots == normalized_slots
                    and self._order_mode == order_mode):
                return
            self._enabled = bool(enabled)
            self._slots = normalized_slots
            self._order_mode = order_mode
            self._restart_round_locked()

    # --- round / order helpers (call with the lock held) -------------------
    def _restart_round_locked(self) -> None:
        count = len(self._slots)
        order = list(range(count))
        if self._order_mode == self.ORDER_SHUFFLE and count > 1:
            random.shuffle(order)
            LOG.debug("combo attack: round order %s", order)
        self._play_order = order
        self._order_pos = 0
        self._remaining = 0

    def _current_slot_locked(self) -> ComboAttackSlot:
        index = self._play_order[self._order_pos % len(self._play_order)]
        return self._slots[index]

    def _advance_locked(self) -> None:
        """Move to the next run of this round; a finished round reshuffles."""

        self._order_pos += 1
        if self._order_pos >= len(self._play_order):
            self._restart_round_locked()

    def peek_key(self, default_key: str) -> Optional[str]:
        """Return the current key without consuming its configured count."""

        with self._lock:
            if not self._enabled:
                return default_key
            if self._remaining > 0:
                return self._current_slot_locked().key
            # A zero-count run is disabled for this pass.  Walk forward until
            # one run samples a positive count; if every run is zero, return
            # a safe idle beat without inventing an attack.
            for _ in range(len(self._slots)):
                slot = self._current_slot_locked()
                # Identical bounds are intentionally deterministic.
                self._remaining = (
                    slot.minimum if slot.minimum == slot.maximum
                    else random.randint(slot.minimum, slot.maximum)
                )
                if self._remaining > 0:
                    return slot.key
                self._advance_locked()
            return None

    def consume(self) -> None:
        """Consume one approved beat after the attack worker accepts it."""

        with self._lock:
            if not self._enabled:
                return
            if self._remaining <= 0:
                return
            self._remaining -= 1
            if self._remaining <= 0:
                self._advance_locked()


__all__ = ["ComboAttackPlan", "ComboAttackSlot"]
