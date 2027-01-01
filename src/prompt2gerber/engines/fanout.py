"""Deterministic pre-fanout planner for GND/plane pads and fine-pitch packages.

KB references: `bga-002` (dog-bone probes), `bga-004` (fanout order), `rules-004` (via annular ring), `power-005` (EPAD thermal vias).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from prompt2gerber.engines.placer.emc_physics import (
    is_decoupling_ic_candidate,
    is_non_decoupling_cap_ref,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    min_distance_to_polygon_edges,
    point_in_polygon,
    rotate_vector,
)
from prompt2gerber.fabricators import get_fabricator_profile
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints

_BGA_002 = get_rule_thresholds("bga-002", {"probe_offsets_mm": [0.0, 0.25, 0.5, 0.85]})
_BGA_004 = get_rule_thresholds(
    "bga-004",
    {"fine_pitch_min_pads": 12, "epad_via_margin_mm": 0.20},
)
_POWER_001 = get_rule_thresholds("power-001", {"max_trace_to_cap_mm": 3.0})


@dataclass(frozen=True)
class FanoutStub:
    """Short locked copper stub from an SMD pad to its fanout via."""

    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    width_mm: float
    layer: int
    net_name: str


@dataclass(frozen=True)
class FanoutVia:
    """Locked through-hole fanout via specification in millimeters."""

    x_mm: float
    y_mm: float
    net_name: str
    drill_mm: float = 0.3
    diameter_mm: float = 0.6


@dataclass(frozen=True)
class PreFanoutPlan:
    """Deterministic pre-fanout stubs and vias to inject before DSN export."""

    stubs: list[FanoutStub] = field(default_factory=list)
    vias: list[FanoutVia] = field(default_factory=list)
    skipped_pads: int = 0


def snapshot_with_placement(
    snapshot: BoardGeometrySnapshot,
    placements: Mapping[str, Mapping[str, object]],
) -> BoardGeometrySnapshot:
    """Return a shallow-copied snapshot with pad and component coordinates updated."""
    new_comps: dict[str, ComponentGeometry] = {}
    for ref, comp in snapshot.components.items():
        p = placements.get(ref)
        if p is None:
            new_comps[ref] = comp
            continue
        cx = float(p["x_mm"])  # type: ignore[arg-type]
        cy = float(p["y_mm"])  # type: ignore[arg-type]
        rot = float(p.get("rot_deg", comp.rotation))  # type: ignore[arg-type]
        side_str = str(p.get("side", "top" if comp.layer == 1 else "bottom")).lower()
        layer = 2 if side_str == "bottom" else 1

        new_pads = []
        for pad in comp.pads:
            dy0 = -pad.dy_0_mm if layer == 2 else pad.dy_0_mm
            dx, dy = rotate_vector(pad.dx_0_mm, dy0, rot)
            pad_copy = copy.copy(pad)
            pad_copy.x_mm = cx + dx
            pad_copy.y_mm = cy + dy
            new_pads.append(pad_copy)

        new_comps[ref] = ComponentGeometry(
            designator=comp.designator,
            primitive_id=comp.primitive_id,
            footprint=comp.footprint,
            x_mm=cx,
            y_mm=cy,
            rotation=rot,
            layer=layer,
            locked=comp.locked,
            pads=new_pads,
            courtyard_w_mm=comp.courtyard_w_mm,
            courtyard_h_mm=comp.courtyard_h_mm,
        )

    return BoardGeometrySnapshot(
        extracted_at=snapshot.extracted_at,
        components_count=snapshot.components_count,
        pads_count=snapshot.pads_count,
        nets_count=snapshot.nets_count,
        board_outline=snapshot.board_outline,
        components=new_comps,
        nets=snapshot.nets,
        keepout_rects=snapshot.keepout_rects,
        routed_tracks=snapshot.routed_tracks,
        routed_vias=snapshot.routed_vias,
    )


def _is_fine_pitch_component(comp: ComponentGeometry) -> bool:
    """Return True if `comp` has >= 12 SMD pads or fine pad-to-pad pitch <= 0.85 mm (KB: `bga-004`)."""
    smd_pads = [p for p in comp.pads if p.drill_mm <= 0.0]
    if len(smd_pads) < 4:
        return False
    if len(smd_pads) >= int(_BGA_004.get("fine_pitch_min_pads", 12)):
        return True
    min_dist = float("inf")
    for i in range(len(smd_pads)):
        pi = smd_pads[i]
        for j in range(i + 1, len(smd_pads)):
            pj = smd_pads[j]
            d = math.hypot(pi.x_mm - pj.x_mm, pi.y_mm - pj.y_mm)
            if d > 1e-4:
                min_dist = min(min_dist, d)
    return min_dist <= 0.85


def _point_to_seg_dist(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx, dy = x2 - x1, y2 - y1
    seg_sq = dx * dx + dy * dy
    if seg_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_to_seg_dist(
    ax1: float,
    ay1: float,
    ax2: float,
    ay2: float,
    bx1: float,
    by1: float,
    bx2: float,
    by2: float,
) -> float:
    """Return minimum Euclidean distance between two 2D line segments."""

    def _cross(ux: float, uy: float, vx: float, vy: float) -> float:
        return ux * vy - uy * vx

    def _on_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> bool:
        return min(x1, x2) - 1e-9 <= px <= max(x1, x2) + 1e-9 and min(y1, y2) - 1e-9 <= py <= max(y1, y2) + 1e-9

    d1 = _cross(bx2 - bx1, by2 - by1, ax1 - bx1, ay1 - by1)
    d2 = _cross(bx2 - bx1, by2 - by1, ax2 - bx1, ay2 - by1)
    d3 = _cross(ax2 - ax1, ay2 - ay1, bx1 - ax1, by1 - ay1)
    d4 = _cross(ax2 - ax1, ay2 - ay1, bx2 - ax1, by2 - ay1)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return 0.0
    if abs(d1) <= 1e-9 and _on_seg(ax1, ay1, bx1, by1, bx2, by2):
        return 0.0
    if abs(d2) <= 1e-9 and _on_seg(ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    if abs(d3) <= 1e-9 and _on_seg(bx1, by1, ax1, ay1, ax2, ay2):
        return 0.0
    if abs(d4) <= 1e-9 and _on_seg(bx2, by2, ax1, ay1, ax2, ay2):
        return 0.0
    return min(
        _point_to_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        _point_to_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        _point_to_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        _point_to_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def _collect_keepout_rects(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
) -> list[tuple[float, float, float, float]]:
    rects = list(snapshot.keepout_rects)
    for kz in constraints.keepout_zones:
        if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
            x0, y0 = float(kz["x_mm"]), float(kz["y_mm"])
            rects.append((x0, y0, x0 + float(kz["width_mm"]), y0 + float(kz["height_mm"])))
        elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
            x0, x1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
            y0, y1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            rects.append((x0, y0, x1, y1))
    return rects


def compute_pre_fanout(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
) -> PreFanoutPlan:
    """Compute collision-free fanout stubs and locked vias for plane-net SMD pads.

    Targets:
    - Large SMD thermal/exposed pads on `plane_nets` (via-in-pad when pad >= via + 0.2 mm).
    - Perimeter/regular SMD pads on active plane nets (`plane_nets[0]` on 2-layer boards,
      all `plane_nets` on 4+ layer boards), prioritizing fine-pitch QFNs/connectors and
      remaining SMD ground pads so FastRoute starts with clear routing channels.
    """
    if not constraints.plane_nets:
        return PreFanoutPlan()

    sorted_planes = sorted(constraints.plane_nets)
    if constraints.board.layers >= 4:
        target_nets = set(constraints.plane_nets)
    else:
        target_nets = {sorted_planes[0]}

    drill_mm = 0.3
    diameter_mm = 0.6
    clearance_mm = 0.2
    stub_width_mm = 0.25
    min_fab_track_mm = 0.15
    if constraints.fabricator_profile:
        profile = get_fabricator_profile(constraints.fabricator_profile)
        drill_mm = profile.min_via_drill_mm
        # KB `rules-004` / `bga-003`: respect fabricator min annular ring instead of hardcoded +0.2 mm
        diameter_mm = max(
            profile.min_via_diameter_mm,
            round(drill_mm + 2.0 * profile.min_annular_ring_mm, 4),
        )
        clearance_mm = profile.min_clearance_mm
        min_fab_track_mm = profile.min_track_width_mm
        stub_width_mm = max(profile.min_track_width_mm, 0.15)
    default_nc = constraints.net_classes.get("default")
    if isinstance(default_nc, dict):
        if default_nc.get("clearance_mm") is not None:
            clearance_mm = max(clearance_mm, float(default_nc["clearance_mm"]))
        if default_nc.get("track_width_mm") is not None:
            stub_width_mm = max(stub_width_mm, float(default_nc["track_width_mm"]))

    via_radius = diameter_mm / 2.0
    edge_margin = float(constraints.board.edge_clearance_mm or 0.5) + via_radius + 0.1

    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    outline_poly = constraints.board.outline_polygon_mm
    use_poly = bool(outline_poly and len(outline_poly) >= 3)
    keepout_rects = _collect_keepout_rects(snapshot, constraints)

    # Collect static obstacles: copper pads (skip paste-only apertures) and NPTH alignment holes
    pad_entries: list[tuple[str, str, float, float, float, float, bool]] = []
    npth_obstacles: list[tuple[float, float, float]] = []
    for ref, comp in snapshot.components.items():
        for pad in comp.pads:
            if not pad.number and not pad.net:
                if pad.drill_mm > 0.0:
                    npth_obstacles.append(
                        (pad.x_mm, pad.y_mm, pad.drill_mm / 2.0 + via_radius + edge_margin)
                    )
                continue
            swap = round(comp.rotation) % 180 == 90
            pw = pad.height_mm if swap else pad.width_mm
            ph = pad.width_mm if swap else pad.height_mm
            is_circle = pad.shape.upper() == "CIRCLE"
            pad_entries.append((ref, pad.number, pad.x_mm, pad.y_mm, pw, ph, is_circle))

    hole_obstacles: list[tuple[float, float, float]] = []
    for hole in constraints.board.mounting_holes:
        hx = hole.get("x_mm")
        hy = hole.get("y_mm")
        hd = hole.get("diameter_mm", 3.0)
        if hx is not None and hy is not None:
            hole_obstacles.append((float(hx), float(hy), float(hd) / 2.0 + via_radius + clearance_mm))

    existing_vias: list[tuple[float, float, float]] = [
        (vx, vy, vdiam / 2.0) for vx, vy, vdiam, _ in snapshot.routed_vias
    ]

    def _via_is_clear(vx: float, vy: float, src_ref: str, src_pad_num: str) -> bool:
        if use_poly and outline_poly is not None:
            if not point_in_polygon(vx, vy, outline_poly):
                return False
            if min_distance_to_polygon_edges(vx, vy, outline_poly) < edge_margin:
                return False
        else:
            if vx < edge_margin or vx > w_mm - edge_margin:
                return False
            if vy < edge_margin or vy > h_mm - edge_margin:
                return False

        for kx0, ky0, kx1, ky1 in keepout_rects:
            if (kx0 - via_radius) <= vx <= (kx1 + via_radius) and (ky0 - via_radius) <= vy <= (ky1 + via_radius):
                return False

        for hx, hy, hr in hole_obstacles:
            if math.hypot(vx - hx, vy - hy) < hr:
                return False

        for nx, ny, nr in npth_obstacles:
            if math.hypot(vx - nx, vy - ny) < nr:
                return False

        for pref, pnum, px, py, pw, ph, is_circle in pad_entries:
            if pref == src_ref and pnum == src_pad_num:
                continue
            if is_circle:
                pad_r = max(pw, ph) / 2.0
                if math.hypot(vx - px, vy - py) < (pad_r + via_radius + clearance_mm):
                    return False
            else:
                dx = max(0.0, abs(vx - px) - pw / 2.0)
                dy = max(0.0, abs(vy - py) - ph / 2.0)
                if math.hypot(dx, dy) < (via_radius + clearance_mm):
                    return False

        for evx, evy, evr in existing_vias:
            if math.hypot(vx - evx, vy - evy) < (evr + via_radius + clearance_mm):
                return False

        return True

    def _stub_is_clear(
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        src_ref: str,
        src_pad_num: str,
        src_layer: int,
        src_net: str,
        stub_w: float = stub_width_mm,
    ) -> bool:
        half_w = stub_w / 2.0
        for pref, pnum, px, py, pw, ph, _ in pad_entries:
            if pref == src_ref and pnum == src_pad_num:
                continue
            pad_r = max(pw, ph) / 2.0
            if _point_to_seg_dist(px, py, x1, y1, x2, y2) < (pad_r + half_w + clearance_mm):
                return False
        for evx, evy, evr in existing_vias:
            if _point_to_seg_dist(evx, evy, x1, y1, x2, y2) < (evr + half_w + clearance_mm):
                return False
        for nx, ny, nr in npth_obstacles:
            if _point_to_seg_dist(nx, ny, x1, y1, x2, y2) < (nr - via_radius + half_w):
                return False
        for estub in stubs:
            if estub.layer != src_layer or estub.net_name == src_net:
                continue
            min_sep = estub.width_mm / 2.0 + half_w + clearance_mm
            if _seg_to_seg_dist(x1, y1, x2, y2, estub.x1_mm, estub.y1_mm, estub.x2_mm, estub.y2_mm) < min_sep:
                return False
        return True

    def _detect_bga_pitch(comp: ComponentGeometry) -> float | None:
        if "BGA" not in (comp.footprint or "").upper():
            return None
        smd = [p for p in comp.pads if p.drill_mm <= 0.0]
        if len(smd) < 16:
            return None
        best = float("inf")
        # Sample up to first 64 pads to keep pitch detection O(1) on large BGAs
        sample = smd[:64]
        for i in range(len(sample)):
            pi = sample[i]
            for j in range(i + 1, len(sample)):
                pj = sample[j]
                d = math.hypot(pi.x_mm - pj.x_mm, pi.y_mm - pj.y_mm)
                if 0.1 < d < best:
                    best = d
        return best if best <= 1.5 else None

    # Process fine-pitch packages first so their escape channels are reserved first
    ordered_comps = sorted(
        snapshot.components.values(),
        key=lambda c: (0 if _is_fine_pitch_component(c) else 1, c.designator),
    )

    stubs: list[FanoutStub] = []
    vias: list[FanoutVia] = []
    skipped = 0

    for comp in ordered_comps:
        cx, cy = comp.x_mm, comp.y_mm
        swap = round(comp.rotation) % 180 == 90
        bga_pitch = _detect_bga_pitch(comp)
        comp_stub_w = (
            min(stub_width_mm, min_fab_track_mm)
            if (bga_pitch is not None and bga_pitch <= 0.55)
            else stub_width_mm
        )
        for pad in comp.pads:
            if pad.drill_mm > 0.0:
                continue
            if pad.net not in target_nets:
                continue

            pw = pad.height_mm if swap else pad.width_mm
            ph = pad.width_mm if swap else pad.height_mm
            px, py = pad.x_mm, pad.y_mm
            is_circle = pad.shape.upper() == "CIRCLE"

            # 1. Via-in-pad for large exposed thermal pads (KB: bga-004, power-005)
            epad_margin = float(_BGA_004.get("epad_via_margin_mm", 0.2))
            if min(pw, ph) >= diameter_mm + epad_margin and _via_is_clear(
                px, py, comp.designator, pad.number
            ):
                vx, vy = round(px, 4), round(py, 4)
                vias.append(
                    FanoutVia(
                        x_mm=vx,
                        y_mm=vy,
                        net_name=pad.net,
                        drill_mm=drill_mm,
                        diameter_mm=diameter_mm,
                    )
                )
                existing_vias.append((vx, vy, via_radius))
                continue

            # 2a. BGA exact 4-ball diagonal quadrant-center dog-bone probe (KB: bga-002, bga-003)
            dx_c = px - cx
            dy_c = py - cy
            placed_pad = False
            if bga_pitch is not None:
                half_p = bga_pitch / 2.0
                qx = 1.0 if dx_c >= 0.0 else -1.0
                qy = 1.0 if dy_c >= 0.0 else -1.0
                for sx, sy in ((qx, qy), (qx, -qy), (-qx, qy), (-qx, -qy)):
                    vx = round(px + sx * half_p, 4)
                    vy = round(py + sy * half_p, 4)
                    if not _via_is_clear(vx, vy, comp.designator, pad.number):
                        continue
                    if not _stub_is_clear(
                        px, py, vx, vy, comp.designator, pad.number, comp.layer, pad.net, comp_stub_w
                    ):
                        continue
                    stubs.append(
                        FanoutStub(
                            x1_mm=round(px, 4),
                            y1_mm=round(py, 4),
                            x2_mm=vx,
                            y2_mm=vy,
                            width_mm=comp_stub_w,
                            layer=comp.layer,
                            net_name=pad.net,
                        )
                    )
                    vias.append(
                        FanoutVia(
                            x_mm=vx,
                            y_mm=vy,
                            net_name=pad.net,
                            drill_mm=drill_mm,
                            diameter_mm=diameter_mm,
                        )
                    )
                    existing_vias.append((vx, vy, via_radius))
                    placed_pad = True
                    break
                if placed_pad:
                    continue

            # 2b. Outward short stub + locked via
            dirs: list[tuple[float, float]] = []
            if bga_pitch is not None:
                # For BGAs, prefer 45° diagonal escape before cardinal probes to keep perimeter rows open
                qx = 0.7071 if dx_c >= 0.0 else -0.7071
                qy = 0.7071 if dy_c >= 0.0 else -0.7071
                dirs.extend([(qx, qy), (qx, -qy), (-qx, qy), (-qx, -qy)])
            if abs(dx_c) >= abs(dy_c) and abs(dx_c) > 1e-4:
                sx = 1.0 if dx_c > 0 else -1.0
                if (sx, 0.0) not in dirs:
                    dirs.append((sx, 0.0))
                if abs(dy_c) > 1e-4:
                    sy_cand = (0.0, 1.0 if dy_c > 0 else -1.0)
                    if sy_cand not in dirs:
                        dirs.append(sy_cand)
            elif abs(dy_c) > 1e-4:
                sy = 1.0 if dy_c > 0 else -1.0
                if (0.0, sy) not in dirs:
                    dirs.append((0.0, sy))
                if abs(dx_c) > 1e-4:
                    sx_cand = (1.0 if dx_c > 0 else -1.0, 0.0)
                    if sx_cand not in dirs:
                        dirs.append(sx_cand)

            for cand in (
                (1.0, 0.0),
                (-1.0, 0.0),
                (0.0, 1.0),
                (0.0, -1.0),
                (0.7071, 0.7071),
                (-0.7071, 0.7071),
                (0.7071, -0.7071),
                (-0.7071, -0.7071),
            ):
                if cand not in dirs:
                    dirs.append(cand)

            probe_offsets = tuple(
                float(v) for v in _BGA_002.get("probe_offsets_mm", [0.0, 0.25, 0.5, 0.85])
            )
            for ux, uy in dirs:
                pad_half_along = (
                    max(pw, ph) / 2.0
                    if is_circle
                    else (pw / 2.0) * abs(ux) + (ph / 2.0) * abs(uy)
                )
                base_dist = pad_half_along + via_radius + clearance_mm
                for extra in probe_offsets:
                    dist = base_dist + extra
                    vx = round(px + ux * dist, 4)
                    vy = round(py + uy * dist, 4)
                    if not _via_is_clear(vx, vy, comp.designator, pad.number):
                        continue
                    if not _stub_is_clear(
                        px, py, vx, vy, comp.designator, pad.number, comp.layer, pad.net, comp_stub_w
                    ):
                        continue
                    stubs.append(
                        FanoutStub(
                            x1_mm=round(px, 4),
                            y1_mm=round(py, 4),
                            x2_mm=vx,
                            y2_mm=vy,
                            width_mm=comp_stub_w,
                            layer=comp.layer,
                            net_name=pad.net,
                        )
                    )
                    vias.append(
                        FanoutVia(
                            x_mm=vx,
                            y_mm=vy,
                            net_name=pad.net,
                            drill_mm=drill_mm,
                            diameter_mm=diameter_mm,
                        )
                    )
                    existing_vias.append((vx, vy, via_radius))
                    placed_pad = True
                    break
                if placed_pad:
                    break

            if not placed_pad:
                skipped += 1

    # 3. Direct short stubs connecting nearby decoupling cap pads to their IC rail pad (KB: power-001)
    # Widened to 5.0 mm when clear so caps placed at 3.1-5.0 mm never trigger 35-45 mm FastRoute detours.
    max_dec_dist = max(float(_POWER_001.get("max_trace_to_cap_mm", 3.0)), 5.0)
    plane_set = {n.upper() for n in constraints.plane_nets} or {"GND"}
    ic_comps = [
        c
        for c in snapshot.components.values()
        if is_decoupling_ic_candidate(c.designator, c.footprint, len(c.pads))
    ]
    half_w = stub_width_mm / 2.0

    def _pair_stub_is_clear(
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        c_ref: str,
        c_pnum: str,
        u_ref: str,
        u_pnum: str,
        layer: int,
        net_name: str,
    ) -> bool:
        for pref, pnum, ppx, ppy, ppw, pph, _ in pad_entries:
            if (pref == c_ref and pnum == c_pnum) or (pref == u_ref and pnum == u_pnum):
                continue
            pad_r = max(ppw, pph) / 2.0
            if _point_to_seg_dist(ppx, ppy, x1, y1, x2, y2) < (pad_r + half_w + clearance_mm):
                return False
        for evx, evy, evr in existing_vias:
            if _point_to_seg_dist(evx, evy, x1, y1, x2, y2) < (evr + half_w + clearance_mm):
                return False
        for nx, ny, nr in npth_obstacles:
            if _point_to_seg_dist(nx, ny, x1, y1, x2, y2) < (nr - via_radius + half_w):
                return False
        for estub in stubs:
            if estub.layer != layer or estub.net_name == net_name:
                continue
            min_sep = estub.width_mm / 2.0 + half_w + clearance_mm
            if _seg_to_seg_dist(x1, y1, x2, y2, estub.x1_mm, estub.y1_mm, estub.x2_mm, estub.y2_mm) < min_sep:
                return False
        return True

    for c_comp in sorted(snapshot.components.values(), key=lambda c: c.designator):
        if not c_comp.designator.upper().startswith("C") or len(c_comp.pads) != 2:
            continue
        if is_non_decoupling_cap_ref(c_comp.designator):
            continue
        c_nets = {p.net for p in c_comp.pads if p.net}
        has_gnd = any(n.upper() in plane_set or n.upper() == "GND" for n in c_nets)
        rail_nets = [n for n in c_nets if n.upper() not in plane_set and n.upper() != "GND"]
        if not has_gnd or len(rail_nets) != 1:
            continue
        rail = rail_nets[0]
        c_rail_pads = [p for p in c_comp.pads if p.net == rail and p.drill_mm <= 0.0]
        if not c_rail_pads:
            continue
        cp = c_rail_pads[0]
        best_match: tuple[float, ComponentGeometry, float, float, str] | None = None
        for u_comp in ic_comps:
            if u_comp.layer != c_comp.layer:
                continue
            for up in u_comp.pads:
                if up.net != rail or up.drill_mm > 0.0:
                    continue
                d = math.hypot(cp.x_mm - up.x_mm, cp.y_mm - up.y_mm)
                if 0.05 < d <= max_dec_dist and (best_match is None or d < best_match[0]):
                    best_match = (d, u_comp, up.x_mm, up.y_mm, up.number)
        if best_match is None:
            continue
        _, u_comp, ux, uy, u_pnum = best_match
        if _pair_stub_is_clear(
            cp.x_mm,
            cp.y_mm,
            ux,
            uy,
            c_comp.designator,
            cp.number,
            u_comp.designator,
            u_pnum,
            c_comp.layer,
            rail,
        ):
            stubs.append(
                FanoutStub(
                    x1_mm=round(cp.x_mm, 4),
                    y1_mm=round(cp.y_mm, 4),
                    x2_mm=round(ux, 4),
                    y2_mm=round(uy, 4),
                    width_mm=stub_width_mm,
                    layer=c_comp.layer,
                    net_name=rail,
                )
            )

    # 4. Short direct bridges between adjacent same-net SMD GND/plane pads on the same component
    # (prevents orphaned adjacent GND pins like OpenHVAC U4.1 <-> U4.2).
    for comp in sorted(snapshot.components.values(), key=lambda c: c.designator):
        plane_pads = [
            p
            for p in comp.pads
            if p.drill_mm <= 0.0 and p.net and p.net in target_nets
        ]
        if len(plane_pads) < 2:
            continue
        by_net: dict[str, list] = {}
        for p in plane_pads:
            by_net.setdefault(p.net, []).append(p)
        for net_name, plist in by_net.items():
            for i in range(len(plist) - 1):
                pa = plist[i]
                pb = plist[i + 1]
                d = math.hypot(pa.x_mm - pb.x_mm, pa.y_mm - pb.y_mm)
                if 0.05 < d <= 1.2 and _pair_stub_is_clear(
                    pa.x_mm,
                    pa.y_mm,
                    pb.x_mm,
                    pb.y_mm,
                    comp.designator,
                    pa.number,
                    comp.designator,
                    pb.number,
                    comp.layer,
                    net_name,
                ):
                    stubs.append(
                        FanoutStub(
                            x1_mm=round(pa.x_mm, 4),
                            y1_mm=round(pa.y_mm, 4),
                            x2_mm=round(pb.x_mm, 4),
                            y2_mm=round(pb.y_mm, 4),
                            width_mm=stub_width_mm,
                            layer=comp.layer,
                            net_name=net_name,
                        )
                    )

    return PreFanoutPlan(stubs=stubs, vias=vias, skipped_pads=skipped)
