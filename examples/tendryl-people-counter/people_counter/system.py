"""Small system readings for the dashboard footer (CPU use), with no extra packages."""

from __future__ import annotations


class CpuMeter:
    """Whole-system CPU use from /proc/stat, as a percentage since the last call.

    Returns None where /proc/stat does not exist (e.g. when developing on a Mac).
    """

    def __init__(self) -> None:
        self._last: tuple[int, int] | None = self._read()

    @staticmethod
    def _read() -> tuple[int, int] | None:
        try:
            with open("/proc/stat", encoding="ascii") as fh:
                fields = [int(v) for v in fh.readline().split()[1:]]
        except (OSError, ValueError):
            return None
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0)  # idle + iowait
        return sum(fields), idle

    def percent(self) -> float | None:
        now = self._read()
        if now is None or self._last is None:
            return None
        total, idle = now[0] - self._last[0], now[1] - self._last[1]
        self._last = now
        if total <= 0:
            return None
        return round(100.0 * (total - idle) / total, 1)
