"""Region counts: people inside each named polygon from the config (FR-9 to FR-12).

A person is inside a region when their ground-contact point (bottom-centre of the
box) is inside the polygon. Regions may overlap, and a person then counts in each.

``min_dwell_s`` turns a region into a queue counter: a person counts only once
they have stayed inside that long. People standing on the edge of a region tend to
flicker in and out as their box jitters, so a short ``exit_grace_s`` (module
option, default 1 s) lets them step out briefly without restarting their timer.
"""

from __future__ import annotations

from typing import Any

from people_counter.analytics.base import AnalyticsModule, register
from people_counter.analytics.regions.geometry import point_in_polygon
from people_counter.config.schema import RegionConfig
from people_counter.core.types import TrackedFrame


class _RegionState:
    def __init__(self, region: RegionConfig) -> None:
        self.region = region
        self.entered_at: dict[int, float] = {}  # track ID -> when the dwell timer started
        self.last_inside: dict[int, float] = {}
        self.inside_now: set[int] = set()
        self.counted: set[int] = set()

    def update(self, frame: TrackedFrame, exit_grace_s: float) -> None:
        ts = frame.timestamp
        self.inside_now = {
            p.track_id
            for p in frame.people
            if point_in_polygon(p.ground_point, self.region.polygon)
        }
        for tid in self.inside_now:
            self.entered_at.setdefault(tid, ts)
            self.last_inside[tid] = ts
        for tid in list(self.entered_at):
            if tid not in self.inside_now and ts - self.last_inside[tid] > exit_grace_s:
                del self.entered_at[tid]
                del self.last_inside[tid]
        dwell = self.region.min_dwell_s
        self.counted = {tid for tid in self.inside_now if ts - self.entered_at[tid] >= dwell}


@register
class RegionCounter(AnalyticsModule):
    name = "regions"

    def __init__(self, config, options) -> None:
        super().__init__(config, options)
        self.exit_grace_s = float(options.get("exit_grace_s", 1.0))
        self._states = [_RegionState(r) for r in config.regions]
        self._outside: set[int] = set()

    @classmethod
    def validate_options(cls, options: dict[str, Any]) -> list[str]:
        problems = []
        for key in options:
            if key != "exit_grace_s":
                problems.append(f"unknown option '{key}' (available: exit_grace_s)")
        grace = options.get("exit_grace_s", 1.0)
        if not isinstance(grace, int | float) or isinstance(grace, bool) or grace < 0:
            problems.append("exit_grace_s must be a number ≥ 0")
        return problems

    def update(self, frame: TrackedFrame) -> None:
        in_any: set[int] = set()
        for state in self._states:
            state.update(frame, self.exit_grace_s)
            in_any |= state.inside_now
        self._outside = {p.track_id for p in frame.people if p.track_id not in in_any}

    def series(self) -> dict[str, int]:
        if not self._states:
            return {}
        values = {f"region:{s.region.name}": len(s.counted) for s in self._states}
        values["outside"] = len(self._outside)
        return values

    def members(self) -> dict[str, set[int]]:
        if not self._states:
            return {}
        ids = {f"region:{s.region.name}": set(s.counted) for s in self._states}
        ids["outside"] = self._outside
        return ids

    def state(self) -> dict[str, Any]:
        return {
            "regions": [
                {
                    "name": s.region.name,
                    "polygon": [list(p) for p in s.region.polygon],
                    "min_dwell_s": s.region.min_dwell_s,
                    "count": len(s.counted),
                    "track_ids_inside": sorted(s.inside_now),
                    "track_ids_counted": sorted(s.counted),
                }
                for s in self._states
            ]
        }
