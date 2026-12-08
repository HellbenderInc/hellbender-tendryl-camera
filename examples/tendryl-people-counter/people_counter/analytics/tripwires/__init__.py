"""Tripwires: count people crossing a line on the floor, in each direction.

A tripwire is two points in the config file (``tripwires:``). Looking from the first point
to the second, crossing towards the right-hand side counts as **in** and towards the
left as **out**; the dashboard draws an arrow on the "in" side. (In camera pixels, y
grows downwards, so a line drawn left to right counts people walking *down* the
picture, usually towards the camera, as "in".)

Like regions, crossings use each person's feet (ground-contact point), so draw tripwires
on the floor, across a doorway or corridor.

Two things keep the count honest:

* **Hysteresis.** A person's side only changes once their feet are ``margin_px``
  (module option, default 20) past the line, so someone standing on it, whose box
  jitters by a few pixels, doesn't rack up crossings.
* **Within the line.** The crossing point must be between the two ends, so walking
  around the end of a line isn't a crossing.

Series: ``tripwire:<name>:in`` and ``tripwire:<name>:out``, each the number of crossings
since local midnight. Totals survive restarts and config edits: they are rebuilt
from history (see :meth:`restore`). Each crossing is also reported as a member with
a unique event ID, so history records exactly how many crossings happened per
interval.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from people_counter.analytics.base import AnalyticsModule, register
from people_counter.config.schema import TripwireConfig
from people_counter.core.types import TrackedFrame

# Unique across module instances, so crossings from before and after a config reload
# never share an ID within one history interval.
_EVENT_IDS = itertools.count(1)
FORGET_AFTER_S = 10.0  # drop a person's side once they have been gone this long


def series_names(name: str) -> tuple[str, str]:
    return f"tripwire:{name}:in", f"tripwire:{name}:out"


def next_midnight(ts: float) -> float:
    day = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0)
    return (day + timedelta(days=1)).timestamp()


class _TripwireState:
    def __init__(self, tripwire: TripwireConfig, margin_px: float) -> None:
        self.tripwire = tripwire
        (self.ax, self.ay), (self.bx, self.by) = tripwire.points
        self.dx, self.dy = self.bx - self.ax, self.by - self.ay
        self.length = math.hypot(self.dx, self.dy)
        self.margin = margin_px
        self.total_in = 0
        self.total_out = 0
        # track ID -> (side, x, y, last seen): the side a person was last clearly on
        self.sides: dict[int, tuple[int, float, float, float]] = {}

    def signed_distance(self, x: float, y: float) -> float:
        """Distance from the line, positive on the "in" (right-hand) side."""
        return (self.dx * (y - self.ay) - self.dy * (x - self.ax)) / self.length

    def within_line(self, x0: float, y0: float, d0: float, x1: float, y1: float, d1: float):
        """Does the path (x0, y0) → (x1, y1), which changes side, cross between the ends?"""
        f = d0 / (d0 - d1)  # where along the path it meets the (infinite) line
        cx, cy = x0 + f * (x1 - x0), y0 + f * (y1 - y0)
        t = ((cx - self.ax) * self.dx + (cy - self.ay) * self.dy) / self.length**2
        slack = self.margin / self.length  # a little leeway at the ends
        return -slack <= t <= 1 + slack

    def update(self, people, ts: float) -> list[str]:
        """Returns "in"/"out" for each crossing in this frame."""
        crossings = []
        for p in people:
            x, y = p.ground_point
            d = self.signed_distance(x, y)
            if abs(d) < self.margin:
                # On the line: undecided. Remember we saw them, keep the old side.
                if p.track_id in self.sides:
                    side, sx, sy, _ = self.sides[p.track_id]
                    self.sides[p.track_id] = (side, sx, sy, ts)
                continue
            side = 1 if d > 0 else -1
            prev = self.sides.get(p.track_id)
            if prev is not None and prev[0] != side:
                _, px, py, _ = prev
                if self.within_line(px, py, self.signed_distance(px, py), x, y, d):
                    if side > 0:
                        self.total_in += 1
                        crossings.append("in")
                    else:
                        self.total_out += 1
                        crossings.append("out")
            self.sides[p.track_id] = (side, x, y, ts)
        for tid, (*_, seen) in list(self.sides.items()):
            if ts - seen > FORGET_AFTER_S:
                del self.sides[tid]
        return crossings


@register
class TripwireCounter(AnalyticsModule):
    name = "tripwires"

    def __init__(self, config, options) -> None:
        super().__init__(config, options)
        margin = float(options.get("margin_px", 20))
        self._tripwires = [_TripwireState(t, margin) for t in config.tripwires]
        self._events: dict[str, set[int]] = {}
        self._reset_at: float | None = None

    @classmethod
    def validate_options(cls, options: dict[str, Any]) -> list[str]:
        problems = [
            f"unknown option '{k}' (available: margin_px)" for k in options if k != "margin_px"
        ]
        margin = options.get("margin_px", 20)
        if not isinstance(margin, int | float) or isinstance(margin, bool) or margin < 0:
            problems.append("margin_px must be a number ≥ 0")
        return problems

    def restore(self, today_total: Callable[[str], int]) -> None:
        for s in self._tripwires:
            name_in, name_out = series_names(s.tripwire.name)
            s.total_in, s.total_out = today_total(name_in), today_total(name_out)

    def update(self, frame: TrackedFrame) -> None:
        if self._reset_at is None:
            self._reset_at = next_midnight(frame.timestamp)
        elif frame.timestamp >= self._reset_at:
            for s in self._tripwires:
                s.total_in = s.total_out = 0
            self._reset_at = next_midnight(frame.timestamp)
        self._events = {}
        for s in self._tripwires:
            name_in, name_out = series_names(s.tripwire.name)
            self._events[name_in], self._events[name_out] = set(), set()
            for direction in s.update(frame.people, frame.timestamp):
                self._events[name_in if direction == "in" else name_out].add(next(_EVENT_IDS))

    def series(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for s in self._tripwires:
            name_in, name_out = series_names(s.tripwire.name)
            values[name_in], values[name_out] = s.total_in, s.total_out
        return values

    def members(self) -> dict[str, set[int]]:
        # One ID per crossing, so "unique people" in history is the number of crossings.
        return self._events or {name: set() for name in self.series()}

    def state(self) -> dict[str, Any]:
        return {
            "tripwires": [
                {
                    "name": s.tripwire.name,
                    "points": [list(p) for p in s.tripwire.points],
                    "in": s.total_in,
                    "out": s.total_out,
                }
                for s in self._tripwires
            ]
        }
