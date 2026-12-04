"""Count history: one row per interval per series (FR-5 to FR-8).

Each row holds the average and peak count, and how many different people
(track IDs) the series counted during the interval. To chart longer periods,
rows also store ``entered``: the people who were not already counted at the end
of the previous interval. The unique people in a run of rows is then the first
row's ``unique`` plus the later rows' ``entered``, so nobody standing still is
counted once per minute.

A person who is lost by the tracker and picked up again gets a new ID and is
counted again, so unique counts are an upper bound in busy or occluded scenes.

Only numbers are stored, never images (FR-3). At the default 60 s interval, a
camera with 5 series writes ~216,000 rows in 30 days, roughly 15 MB.
"""

from __future__ import annotations

import csv
import sqlite3
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO


@dataclass(frozen=True, slots=True)
class HistoryRow:
    ts_start: int  # Unix time at the start of the interval
    interval_s: int
    series: str
    average: float
    peak: int
    samples: int
    unique: int | None = None  # different people counted in the interval
    entered: int | None = None  # …of whom were not counted when the previous interval ended


class _Acc:
    __slots__ = ("total", "peak", "samples", "ids", "has_ids")

    def __init__(self) -> None:
        self.total = 0
        self.peak = 0
        self.samples = 0
        self.ids: set[int] = set()
        self.has_ids = False

    def add(self, value: int, ids: set[int] | None) -> None:
        self.total += value
        self.peak = max(self.peak, value)
        self.samples += 1
        if ids is not None:
            self.ids |= ids
            self.has_ids = True


