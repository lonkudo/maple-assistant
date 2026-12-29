"""Adaptive target filtering for cursor tracking, independent of input output."""

from math import hypot
from time import monotonic


class AdaptiveTargetSmoother:
    """Suppress tiny jitter, blend nearby targets, and follow large moves quickly."""

    def __init__(self, *, deadband=3.0, near_distance=24.0, far_distance=80.0,
                 near_weight=0.35, stale_seconds=1.0):
        self.deadband = deadband
        self.near_distance = near_distance
        self.far_distance = far_distance
        self.near_weight = near_weight
        self.stale_seconds = stale_seconds
        self.point = None
        self.last_time = None

    def update(self, x, y, *, now=None):
        now = monotonic() if now is None else float(now)
        x, y = float(x), float(y)
        if self.point is None or self.last_time is None or now - self.last_time > self.stale_seconds:
            self.point = (x, y)
        else:
            px, py = self.point
            distance = hypot(x - px, y - py)
            if distance > self.deadband:
                fraction = min(1.0, max(0.0, (distance - self.near_distance) /
                                            (self.far_distance - self.near_distance)))
                weight = self.near_weight + (1.0 - self.near_weight) * fraction
                self.point = (px + (x - px) * weight, py + (y - py) * weight)
        self.last_time = now
        return self.point
