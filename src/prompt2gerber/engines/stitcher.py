"""Multi-layer ground plane stitching via planner (inspired by OBD2 pcb-stitcher).

KB references: `si-005` (return vias near high-speed signal transitions), `si-006` (stitching grid & clearances), `dfm-004` (mounting-hole/keepout clearance).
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
from prompt2gerber.schemas.constraints import collect_high_speed_nets

_SI_005 = get_rule_thresholds(
    "si-005",
    {"max_vias_per_hs_net": 4, "return_via_max_dist_mm": 2.0},
)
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
    max_cls_cl = max(
        (
            float(cfg.get("clearance_mm", 0.0))
            for cfg in constraints.net_classes.values()
            if isinstance(cfg, dict) and cfg.get("clearance_mm") is not None
        ),
        default=0.0,
    )
    if max_cls_cl > 0.0:
        trace_clearance_mm = max(trace_clearance_mm, max_cls_cl + 0.15)
        pad_clearance_mm = max(pad_clearance_mm, max_cls_cl + 0.25)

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

    def _is_clear(
        x: float, y: float, placed: list[StitchingVia], min_via_spacing: float | None = None
    ) -> bool:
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
        sep = grid_step_mm * 0.6 if min_via_spacing is None else min_via_spacing
        for v in placed:
            if math.hypot(x - v.x_mm, y - v.y_mm) < sep:
                return False
        return True

    vias: list[StitchingVia] = []
    # 1. High-speed signal return-path GND vias (KB: si-005)
    hs_nets = collect_high_speed_nets(
        constraints, (vnet for _, _, _, vnet in snapshot.routed_vias)
    )
    return_max_dist = float(_SI_005.get("return_via_max_dist_mm", 2.0))
    existing_gnd_pts: list[tuple[float, float]] = [
        (vx, vy) for vx, vy, _vd, vnet in snapshot.routed_vias if vnet == target_net
    ]
    for comp in snapshot.components.values():
        for pad in comp.pads:
            if pad.net == target_net:
                existing_gnd_pts.append((pad.x_mm, pad.y_mm))

    for vx, vy, vdiam, vnet in snapshot.routed_vias:
        if vnet == target_net or vnet not in hs_nets:
            continue
        has_nearby_gnd = any(
            math.hypot(vx - gx, vy - gy) <= return_max_dist for gx, gy in existing_gnd_pts
        ) or any(math.hypot(vx - v.x_mm, vy - v.y_mm) <= return_max_dist for v in vias)
        if has_nearby_gnd:
            continue
        min_r = vdiam / 2.0 + via_radius + trace_clearance_mm + 0.15
        placed_return = False
        for dist in (max(min_r, 0.9), min(return_max_dist * 0.8, max(min_r + 0.4, 1.4))):
            for angle_idx in range(8):
                ang = angle_idx * (math.pi / 4.0)
                cx = round(vx + dist * math.cos(ang), 2)
                cy = round(vy + dist * math.sin(ang), 2)
                if _is_clear(cx, cy, vias, min_via_spacing=diameter_mm * 1.5):
                    vias.append(
                        StitchingVia(
                            x_mm=cx,
                            y_mm=cy,
                            net_name=target_net,
                            drill_mm=drill_mm,
                            diameter_mm=diameter_mm,
                        )
                    )
                    placed_return = True
                    break
            if placed_return:
                break

    # 2. Uniform ground-plane stitching grid (KB: si-006)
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