class HistoryAggregator:
    """Folds per-frame counts into per-interval average and peak.

    Intervals are aligned to the clock (e.g. 12:00:00–12:01:00), so rows from
    different cameras or restarts line up.
    """

    def __init__(self, interval_s: int) -> None:
        self.interval_s = interval_s
        self._start: int | None = None
        self._accs: dict[str, _Acc] = {}
        self._last: dict[str, set[int]] = {}  # members in the latest frame
        self._carried: dict[str, set[int]] = {}  # members when the previous interval ended

    def add(
        self, ts: float, values: dict[str, int], members: dict[str, set[int]] | None = None
    ) -> list[HistoryRow]:
        start = int(ts // self.interval_s) * self.interval_s
        done: list[HistoryRow] = []
        if self._start is not None and start != self._start:
            # Only carry people over into the very next interval, not across a gap.
            gap = start - self._start > self.interval_s
            done = self.flush()
            if gap:
                self._carried = {}
        self._start = start
        members = members or {}
        for series, value in values.items():
            ids = members.get(series)
            self._accs.setdefault(series, _Acc()).add(value, ids)
            if ids is not None:
                self._last[series] = set(ids)
        return done

    def _unique(self, series: str, acc: _Acc) -> tuple[int | None, int | None]:
        if not acc.has_ids:
            return None, None
        return len(acc.ids), len(acc.ids - self._carried.get(series, set()))

    def flush(self) -> list[HistoryRow]:
        """Close the current interval (also used on shutdown, so no data is lost)."""
        if self._start is None:
            return []
        rows = [
            HistoryRow(
                self._start,
                self.interval_s,
                s,
                a.total / a.samples,
                a.peak,
                a.samples,
                *self._unique(s, a),
            )
            for s, a in sorted(self._accs.items())
            if a.samples
        ]
        self._start = None
        self._accs = {}
        self._carried, self._last = self._last, {}
        return rows

    def current(self) -> dict[str, dict[str, float | int | None]]:
        """Average, peak and unique people so far in the open interval."""
        out: dict[str, dict[str, float | int | None]] = {}
        for s, a in self._accs.items():
            if a.samples:
                unique, entered = self._unique(s, a)
                out[s] = {
                    "average": a.total / a.samples,
                    "peak": a.peak,
                    "unique": unique,
                    "entered": entered,
                }
        return out


_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    ts_start   INTEGER NOT NULL,
    interval_s INTEGER NOT NULL,
    series     TEXT    NOT NULL,
    average    REAL    NOT NULL,
    peak       INTEGER NOT NULL,
    samples    INTEGER NOT NULL,
    unique_people INTEGER,
    entered    INTEGER,
    PRIMARY KEY (series, ts_start)
);
CREATE INDEX IF NOT EXISTS history_ts ON history (ts_start);
"""


class HistoryStore:
    """SQLite storage. Safe to share between the main loop and web/API threads."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            # WAL lets readers (dashboard, CLI export) run while the app writes.
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            # Databases from before unique counts were added get the new columns.
            have = {r[1] for r in self._db.execute("PRAGMA table_info(history)")}
            for column in ("unique_people", "entered"):
                if column not in have:
                    self._db.execute(f"ALTER TABLE history ADD COLUMN {column} INTEGER")
            # Tripwires were called "lines" in early versions: rename their series.
            self._db.execute(
                "UPDATE history SET series = 'tripwire:' || substr(series, 6)"
                " WHERE series LIKE 'line:%'"
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def write(self, rows: Iterable[HistoryRow]) -> None:
        rows = list(rows)
        if not rows:
            return
        with self._lock, self._db:
            # A restart mid-interval writes the same interval twice: merge the two parts.
            self._db.executemany(
                """
                INSERT INTO history
                    (ts_start, interval_s, series, average, peak, samples, unique_people, entered)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (series, ts_start) DO UPDATE SET
                    average = (average * samples + excluded.average * excluded.samples)
                              / (samples + excluded.samples),
                    peak = MAX(peak, excluded.peak),
                    samples = samples + excluded.samples,
                    -- after a restart everyone gets a new ID, so the parts simply add up
                    unique_people = COALESCE(unique_people + excluded.unique_people,
                                             excluded.unique_people, unique_people),
                    entered = COALESCE(entered + excluded.entered, excluded.entered, entered)
                """,
                [
                    (
                        r.ts_start,
                        r.interval_s,
                        r.series,
                        r.average,
                        r.peak,
                        r.samples,
                        r.unique,
                        r.entered,
                    )
                    for r in rows
                ],
            )

    def clear(self) -> int:
        """Delete every row (the dashboard's Clear history). Returns how many."""
        with self._lock:
            with self._db:
                deleted = self._db.execute("DELETE FROM history").rowcount
            self._db.execute("VACUUM")  # give the space back to the disk
        return deleted

    def delete_older_than(self, retention_days: int, now: float | None = None) -> int:
        cutoff = int((now if now is not None else time.time()) - retention_days * 86400)
        with self._lock, self._db:
            return self._db.execute("DELETE FROM history WHERE ts_start < ?", (cutoff,)).rowcount

    def query(
        self, since: float, until: float | None = None, series: Iterable[str] | None = None
    ) -> list[HistoryRow]:
        sql = (
            "SELECT ts_start, interval_s, series, average, peak, samples, unique_people, entered"
            " FROM history WHERE ts_start >= ?"
        )
        args: list = [int(since)]
        if until is not None:
            sql += " AND ts_start < ?"
            args.append(int(until))
        if series is not None:
            names = list(series)
            sql += f" AND series IN ({','.join('?' * len(names))})"
            args.extend(names)
        sql += " ORDER BY ts_start, series"
        with self._lock:
            return [HistoryRow(*r) for r in self._db.execute(sql, args)]

    def series_names(self) -> list[str]:
        with self._lock:
            return [
                r[0] for r in self._db.execute("SELECT DISTINCT series FROM history ORDER BY 1")
            ]

    def export_csv(self, out: TextIO, since: float, until: float | None = None) -> int:
        """Write history as CSV, one row per interval per series (FR-8)."""
        writer = csv.writer(out)
        writer.writerow(
            ["interval_start", "interval_s", "series", "average", "peak", "unique_people"]
        )
        rows = self.query(since, until)
        for r in rows:
            start = datetime.fromtimestamp(r.ts_start).astimezone().isoformat(timespec="seconds")
            unique = "" if r.unique is None else r.unique
            writer.writerow([start, r.interval_s, r.series, f"{r.average:.2f}", r.peak, unique])
        return len(rows)


def summarize(
    rows: Iterable[HistoryRow], current: dict[str, float | int | None] | None = None
) -> dict[str, float | int | None]:
    """Peak (and when) and the number of different people over a run of rows for one
    series, optionally including the interval still being counted (``current``, from
    :meth:`HistoryAggregator.current`)."""
    peak, peak_at, unique, first = 0, None, 0, True
    for r in sorted(rows, key=lambda r: r.ts_start):
        unique += (r.unique if first else r.entered) or 0
        first = False
        if peak_at is None or r.peak > peak:
            peak, peak_at = r.peak, r.ts_start
    if current:
        unique += int((current["unique"] if first else current["entered"]) or 0)
        if peak_at is None or int(current["peak"] or 0) > peak:
            peak, peak_at = int(current["peak"] or 0), None
    return {"peak": peak, "peak_at": peak_at, "unique": unique}


def bucket_rows(
    rows: Iterable[HistoryRow], since: float, until: float, bucket_s: int
) -> list[dict[str, float | int | None]]:
    """Group history rows for one series into fixed, clock-aligned buckets for charts.

    Each bucket gets the sample-weighted average, the peak, and the number of
    different people seen (the first row's ``unique`` plus the later rows'
    ``entered``; None if the rows predate unique counting). Buckets with no data
    are kept (with None values) so a chart shows the gap.
    """
    first = int(since // bucket_s) * bucket_s
    accs: dict[int, dict[str, float | int | None]] = {}
    for r in sorted(rows, key=lambda r: r.ts_start):
        b = int(r.ts_start // bucket_s) * bucket_s
        acc = accs.get(b)
        if acc is None:
            accs[b] = {"sum": r.average * r.samples, "n": r.samples, "peak": r.peak,
                       "unique": r.unique}  # fmt: skip
            continue
        acc["sum"] += r.average * r.samples
        acc["n"] += r.samples
        acc["peak"] = max(acc["peak"], r.peak)
        if r.entered is not None:
            acc["unique"] = (acc["unique"] or 0) + r.entered
    out: list[dict[str, float | int | None]] = []
    t = first
    while t < until:
        acc = accs.get(t)
        if acc and acc["n"]:
            out.append(
                {
                    "t": t,
                    "average": round(acc["sum"] / acc["n"], 2),
                    "peak": int(acc["peak"]),
                    "unique": acc["unique"],
                }
            )
        else:
            out.append({"t": t, "average": None, "peak": None, "unique": None})
        t += bucket_s
    return out
