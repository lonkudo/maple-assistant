"""Background-warmed ABCurves stream for the exclusive cursor controller."""
from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

from runtime_paths import application_root

LOG = logging.getLogger(__name__)
_state_lock = threading.Lock()
_lease = threading.Lock()
_planner = None
_warming = False


def start_warmup():
    """Load once off the UI thread; return immediately."""
    global _warming
    with _state_lock:
        if _warming or _planner is not None:
            return
        _warming = True

    def load():
        global _planner, _warming
        try:
            from abcurves.continuous import ContinuousPlanner
            assets = Path(application_root(__file__)) / 'abcurves_models' / 'continuous'
            model = ContinuousPlanner(assets=assets, seed=7, prewarm=True)
            with _state_lock:
                _planner = model
            LOG.info('ABCurves continuous planner ready')
        except Exception:
            LOG.exception('ABCurves unavailable; linear fallback remains active')
        finally:
            with _state_lock:
                _warming = False
    threading.Thread(target=load, name='abcurves-warmup', daemon=True).start()


class CursorStream:
    """One screen-space stream, translating screen-down to planner-up."""

    def __init__(self, origin):
        with _state_lock:
            model = _planner
        if model is None or not _lease.acquire(blocking=False):
            raise RuntimeError('ABCurves planner is not ready or already in use')
        self.model = model
        self.origin = tuple(map(float, origin))
        self.time_us = 0
        self.closed = False
        try:
            self.model.reset(initial_xy=(0.0, 0.0), seed=7)
        except Exception:
            self.close()
            raise

    def advance(self, target, interval_seconds):
        x = float(target[0]) - self.origin[0]
        y = self.origin[1] - float(target[1])
        self.model.update_target((x, y), timestamp_us=self.time_us)
        self.time_us += max(1000, min(50000, int(interval_seconds * 1_000_000)))
        result = self.model.advance(self.time_us)['xy']
        if not len(result):
            return None
        px, py = map(float, result[-1])
        if not math.isfinite(px) or not math.isfinite(py):
            raise ValueError('ABCurves returned non-finite coordinates')
        return self.origin[0] + px, self.origin[1] - py

    def reanchor(self, position):
        """Reconcile planner history with the actual guarded cursor position."""
        self.origin = tuple(map(float, position))
        self.time_us = 0
        self.model.reset(initial_xy=(0.0, 0.0), seed=7)

    def close(self):
        if not self.closed:
            self.closed = True
            _lease.release()
