"""Parametric 3D enclosure generator (`.scad` + watertight binary `.stl` shells).

Generates manufacturer-ready `enclosure_bottom.stl` and `enclosure_top.stl` plus
editable OpenSCAD source `enclosure.scad` under `fab/enclosure/`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
from prompt2gerber.schemas import BoardConstraints
from prompt2gerber.schemas.constraints import TopCutoutSpec


@dataclass(frozen=True)
class ConnectorCutout:
    """Rectangular cutout on one of the four enclosure walls."""

    ref: str
    edge: str  # left | right | top | bottom
    center_along_mm: float  # X for top/bottom, Y for left/right (in board frame)
    width_mm: float
    height_mm: float


@dataclass(frozen=True)
class EnclosureBuildResult:
    """Paths and summary metadata for generated enclosure artifacts."""

    enclosure_dir: Path
    scad_file: Path
    bottom_stl: Path
    top_stl: Path
    cutouts: list[ConnectorCutout]
    board_width_mm: float
    board_height_mm: float
    inner_height_mm: float
    top_cutouts: list[TopCutoutSpec] = field(default_factory=list)


def _box_triangles(
    x0: float,
    y0: float,
    z0: float,
    x1: float,
    y1: float,
    z1: float,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Return 12 outward-wound triangles for an axis-aligned box `[x0,x1]x[y0,y1]x[z0,z1]`."""
    if x1 <= x0 or y1 <= y0 or z1 <= z0:
        return []
    v000 = (x0, y0, z0)
    v100 = (x1, y0, z0)
    v110 = (x1, y1, z0)
    v010 = (x0, y1, z0)
    v001 = (x0, y0, z1)
    v101 = (x1, y0, z1)
    v111 = (x1, y1, z1)
    v011 = (x0, y1, z1)
    return [
        # Bottom (-Z)
        (v000, v110, v100),
        (v000, v010, v110),
        # Top (+Z)
        (v001, v101, v111),
        (v001, v111, v011),
        # Front (-Y)
        (v000, v100, v101),
        (v000, v101, v001),
        # Back (+Y)
        (v010, v111, v110),
        (v010, v011, v111),
        # Left (-X)
        (v000, v001, v011),
        (v000, v011, v010),
        # Right (+X)
        (v100, v110, v111),
        (v100, v111, v101),
    ]


