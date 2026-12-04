"""Plain data types passed between the pipeline stages.

Everything downstream of inference works in *frame pixel coordinates* (the camera
frame as configured, e.g. 1920x1080), so region polygons in the config file, the
live view and the analytics all share one coordinate system.
"""

from __future__ import annotations

from dataclasses import dataclass, field

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class BBox:
    """Axis-aligned box in frame pixels."""

    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def ground_point(self) -> Point:
        """Bottom-centre of the box: where the person's feet touch the floor (FR-2).

        Region membership uses this point rather than the box centre so that a
        tall person standing just outside a floor region is not counted inside it.
        """
        return ((self.x1 + self.x2) / 2.0, self.y2)

    def iou(self, other: BBox) -> float:
        ix = max(0.0, min(self.x2, other.x2) - max(self.x1, other.x1))
        iy = max(0.0, min(self.y2, other.y2) - max(self.y1, other.y1))
        inter = ix * iy
        union = self.area + other.area - inter
        return inter / union if union > 0 else 0.0


@dataclass(frozen=True, slots=True)
class Detection:
    """One person detection from the model, before tracking."""

    bbox: BBox
    confidence: float


@dataclass(frozen=True, slots=True)
class DetectionFrame:
    """All person detections for one camera frame."""

    timestamp: float  # Unix time (seconds) the frame was captured
    detections: list[Detection]
    frame_size: tuple[int, int]  # (width, height) in pixels


@dataclass(frozen=True, slots=True)
class TrackedPerson:
    """A tracked person as seen by the analytics modules."""

    track_id: int
    bbox: BBox
    confidence: float
    seen_now: bool  # False while the tracker is briefly coasting through a missed detection

    @property
    def ground_point(self) -> Point:
        return self.bbox.ground_point


@dataclass(frozen=True, slots=True)
class TrackedFrame:
    """Input to every analytics module: the people currently counted in view."""

    timestamp: float
    frame_size: tuple[int, int]
    people: list[TrackedPerson] = field(default_factory=list)
