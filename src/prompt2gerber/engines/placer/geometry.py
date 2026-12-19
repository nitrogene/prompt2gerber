"""Pure EDA-agnostic geometric data structures for PCB placement."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PadGeometry:
    """Physical pad geometry and net assignment in millimeters."""

    number: str
    net: str
    x_mm: float
    y_mm: float
    dx_0_mm: float
    dy_0_mm: float
    width_mm: float = 0.0
    height_mm: float = 0.0
    shape: str = "RECT"
    drill_mm: float = 0.0
    primitive_id: str = ""


@dataclass
class ComponentGeometry:
    """Physical component placement and pads in millimeters."""

    designator: str
    primitive_id: str
    footprint: str
    x_mm: float
    y_mm: float
    rotation: float
    layer: int
    locked: bool
    pads: list[PadGeometry] = field(default_factory=list)
    courtyard_w_mm: float = 0.0
    courtyard_h_mm: float = 0.0
    courtyard_bounds_mm: tuple[float, float, float, float] | None = None


@dataclass
class BoardGeometrySnapshot:
    """Complete board geometry snapshot consumed by placement and scoring engines."""

    extracted_at: str
    components_count: int
    pads_count: int
    nets_count: int
    board_outline: dict[str, Any]
    components: dict[str, ComponentGeometry]
    nets: dict[str, list[tuple[str, str]]]
    keepout_rects: list[tuple[float, float, float, float]] = field(default_factory=list)
    routed_tracks: list[tuple[float, float, float, float, float, str]] = field(default_factory=list)
    routed_vias: list[tuple[float, float, float, str]] = field(default_factory=list)


def rotate_vector(dx: float, dy: float, angle_deg: float) -> tuple[float, float]:
    """Rotate a 2D vector `(dx, dy)` in KiCad Y-down CCW degrees (`-angle_deg` math)."""
    rad = math.radians(-angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return (dx * cos_a - dy * sin_a, dx * sin_a + dy * cos_a)


def point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
    """Return True if `(x, y)` lies inside `polygon` (ray-casting)."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    px1, py1 = polygon[0][0], polygon[0][1]
    for i in range(1, n + 1):
        px2, py2 = polygon[i % n][0], polygon[i % n][1]
        if ((py1 > y) != (py2 > y)) and (
            x < (px2 - px1) * (y - py1) / ((py2 - py1) or 1e-12) + px1
        ):
            inside = not inside
        px1, py1 = px2, py2
    return inside


def min_distance_to_polygon_edges(x: float, y: float, polygon: list[list[float]]) -> float:
    """Return minimum Euclidean distance from `(x, y)` to any segment of `polygon`."""
    n = len(polygon)
    if n < 2:
        return 0.0
    best = float("inf")
    for i in range(n):
        x1, y1 = polygon[i][0], polygon[i][1]
        x2, y2 = polygon[(i + 1) % n][0], polygon[(i + 1) % n][1]
        dx, dy = x2 - x1, y2 - y1
        seg_len_sq = dx * dx + dy * dy
        if seg_len_sq <= 1e-12:
            d = math.hypot(x - x1, y - y1)
        else:
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / seg_len_sq))
            d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
        best = min(best, d)
    return best