def _write_binary_stl(
    path: Path,
    triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
    header_label: str,
) -> None:
    """Write a binary STL file from `(v1, v2, v3)` triangles."""
    hdr = header_label.encode("ascii", errors="replace")[:80].ljust(80, b"\x00")
    buf = bytearray(hdr)
    buf.extend(struct.pack("<I", len(triangles)))
    for v1, v2, v3 in triangles:
        ux, uy, uz = v2[0] - v1[0], v2[1] - v1[1], v2[2] - v1[2]
        vx, vy, vz = v3[0] - v1[0], v3[1] - v1[1], v3[2] - v1[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        nlen = (nx * nx + ny * ny + nz * nz) ** 0.5
        if nlen > 1e-12:
            nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
        else:
            nx, ny, nz = 0.0, 0.0, 0.0
        buf.extend(
            struct.pack(
                "<12fH",
                nx, ny, nz,
                v1[0], v1[1], v1[2],
                v2[0], v2[1], v2[2],
                v3[0], v3[1], v3[2],
                0,
            )
        )
    path.write_bytes(bytes(buf))


def _infer_cutouts(
    constraints: BoardConstraints,
    snapshot: BoardGeometrySnapshot | None = None,
) -> list[ConnectorCutout]:
    """Derive connector cutout windows from `edge_flush` anchors (and optional PCB snapshot)."""
    cutouts: list[ConnectorCutout] = []
    for ref, anchor in sorted(constraints.anchors.items()):
        if not anchor.edge_flush:
            continue
        edge = str(anchor.edge_flush).lower()
        if edge not in {"left", "right", "top", "bottom"}:
            continue
        comp = snapshot.components.get(ref) if snapshot else None
        fp_upper = (comp.footprint if comp else "").upper()
        # Skip PCB trace antenna modules (RF keepouts don't want open wall slots unless connector)
        if any(tok in fp_upper for tok in ("ESP32", "WROOM", "RFM", "ANTENNA")):
            continue

        center = anchor.y_mm if edge in {"left", "right"} else anchor.x_mm
        if "J1962" in fp_upper or "OBD" in fp_upper:
            cw, ch = 44.0, 17.5
        elif "RJ45" in fp_upper or "MAGJACK" in fp_upper:
            cw, ch = 17.0, 14.5
        elif "HDMI" in fp_upper:
            cw, ch = 16.0, 7.0
        elif "USB" in fp_upper or "TYPE-C" in fp_upper:
            cw, ch = 10.5, 4.2
        elif "JACK" in fp_upper or "AUDIO" in fp_upper:
            cw, ch = 8.0, 6.0
        elif comp is not None and comp.courtyard_w_mm > 0 and comp.courtyard_h_mm > 0:
            cw = max(6.0, (comp.courtyard_h_mm if edge in {"left", "right"} else comp.courtyard_w_mm) + 1.0)
            ch = 6.0
        else:
            cw, ch = 12.0, 6.0
        cutouts.append(
            ConnectorCutout(
                ref=ref,
                edge=edge,
                center_along_mm=round(center, 2),
                width_mm=round(cw, 2),
                height_mm=round(ch, 2),
            )
        )
    return cutouts


def _wall_segments_with_cutouts(
    start: float,
    end: float,
    z_bot: float,
    z_top: float,
    cutout_spans: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """Return `(a0, a1, zb, zt)` solid wall rectangles after subtracting cutout spans."""
    if not cutout_spans:
        return [(start, end, z_bot, z_top)]
    # Sort spans along the wall axis and split into solid segments + lintel/sill strips
    ordered = sorted(cutout_spans, key=lambda s: s[0])
    rects: list[tuple[float, float, float, float]] = []
    cursor = start
    for c0, c1, cz0, cz1 in ordered:
        ca = max(start, c0)
        cb = min(end, c1)
        if cb <= ca:
            continue
        if ca > cursor:
            rects.append((cursor, ca, z_bot, z_top))
        if cz0 > z_bot:
            rects.append((ca, cb, z_bot, min(z_top, cz0)))
        if cz1 < z_top:
            rects.append((ca, cb, max(z_bot, cz1), z_top))
        cursor = max(cursor, cb)
    if cursor < end:
        rects.append((cursor, end, z_bot, z_top))
    return [r for r in rects if r[1] > r[0] + 1e-4 and r[3] > r[2] + 1e-4]


def _plate_rects_with_cutouts(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    holes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """Decompose a rectangular lid `[x0,x1]x[y0,y1]` around rectangular through-openings."""
    if not holes:
        return [(x0, y0, x1, y1)]
    xs = sorted({x0, x1} | {max(x0, min(x1, hx)) for h in holes for hx in (h[0], h[2])})
    ys = sorted({y0, y1} | {max(y0, min(y1, hy)) for h in holes for hy in (h[1], h[3])})
    rects: list[tuple[float, float, float, float]] = []
    for i in range(len(xs) - 1):
        xa, xb = xs[i], xs[i + 1]
        if xb - xa <= 1e-4:
            continue
        mx = 0.5 * (xa + xb)
        for j in range(len(ys) - 1):
            ya, yb = ys[j], ys[j + 1]
            if yb - ya <= 1e-4:
                continue
            my = 0.5 * (ya + yb)
            if any(h[0] < mx < h[2] and h[1] < my < h[3] for h in holes):
                continue
            rects.append((xa, ya, xb, yb))
    return rects


def _build_shell_triangles(
    w_mm: float,
    h_mm: float,
    wall_mm: float,
    clearance_mm: float,
    z_plate0: float,
    z_plate1: float,
    z_wall0: float,
    z_wall1: float,
    cutouts: list[ConnectorCutout],
    mounting_holes: list[dict[str, Any]],
    standoff_z0: float,
    standoff_z1: float,
    top_cutouts: list[TopCutoutSpec] | None = None,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Build watertight box-composed shell triangles in KiCad board coordinates (Z-up)."""
    # Note: KiCad board Y goes down [0..h_mm], while 3D GLB/VRML uses Y_3d = -Y_kicad or Y in [0..h_mm].
    # We keep STL coordinates in board frame: X in [0..w_mm], Y in [-h_mm..0] so it aligns directly
    # with `kicad-cli pcb export glb` (where KiCad Y-down becomes -Y in glTF/Three.js Z-up)!
    ix0 = -clearance_mm
    iy0 = -h_mm - clearance_mm
    ix1 = w_mm + clearance_mm
    iy1 = clearance_mm

    ox0, oy0 = ix0 - wall_mm, iy0 - wall_mm
    ox1, oy1 = ix1 + wall_mm, iy1 + wall_mm

    tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    # Main floor/lid plate (optionally perforated with rectangular top-lid display openings)
    lid_holes = [
        (tc.x_mm, -(tc.y_mm + tc.height_mm), tc.x_mm + tc.width_mm, -tc.y_mm)
        for tc in (top_cutouts or [])
    ]
    for rx0, ry0, rx1, ry1 in _plate_rects_with_cutouts(ox0, oy0, ox1, oy1, lid_holes):
        tris.extend(_box_triangles(rx0, ry0, z_plate0, rx1, ry1, z_plate1))

    # Map cutouts into STL coordinates (board Z=0 is bottom of PCB, Z=+1.6 is top of PCB)
    def _spans_for(edge_name: str) -> list[tuple[float, float, float, float]]:
        spans: list[tuple[float, float, float, float]] = []
        for c in cutouts:
            if c.edge != edge_name:
                continue
            # Connector sits on top of PCB (Z = 1.6 .. 1.6 + height_mm)
            cz0 = 1.4
            cz1 = 1.6 + c.height_mm
            if edge_name in {"top", "bottom"}:
                spans.append((c.center_along_mm - c.width_mm / 2.0, c.center_along_mm + c.width_mm / 2.0, cz0, cz1))
            else:
                # Board Y -> STL Y = -board_Y
                yc = -c.center_along_mm
                spans.append((yc - c.width_mm / 2.0, yc + c.width_mm / 2.0, cz0, cz1))
        return spans

    # Top edge (board Y=0 -> STL Y=0, outer wall [iy1..oy1])
    for a0, a1, zb, zt in _wall_segments_with_cutouts(ox0, ox1, z_wall0, z_wall1, _spans_for("top")):
        tris.extend(_box_triangles(a0, iy1, zb, a1, oy1, zt))
    # Bottom edge (board Y=h_mm -> STL Y=-h_mm, outer wall [oy0..iy0])
    for a0, a1, zb, zt in _wall_segments_with_cutouts(ox0, ox1, z_wall0, z_wall1, _spans_for("bottom")):
        tris.extend(_box_triangles(a0, oy0, zb, a1, iy0, zt))
    # Left edge (board X=0, outer wall [ox0..ix0])
    for a0, a1, zb, zt in _wall_segments_with_cutouts(iy0, iy1, z_wall0, z_wall1, _spans_for("left")):
        tris.extend(_box_triangles(ox0, a0, zb, ix0, a1, zt))
    # Right edge (board X=w_mm, outer wall [ix1..ox1])
    for a0, a1, zb, zt in _wall_segments_with_cutouts(iy0, iy1, z_wall0, z_wall1, _spans_for("right")):
        tris.extend(_box_triangles(ix1, a0, zb, ox1, a1, zt))

    # Corner mounting standoffs (4-part hollow square boss around each mounting hole)
    if standoff_z1 > standoff_z0:
        for mh in mounting_holes:
            mx = mh.get("x_mm")
            my = mh.get("y_mm")
            if mx is None or my is None:
                continue
            cx = float(mx)
            cy = -float(my)
            drill = float(mh.get("drill_mm") or mh.get("diameter_mm") or 3.0)
            inner_r = max(0.9, drill * 0.42)
            outer_r = inner_r + 1.4
            # Build 4 rectangular cheeks forming a square standoff with center screw bore
            tris.extend(_box_triangles(cx - outer_r, cy - outer_r, standoff_z0, cx + outer_r, cy - inner_r, standoff_z1))
            tris.extend(_box_triangles(cx - outer_r, cy + inner_r, standoff_z0, cx + outer_r, cy + outer_r, standoff_z1))
            tris.extend(_box_triangles(cx - outer_r, cy - inner_r, standoff_z0, cx - inner_r, cy + inner_r, standoff_z1))
            tris.extend(_box_triangles(cx + inner_r, cy - inner_r, standoff_z0, cx + outer_r, cy + inner_r, standoff_z1))

    return tris


def _render_scad_source(
    w_mm: float,
    h_mm: float,
    wall_mm: float,
    clearance_mm: float,
    bot_cav_mm: float,
    top_cav_mm: float,
    cutouts: list[ConnectorCutout],
    mounting_holes: list[dict[str, Any]],
    top_cutouts: list[TopCutoutSpec] | None = None,
) -> str:
    """Emit a clean, human-editable OpenSCAD source file matching the generated STL shells."""
    holes_scad = ", ".join(
        f"[{float(m['x_mm']):.2f}, {-float(m['y_mm']):.2f}, {float(m.get('drill_mm') or m.get('diameter_mm') or 3.0):.2f}]"
        for m in mounting_holes
        if m.get("x_mm") is not None and m.get("y_mm") is not None
    )
    cutout_lines: list[str] = []
    for c in cutouts:
        cz0 = 1.4
        cz1 = 1.6 + c.height_mm
        ch = cz1 - cz0
        if c.edge == "top":
            cutout_lines.append(
                f"  translate([{c.center_along_mm - c.width_mm / 2.0:.2f}, {clearance_mm - 0.1:.2f}, {cz0:.2f}]) "
                f"cube([{c.width_mm:.2f}, {wall_mm + 0.2:.2f}, {ch:.2f}]); // {c.ref} (top)"
            )
        elif c.edge == "bottom":
            cutout_lines.append(
                f"  translate([{c.center_along_mm - c.width_mm / 2.0:.2f}, {-h_mm - clearance_mm - wall_mm - 0.1:.2f}, {cz0:.2f}]) "
                f"cube([{c.width_mm:.2f}, {wall_mm + 0.2:.2f}, {ch:.2f}]); // {c.ref} (bottom)"
            )
        elif c.edge == "left":
            yc = -c.center_along_mm
            cutout_lines.append(
                f"  translate([{-clearance_mm - wall_mm - 0.1:.2f}, {yc - c.width_mm / 2.0:.2f}, {cz0:.2f}]) "
                f"cube([{wall_mm + 0.2:.2f}, {c.width_mm:.2f}, {ch:.2f}]); // {c.ref} (left)"
            )
        elif c.edge == "right":
            yc = -c.center_along_mm
            cutout_lines.append(
                f"  translate([{w_mm + clearance_mm - 0.1:.2f}, {yc - c.width_mm / 2.0:.2f}, {cz0:.2f}]) "
                f"cube([{wall_mm + 0.2:.2f}, {c.width_mm:.2f}, {ch:.2f}]); // {c.ref} (right)"
            )
    cutouts_scad = "\n".join(cutout_lines)
    top_cutouts_body = "\n".join(
        f"  translate([{tc.x_mm:.2f}, {-(tc.y_mm + tc.height_mm):.2f}, 1.6 + top_cav - 0.1]) "
        f"cube([{tc.width_mm:.2f}, {tc.height_mm:.2f}, wall + 0.2]); // {tc.name}"
        for tc in (top_cutouts or [])
    )
    bot_shell_expr = (
        "difference() { union() { shell_box(-bot_cav - wall, 1.6); standoffs(-bot_cav, 0.0); } connector_cutouts(); }"
        if cutouts
        else "union() { shell_box(-bot_cav - wall, 1.6); standoffs(-bot_cav, 0.0); }"
    )
    if cutouts and top_cutouts:
        top_lid_expr = "difference() { union() { shell_box(1.6, 1.6 + top_cav + wall); standoffs(1.6, 1.6 + top_cav); } connector_cutouts(); top_cutouts(); }"
    elif cutouts:
        top_lid_expr = "difference() { union() { shell_box(1.6, 1.6 + top_cav + wall); standoffs(1.6, 1.6 + top_cav); } connector_cutouts(); }"
    elif top_cutouts:
        top_lid_expr = "difference() { union() { shell_box(1.6, 1.6 + top_cav + wall); standoffs(1.6, 1.6 + top_cav); } top_cutouts(); }"
    else:
        top_lid_expr = "union() { shell_box(1.6, 1.6 + top_cav + wall); standoffs(1.6, 1.6 + top_cav); }"
    return (
        f"// Parametric 3D Enclosure generated by prompt2gerber\n"
        f"$fn = 36;\n"
        f"board_w = {w_mm:.2f};\n"
        f"board_h = {h_mm:.2f};\n"
        f"pcb_t = 1.60;\n"
        f"wall = {wall_mm:.2f};\n"
        f"clearance = {clearance_mm:.2f};\n"
        f"bot_cav = {bot_cav_mm:.2f};\n"
        f"top_cav = {top_cav_mm:.2f};\n"
        f"holes = [{holes_scad}];\n\n"
        f"module shell_box(z0, z1) {{\n"
        f"  difference() {{\n"
        f"    translate([-clearance - wall, -board_h - clearance - wall, z0])\n"
        f"      cube([board_w + 2*(clearance + wall), board_h + 2*(clearance + wall), z1 - z0]);\n"
        f"    translate([-clearance, -board_h - clearance, z0 + wall])\n"
        f"      cube([board_w + 2*clearance, board_h + 2*clearance, z1 - z0]);\n"
        f"  }}\n"
        f"}}\n\n"
        f"module standoffs(z0, z1) {{\n"
        f"  for (h = holes) translate([h[0], h[1], z0])\n"
        f"    difference() {{ cylinder(d = h[2] + 2.8, h = z1 - z0); translate([0,0,-0.1]) cylinder(d = h[2]*0.84, h = z1 - z0 + 0.2); }}\n"
        f"}}\n\n"
        f"module connector_cutouts() {{\n"
        f"{cutouts_scad or '  // No edge_flush connector cutouts'}\n"
        f"}}\n\n"
        f"module top_cutouts() {{\n"
        f"{top_cutouts_body or '  // No top-lid display cutouts'}\n"
        f"}}\n\n"
        f"// Bottom shell\n"
        f"{bot_shell_expr}\n"
        f"// Top lid (translate Z for preview)\n"
        f"translate([0, 0, 20]) {top_lid_expr}\n"
    )


def build_enclosure(
    workspace_dir: Path,
    constraints: BoardConstraints,
    snapshot: BoardGeometrySnapshot | None = None,
    *,
    wall_mm: float = 2.0,
    clearance_mm: float = 0.4,
    bottom_cavity_mm: float = 3.0,
    top_cavity_mm: float = 12.0,
) -> EnclosureBuildResult:
    """Generate `fab/enclosure/enclosure.scad`, `enclosure_bottom.stl`, and `enclosure_top.stl`."""
    ws = Path(workspace_dir).resolve()
    enc_dir = ws / "fab" / "enclosure"
    enc_dir.mkdir(parents=True, exist_ok=True)

    w_mm = float(constraints.board.width_mm)
    h_mm = float(constraints.board.height_mm)
    cutouts = _infer_cutouts(constraints, snapshot)
    max_cutout_h = max((c.height_mm for c in cutouts), default=6.0)
    eff_top_cav = max(top_cavity_mm, max_cutout_h + 2.0)

    pcb_t = 1.6
    # Bottom shell: floor [-bot_cav - wall .. -bot_cav], walls [-bot_cav .. pcb_t]
    bot_tris = _build_shell_triangles(
        w_mm=w_mm,
        h_mm=h_mm,
        wall_mm=wall_mm,
        clearance_mm=clearance_mm,
        z_plate0=-bottom_cavity_mm - wall_mm,
        z_plate1=-bottom_cavity_mm,
        z_wall0=-bottom_cavity_mm,
        z_wall1=pcb_t,
        cutouts=cutouts,
        mounting_holes=constraints.board.mounting_holes,
        standoff_z0=-bottom_cavity_mm,
        standoff_z1=0.0,
    )
    # Top shell: walls [pcb_t .. pcb_t + eff_top_cav], lid [pcb_t + eff_top_cav .. pcb_t + eff_top_cav + wall]
    top_cutouts = list(constraints.top_cutouts)
    top_tris = _build_shell_triangles(
        w_mm=w_mm,
        h_mm=h_mm,
        wall_mm=wall_mm,
        clearance_mm=clearance_mm,
        z_plate0=pcb_t + eff_top_cav,
        z_plate1=pcb_t + eff_top_cav + wall_mm,
        z_wall0=pcb_t,
        z_wall1=pcb_t + eff_top_cav,
        cutouts=cutouts,
        mounting_holes=constraints.board.mounting_holes,
        standoff_z0=pcb_t,
        standoff_z1=pcb_t + eff_top_cav,
        top_cutouts=top_cutouts,
    )

    bottom_stl = enc_dir / "enclosure_bottom.stl"
    top_stl = enc_dir / "enclosure_top.stl"
    scad_file = enc_dir / "enclosure.scad"

    _write_binary_stl(bottom_stl, bot_tris, "prompt2gerber enclosure_bottom.stl")
    _write_binary_stl(top_stl, top_tris, "prompt2gerber enclosure_top.stl")
    scad_file.write_text(
        _render_scad_source(
            w_mm=w_mm,
            h_mm=h_mm,
            wall_mm=wall_mm,
            clearance_mm=clearance_mm,
            bot_cav_mm=bottom_cavity_mm,
            top_cav_mm=eff_top_cav,
            cutouts=cutouts,
            mounting_holes=constraints.board.mounting_holes,
            top_cutouts=top_cutouts,
        ),
        encoding="utf-8",
    )

    return EnclosureBuildResult(
        enclosure_dir=enc_dir,
        scad_file=scad_file,
        bottom_stl=bottom_stl,
        top_stl=top_stl,
        cutouts=cutouts,
        board_width_mm=w_mm,
        board_height_mm=h_mm,
        inner_height_mm=round(bottom_cavity_mm + pcb_t + eff_top_cav, 2),
        top_cutouts=top_cutouts,
    )
