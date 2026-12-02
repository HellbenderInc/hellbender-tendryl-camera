"""Record and replay detections, so everything after inference runs without a camera.

A recording is JSON Lines, one camera frame per line::

    {"t": 1764590000.033, "size": [1920, 1080], "d": [[x1, y1, x2, y2, conf], ...]}

Recordings contain only boxes and confidences, never pixels (FR-3), so they are
safe to commit as test data and to share in bug reports.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

from people_counter.core.types import BBox, Detection, DetectionFrame


def frame_to_json(frame: DetectionFrame) -> str:
    dets = [
        [
            round(d.bbox.x1, 1),
            round(d.bbox.y1, 1),
            round(d.bbox.x2, 1),
            round(d.bbox.y2, 1),
            round(d.confidence, 3),
        ]
        for d in frame.detections
    ]
    return json.dumps({"t": round(frame.timestamp, 3), "size": list(frame.frame_size), "d": dets})


def frame_from_json(line: str) -> DetectionFrame:
    obj = json.loads(line)
    dets = [Detection(BBox(x1, y1, x2, y2), c) for x1, y1, x2, y2, c in obj["d"]]
    return DetectionFrame(obj["t"], dets, (obj["size"][0], obj["size"][1]))


def read_recording(path: str | Path) -> Iterator[DetectionFrame]:
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield frame_from_json(line)


class Recorder:
    """Appends detection frames to a JSONL file."""

    def __init__(self, path: str | Path) -> None:
        self._fh: TextIO = open(path, "a", encoding="utf-8")  # noqa: SIM115

    def write(self, frame: DetectionFrame) -> None:
        self._fh.write(frame_to_json(frame) + "\n")

    def close(self) -> None:
        self._fh.close()


class ReplaySource:
    """Plays a recording as if it were a live camera (same interface as HailoPipeline).

    Timestamps are shifted to start "now", and frames are released in real time
    unless ``realtime`` is False (used by tests and benchmarks).
    """

    def __init__(self, path: str, loop: bool = True, realtime: bool = True) -> None:
        self.path = path
        self.loop = loop
        self.realtime = realtime
        self._iter: Iterator[DetectionFrame] | None = None
        self._offset = 0.0
        self._finished = False
        self.dropped_frames = 0
        self.frames_in = 0

    def start(self) -> None:
        self._restart()

    def _restart(self) -> None:
        self._iter = read_recording(self.path)
        self._offset = 0.0

    def stop(self) -> None:
        self._iter = None

    def check(self) -> None:
        from people_counter.core.pipeline import PipelineError

        if self._finished:
            raise PipelineError("end of recording")

    def latest_frame_rgb(self):
        return None  # recordings hold no images

    def get(self, timeout: float) -> DetectionFrame | None:
        if self._iter is None:
            return None
        frame = next(self._iter, None)
        if frame is None:
            if not self.loop:
                self._finished = True
                return None
            self._restart()
            frame = next(self._iter, None)
            if frame is None:
                self._finished = True
                return None
        if self._offset == 0.0:
            self._offset = time.time() - frame.timestamp
        ts = frame.timestamp + self._offset
        if self.realtime:
            delay = ts - time.time()
            if delay > 0:
                time.sleep(min(delay, timeout))
        self.frames_in += 1
        return DetectionFrame(ts, frame.detections, frame.frame_size)
