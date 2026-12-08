"""Multi-person tracker: gives each person a stable ID across frames (FR-1).

This is a compact take on ByteTrack (Zhang et al., 2022, MIT licensed), written
from scratch in pure Python so it has no dependencies and is easy to read:

1. Predict where each existing track should be now (constant velocity).
2. Match confident detections to tracks by box overlap (IoU).
3. Match the remaining *low*-confidence detections to the tracks still unmatched.
   This is ByteTrack's key idea: a partly occluded person often scores low, and
   using those boxes to continue an existing track avoids dropping and re-creating it.
4. Start tentative tracks from unmatched confident detections; a track gets an ID
   (and is counted) only after it has been seen in ``min_hits`` frames, which
   filters out one-frame false positives.
5. Keep unmatched tracks alive for ``max_lost_s`` so a brief miss does not create a
   new ID, but stop counting them after ``count_grace_s``.

With at most a few dozen people per frame, greedy matching is as good as the
Hungarian algorithm in practice and far simpler.
"""

from __future__ import annotations

from dataclasses import dataclass

from people_counter.config.schema import TrackerConfig
from people_counter.core.types import BBox, Detection, DetectionFrame, TrackedFrame, TrackedPerson

MAX_EXTRAPOLATION_S = 0.25


@dataclass(slots=True)
class _Track:
    bbox: BBox
    confidence: float
    last_seen: float
    hits: int = 1
    track_id: int = 0  # 0 until confirmed
    vx: float = 0.0  # box centre velocity, pixels per second
    vy: float = 0.0

    def predicted(self, ts: float, frame_size: tuple[int, int]) -> BBox:
        # Extrapolate only briefly: when someone is partly out of frame or occluded,
        # their box changes shape abruptly, which looks like high speed, and a long
        # extrapolation would carry the track far away (even off the frame).
        dt = min(ts - self.last_seen, MAX_EXTRAPOLATION_S)
        dx, dy = self.vx * dt, self.vy * dt
        b = self.bbox
        w, h = frame_size
        return BBox(
            min(max(b.x1 + dx, 0.0), w),
            min(max(b.y1 + dy, 0.0), h),
            min(max(b.x2 + dx, 0.0), w),
            min(max(b.y2 + dy, 0.0), h),
        )

    def update(self, det: Detection, ts: float) -> None:
        dt = ts - self.last_seen
        if dt > 0:
            old_cx, old_cy = (self.bbox.x1 + self.bbox.x2) / 2, (self.bbox.y1 + self.bbox.y2) / 2
            new_cx, new_cy = (det.bbox.x1 + det.bbox.x2) / 2, (det.bbox.y1 + det.bbox.y2) / 2
            # Smooth the velocity so one jittery box does not fling the prediction.
            alpha = 0.3
            self.vx = alpha * (new_cx - old_cx) / dt + (1 - alpha) * self.vx
            self.vy = alpha * (new_cy - old_cy) / dt + (1 - alpha) * self.vy
        self.bbox = det.bbox
        self.confidence = det.confidence
        self.last_seen = ts
        self.hits += 1


def _greedy_match(
    tracks: list[_Track], boxes: list[BBox], dets: list[Detection], min_iou: float
) -> tuple[list[tuple[int, int]], set[int], set[int]]:
    """Match tracks (with predicted ``boxes``) to detections, best overlap first."""
    pairs = []
    for ti, tb in enumerate(boxes):
        for di, det in enumerate(dets):
            iou = tb.iou(det.bbox)
            if iou >= min_iou:
                pairs.append((iou, ti, di))
    pairs.sort(reverse=True)
    matches, used_t, used_d = [], set(), set()
    for _, ti, di in pairs:
        if ti in used_t or di in used_d:
            continue
        matches.append((ti, di))
        used_t.add(ti)
        used_d.add(di)
    return matches, set(range(len(tracks))) - used_t, set(range(len(dets))) - used_d


class Tracker:
    def __init__(self, config: TrackerConfig) -> None:
        self.config = config
        self._tracks: list[_Track] = []
        self._next_id = 1

    def reset_ids(self) -> None:
        """Renumber live tracks from 1. Track IDs are temporary by design (privacy)."""
        self._next_id = 1
        for t in self._tracks:
            if t.track_id:
                t.track_id = self._next_id
                self._next_id += 1

    def update(self, frame: DetectionFrame) -> TrackedFrame:
        cfg = self.config
        ts = frame.timestamp
        high = [d for d in frame.detections if d.confidence >= cfg.high_confidence]
        low = [d for d in frame.detections if d.confidence < cfg.high_confidence]

        # Stage 1: confident detections against every track.
        tracks = self._tracks
        predicted = [t.predicted(ts, frame.frame_size) for t in tracks]
        matches, unmatched_t, unmatched_d = _greedy_match(tracks, predicted, high, cfg.match_iou)
        for ti, di in matches:
            tracks[ti].update(high[di], ts)

        # Stage 2: low-confidence detections only continue established tracks.
        remaining = [ti for ti in sorted(unmatched_t) if tracks[ti].track_id]
        rem_boxes = [predicted[ti] for ti in remaining]
        rem_tracks = [tracks[ti] for ti in remaining]
        matches2, _, _ = _greedy_match(rem_tracks, rem_boxes, low, cfg.match_iou)
        for ri, di in matches2:
            rem_tracks[ri].update(low[di], ts)

        # Drop tentative tracks that missed a frame and confirmed ones lost too long.
        self._tracks = [
            t
            for t in tracks
            if t.last_seen == ts or (t.track_id and ts - t.last_seen <= cfg.max_lost_s)
        ]

        for di in sorted(unmatched_d):
            self._tracks.append(_Track(high[di].bbox, high[di].confidence, ts))

        for t in self._tracks:
            if not t.track_id and t.hits >= cfg.min_hits:
                t.track_id = self._next_id
                self._next_id += 1

        people = [
            TrackedPerson(
                t.track_id, t.predicted(ts, frame.frame_size), t.confidence, t.last_seen == ts
            )
            for t in self._tracks
            if t.track_id and ts - t.last_seen <= cfg.count_grace_s
        ]
        return TrackedFrame(ts, frame.frame_size, people)
