"""Synthetic detections for tests: people walking along scripted paths.

Each person is a list of (time_s, x, y) waypoints for their feet, in frame pixels;
their box is interpolated between waypoints and only exists between the first and
last waypoint. Optional jitter and dropped detections make it realistic enough to
exercise the tracker.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass

from people_counter.core.types import BBox, Detection, DetectionFrame

FRAME = (1920, 1080)
T0 = 1_764_590_400.0  # 2025-12-01 12:00:00 UTC; any fixed time works


@dataclass
class Walker:
    waypoints: list[tuple[float, float, float]]  # (t, foot_x, foot_y)
    width: float = 90.0
    height: float = 260.0
    confidence: float = 0.8

    def foot_at(self, t: float) -> tuple[float, float] | None:
        wp = self.waypoints
        if t < wp[0][0] or t > wp[-1][0]:
            return None
        for (t1, x1, y1), (t2, x2, y2) in zip(wp, wp[1:], strict=False):
            if t1 <= t <= t2:
                f = 0.0 if t2 == t1 else (t - t1) / (t2 - t1)
                return x1 + f * (x2 - x1), y1 + f * (y2 - y1)
        return wp[-1][1], wp[-1][2]


def frames(
    walkers: list[Walker],
    duration_s: float,
    fps: float = 30.0,
    jitter_px: float = 0.0,
    drop_rate: float = 0.0,
    false_positive_rate: float = 0.0,
    seed: int = 1,
) -> Iterator[DetectionFrame]:
    rng = random.Random(seed)
    n = int(duration_s * fps)
    for i in range(n + 1):
        t = i / fps
        dets = []
        for w in walkers:
            foot = w.foot_at(t)
            if foot is None or rng.random() < drop_rate:
                continue
            fx = foot[0] + rng.uniform(-jitter_px, jitter_px)
            fy = foot[1] + rng.uniform(-jitter_px, jitter_px)
            box = BBox(fx - w.width / 2, fy - w.height, fx + w.width / 2, fy)
            dets.append(Detection(box, w.confidence))
        if rng.random() < false_positive_rate:
            x, y = rng.uniform(100, 1800), rng.uniform(300, 1000)
            dets.append(Detection(BBox(x, y - 200, x + 80, y), 0.5))
        yield DetectionFrame(T0 + t, dets, FRAME)


def standing(x: float, y: float, t_from: float, t_to: float, **kw) -> Walker:
    return Walker([(t_from, x, y), (t_to, x, y)], **kw)
