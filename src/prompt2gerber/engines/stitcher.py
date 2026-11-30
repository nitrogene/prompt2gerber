"""Multi-layer ground plane stitching via planner (inspired by OBD2 pcb-stitcher)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
from prompt2gerber.schemas import BoardConstraints


@dataclass(frozen=True)
class StitchingVia:
    """Physical stitching via specification in millimeters."""

    x_mm: float
    y_mm: float
    net_name: str
    drill_mm: float = 0.3
    diameter_mm: float = 0.6


def compute_stitching_vias(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    grid_step_mm: float = 10.0,
    drill_mm: float = 0.3,
    diameter_mm: float = 0.6,
    pad_clearance_mm: float = 0.7,
) -> list[StitchingVia]:
    """Compute collision-free stitching vias for the primary plane net (e.g. GND)."""
    if not constraints.plane_nets:
        return []

    target_net = constraints.plane_nets[0]
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    edge_margin = max(1.5, (constraints.board.edge_clearance_mm or 0.5) + diameter_mm)

    pad_obstacles: list[tuple[float, float, float]] = []
    for comp in snapshot.components.values():
        for pad in comp.pads:
            radius = max(pad.width_mm, pad.height_mm) / 2.0 + diameter_mm / 2.0 + pad_clearance_mm
            pad_obstacles.append((pad.x_mm, pad.y_mm, radius))

    def _is_clear(x: float, y: float, placed: list[StitchingVia]) -> bool:
        if x < edge_margin or x > w_mm - edge_margin:
            return False
        if y < edge_margin or y > h_mm - edge_margin:
            return False
        for px, py, r in pad_obstacles:
            if math.hypot(x - px, y - py) < r:
                return False
        for v in placed:
            if math.hypot(x - v.x_mm, y - v.y_mm) < grid_step_mm * 0.6:
                return False
        return True

    vias: list[StitchingVia] = []
    x = edge_margin
    while x <= w_mm - edge_margin + 1e-6:
        y = edge_margin
        while y <= h_mm - edge_margin + 1e-6:
            if _is_clear(x, y, vias):
                vias.append(
                    StitchingVia(
                        x_mm=round(x, 2),
                        y_mm=round(y, 2),
                        net_name=target_net,
                        drill_mm=drill_mm,
                        diameter_mm=diameter_mm,
                    )
                )
            y += grid_step_mm
        x += grid_step_mm

    return vias
