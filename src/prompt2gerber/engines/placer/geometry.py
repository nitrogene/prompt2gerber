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


def rotate_vector(dx: float, dy: float, angle_deg: float) -> tuple[float, float]:
    """Rotate a 2D vector `(dx, dy)` counterclockwise by `angle_deg` degrees."""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return (dx * cos_a - dy * sin_a, dx * sin_a + dy * cos_a)
