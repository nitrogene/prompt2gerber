"""Multi-layer ground plane stitching via planner (inspired by OBD2 pcb-stitcher).

KB references: `si-005` (return vias near high-speed signal transitions), `si-006` (stitching grid & clearances), `dfm-004` (mounting-hole/keepout clearance).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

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


@dataclass(frozen=True)
class IslandBridge:
    """Short collision-free plane-net trace bridging an isolated pad/via island."""

    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    width_mm: float
    layer: str  # "F.Cu" | "B.Cu"
    net_name: str


def _parse_item_layer(desc: str) -> str | None:
    if "B.Cu" in desc and "F.Cu" not in desc:
        return "B.Cu"
    if "F.Cu" in desc and "B.Cu" not in desc:
        return "F.Cu"
    return None


def _extract_bracket_net(desc: str) -> str | None:
    if "[" not in desc or "]" not in desc:
        return None
    start = desc.find("[") + 1
    end = desc.find("]", start)
    if end <= start:
        return None
    return desc[start:end].strip()


def _seg_to_seg_dist(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> float:
    def _pt_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        dx, dy = x2 - x1, y2 - y1
        seg_sq = dx * dx + dy * dy
        if seg_sq <= 1e-12:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_sq))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def _cross(ax: float, ay: float, bx: float, by: float) -> float:
        return ax * by - ay * bx

    d1 = _cross(bx2 - bx1, by2 - by1, ax1 - bx1, ay1 - by1)
    d2 = _cross(bx2 - bx1, by2 - by1, ax2 - bx1, ay2 - by1)
    d3 = _cross(ax2 - ax1, ay2 - ay1, bx1 - ax1, by1 - ay1)
    d4 = _cross(ax2 - ax1, ay2 - ay1, bx2 - ax1, by2 - ay1)
    if ((d1 > 1e-9 and d2 < -1e-9) or (d1 < -1e-9 and d2 > 1e-9)) and (
        (d3 > 1e-9 and d4 < -1e-9) or (d3 < -1e-9 and d4 > 1e-9)
    ):
        return 0.0
    return min(
        _pt_seg(ax1, ay1, bx1, by1, bx2, by2),
        _pt_seg(ax2, ay2, bx1, by1, bx2, by2),
        _pt_seg(bx1, by1, ax1, ay1, ax2, ay2),
        _pt_seg(bx2, by2, ax1, ay1, ax2, ay2),
    )


def compute_plane_island_bridges(
    drc_report_path: Path,
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    max_gap_mm: float = 1.0,
    trace_width_mm: float = 0.15,
    clearance_mm: float = 0.12,
) -> list[IslandBridge]:
    """Build short clearance-safe plane-net bridges for isolated BGA/pad islands (KB: `bga-002`, `si-006`)."""
    report_file = Path(drc_report_path)
    if not report_file.is_file() or not constraints.plane_nets:
        return []
    plane_set = set(constraints.plane_nets)
    data = json.loads(report_file.read_text(encoding="utf-8"))
    unconnected = data.get("unconnected_items") or []
    if not unconnected:
        return []

    layer_int = {"F.Cu": 1, "B.Cu": 2}
    half_w = trace_width_mm / 2.0

    # Gather non-plane copper obstacles
    def _is_clear(
        x1: float, y1: float, x2: float, y2: float, layer_name: str, net_name: str
    ) -> bool:
        lyr_id = layer_int[layer_name]
        for comp in snapshot.components.values():
            swap = round(comp.rotation) % 180 == 90
            for pad in comp.pads:
                if pad.net == net_name or (not pad.number and not pad.net):
                    continue
                if pad.drill_mm <= 0.0 and comp.layer != lyr_id:
                    continue
                pw = pad.height_mm if swap else pad.width_mm
                ph = pad.width_mm if swap else pad.height_mm
                pad_r = math.hypot(pw, ph) / 2.0
                if (
                    _seg_to_seg_dist(x1, y1, x2, y2, pad.x_mm, pad.y_mm, pad.x_mm, pad.y_mm)
                    < pad_r + half_w + clearance_mm
                ):
                    return False
        for vx, vy, vd, vnet in snapshot.routed_vias:
            if vnet == net_name:
                continue
            if (
                _seg_to_seg_dist(x1, y1, x2, y2, vx, vy, vx, vy)
                < vd / 2.0 + half_w + clearance_mm
            ):
                return False
        for tx1, ty1, tx2, ty2, tw, tnet in snapshot.routed_tracks:
            if tnet == net_name:
                continue
            if (
                _seg_to_seg_dist(x1, y1, x2, y2, tx1, ty1, tx2, ty2)
                < tw / 2.0 + half_w + clearance_mm
            ):
                return False
        return True

    bridges: list[IslandBridge] = []
    seen: set[tuple[str, float, float, float, float]] = set()
    for unc in unconnected:
        if not isinstance(unc, dict):
            continue
        items = unc.get("items") or []
        if len(items) < 2:
            continue
        a, b = items[0], items[1]
        pos_a, pos_b = a.get("pos"), b.get("pos")
        if not isinstance(pos_a, dict) or not isinstance(pos_b, dict):
            continue
        desc_a = str(a.get("description", ""))
        desc_b = str(b.get("description", ""))
        net_a = _extract_bracket_net(desc_a)
        net_b = _extract_bracket_net(desc_b)
        if not net_a or net_a != net_b or net_a not in plane_set:
            continue
        try:
            x1, y1 = float(pos_a["x"]), float(pos_a["y"])
            x2, y2 = float(pos_b["x"]), float(pos_b["y"])
        except (KeyError, TypeError, ValueError):
            continue
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist <= 1e-4 or dist > max_gap_mm:
            continue
        la = _parse_item_layer(desc_a)
        lb = _parse_item_layer(desc_b)
        if la and lb and la != lb:
            continue
        layer_name = la or lb or "F.Cu"
        key = (net_a, round(min(x1, x2), 3), round(min(y1, y2), 3), round(max(x1, x2), 3), round(max(y1, y2), 3))
        if key in seen:
            continue
        if _is_clear(x1, y1, x2, y2, layer_name, net_a):
            seen.add(key)
            bridges.append(
                IslandBridge(
                    x1_mm=round(x1, 4),
                    y1_mm=round(y1, 4),
                    x2_mm=round(x2, 4),
                    y2_mm=round(y2, 4),
                    width_mm=trace_width_mm,
                    layer=layer_name,
                    net_name=net_a,
                )
            )
    return bridges
