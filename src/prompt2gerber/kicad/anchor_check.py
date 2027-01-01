"""Lightweight pure-Python `constraints.json` pre-flight checks for Pipeline 1 & `pcb check`.

Checks (zero `pcbnew`, zero routing, `< 100 ms`):
1. `dfm-001` — Anchor copper pads vs `Edge.Cuts` / `outline_polygon_mm` (reports exact inset).
2. `dfm-002` — Anchor-to-anchor and anchor-to-`mounting_holes` bounding-box overlaps.
3. `dfm-003` — `edge_flush` anchors positioned far from or on the wrong declared edge.
4. `stackup-002` — Board area utilization & pin density vs `board.layers`.
5. `rules-001` — Cross-reference consistency (`constraints.json` <-> `netlist.json`).
6. `bga-004` — Fine-pitch (`<= 0.5 mm`) package escape vs `net_classes` track width/clearance.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from prompt2gerber.engines.group_rules import GroupIssue
from prompt2gerber.engines.placer.geometry import min_distance_to_polygon_edges, point_in_polygon
from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries
from prompt2gerber.schemas import BoardConstraints, Netlist
from prompt2gerber.schemas.component_db import get_builtin_footprints_dir

_PAD_HEAD_RE = re.compile(r'\(pad\s+"?([^"\s)]+)"?\s+(smd|thru_hole|np_thru_hole|connect)\s+\w+')
_AT_RE = re.compile(r"\(at\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)(?:\s+([-+]?\d*\.?\d+))?\)")
_SIZE_RE = re.compile(r"\(size\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\)")
_PITCH_RE = re.compile(r"_P(0\.\d+)mm", re.IGNORECASE)
_XY_RE = re.compile(r"\(xy\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\)")


def _iter_footprint_dirs(workspace: Path) -> list[Path]:
    dirs: list[Path] = []
    local_fp = workspace / "libs" / "footprints"
    if local_fp.is_dir():
        dirs.append(local_fp)
    builtin_fp = get_builtin_footprints_dir()
    if builtin_fp is not None and builtin_fp.is_dir():
        dirs.append(builtin_fp)
    libs = find_kicad_libraries(find_kicad_cli())
    if libs.footprints_dir is not None and libs.footprints_dir.is_dir():
        dirs.append(libs.footprints_dir)
    return dirs


def _find_kicad_mod(fp_id: str, fp_dirs: list[Path]) -> Path | None:
    if ":" in fp_id:
        lib_name, fp_name = fp_id.split(":", 1)
        for base in fp_dirs:
            cand = base / f"{lib_name}.pretty" / f"{fp_name}.kicad_mod"
            if cand.is_file():
                return cand
        for base in fp_dirs:
            cand = base / f"{fp_name}.kicad_mod"
            if cand.is_file():
                return cand
    else:
        for base in fp_dirs:
            cand = base / f"{fp_id}.kicad_mod"
            if cand.is_file():
                return cand
    return None


def _extract_balanced_sexp(text: str, start: int) -> str:
    """Return balanced S-expression block starting at `start`."""
    depth = 0
    in_str = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


def _parse_kicad_mod_pads(
    mod_path: Path,
) -> list[tuple[str, str, float, float, float, float, float]]:
    """Return `(pad_num, pad_type, rel_x, rel_y, w_mm, h_mm, pad_rot_deg)` from `.kicad_mod`."""
    text = mod_path.read_text(encoding="utf-8", errors="replace")
    pads: list[tuple[str, str, float, float, float, float, float]] = []
    for m in _PAD_HEAD_RE.finditer(text):
        pad_num = m.group(1)
        pad_type = m.group(2)
        pad_block = _extract_balanced_sexp(text, m.start())
        m_at = _AT_RE.search(pad_block)
        m_sz = _SIZE_RE.search(pad_block)
        if not m_at or not m_sz:
            continue
        pad_rot = float(m_at.group(3)) if m_at.group(3) is not None else 0.0
        pads.append(
            (
                pad_num,
                pad_type,
                float(m_at.group(1)),
                float(m_at.group(2)),
                float(m_sz.group(1)),
                float(m_sz.group(2)),
                pad_rot,
            )
        )
    return pads


def _parse_kicad_mod_keepouts(mod_path: Path) -> list[list[list[float]]]:
    """Return list of keepout polygons `[[x, y], ...]` in footprint-local coordinates."""
    text = mod_path.read_text(encoding="utf-8", errors="replace")
    polys: list[list[list[float]]] = []
    pos = 0
    while True:
        k_idx = text.find("(keepout", pos)
        if k_idx < 0:
            break
        # Limit search to the current zone block to avoid crossing into unrelated zones.
        next_zone = text.find("(zone\n", k_idx)
        if next_zone < 0:
            next_zone = text.find("(zone ", k_idx)
        limit = next_zone if next_zone > k_idx else len(text)
        p_idx = text.find("(polygon", k_idx, limit)
        if p_idx >= 0:
            pts_idx = text.find("(pts", p_idx, limit)
            if pts_idx >= 0:
                depth = 0
                end_idx = pts_idx
                for i in range(pts_idx, limit):
                    ch = text[i]
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            end_idx = i + 1
                            break
                pts = [
                    [float(xm.group(1)), float(xm.group(2))]
                    for xm in _XY_RE.finditer(text[pts_idx:end_idx])
                ]
                if len(pts) >= 3:
                    polys.append(pts)
        pos = k_idx + 8
    return polys


def _transform_pad(
    rel_x: float,
    rel_y: float,
    raw_w: float,
    raw_h: float,
    ax: float,
    ay: float,
    rot_deg: float,
    mirror_y: bool = False,
    pad_rot_deg: float = 0.0,
) -> tuple[float, float, float, float]:
    if mirror_y:
        rel_y = -rel_y
    rad = math.radians(rot_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    px = ax + (rel_x * cos_a + rel_y * sin_a)
    py = ay + (-rel_x * sin_a + rel_y * cos_a)
    total_rot = (rot_deg - pad_rot_deg) if mirror_y else (rot_deg + pad_rot_deg)
    prad = math.radians(total_rot)
    pcos, psin = abs(math.cos(prad)), abs(math.sin(prad))
    pw = raw_w * pcos + raw_h * psin
    ph = raw_w * psin + raw_h * pcos
    return px, py, pw, ph


def _pads_bbox(
    pads: list[tuple[str, str, float, float, float, float, float]],
    ax: float,
    ay: float,
    rot_deg: float,
    mirror_y: bool = False,
) -> tuple[float, float, float, float] | None:
    if not pads:
        return None
    xs0, ys0, xs1, ys1 = [], [], [], []
    for _, _, rel_x, rel_y, raw_w, raw_h, pad_rot in pads:
        px, py, pw, ph = _transform_pad(
            rel_x,
            rel_y,
            raw_w,
            raw_h,
            ax,
            ay,
            rot_deg,
            mirror_y=mirror_y,
            pad_rot_deg=pad_rot,
        )
        xs0.append(px - pw / 2.0)
        ys0.append(py - ph / 2.0)
        xs1.append(px + pw / 2.0)
        ys1.append(py + ph / 2.0)
    return min(xs0), min(ys0), max(xs1), max(ys1)


def _rect_overlaps(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _hole_overlaps_rect(
    hx: float,
    hy: float,
    hr: float,
    rect: tuple[float, float, float, float],
) -> bool:
    cx = max(rect[0], min(hx, rect[2]))
    cy = max(rect[1], min(hy, rect[3]))
    return (hx - cx) ** 2 + (hy - cy) ** 2 < hr**2


def _rotated_pad_corners(
    px: float,
    py: float,
    raw_w: float,
    raw_h: float,
    total_rot_deg: float,
) -> list[tuple[float, float]]:
    """Return the 4 world-space corners of a rotated rectangular pad."""
    hw = raw_w / 2.0
    hh = raw_h / 2.0
    rad = math.radians(total_rot_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    local_corners = ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
    return [
        (px + (lx * cos_a + ly * sin_a), py + (-lx * sin_a + ly * cos_a))
        for lx, ly in local_corners
    ]


def _point_to_segment_distance(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> float:
    dx, dy = x2 - x1, y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    eps: float = 1e-9,
) -> bool:
    def _orient(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def _on_seg(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
        return (
            min(p[0], q[0]) - eps <= r[0] <= max(p[0], q[0]) + eps
            and min(p[1], q[1]) - eps <= r[1] <= max(p[1], q[1]) + eps
        )

    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (
        o3 > eps and o4 < -eps or o3 < -eps and o4 > eps
    ):
        return True
    if abs(o1) <= eps and _on_seg(a1, a2, b1):
        return True
    if abs(o2) <= eps and _on_seg(a1, a2, b2):
        return True
    if abs(o3) <= eps and _on_seg(b1, b2, a1):
        return True
    return abs(o4) <= eps and _on_seg(b1, b2, a2)


def _pad_distance_to_polygon(
    px: float,
    py: float,
    raw_w: float,
    raw_h: float,
    total_rot_deg: float,
    polygon: list[list[float]],
) -> float:
    """Return signed Euclidean clearance from a rotated pad rectangle to `polygon` edges.

    Positive values indicate the entire pad lies strictly inside `polygon` at the
    returned distance from the nearest outline segment; non-positive values indicate
    the pad touches, crosses, or overhangs outside the outline.
    """
    corners = _rotated_pad_corners(px, py, raw_w, raw_h, total_rot_deg)
    outside_dists = [
        min_distance_to_polygon_edges(cx, cy, polygon)
        for cx, cy in corners
        if not point_in_polygon(cx, cy, polygon)
    ]
    if outside_dists:
        return -max(outside_dists)
    if not point_in_polygon(px, py, polygon):
        return -min_distance_to_polygon_edges(px, py, polygon)

    n = len(polygon)
    pad_poly = [[cx, cy] for cx, cy in corners]
    for i in range(n):
        v1 = (polygon[i][0], polygon[i][1])
        v2 = (polygon[(i + 1) % n][0], polygon[(i + 1) % n][1])
        if point_in_polygon(v1[0], v1[1], pad_poly):
            penetration = min(
                _point_to_segment_distance(
                    v1[0],
                    v1[1],
                    corners[k][0],
                    corners[k][1],
                    corners[(k + 1) % 4][0],
                    corners[(k + 1) % 4][1],
                )
                for k in range(4)
            )
            return -max(penetration, 1e-6)
        for k in range(4):
            if _segments_intersect(corners[k], corners[(k + 1) % 4], v1, v2):
                return 0.0

    best = min(min_distance_to_polygon_edges(cx, cy, polygon) for cx, cy in corners)
    for vx, vy in ((pt[0], pt[1]) for pt in polygon):
        for k in range(4):
            d = _point_to_segment_distance(
                vx,
                vy,
                corners[k][0],
                corners[k][1],
                corners[(k + 1) % 4][0],
                corners[(k + 1) % 4][1],
            )
            best = min(best, d)
    return best


def _check_cross_refs(
    constraints: BoardConstraints,
    netlist: Netlist,
) -> list[GroupIssue]:
    issues: list[GroupIssue] = []
    comp_refs = set(netlist.components.keys())
    net_names = {n.name for n in netlist.nets}

    bad_anchors = sorted(ref for ref in constraints.anchors if ref not in comp_refs)
    if bad_anchors:
        issues.append(
            GroupIssue(
                severity="warning",
                rule="rules-001",
                message=f"anchor(s) missing from netlist.json components: {', '.join(bad_anchors)}",
            )
        )

    bad_planes = sorted(n for n in constraints.plane_nets if n not in net_names)
    if bad_planes:
        issues.append(
            GroupIssue(
                severity="warning",
                rule="rules-001",
                message=f"plane_nets missing from netlist.json nets: {', '.join(bad_planes)}",
            )
        )

    for dp in constraints.differential_pairs:
        missing = [n for n in (dp.p, dp.n) if n not in net_names]
        if missing:
            issues.append(
                GroupIssue(
                    severity="warning",
                    rule="rules-001",
                    message=(
                        f"differential_pair ({dp.p}, {dp.n}) references unknown net(s): "
                        f"{', '.join(missing)}"
                    ),
                )
            )

    for grp in constraints.length_matching_groups:
        missing = [n for n in grp.nets if n not in net_names]
        if missing:
            issues.append(
                GroupIssue(
                    severity="warning",
                    rule="rules-001",
                    message=(
                        f"length_matching_group '{grp.name}' references unknown net(s): "
                        f"{', '.join(missing[:5])}"
                    ),
                )
            )

    bad_hs = sorted(n for n in constraints.high_speed_nets if n not in net_names)
    if bad_hs:
        issues.append(
            GroupIssue(
                severity="warning",
                rule="rules-001",
                message=f"high_speed_nets missing from netlist.json: {', '.join(bad_hs[:6])}",
            )
        )

    for rule in constraints.separation_rules:
        if not isinstance(rule, dict):
            continue
        for key in ("aggressor", "victim"):
            ref = rule.get(key)
            if isinstance(ref, str) and ref and ref not in comp_refs:
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="rules-001",
                        message=f"separation_rules {key} '{ref}' missing from netlist.json",
                    )
                )

    return issues


def _check_fine_pitch_net_classes(
    constraints: BoardConstraints,
    netlist: Netlist,
) -> list[GroupIssue]:
    fine_parts: list[str] = []
    for ref, comp in sorted(netlist.components.items()):
        fp = comp.footprint or ""
        m = _PITCH_RE.search(fp)
        is_bga = "BGA" in fp.upper()
        if (m and float(m.group(1)) <= 0.5) or is_bga:
            fine_parts.append(f"{ref} ({fp.split(':')[-1]})")
    if not fine_parts:
        return []

    default_cls: dict[str, Any] | None = None
    power_cls: dict[str, Any] | None = None
    for cls_name, cfg in constraints.net_classes.items():
        if not isinstance(cfg, dict):
            continue
        low = cls_name.lower()
        if low == "default":
            default_cls = cfg
        elif low == "power":
            power_cls = cfg

    sample = ", ".join(fine_parts[:3])
    out: list[GroupIssue] = []
    if default_cls is not None:
        tw = default_cls.get("track_width_mm")
        cl = default_cls.get("clearance_mm")
        problems: list[str] = []
        if isinstance(tw, (int, float)) and tw > 0.15:
            problems.append(f"track_width_mm={tw:g} > 0.15")
        if isinstance(cl, (int, float)) and cl > 0.15:
            problems.append(f"clearance_mm={cl:g} > 0.15")
        if problems:
            out.append(
                GroupIssue(
                    severity="warning",
                    rule="bga-004",
                    message=(
                        f"fine-pitch/BGA part(s) detected ({sample}) while Default net class has "
                        f"{', '.join(problems)}; consider lowering to 0.127-0.15mm to avoid blocked escape"
                    ),
                )
            )
    if power_cls is not None:
        ptw = power_cls.get("track_width_mm")
        if isinstance(ptw, (int, float)) and ptw > 0.25:
            out.append(
                GroupIssue(
                    severity="warning",
                    rule="bga-004",
                    message=(
                        f"fine_pitch_power_too_wide: fine-pitch/BGA part(s) detected ({sample}) "
                        f"while POWER track_width_mm={ptw:g} > 0.25; consider <= 0.25mm for pad escape"
                    ),
                )
            )
    return out


def check_constraints_preflight(workspace: Path, netlist: Netlist) -> list[GroupIssue]:
    """Run all lightweight pure-Python pre-flight checks on `constraints.json`."""
    ws = Path(workspace)
    constraints_path = ws / "constraints.json"
    if not constraints_path.is_file():
        return []
    try:
        constraints = BoardConstraints.model_validate_json(
            constraints_path.read_text(encoding="utf-8")
        )
    except Exception as exc:  # noqa: BLE001
        summary = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return [
            GroupIssue(
                severity="error",
                rule="rules-001",
                message=f"constraints.json failed validation: {summary}",
            )
        ]

    issues: list[GroupIssue] = []

    if netlist.blocks:
        from prompt2gerber.engines.blocks import expand_netlist_blocks

        expanded = expand_netlist_blocks(netlist, constraints=constraints, workspace_dir=ws)
        for err in expanded.errors:
            issues.append(GroupIssue(severity="error", rule="stackup-003", message=err))
        for warn in expanded.warnings:
            issues.append(GroupIssue(severity="warning", rule="stackup-003", message=warn))
        if not expanded.errors:
            netlist = expanded.netlist

    # Check #5: cross-reference consistency
    issues.extend(_check_cross_refs(constraints, netlist))

    # Check #6: fine-pitch escape vs Default net_classes
    issues.extend(_check_fine_pitch_net_classes(constraints, netlist))

    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    edge_clearance = constraints.board.edge_clearance_mm or 0.5
    # `dfm-001`: enforce declared `edge_clearance_mm` (floored at 0.05 mm) for normal anchors;
    # relax to `min(0.05, edge_clearance)` for `edge_flush` connectors whose pads sit near the edge.
    default_min_pad_edge = max(0.05, edge_clearance)
    flush_min_pad_edge = min(0.05, edge_clearance)
    outline_poly = constraints.board.outline_polygon_mm
    use_poly = bool(outline_poly and len(outline_poly) >= 3)

    fp_dirs = _iter_footprint_dirs(ws)
    pad_cache: dict[str, list[tuple[str, str, float, float, float, float, float]]] = {}
    keepout_cache: dict[str, list[list[list[float]]]] = {}

    def _get_pads(fp_id: str) -> list[tuple[str, str, float, float, float, float, float]]:
        if fp_id not in pad_cache:
            mp = _find_kicad_mod(fp_id, fp_dirs)
            pad_cache[fp_id] = _parse_kicad_mod_pads(mp) if mp is not None else []
            keepout_cache[fp_id] = _parse_kicad_mod_keepouts(mp) if mp is not None else []
        return pad_cache[fp_id]

    # Check #7: deterministic footprint resolution & net connection pin check (`rules-001`)
    has_kicad_libs = len(fp_dirs) > 0 and any((d / "Resistor_SMD.pretty").is_dir() for d in fp_dirs)
    comp_pad_nums: dict[str, set[str]] = {}
    missing_fps: list[str] = []
    for ref, nl_comp in sorted(netlist.components.items()):
        fp_id = nl_comp.footprint or ""
        if not fp_id:
            missing_fps.append(f"{ref} (<empty>)")
            continue
        pads = _get_pads(fp_id)
        if not pads:
            if has_kicad_libs:
                missing_fps.append(f"{ref} ({fp_id})")
        else:
            comp_pad_nums[ref] = {p[0] for p in pads}
    if missing_fps:
        sample = ", ".join(missing_fps[:5])
        issues.append(
            GroupIssue(
                severity="warning",
                rule="rules-001",
                message=f"footprint(s) not found or unreadable ({len(missing_fps)}): {sample}",
            )
        )
    bad_pins: list[str] = []
    for net in netlist.nets:
        for conn in net.connections:
            if conn.ref not in netlist.components:
                bad_pins.append(f"{net.name}:{conn.ref}.{conn.pin} (unknown ref)")
            elif conn.ref in comp_pad_nums and str(conn.pin) not in comp_pad_nums[conn.ref]:
                bad_pins.append(f"{net.name}:{conn.ref}.{conn.pin}")
    if bad_pins:
        sample = ", ".join(bad_pins[:6])
        issues.append(
            GroupIssue(
                severity="warning",
                rule="rules-001",
                message=f"net connection(s) referencing missing footprint pad ({len(bad_pins)}): {sample}",
            )
        )

    # Collect anchor boxes and internal footprint keepout polygons
    anchor_boxes: dict[str, tuple[tuple[float, float, float, float], str, bool]] = {}
    anchor_keepouts: list[tuple[str, list[list[float]]]] = []

    for ref, anchor in sorted(constraints.anchors.items()):
        comp = netlist.components.get(ref)
        if comp is None or not comp.footprint:
            continue
        pads = _get_pads(comp.footprint)
        if not pads:
            continue

        # Check #1: anchor copper pads vs Edge.Cuts (`dfm-001`)
        is_bottom = anchor.side == "bottom"
        min_pad_edge = flush_min_pad_edge if anchor.edge_flush else default_min_pad_edge
        for pad_num, pad_type, rel_x, rel_y, raw_w, raw_h, pad_rot in pads:
            if pad_type in ("np_thru_hole", "connect"):
                continue
            is_mechanical_tab = pad_num.strip().upper() in {"MP", "MH"}
            px, py, pw, ph = _transform_pad(
                rel_x,
                rel_y,
                raw_w,
                raw_h,
                anchor.x_mm,
                anchor.y_mm,
                anchor.rot_deg,
                mirror_y=is_bottom,
                pad_rot_deg=pad_rot,
            )
            if use_poly and outline_poly is not None:
                total_rot = (anchor.rot_deg - pad_rot) if is_bottom else (anchor.rot_deg + pad_rot)
                edge_dist = _pad_distance_to_polygon(px, py, raw_w, raw_h, total_rot, outline_poly)
            else:
                edge_dist = min(
                    px - pw / 2.0,
                    py - ph / 2.0,
                    w_mm - (px + pw / 2.0),
                    h_mm - (py + ph / 2.0),
                )

            # Allow strictly internal mechanical mounting tabs (`MP`/`MH`) closer to the edge
            # as long as they remain inside the board outline (`edge_dist >= 0.0`).
            if is_mechanical_tab and edge_dist >= 0.0:
                continue
            if edge_dist < min_pad_edge:
                inset_needed = min_pad_edge - edge_dist
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="dfm-001",
                        message=(
                            f"anchor '{ref}' pad {pad_num} edge clearance is {edge_dist:.2f}mm "
                            f"(< {min_pad_edge:.2f}mm); inset anchor from Edge.Cuts by >= {inset_needed:.2f}mm"
                        ),
                    )
                )
                break

        bbox = _pads_bbox(pads, anchor.x_mm, anchor.y_mm, anchor.rot_deg, mirror_y=is_bottom)
        for local_poly in keepout_cache.get(comp.footprint, ()):
            rad = math.radians(anchor.rot_deg)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            world_poly = [
                [
                    anchor.x_mm + (rx * cos_a + (-ry if is_bottom else ry) * sin_a),
                    anchor.y_mm + (-rx * sin_a + (-ry if is_bottom else ry) * cos_a),
                ]
                for rx, ry in local_poly
            ]
            anchor_keepouts.append((ref, world_poly))
        if bbox is not None:
            has_tht = any(pt == "thru_hole" for _, pt, *_ in pads)
            anchor_boxes[ref] = (bbox, anchor.side, has_tht)

            # Check #3: `edge_flush` sanity (`dfm-003`)
            if anchor.edge_flush:
                ef = anchor.edge_flush.strip().lower()
                dists = {
                    "left": abs(bbox[0]),
                    "right": abs(w_mm - bbox[2]),
                    "top": abs(bbox[1]),
                    "bottom": abs(h_mm - bbox[3]),
                }
                if ef in dists:
                    declared_dist = dists[ef]
                    closest_edge = min(dists, key=lambda k: dists[k])
                    if closest_edge != ef or declared_dist > 10.0:
                        issues.append(
                            GroupIssue(
                                severity="warning",
                                rule="dfm-003",
                                message=(
                                    f"anchor '{ref}' declares edge_flush='{ef}' but its pads are "
                                    f"{declared_dist:.1f}mm from '{ef}' (closest edge: '{closest_edge}' "
                                    f"at {dists[closest_edge]:.1f}mm)"
                                ),
                            )
                        )

    # Check #2a: anchor <-> anchor overlaps (`dfm-002`)
    anchor_refs = sorted(anchor_boxes.keys())
    for i in range(len(anchor_refs)):
        ra = anchor_refs[i]
        ba, sa, tha = anchor_boxes[ra]
        for j in range(i + 1, len(anchor_refs)):
            rb = anchor_refs[j]
            bb, sb, thb = anchor_boxes[rb]
            if sa != sb and not (tha or thb):
                continue
            if _rect_overlaps(ba, bb):
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="dfm-002",
                        message=f"anchor '{ra}' overlaps anchor '{rb}' (check coordinates/rotations)",
                    )
                )

    # Check #2b: anchor <-> mounting_holes overlaps (`dfm-002`)
    for idx, hole in enumerate(constraints.board.mounting_holes, start=1):
        if not isinstance(hole, dict):
            continue
        hx = hole.get("x_mm")
        hy = hole.get("y_mm")
        raw_drill = hole.get("drill_mm")
        if raw_drill is None:
            raw_drill = hole.get("diameter_mm")
        drill = float(raw_drill) if isinstance(raw_drill, (int, float)) else 3.2
        raw_pad_d = hole.get("pad_diameter_mm")
        pad_d = float(raw_pad_d) if isinstance(raw_pad_d, (int, float)) else (drill + 2.0)
        if not isinstance(hx, (int, float)) or not isinstance(hy, (int, float)):
            continue
        hr = max(drill, pad_d) / 2.0
        h_name = str(hole.get("ref") or f"MH{idx}")
        for ref, (bbox, _, _) in anchor_boxes.items():
            if _hole_overlaps_rect(float(hx), float(hy), hr, bbox):
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="dfm-002",
                        message=(
                            f"anchor '{ref}' overlaps mounting hole '{h_name}' "
                            f"at ({float(hx):.1f}, {float(hy):.1f})mm"
                        ),
                    )
                )
        for k_ref, k_poly in anchor_keepouts:
            if point_in_polygon(float(hx), float(hy), k_poly):
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="if-006",
                        message=(
                            f"mounting hole '{h_name}' at ({float(hx):.1f}, {float(hy):.1f})mm "
                            f"falls inside '{k_ref}' built-in keepout zone"
                        ),
                    )
                )

    # Check #2c: other anchors inside built-in footprint keepout zones (`if-006`)
    for k_ref, k_poly in anchor_keepouts:
        for ref, (bbox, _, _) in anchor_boxes.items():
            if ref == k_ref:
                continue
            cx = (bbox[0] + bbox[2]) / 2.0
            cy = (bbox[1] + bbox[3]) / 2.0
            if point_in_polygon(cx, cy, k_poly):
                issues.append(
                    GroupIssue(
                        severity="warning",
                        rule="if-006",
                        message=f"anchor '{ref}' falls inside '{k_ref}' built-in keepout zone",
                    )
                )

    # Check #4: board area utilization & pin density vs layers (`stackup-002`)
    board_area = w_mm * h_mm
    if board_area > 0 and netlist.components:
        total_comp_area = 0.0
        total_pads = 0
        for comp in netlist.components.values():
            if not comp.footprint:
                continue
            pads = _get_pads(comp.footprint)
            total_pads += len(pads)
            bbox = _pads_bbox(pads, 0.0, 0.0, 0.0)
            if bbox is not None:
                total_comp_area += (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
        util_pct = (total_comp_area / board_area) * 100.0
        area_cm2 = board_area / 100.0
        pins_per_cm2 = total_pads / area_cm2 if area_cm2 > 0 else 0.0
        if util_pct > 70.0:
            issues.append(
                GroupIssue(
                    severity="warning",
                    rule="stackup-002",
                    message=(
                        f"high footprint pad-area density ({util_pct:.0f}% of board area); "
                        "consider enlarging board or using --double-sided"
                    ),
                )
            )
        if constraints.board.layers <= 2 and pins_per_cm2 > 25.0:
            issues.append(
                GroupIssue(
                    severity="warning",
                    rule="stackup-002",
                    message=(
                        f"high pin density ({pins_per_cm2:.1f} pins/cm²) on {constraints.board.layers} layers; "
                        "consider upgrading to 4 layers"
                    ),
                )
            )

    # Check #8: Validated component `reference_circuits` compliance (`rules-001` / `power-001`)
    from prompt2gerber.engines.group_rules import check_reference_circuit_compliance
    from prompt2gerber.schemas.component_db import load_component_db

    issues.extend(
        check_reference_circuit_compliance(netlist, component_db=load_component_db(workspace_dir=workspace))
    )

    return issues


def check_anchor_edge_clearances(workspace: Path, netlist: Netlist) -> list[GroupIssue]:
    """Backward-compatible wrapper around `check_constraints_preflight()`."""
    return check_constraints_preflight(workspace, netlist)
