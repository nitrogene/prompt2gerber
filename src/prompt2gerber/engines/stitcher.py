"""Multi-layer ground plane stitching via planner (inspired by OBD2 pcb-stitcher).

KB references: `si-006` (stitching grid & clearances), `dfm-004` (mounting-hole/keepout clearance).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    min_distance_to_polygon_edges,
    point_in_polygon,
)
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints

_SI_006 = get_rule_thresholds(
    "si-006",
    {
        "default_grid_step_mm": 10.0,
        "default_drill_mm": 0.30,
        "default_diameter_mm": 0.60,
        "pad_clearance_mm": 0.70,
        "trace_clearance_mm": 0.35,
    },
)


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
    grid_step_mm: float = float(_SI_006.get("default_grid_step_mm", 10.0)),
    drill_mm: float = float(_SI_006.get("default_drill_mm", 0.3)),
    diameter_mm: float = float(_SI_006.get("default_diameter_mm", 0.6)),
    pad_clearance_mm: float = float(_SI_006.get("pad_clearance_mm", 0.7)),
) -> list[StitchingVia]:
    """Compute collision-free stitching vias for the primary plane net (e.g. GND)."""
    if not constraints.plane_nets:
        return []

    target_net = constraints.plane_nets[0]
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    edge_margin = max(1.5, (constraints.board.edge_clearance_mm or 0.5) + diameter_mm)

    via_radius = diameter_mm / 2.0
    pad_obstacles: list[tuple[float, float, float]] = []
    for comp in snapshot.components.values():
        for pad in comp.pads:
            radius = max(pad.width_mm, pad.height_mm) / 2.0 + via_radius + pad_clearance_mm
            pad_obstacles.append((pad.x_mm, pad.y_mm, radius))

    for hole in constraints.board.mounting_holes:
        hx = hole.get("x_mm")
        hy = hole.get("y_mm")
        vals = [float(hole[k]) for k in ("diameter_mm", "pad_mm", "drill_mm") if hole.get(k) is not None]
        hd = max(vals) if vals else 3.0
        if hx is not None and hy is not None:
            pad_obstacles.append((float(hx), float(hy), hd / 2.0 + via_radius + pad_clearance_mm))

    keepout_rects: list[tuple[float, float, float, float]] = list(snapshot.keepout_rects)
    for kz in constraints.keepout_zones:
        if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
            x0, y0 = float(kz["x_mm"]), float(kz["y_mm"])
            keepout_rects.append((x0, y0, x0 + float(kz["width_mm"]), y0 + float(kz["height_mm"])))
        elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
            x0, x1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
            y0, y1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            keepout_rects.append((x0, y0, x1, y1))

    outline_poly = constraints.board.outline_polygon_mm
    use_poly = bool(outline_poly and len(outline_poly) >= 3)
    trace_clearance_mm = float(_SI_006.get("trace_clearance_mm", 0.35))

    for vx, vy, vdiam, _vnet in snapshot.routed_vias:
        pad_obstacles.append((vx, vy, vdiam / 2.0 + via_radius + trace_clearance_mm))

    def _point_to_seg_dist(
        px: float, py: float, x1: float, y1: float, x2: float, y2: float
    ) -> float:
        dx, dy = x2 - x1, y2 - y1
        seg_sq = dx * dx + dy * dy
        if seg_sq <= 1e-12:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_sq))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def _is_clear(x: float, y: float, placed: list[StitchingVia]) -> bool:
        if use_poly and outline_poly is not None:
            if not point_in_polygon(x, y, outline_poly):
                return False
            if min_distance_to_polygon_edges(x, y, outline_poly) < edge_margin:
                return False
        else:
            if x < edge_margin or x > w_mm - edge_margin:
                return False
            if y < edge_margin or y > h_mm - edge_margin:
                return False
        for kx0, ky0, kx1, ky1 in keepout_rects:
            if (kx0 - via_radius) <= x <= (kx1 + via_radius) and (ky0 - via_radius) <= y <= (ky1 + via_radius):
                return False
        for px, py, r in pad_obstacles:
            if math.hypot(x - px, y - py) < r:
                return False
        for tx1, ty1, tx2, ty2, tw, tnet in snapshot.routed_tracks:
            if tnet == target_net:
                continue
            if _point_to_seg_dist(x, y, tx1, ty1, tx2, ty2) < (tw / 2.0 + via_radius + trace_clearance_mm):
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
