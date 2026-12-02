"""Polygon helpers in frame-pixel coordinates."""

from __future__ import annotations

from collections.abc import Sequence

from people_counter.core.types import Point


def point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    """Ray casting: count how many polygon edges a ray to the right of ``point`` crosses.

    Works for any simple polygon, convex or not. Points exactly on an edge may fall
    either way, which does not matter for counting people.
    """
    x, y = point
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside
