"""Pure geometry, THT pad-box, and fixed-constraint conflict checks for the PCB placer.

Extracted from `annealer.py` to keep the simulated annealing engine focused.
KB references: `dfm-001` (edge clearance), `dfm-002` (courtyard margin), `dfm-004` (mounting holes/keepouts).
"""

from __future__ import annotations

import math
from typing import Any

from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    min_distance_to_polygon_edges,
    point_in_polygon,
    rotate_vector,
)
from prompt2gerber.fabricators import FabricatorProfile, get_fabricator_profile
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints, PcbManifest

_DFM_002 = get_rule_thresholds(
    "dfm-002",
    {"default_courtyard_margin_mm": 0.25, "min_courtyard_gap_mm": 0.15},
)


def _component_half_extents(
    comp: ComponentGeometry,
    rot_deg: float,
    manifest: PcbManifest | None = None,
    routing_margin_mm: float = 0.0,
) -> tuple[float, float]:
    """Compute half-width and half-height (mm) including courtyard and escape margin."""
    escape = (
        routing_margin_mm * min(1.5, 0.25 + len(comp.pads) / 16.0)
        if routing_margin_mm > 0.0
        else 0.0
    )
    if manifest and comp.designator in manifest.components:
        pkg_name = manifest.components[comp.designator].package
        if pkg_name in manifest.packages:
            pkg = manifest.packages[pkg_name]
            margin = pkg.courtyard_margin_mm or float(
                _DFM_002.get("default_courtyard_margin_mm", 0.25)
            )
            w = max(pkg.width_mm + 2 * margin, comp.courtyard_w_mm) + 2 * escape
            h = max(pkg.length_mm + 2 * margin, comp.courtyard_h_mm) + 2 * escape
            if round(rot_deg) % 180 == 90:
                return h / 2.0, w / 2.0
            return w / 2.0, h / 2.0

    if not comp.pads:
        w = max(3.0, comp.courtyard_w_mm) + 2 * escape
        h = max(3.0, comp.courtyard_h_mm) + 2 * escape
        if round(rot_deg) % 180 == 90:
            return h / 2.0, w / 2.0
        return w / 2.0, h / 2.0

    xs = [p.dx_0_mm for p in comp.pads]
    ys = [p.dy_0_mm for p in comp.pads]
    max_pad_w = max((p.width_mm for p in comp.pads), default=0.6)
    max_pad_h = max((p.height_mm for p in comp.pads), default=0.6)
    w = max((max(xs) - min(xs)) + max_pad_w + 0.8, comp.courtyard_w_mm) + 2 * escape
    h = max((max(ys) - min(ys)) + max_pad_h + 0.8, comp.courtyard_h_mm) + 2 * escape
    if round(rot_deg) % 180 == 90:
        return h / 2.0, w / 2.0
    return w / 2.0, h / 2.0


def _component_box_offsets(
    comp: ComponentGeometry,
    rot_deg: float,
    manifest: PcbManifest | None = None,
    routing_margin_mm: float = 0.0,
    layer: int | None = None,
) -> tuple[float, float, float, float]:
    """Return `(dx0, dy0, dx1, dy1)` offsets from origin, honoring asymmetric courtyards and B.Cu flip."""
    if comp.courtyard_bounds_mm is not None:
        escape = (
            routing_margin_mm * min(1.5, 0.25 + len(comp.pads) / 16.0)
            if routing_margin_mm > 0.0
            else 0.0
        )
        bx0, by0, bx1, by1 = comp.courtyard_bounds_mm
        # KiCad mirrors local Y when a footprint is flipped between F.Cu (1) and B.Cu (2).
        if layer is not None and layer != comp.layer:
            by0, by1 = -by1, -by0
        rxs: list[float] = []
        rys: list[float] = []
        for cx, cy in ((bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)):
            rx, ry = rotate_vector(cx, cy, rot_deg)
            rxs.append(rx)
            rys.append(ry)
        rx0, ry0, rx1, ry1 = min(rxs), min(rys), max(rxs), max(rys)
        if manifest and comp.designator in manifest.components:
            pkg_name = manifest.components[comp.designator].package
            if pkg_name in manifest.packages:
                pkg = manifest.packages[pkg_name]
                margin = pkg.courtyard_margin_mm or float(
                    _DFM_002.get("default_courtyard_margin_mm", 0.25)
                )
                req_w = pkg.width_mm + 2 * margin
                req_h = pkg.length_mm + 2 * margin
                if round(rot_deg) % 180 == 90:
                    req_w, req_h = req_h, req_w
                if req_w > (rx1 - rx0):
                    pad_x = (req_w - (rx1 - rx0)) / 2.0
                    rx0 -= pad_x
                    rx1 += pad_x
                if req_h > (ry1 - ry0):
                    pad_y = (req_h - (ry1 - ry0)) / 2.0
                    ry0 -= pad_y
                    ry1 += pad_y
        return (rx0 - escape, ry0 - escape, rx1 + escape, ry1 + escape)

    hx, hy = _component_half_extents(comp, rot_deg, manifest, routing_margin_mm=routing_margin_mm)
    return (-hx, -hy, hx, hy)


def _hole_diameter_mm(hole: dict[str, Any]) -> float:
    """Return effective mounting-hole keepout diameter from `diameter_mm`, `pad_mm`, or `drill_mm`."""
    vals = [float(hole[k]) for k in ("diameter_mm", "pad_mm", "drill_mm") if hole.get(k) is not None]
    return max(vals) if vals else 3.0


def _collect_obstacle_rects(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
) -> list[tuple[float, float, float, float]]:
    """Collect keepout rectangles and mounting-hole exclusion boxes."""
    rects: list[tuple[float, float, float, float]] = list(snapshot.keepout_rects)
    for kz in constraints.keepout_zones:
        if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
            x0, y0 = float(kz["x_mm"]), float(kz["y_mm"])
            rects.append((x0, y0, x0 + float(kz["width_mm"]), y0 + float(kz["height_mm"])))
        elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
            x0, x1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
            y0, y1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            rects.append((x0, y0, x1, y1))

    for hole in constraints.board.mounting_holes:
        hx = hole.get("x_mm")
        hy = hole.get("y_mm")
        if hx is not None and hy is not None:
            r = _hole_diameter_mm(hole) / 2.0 + 0.75
            rects.append((float(hx) - r, float(hy) - r, float(hx) + r, float(hy) + r))
    return rects


def _component_layer(comp: ComponentGeometry, constraints: BoardConstraints) -> int:
    """Return `1` for top (`F.Cu`) or `2` for bottom (`B.Cu`)."""
    anchor = constraints.anchors.get(comp.designator)
    if anchor is not None and str(anchor.side).lower() == "bottom":
        return 2
    side_ov = constraints.side_overrides.get(comp.designator)
    if side_ov == "bottom":
        return 2
    if side_ov == "top":
        return 1
    return 2 if comp.layer == 2 else 1


def _is_through_hole(comp: ComponentGeometry) -> bool:
    return any(p.drill_mm > 0.0 for p in comp.pads)


def _tht_pad_world_boxes(
    comp: ComponentGeometry,
    x: float,
    y: float,
    rot_deg: float,
    layer: int,
    margin_mm: float = 0.25,
) -> list[tuple[float, float, float, float]]:
    """Return world-space bounding boxes for through-hole pads of `comp`."""
    swap = round(rot_deg) % 180 == 90
    boxes: list[tuple[float, float, float, float]] = []
    for pad in comp.pads:
        if pad.drill_mm <= 0.0:
            continue
        dy0 = -pad.dy_0_mm if layer == 2 else pad.dy_0_mm
        dx, dy = rotate_vector(pad.dx_0_mm, dy0, rot_deg)
        px = x + dx
        py = y + dy
        hw = ((pad.height_mm if swap else pad.width_mm) / 2.0) + margin_mm
        hh = ((pad.width_mm if swap else pad.height_mm) / 2.0) + margin_mm
        boxes.append((px - hw, py - hh, px + hw, py + hh))
    return boxes


def _pair_overlap_area(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
    same_side: bool,
    tht_a: list[tuple[float, float, float, float]],
    tht_b: list[tuple[float, float, float, float]],
) -> float:
    """Return overlap area between two components, using THT pad boxes for cross-side pairs."""
    if same_side:
        dx = min(box_a[2], box_b[2]) - max(box_a[0], box_b[0])
        dy = min(box_a[3], box_b[3]) - max(box_a[1], box_b[1])
        return dx * dy if (dx > 0.0 and dy > 0.0) else 0.0
    if not tht_a and not tht_b:
        return 0.0
    rects_a = tht_a if tht_a else [box_a]
    rects_b = tht_b if tht_b else [box_b]
    area = 0.0
    for ax0, ay0, ax1, ay1 in rects_a:
        for bx0, by0, bx1, by1 in rects_b:
            dx = min(ax1, bx1) - max(ax0, bx0)
            dy = min(ay1, by1) - max(ay0, by0)
            if dx > 0.0 and dy > 0.0:
                area += dx * dy
    return area


