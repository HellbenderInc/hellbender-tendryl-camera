"""The counting engine: detections in, counts and history out.

It has no knowledge of cameras, GStreamer or the network, so tests and tools can
feed it recorded detections and check the counts it produces.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from people_counter.analytics import AnalyticsModule, available_modules
from people_counter.config.schema import Config
from people_counter.core.tracker import Tracker
from people_counter.core.types import DetectionFrame, TrackedFrame
from people_counter.history import HistoryAggregator, HistoryStore

log = logging.getLogger(__name__)


def build_modules(config: Config) -> list[AnalyticsModule]:
    modules = available_modules()
    return [modules[name](config, options) for name, options in config.analytics.items()]


def local_midnight(now: float) -> float:
    return (
        datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )


def next_reset_time(now: float, hour: int) -> float | None:
    """Unix time of the next local ``hour``:00, or None if resets are disabled."""
    if hour < 0:
        return None
    dt = datetime.fromtimestamp(now)
    target = dt.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= dt:
        target += timedelta(days=1)
    return target.timestamp()


class Engine:
    def __init__(self, config: Config, store: HistoryStore | None = None) -> None:
        self.config = config
        self.store = store
        self.tracker = Tracker(config.tracker)
        self.aggregator = HistoryAggregator(config.history.interval_s)
        self.modules = build_modules(config)
        self._restore_modules()
        self.last_frame: TrackedFrame | None = None
        self.frames_processed = 0
        self._next_id_reset = next_reset_time(time.time(), config.tracker.id_reset_hour)

    def reconfigure(self, new: Config) -> None:
        """Apply a reloaded config, keeping as much live state as possible."""
        old = self.config
        self.config = new
        if new.tracker != old.tracker:
            self.tracker = Tracker(new.tracker)
            self._next_id_reset = next_reset_time(time.time(), new.tracker.id_reset_hour)
        if new.regions != old.regions or new.analytics != old.analytics:
            # Rebuilding restarts dwell timers; acceptable for a config edit.
            self.modules = build_modules(new)
            self._restore_modules()
        if new.history.interval_s != old.history.interval_s:
            self._write(self.aggregator.flush())
            self.aggregator = HistoryAggregator(new.history.interval_s)

    def _restore_modules(self) -> None:
        """Let modules with running totals (e.g. line crossings) pick up today's count."""
        since = local_midnight(time.time())

        def today_total(series: str) -> int:
            rows = self.store.query(since, None, [series]) if self.store else []
            total = sum(r.entered or 0 for r in rows)
            current = self.aggregator.current().get(series)
            return total + int((current or {}).get("entered") or 0)

        for module in self.modules:
            module.restore(today_total)

    def clear_history(self) -> int:
        """Delete all stored history, including the interval being counted, and start
        running totals (line crossings) again from zero. Returns the rows deleted."""
        self.aggregator = HistoryAggregator(self.config.history.interval_s)
        deleted = self.store.clear() if self.store else 0
        self._restore_modules()
        return deleted

    def process(self, frame: DetectionFrame) -> TrackedFrame:
        if self._next_id_reset is not None and frame.timestamp < self._next_id_reset - 86400:
            # The clock was set back by more than a day: plan the next reset from the new time.
            self._next_id_reset = next_reset_time(
                frame.timestamp, self.config.tracker.id_reset_hour
            )
        if self._next_id_reset is not None and frame.timestamp >= self._next_id_reset:
            log.info("Daily track ID reset")
            self.tracker.reset_ids()
            self._next_id_reset = next_reset_time(
                frame.timestamp, self.config.tracker.id_reset_hour
            )

        tracked = self.tracker.update(frame)
        for module in self.modules:
            module.update(tracked)
        self._write(self.aggregator.add(tracked.timestamp, self.series(), self.members()))
        self.last_frame = tracked
        self.frames_processed += 1
        return tracked

    def series(self) -> dict[str, int]:
        values: dict[str, int] = {}
        for module in self.modules:
            values.update(module.series())
        return values

    def members(self) -> dict[str, set[int]]:
        ids: dict[str, set[int]] = {}
        for module in self.modules:
            ids.update(module.members())
        return ids

    def module_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {}
        for module in self.modules:
            state.update(module.state())
        return state

    def close(self) -> None:
        self._write(self.aggregator.flush())

    def _write(self, rows) -> None:
        if rows and self.store is not None:
            self.store.write(rows)

    def people(self) -> list[dict[str, Any]]:
        if self.last_frame is None:
            return []
        return [
            {
                "id": p.track_id,
                "bbox": [round(v, 1) for v in dataclasses.astuple(p.bbox)],
                "ground_point": [round(v, 1) for v in p.ground_point],
                "confidence": round(p.confidence, 2),
            }
            for p in self.last_frame.people
        ]
