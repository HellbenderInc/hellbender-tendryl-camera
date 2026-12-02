"""People counter: how many people are in view right now (FR-4)."""

from __future__ import annotations

from people_counter.analytics.base import AnalyticsModule, register
from people_counter.core.types import TrackedFrame


@register
class PeopleCounter(AnalyticsModule):
    name = "counter"

    def __init__(self, config, options) -> None:
        super().__init__(config, options)
        self._ids: set[int] = set()

    def update(self, frame: TrackedFrame) -> None:
        self._ids = {p.track_id for p in frame.people}

    def series(self) -> dict[str, int]:
        return {"total": len(self._ids)}

    def members(self) -> dict[str, set[int]]:
        return {"total": self._ids}