def _polygon_area(polygon: list[list[float]]) -> float:
    """Return signed shoelace area of a 2D polygon."""
    n = len(polygon)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x1, y1 = polygon[i][0], polygon[i][1]
        x2, y2 = polygon[(i + 1) % n][0], polygon[(i + 1) % n][1]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _segment_intersects_rect(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    rx0: float,
    ry0: float,
    rx1: float,
    ry1: float,
) -> bool:
    """Return True if segment `(ax, ay)-(bx, by)` intersects axis-aligned rectangle."""
    if max(ax, bx) < rx0 or min(ax, bx) > rx1 or max(ay, by) < ry0 or min(ay, by) > ry1:
        return False
    dx = bx - ax
    dy = by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - rx0), (dx, rx1 - ax), (-dy, ay - ry0), (dy, ry1 - ay)):
        if p == 0.0:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return t0 <= t1


def find_fixed_constraint_conflicts(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    net_names: set[str] | None = None,
) -> list[str]:
    """Validate `constraints.json` geometry, cross-references, and fixed anchor/hole conflicts."""
    conflicts: list[str] = []
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    outline_poly = constraints.board.outline_polygon_mm

    if outline_poly is not None and (len(outline_poly) < 3 or _polygon_area(outline_poly) <= 1e-3):
        conflicts.append("outline_polygon_mm must have >= 3 vertices and non-zero area")

    for ref in constraints.anchors:
        if ref not in snapshot.components:
            conflicts.append(f"anchor '{ref}' does not exist in netlist.json")

    known_nets = net_names if net_names is not None else set(snapshot.nets.keys())
    if known_nets:
        for pnet in constraints.plane_nets:
            if pnet not in known_nets:
                conflicts.append(f"plane_net '{pnet}' does not exist in netlist.json")
        for pair in constraints.differential_pairs:
            if pair.p not in known_nets:
                conflicts.append(f"differential_pair '{pair.p}/{pair.n}' net '{pair.p}' does not exist in netlist.json")
            if pair.n not in known_nets:
                conflicts.append(f"differential_pair '{pair.p}/{pair.n}' net '{pair.n}' does not exist in netlist.json")

    fab_profile: FabricatorProfile | None = None
    if constraints.fabricator_profile:
        try:
            fab_profile = get_fabricator_profile(constraints.fabricator_profile)
        except ValueError as exc:
            conflicts.append(str(exc))

    if (
        fab_profile is not None
        and constraints.board.edge_clearance_mm is not None
        and constraints.board.edge_clearance_mm < fab_profile.min_edge_clearance_mm
    ):
        conflicts.append(
            f"board.edge_clearance_mm={constraints.board.edge_clearance_mm} is below "
            f"{fab_profile.display_name} minimum ({fab_profile.min_edge_clearance_mm}mm)"
        )

    min_tw = fab_profile.min_track_width_mm if fab_profile is not None else 0.10
    min_cl = fab_profile.min_clearance_mm if fab_profile is not None else 0.10
    tw_label = f"{fab_profile.display_name} minimum ({min_tw}mm)" if fab_profile else "0.10mm"
    cl_label = f"{fab_profile.display_name} minimum ({min_cl}mm)" if fab_profile else "0.10mm"

    for cls_name, cfg in constraints.net_classes.items():
        if not isinstance(cfg, dict):
            continue
        raw_tw = cfg.get("track_width_mm")
        if raw_tw is None:
            raw_tw = cfg.get("width_mm")
        tw = float(raw_tw if raw_tw is not None else 0.25)
        raw_cl = cfg.get("clearance_mm")
        cl = float(raw_cl if raw_cl is not None else 0.20)
        if tw < min_tw:
            conflicts.append(f"net_class '{cls_name}' track_width_mm={tw} is below {tw_label}")
        if cl < min_cl:
            conflicts.append(f"net_class '{cls_name}' clearance_mm={cl} is below {cl_label}")

    fixed_refs = [
        ref
        for ref, comp in snapshot.components.items()
        if ref in constraints.anchors or comp.locked
    ]
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for ref in fixed_refs:
        comp = snapshot.components[ref]
        anchor = constraints.anchors.get(ref)
        cx = anchor.x_mm if anchor is not None else comp.x_mm
        cy = anchor.y_mm if anchor is not None else comp.y_mm
        rot = anchor.rot_deg if anchor is not None else comp.rotation
        dx0, dy0, dx1, dy1 = _component_box_offsets(
            comp, rot, manifest, layer=_component_layer(comp, constraints)
        )
        boxes[ref] = (cx + dx0, cy + dy0, cx + dx1, cy + dy1)

    layers = {ref: _component_layer(snapshot.components[ref], constraints) for ref in fixed_refs}
    tht = {ref: _is_through_hole(snapshot.components[ref]) for ref in fixed_refs}

    edge_cl = (
        constraints.board.edge_clearance_mm
        if constraints.board.edge_clearance_mm is not None
        else 0.5
    )
    use_poly = bool(outline_poly and len(outline_poly) >= 3 and _polygon_area(outline_poly) > 1e-3)
    for ref in fixed_refs:
        comp = snapshot.components[ref]
        if "mountinghole" in comp.footprint.lower() or (not comp.footprint and ref.startswith("MH")) or not comp.pads:
            continue
        anchor = constraints.anchors.get(ref)
        is_edge_flush = bool(anchor is not None and anchor.edge_flush)
        cx = anchor.x_mm if anchor is not None else comp.x_mm
        cy = anchor.y_mm if anchor is not None else comp.y_mm
        rot = anchor.rot_deg if anchor is not None else comp.rotation
        swap_axes = round(rot) % 180 == 90
        for pad in comp.pads:
            dx, dy = rotate_vector(pad.dx_0_mm, pad.dy_0_mm, rot)
            px, py = cx + dx, cy + dy
            if is_edge_flush:
                outside = (
                    not point_in_polygon(px, py, outline_poly)
                    if (use_poly and outline_poly is not None)
                    else (px < -1e-4 or py < -1e-4 or px > w_mm + 1e-4 or py > h_mm + 1e-4)
                )
                if outside:
                    conflicts.append(
                        f"edge_flush anchor '{ref}' has pad '{pad.number}' outside board outline "
                        f"({px:.2f}, {py:.2f})"
                    )
                    break
                continue
            pw_h = (pad.height_mm if swap_axes else pad.width_mm) / 2.0
            ph_h = (pad.width_mm if swap_axes else pad.height_mm) / 2.0
            if use_poly and outline_poly is not None:
                if (
                    not point_in_polygon(px, py, outline_poly)
                    or min_distance_to_polygon_edges(px, py, outline_poly) - max(pw_h, ph_h)
                    < edge_cl - 1e-4
                ):
                    conflicts.append(
                        f"anchor '{ref}' pad '{pad.number}' violates edge_clearance_mm={edge_cl}"
                    )
                    break
            elif (
                px - pw_h < edge_cl - 1e-4
                or py - ph_h < edge_cl - 1e-4
                or px + pw_h > w_mm - edge_cl + 1e-4
                or py + ph_h > h_mm - edge_cl + 1e-4
            ):
                conflicts.append(
                    f"anchor '{ref}' pad '{pad.number}' violates edge_clearance_mm={edge_cl}"
                )
                break

    courtyard_margin = float(_DFM_002.get("min_courtyard_gap_mm", 0.15))
    for i in range(len(fixed_refs)):
        ri = fixed_refs[i]
        ax0, ay0, ax1, ay1 = boxes[ri]
        for j in range(i + 1, len(fixed_refs)):
            rj = fixed_refs[j]
            if layers[ri] != layers[rj] and not (tht[ri] or tht[rj]):
                continue
            bx0, by0, bx1, by1 = boxes[rj]
            if min(ax1, bx1) > max(ax0, bx0) - courtyard_margin and min(ay1, by1) > max(ay0, by0) - courtyard_margin:
                conflicts.append(
                    f"anchor '{ri}' overlaps anchor '{rj}' (min {courtyard_margin:.2f}mm courtyard gap)"
                )

    parsed_holes: list[tuple[str, float, float, float]] = []
    for idx, hole in enumerate(constraints.board.mounting_holes, start=1):
        raw_x = hole.get("x_mm")
        raw_y = hole.get("y_mm")
        if raw_x is None or raw_y is None:
            continue
        fx, fy, fd = float(raw_x), float(raw_y), _hole_diameter_mm(hole)
        hr = fd / 2.0
        hole_label = str(hole.get("id") or f"MH{idx}")
        if use_poly and outline_poly is not None:
            if not point_in_polygon(fx, fy, outline_poly) or min_distance_to_polygon_edges(fx, fy, outline_poly) < hr:
                conflicts.append(f"mounting hole '{hole_label}' is outside board outline")
        elif fx < hr or fy < hr or fx > w_mm - hr or fy > h_mm - hr:
            conflicts.append(f"mounting hole '{hole_label}' is outside board bounds")

        for prev_label, px, py, pr in parsed_holes:
            if math.hypot(fx - px, fy - py) < (hr + pr):
                conflicts.append(f"mounting hole '{hole_label}' overlaps '{prev_label}'")
        parsed_holes.append((hole_label, fx, fy, hr))

        r = hr + 0.5
        hx0, hy0, hx1, hy1 = fx - r, fy - r, fx + r, fy + r
        for kz in constraints.keepout_zones:
            if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
                kx0, ky0 = float(kz["x_mm"]), float(kz["y_mm"])
                kx1, ky1 = kx0 + float(kz["width_mm"]), ky0 + float(kz["height_mm"])
            elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
                kx0, kx1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
                ky0, ky1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            else:
                continue
            if min(kx1, hx1) > max(kx0, hx0) and min(ky1, hy1) > max(ky0, hy0):
                conflicts.append(
                    f"mounting hole '{hole_label}' overlaps keepout zone "
                    f"({kx0:.1f},{ky0:.1f})-({kx1:.1f},{ky1:.1f})"
                )
        for ref in fixed_refs:
            comp = snapshot.components[ref]
            if "mountinghole" in comp.footprint.lower() or (not comp.footprint and ref.startswith("MH")):
                anchor = constraints.anchors.get(ref)
                cx = anchor.x_mm if anchor is not None else comp.x_mm
                cy = anchor.y_mm if anchor is not None else comp.y_mm
                if math.hypot(cx - fx, cy - fy) <= 0.5:
                    continue
            ax0, ay0, ax1, ay1 = boxes[ref]
            if min(ax1, hx1) > max(ax0, hx0) and min(ay1, hy1) > max(ay0, hy0):
                conflicts.append(f"anchor '{ref}' overlaps mounting hole '{hole_label}'")

    # Check copper pads of anchored components against board outline edge clearance (`dfm-001`).
    # For `edge_flush` connectors, only flag pads touching/crossing the board edge (< 0.05 mm).
    edge_cl_req = float(
        constraints.board.edge_clearance_mm
        if constraints.board.edge_clearance_mm is not None
        else 0.5
    )
    for ref in fixed_refs:
        comp = snapshot.components[ref]
        anchor = constraints.anchors.get(ref)
        if anchor is None:
            continue
        is_flush = bool(anchor.edge_flush)
        min_pad_edge = 0.05 if is_flush else edge_cl_req
        layer = _component_layer(comp, constraints)
        for pad in comp.pads:
            if not pad.net and pad.drill_mm > 0.0:
                continue
            dy0 = -pad.dy_0_mm if layer == 2 else pad.dy_0_mm
            dx, dy = rotate_vector(pad.dx_0_mm, dy0, anchor.rot_deg)
            px = anchor.x_mm + dx
            py = anchor.y_mm + dy
            swap = round(anchor.rot_deg) % 180 == 90
            pw = pad.height_mm if swap else pad.width_mm
            ph = pad.width_mm if swap else pad.height_mm
            if use_poly and outline_poly is not None:
                if not point_in_polygon(px, py, outline_poly):
                    edge_dist = -min_distance_to_polygon_edges(px, py, outline_poly)
                else:
                    edge_dist = min_distance_to_polygon_edges(px, py, outline_poly) - max(pw, ph) / 2.0
            else:
                edge_dist = min(
                    px - pw / 2.0,
                    py - ph / 2.0,
                    w_mm - (px + pw / 2.0),
                    h_mm - (py + ph / 2.0),
                )
            if edge_dist < min_pad_edge:
                inset_needed = min_pad_edge - edge_dist
                conflicts.append(
                    f"anchor '{ref}' pad {pad.number} [{pad.net or 'NC'}] edge clearance is "
                    f"{edge_dist:.2f}mm (< {min_pad_edge:.2f}mm); inset anchor from Edge.Cuts "
                    f"by >= {inset_needed:.2f}mm"
                )
                break

    if len(snapshot.components) >= 4:
        board_area = _polygon_area(outline_poly) if (use_poly and outline_poly is not None) else (w_mm * h_mm)
        top_area = 0.0
        bottom_area = 0.0
        for ref, comp in snapshot.components.items():
            dx0, dy0, dx1, dy1 = _component_box_offsets(comp, comp.rotation, manifest)
            c_area = max(0.0, dx1 - dx0) * max(0.0, dy1 - dy0)
            if _component_layer(comp, constraints) == 2 and not _is_through_hole(comp):
                bottom_area += c_area
            else:
                top_area += c_area
        if board_area > 0.0 and (top_area > board_area * 0.95 or bottom_area > board_area * 0.95):
            conflicts.append(
                f"board area saturated (top={top_area:.0f}mm2, bottom={bottom_area:.0f}mm2, board={board_area:.0f}mm2)"
            )

    return conflicts


