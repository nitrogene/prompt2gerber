"""Isolated KiCad CLI and bundled `pcbnew` adapter (replaces EasyEDA bridge)."""

from __future__ import annotations

import csv
import json
import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
    rotate_vector,
)
from prompt2gerber.fabricators import get_fabricator_profile
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.kicad.discovery import (
    find_kicad_cli,
    find_kicad_libraries,
    find_kicad_python,
)
from prompt2gerber.schemas import BoardConstraints, Netlist
from prompt2gerber.schemas.component_db import get_builtin_footprints_dir


@dataclass(frozen=True)
class DrcReport:
    """Structured summary of `kicad-cli pcb drc --format json`."""

    ok: bool
    violations_count: int
    unconnected_count: int
    raw_report_path: Path


def _require_kicad_tools() -> tuple[Path, Path, Path]:
    """Return `(kicad_cli, kicad_python, footprints_dir)` or raise if missing."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")

    kicad_python = find_kicad_python(kicad_cli)
    if kicad_python is None:
        raise RuntimeError(f"KiCad bundled Python not found near {kicad_cli}")

    libs = find_kicad_libraries(kicad_cli)
    if libs.footprints_dir is None:
        raise RuntimeError("KiCad footprint libraries not found. Run `prompt2gerber doctor`.")

    return kicad_cli, kicad_python, libs.footprints_dir


def _run_kicad_python(kicad_python: Path, script: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Execute a self-contained `pcbnew` script via KiCad's bundled Python."""
    proc = subprocess.run(
        [str(kicad_python), "-c", script],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"KiCad pcbnew subprocess failed (code {proc.returncode}):\n{proc.stderr or proc.stdout}"
        )
    stdout = proc.stdout.strip()
    if not stdout:
        return {}
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return json.loads(stripped)
    return json.loads(stdout.splitlines()[-1])


_PCBNEW_BUILD_SCRIPT = """
import json, sys
from pathlib import Path
import os, re
import pcbnew

cfg = json.load(sys.stdin)
pcb_path = cfg["pcb_path"]
fp_dirs = [Path(d) for d in cfg["fp_dirs"]]
local_fp_dir = cfg.get("local_fp_dir") or (str(fp_dirs[0]) if len(fp_dirs) > 1 else "")
board_cfg = cfg["board"]
components = cfg["components"]
nets_cfg = cfg["nets"]
anchors = cfg["anchors"]
plane_nets = set(cfg.get("plane_nets", []))

board = pcbnew.BOARD()
design_settings = board.GetDesignSettings()
layers = int(board_cfg.get("layers", 2))
design_settings.SetCopperLayerCount(layers)

design_rules = cfg.get("design_rules") or {}
if design_rules:
    design_settings.m_TrackMinWidth = pcbnew.FromMM(float(design_rules["min_track_width_mm"]))
    design_settings.m_MinClearance = pcbnew.FromMM(float(design_rules["min_clearance_mm"]))
    design_settings.m_ViasMinSize = pcbnew.FromMM(float(design_rules["min_via_diameter_mm"]))
    design_settings.m_ViasMinDrill = pcbnew.FromMM(float(design_rules["min_via_drill_mm"]))
    design_settings.m_CopperEdgeClearance = pcbnew.FromMM(float(design_rules["min_edge_clearance_mm"]))

w_mm = float(board_cfg["width_mm"])
h_mm = float(board_cfg["height_mm"])

# Board outline (Edge.Cuts): custom polygon if provided, else rectangle
outline_poly = board_cfg.get("outline_polygon_mm") or []
if len(outline_poly) >= 3:
    n_pts = len(outline_poly)
    for i in range(n_pts):
        p0 = outline_poly[i]
        p1 = outline_poly[(i + 1) % n_pts]
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(float(p0[0])), pcbnew.FromMM(float(p0[1]))))
        seg.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(float(p1[0])), pcbnew.FromMM(float(p1[1]))))
        seg.SetWidth(pcbnew.FromMM(0.1))
        board.Add(seg)
else:
    outline = pcbnew.PCB_SHAPE(board)
    outline.SetShape(pcbnew.SHAPE_T_RECT)
    outline.SetLayer(pcbnew.Edge_Cuts)
    outline.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(0), pcbnew.FromMM(0)))
    outline.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(w_mm), pcbnew.FromMM(h_mm)))
    outline.SetWidth(pcbnew.FromMM(0.1))
    board.Add(outline)

def _load_fp(fp_id: str):
    if ":" in fp_id:
        lib_name, fp_name = fp_id.split(":", 1)
        for base in fp_dirs:
            pretty = base / f"{lib_name}.pretty"
            if pretty.is_dir():
                fp = pcbnew.FootprintLoad(str(pretty), fp_name)
                if fp is not None:
                    return fp
        for base in fp_dirs:
            if (base / f"{fp_name}.kicad_mod").is_file():
                fp = pcbnew.FootprintLoad(str(base), fp_name)
                if fp is not None:
                    return fp
    else:
        for base in fp_dirs:
            if (base / f"{fp_id}.kicad_mod").is_file():
                fp = pcbnew.FootprintLoad(str(base), fp_id)
                if fp is not None:
                    return fp
    raise FileNotFoundError(f"Footprint '{fp_id}' not found in {[str(d) for d in fp_dirs]}")

# Create nets first
net_objs = {}
for net_spec in nets_cfg:
    net_name = net_spec["name"]
    item = pcbnew.NETINFO_ITEM(board, net_name)
    board.Add(item)
    net_objs[net_name] = item

# Place components in initial grid (or at anchor coordinates)
cols = max(1, int(len(components) ** 0.5) + 1)
_std_fp = cfg.get("std_fp_dir") or (fp_dirs[0] if fp_dirs else "")
_3DMODELS_DIR = os.path.join(os.path.dirname(str(_std_fp)), "3dmodels") if _std_fp else ""


def _model_exists_on_disk(model_filename):
    if not model_filename:
        return False
    expanded = os.path.expandvars(model_filename)
    for var in ("KICAD10_3DMODEL_DIR", "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KICAD7_3DMODEL_DIR"):
        token = "${" + var + "}"
        if token in expanded and _3DMODELS_DIR:
            expanded = expanded.replace(token, _3DMODELS_DIR)
    return os.path.isfile(expanded)


def _ensure_fallback_3d_model(fp, ref, fp_id_str):
    if any(_model_exists_on_disk(m.m_Filename) for m in fp.Models()):
        return
    upper_meta = f"{ref} {fp_id_str}".upper()
    if any(skip in upper_meta for skip in ("TESTPOINT", "MOUNTINGHOLE", "FIDUCIAL", "TP_")):
        return
    if not local_fp_dir:
        return

    is_conn = ref.upper().startswith("J") or "CONNECTOR" in upper_meta or "USB" in upper_meta
    fp_pos = fp.GetPosition()
    cx_rel_mm = 0.0
    cy_rel_mm = 0.0
    # Prefer F.Fab/B.Fab or pad bounds over courtyard (which may include wide RF keepouts)
    fab_layers = {pcbnew.F_Fab, pcbnew.B_Fab}
    fab_pts = []
    for g in fp.GraphicalItems():
        if g.GetLayer() in fab_layers:
            gb = g.GetBoundingBox()
            fab_pts.append((pcbnew.ToMM(gb.GetX() - fp_pos.x), pcbnew.ToMM(gb.GetY() - fp_pos.y)))
            fab_pts.append((pcbnew.ToMM(gb.GetRight() - fp_pos.x), pcbnew.ToMM(gb.GetBottom() - fp_pos.y)))
    if fab_pts:
        xs = [p[0] for p in fab_pts]
        ys = [p[1] for p in fab_pts]
        w_mm = max(1.0, max(xs) - min(xs))
        d_mm = max(1.0, max(ys) - min(ys))
        cx_rel_mm = (max(xs) + min(xs)) / 2.0
        cy_rel_mm = (max(ys) + min(ys)) / 2.0
    else:
        try:
            cy = fp.GetCourtyard(fp.GetLayer())
            bb = cy.BBox() if cy.OutlineCount() > 0 else fp.GetFpPadsLocalBbox()
            w_mm = max(1.0, pcbnew.ToMM(bb.GetWidth()) - 0.5)
            d_mm = max(1.0, pcbnew.ToMM(bb.GetHeight()) - 0.5)
            cx_rel_mm = pcbnew.ToMM(bb.GetCenter().x - fp_pos.x)
            cy_rel_mm = pcbnew.ToMM(bb.GetCenter().y - fp_pos.y)
        except Exception:
            bb = fp.GetBoundingBox(False, False)
            w_mm = max(1.0, pcbnew.ToMM(bb.GetWidth()))
            d_mm = max(1.0, pcbnew.ToMM(bb.GetHeight()))

    def _vrml_box(bx, by, bz, bw, bd, bh, rgb):
        return (
            "Transform {\\n"
            f"  translation {bx:.4f} {by:.4f} {bz:.4f}\\n"
            "  children [\\n"
            "    Shape {\\n"
            "      appearance Appearance {\\n"
            f"        material Material {{ diffuseColor {rgb} }}\\n"
            "      }\\n"
            f"      geometry Box {{ size {bw:.4f} {bd:.4f} {bh:.4f} }}\\n"
            "    }\\n"
            "  ]\\n"
            "}"
        )

    def _vrml_cyl(bx, by, bz, r, ch, rgb, rot="1 0 0 1.5708"):
        return (
            "Transform {\\n"
            f"  translation {bx:.4f} {by:.4f} {bz:.4f}\\n"
            f"  rotation {rot}\\n"
            "  children [\\n"
            "    Shape {\\n"
            "      appearance Appearance {\\n"
            f"        material Material {{ diffuseColor {rgb} }}\\n"
            "      }\\n"
            f"      geometry Cylinder {{ radius {r:.4f} height {ch:.4f} }}\\n"
            "    }\\n"
            "  ]\\n"
            "}"
        )

    pad_count = len(list(fp.Pads()))
    u = 2.54
    sx, sy = w_mm / u, d_mm / u
    tx, ty = cx_rel_mm / u, -cy_rel_mm / u

    models_dir = os.path.join(local_fp_dir, "3dmodels")
    os.makedirs(models_dir, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", fp_id_str.split(":")[-1])
    wrl_path = os.path.join(models_dir, f"{safe_name}.wrl")
    existing_v2 = False
    if os.path.isfile(wrl_path):
        try:
            with open(wrl_path, "r", encoding="utf-8", errors="ignore") as fh:
                existing_v2 = "# p2g-vrml-v2" in fh.readline(200)
        except OSError:
            existing_v2 = False

    if not existing_v2:
        parts = ["#VRML V2.0 utf8 # p2g-vrml-v2"]
        if "J1962" in upper_meta or "OBD" in upper_meta:
            # Right-angle SAE J1962M 16-pin OBD-II connector: dark housing + mating collar + 2x8 gold pins
            h_body = 16.0 / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx, sy, h_body, "0.12 0.12 0.14"))
            # Recessed dark cavity & metallic pins along the wider axis
            wide_x = sx >= sy
            col_w = sx * 0.88 if wide_x else sx * 0.65
            col_d = sy * 0.65 if wide_x else sy * 0.88
            parts.append(_vrml_box(tx, ty, h_body * 0.55, col_w, col_d, h_body * 0.92, "0.06 0.06 0.07"))
            pin_r = 0.45 / u
            pin_h = (col_d if wide_x else col_w) * 0.85
            pin_rot = "1 0 0 0" if wide_x else "0 0 1 1.5708"
            for row in (-1, 1):
                for col in range(8):
                    off_major = ((col - 3.5) * 4.0) / u
                    off_minor = (row * 2.5) / u
                    px = tx + (off_major if wide_x else off_minor)
                    py = ty + (off_minor if wide_x else off_major)
                    parts.append(_vrml_cyl(px, py, h_body * 0.52, pin_r, pin_h, "0.85 0.70 0.25", rot=pin_rot))
        elif any(k in upper_meta for k in ("JACK", "PHONE", "AUDIO", "PJ-")):
            h_body = 5.0 / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx * 0.82, sy * 0.82, h_body, "0.14 0.14 0.16"))
            bar_r = min(sx, sy) * 0.34
            bar_l = max(sx, sy) * 0.45
            rot = "0 0 1 1.5708" if sx >= sy else "1 0 0 0"
            parts.append(_vrml_cyl(tx + (sx * 0.35 if sx >= sy else 0.0), ty + (0.0 if sx >= sy else sy * 0.35), h_body * 0.52, bar_r, bar_l, "0.72 0.74 0.78", rot=rot))
        elif "USB" in upper_meta or "TYPE-C" in upper_meta:
            h_body = 3.2 / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx, sy, h_body, "0.68 0.70 0.74"))
            parts.append(_vrml_box(tx, ty, h_body * 0.50, sx * 0.84, sy * 0.84, h_body * 0.68, "0.08 0.08 0.10"))
            parts.append(_vrml_box(tx, ty, h_body * 0.50, sx * 0.65, sy * 0.55, h_body * 0.22, "0.18 0.18 0.22"))
        elif "RJ45" in upper_meta or "MAGJACK" in upper_meta or "ETHERNET" in upper_meta:
            h_body = 13.5 / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx, sy, h_body, "0.65 0.68 0.72"))
            parts.append(_vrml_box(tx, ty, h_body * 0.48, sx * 0.78, sy * 0.78, h_body * 0.62, "0.08 0.08 0.10"))
        elif ref.upper().startswith("SW") or any(k in upper_meta for k in ("SWITCH", "TACT", "PTS", "BUTTON")):
            h_base = 1.6 / u
            parts.append(_vrml_box(tx, ty, h_base / 2.0, sx, sy, h_base, "0.22 0.22 0.25"))
            parts.append(_vrml_box(tx, ty, h_base + 0.2 / u, sx * 0.88, sy * 0.88, 0.35 / u, "0.72 0.74 0.78"))
            btn_r = min(sx, sy) * 0.28
            parts.append(_vrml_cyl(tx, ty, h_base + 0.9 / u, btn_r, 1.4 / u, "0.15 0.15 0.18"))
        elif ref.upper().startswith("L") or "IND" in upper_meta:
            h_body = min(4.5, max(1.8, max(w_mm, d_mm) * 0.55)) / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx * 0.92, sy * 0.92, h_body, "0.22 0.22 0.25"))
            parts.append(_vrml_box(tx, ty, h_body * 0.15, sx, sy * 0.65, h_body * 0.25, "0.72 0.74 0.78"))
        elif is_conn:
            h_body = 5.5 / u
            body_rgb = "0.88 0.86 0.80" if ("JST" in upper_meta or "XH" in upper_meta or "SH" in upper_meta) else "0.16 0.16 0.19"
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx, sy, h_body, body_rgb))
            parts.append(_vrml_box(tx, ty, h_body * 0.90, sx * 0.72, sy * 0.72, h_body * 0.30, "0.82 0.68 0.25"))
        else:
            h_body = (1.5 if pad_count >= 8 else 0.8) / u
            parts.append(_vrml_box(tx, ty, h_body / 2.0, sx * 0.90, sy * 0.90, h_body, "0.16 0.16 0.18"))
            if pad_count >= 8:
                dot_r = min(sx, sy) * 0.06
                parts.append(_vrml_cyl(tx - sx * 0.30, ty + sy * 0.30, h_body + 0.02 / u, dot_r, 0.05 / u, "0.78 0.78 0.82"))

        with open(wrl_path, "w", encoding="utf-8") as fh:
            fh.write("\\n".join(parts) + "\\n")

    model = pcbnew.FP_3DMODEL()
    model.m_Filename = wrl_path
    model.m_Show = True
    if hasattr(fp, "Add3DModel"):
        fp.Add3DModel(model)
    else:
        fp.AddModel(model)


idx = 0
for ref, comp in components.items():
    fp = _load_fp(comp["footprint"])
    min_via_drill_mm = float(design_rules.get("min_via_drill_mm") or 0.0)
    if min_via_drill_mm > 0.0:
        smd_pad_nums = {
            str(p.GetNumber())
            for p in fp.Pads()
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD
        }
        if smd_pad_nums:
            min_pad_sz_mm = min_via_drill_mm + 0.15
            for pad in fp.Pads():
                if (
                    pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH
                    and str(pad.GetNumber()) in smd_pad_nums
                ):
                    cur_drill = pcbnew.ToMM(pad.GetDrillSize().x)
                    if 0.0 < cur_drill < min_via_drill_mm:
                        pad.SetDrillSize(
                            pcbnew.VECTOR2I(
                                pcbnew.FromMM(min_via_drill_mm),
                                pcbnew.FromMM(min_via_drill_mm),
                            )
                        )
                        if pcbnew.ToMM(pad.GetSize().x) < min_pad_sz_mm:
                            pad.SetSize(
                                pcbnew.VECTOR2I(
                                    pcbnew.FromMM(min_pad_sz_mm),
                                    pcbnew.FromMM(min_pad_sz_mm),
                                )
                            )
    fp.SetReference(ref)
    fp.SetValue(comp.get("value") or comp.get("mpn") or ref)
    fp.Value().SetVisible(False)
    ref_text = fp.Reference()
    ref_text.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.7), pcbnew.FromMM(0.7)))
    ref_text.SetTextThickness(pcbnew.FromMM(0.12))

    side = "top"
    if ref in anchors:
        x_mm = float(anchors[ref]["x_mm"])
        y_mm = float(anchors[ref]["y_mm"])
        rot_deg = float(anchors[ref].get("rot_deg", 0.0))
        side = str(anchors[ref].get("side", "top")).lower()
        fp.SetLocked(True)
    else:
        col = idx % cols
        row = idx // cols
        x_mm = min(w_mm - 5.0, 8.0 + col * 8.0)
        y_mm = min(h_mm - 5.0, 8.0 + row * 8.0)
        rot_deg = 0.0
        idx += 1

    board.Add(fp)
    fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x_mm), pcbnew.FromMM(y_mm)))
    if side == "bottom" and fp.GetLayer() != pcbnew.B_Cu:
        fp.Flip(fp.GetPosition(), False)
    fp.SetOrientationDegrees(rot_deg)
    _ensure_fallback_3d_model(fp, ref, comp["footprint"])

# Assign nets to pads
fp_by_ref = {fp.GetReference(): fp for fp in board.GetFootprints()}
for net_spec in nets_cfg:
    net_item = net_objs[net_spec["name"]]
    for conn in net_spec["connections"]:
        fp = fp_by_ref.get(conn["ref"])
        if fp is None:
            raise ValueError(f"Net '{net_spec['name']}': component '{conn['ref']}' not found on PCB")
        pin_s = str(conn["pin"])
        matched = [pad for pad in fp.Pads() if str(pad.GetNumber()) == pin_s]
        if not matched:
            available = sorted({str(p.GetNumber()) for p in fp.Pads()})
            raise ValueError(
                f"Net '{net_spec['name']}': pad '{pin_s}' not found on {conn['ref']} "
                f"(available pads: {available})"
            )
        for pad in matched:
            pad.SetNet(net_item)

# Add NPTH mounting holes declared in constraints.board.mounting_holes
# (skip if an explicit MountingHole component footprint already exists at that coordinate)
existing_fp_coords = [
    (pcbnew.ToMM(fp.GetPosition().x), pcbnew.ToMM(fp.GetPosition().y))
    for fp in board.GetFootprints()
]
for mh_idx, mh in enumerate(board_cfg.get("mounting_holes") or []):
    if not isinstance(mh, dict):
        continue
    mh_x = mh.get("x_mm")
    mh_y = mh.get("y_mm")
    if mh_x is None or mh_y is None:
        continue
    mh_x_f = float(mh_x)
    mh_y_f = float(mh_y)
    if any(abs(ex - mh_x_f) <= 0.5 and abs(ey - mh_y_f) <= 0.5 for ex, ey in existing_fp_coords):
        continue
    drill_mm = float(
        mh.get("drill_mm")
        or mh.get("diameter_mm")
        or (float(mh["radius_mm"]) * 2.0 if mh.get("radius_mm") is not None else 3.2)
    )
    mh_fp = pcbnew.FOOTPRINT(board)
    mh_fp.SetReference(f"MH{mh_idx + 1}")
    mh_fp.SetValue(f"MountingHole_{drill_mm:g}mm")
    mh_fp.Reference().SetVisible(False)
    mh_fp.Value().SetVisible(False)
    mh_fp.SetLocked(True)
    if hasattr(mh_fp, "SetExcludedFromBOM"):
        mh_fp.SetExcludedFromBOM(True)
    if hasattr(mh_fp, "SetExcludedFromPosFiles"):
        mh_fp.SetExcludedFromPosFiles(True)
    mh_pad = pcbnew.PAD(mh_fp)
    mh_pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
    mh_pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
    mh_pad.SetLayerSet(pcbnew.LSET.AllCuMask())
    drill_iu = pcbnew.FromMM(drill_mm)
    mh_pad.SetDrillSize(pcbnew.VECTOR2I(drill_iu, drill_iu))
    mh_pad.SetSize(pcbnew.VECTOR2I(drill_iu, drill_iu))
    mh_fp.Add(mh_pad)
    board.Add(mh_fp)
    mh_fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(mh_x_f), pcbnew.FromMM(mh_y_f)))

# Copper plane zones are added after Specctra SES import so FastRoute
# does not crash on pre-existing inner-layer zones (SearchTreeObject.shapeLayer).
pcbnew.SaveBoard(pcb_path, board)
print(json.dumps({"saved": pcb_path, "footprints": len(fp_by_ref)}))
"""


_PCBNEW_EXTRACT_SCRIPT = """
import json, math, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])
bbox = board.GetBoardEdgesBoundingBox()
width_mm = pcbnew.ToMM(bbox.GetWidth())
height_mm = pcbnew.ToMM(bbox.GetHeight())
origin_x_mm = pcbnew.ToMM(bbox.GetX())
origin_y_mm = pcbnew.ToMM(bbox.GetY())

comps = {}
nets = {}
total_pads = 0

for fp in board.GetFootprints():
    ref = fp.GetReference()
    cx = pcbnew.ToMM(fp.GetPosition().x)
    cy = pcbnew.ToMM(fp.GetPosition().y)
    rot = fp.GetOrientationDegrees()
    rad = math.radians(rot)
    cos_a, sin_a = math.cos(rad), math.sin(rad)

    pads_out = []
    for pad in fp.Pads():
        total_pads += 1
        px = pcbnew.ToMM(pad.GetPosition().x)
        py = pcbnew.ToMM(pad.GetPosition().y)
        dx, dy = px - cx, py - cy
        dx0 = dx * cos_a - dy * sin_a
        dy0 = dx * sin_a + dy * cos_a
        net_name = pad.GetNetname()
        p_num = str(pad.GetNumber())
        if net_name:
            nets.setdefault(net_name, []).append([ref, p_num])
        pads_out.append({
            "number": p_num,
            "net": net_name,
            "x_mm": px,
            "y_mm": py,
            "dx_0_mm": dx0,
            "dy_0_mm": dy0,
            "width_mm": pcbnew.ToMM(pad.GetSize().x),
            "height_mm": pcbnew.ToMM(pad.GetSize().y),
            "drill_mm": pcbnew.ToMM(pad.GetDrillSize().x),
        })

    cw_mm = 0.0
    ch_mm = 0.0
    c_bounds = None
    try:
        cy_poly = fp.GetCourtyard(fp.GetLayer())
        cy_bb = cy_poly.BBox() if cy_poly.OutlineCount() > 0 else None
        if cy_bb is not None and cy_bb.GetWidth() > 0 and cy_bb.GetHeight() > 0:
            # Unrotate courtyard corners back to rot=0 footprint frame so asymmetric
            # pin-1-origin footprints (e.g. MKDS, JST_XH, SW868) keep exact bounds.
            bx_min = pcbnew.ToMM(cy_bb.GetX()) - cx
            by_min = pcbnew.ToMM(cy_bb.GetY()) - cy
            bx_max = pcbnew.ToMM(cy_bb.GetRight()) - cx
            by_max = pcbnew.ToMM(cy_bb.GetBottom()) - cy
            uxs, uys = [], []
            for corner_x, corner_y in (
                (bx_min, by_min),
                (bx_max, by_min),
                (bx_max, by_max),
                (bx_min, by_max),
            ):
                uxs.append(corner_x * cos_a - corner_y * sin_a)
                uys.append(corner_x * sin_a + corner_y * cos_a)
            ubx0, uby0, ubx1, uby1 = min(uxs), min(uys), max(uxs), max(uys)
            c_bounds = [round(ubx0, 3), round(uby0, 3), round(ubx1, 3), round(uby1, 3)]
            cw_mm = max(0.0, ubx1 - ubx0)
            ch_mm = max(0.0, uby1 - uby0)
        elif not ref.startswith("MH") and pads_out:
            pxs = [p["dx_0_mm"] - p["width_mm"] / 2.0 for p in pads_out] + [p["dx_0_mm"] + p["width_mm"] / 2.0 for p in pads_out]
            pys = [p["dy_0_mm"] - p["height_mm"] / 2.0 for p in pads_out] + [p["dy_0_mm"] + p["height_mm"] / 2.0 for p in pads_out]
            ubx0, uby0, ubx1, uby1 = min(pxs), min(pys), max(pxs), max(pys)
            c_bounds = [round(ubx0, 3), round(uby0, 3), round(ubx1, 3), round(uby1, 3)]
            cw_mm = max(0.0, ubx1 - ubx0)
            ch_mm = max(0.0, uby1 - uby0)
    except Exception:
        pass

    comps[ref] = {
        "designator": ref,
        "primitive_id": ref,
        "footprint": str(fp.GetFPID().GetUniStringLibItemName()),
        "x_mm": cx,
        "y_mm": cy,
        "rotation": rot,
        "layer": 1 if fp.GetLayer() == pcbnew.F_Cu else 2,
        "locked": bool(fp.IsLocked()),
        "pads": pads_out,
        "courtyard_w_mm": round(cw_mm, 3),
        "courtyard_h_mm": round(ch_mm, 3),
        "courtyard_bounds_mm": c_bounds,
    }

keepout_rects = []
for zone in board.Zones():
    if zone.GetIsRuleArea():
        zb = zone.GetBoundingBox()
        keepout_rects.append([
            round(pcbnew.ToMM(zb.GetX()), 4),
            round(pcbnew.ToMM(zb.GetY()), 4),
            round(pcbnew.ToMM(zb.GetRight()), 4),
            round(pcbnew.ToMM(zb.GetBottom()), 4),
        ])
for fp in board.GetFootprints():
    for zone in fp.Zones():
        if zone.GetIsRuleArea():
            zb = zone.GetBoundingBox()
            keepout_rects.append([
                round(pcbnew.ToMM(zb.GetX()), 4),
                round(pcbnew.ToMM(zb.GetY()), 4),
                round(pcbnew.ToMM(zb.GetRight()), 4),
                round(pcbnew.ToMM(zb.GetBottom()), 4),
            ])

routed_tracks = []
routed_vias = []
for item in board.GetTracks():
    net_name = item.GetNetname() or ""
    if item.Type() == pcbnew.PCB_VIA_T:
        pos = item.GetPosition()
        routed_vias.append([
            round(pcbnew.ToMM(pos.x), 4),
            round(pcbnew.ToMM(pos.y), 4),
            round(pcbnew.ToMM(item.GetWidth(pcbnew.F_Cu)), 4),
            net_name,
        ])
    else:
        st = item.GetStart()
        en = item.GetEnd()
        routed_tracks.append([
            round(pcbnew.ToMM(st.x), 4),
            round(pcbnew.ToMM(st.y), 4),
            round(pcbnew.ToMM(en.x), 4),
            round(pcbnew.ToMM(en.y), 4),
            round(pcbnew.ToMM(item.GetWidth()), 4),
            net_name,
        ])

print(json.dumps({
    "board_outline": {
        "origin_x_mm": origin_x_mm,
        "origin_y_mm": origin_y_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
    },
    "components": comps,
    "nets": nets,
    "total_pads": total_pads,
    "keepout_rects": keepout_rects,
    "routed_tracks": routed_tracks,
    "routed_vias": routed_vias,
}))
"""


_PCBNEW_APPLY_PLACEMENT_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])
placements = cfg["placements"]

updated = 0
for fp in board.GetFootprints():
    ref = fp.GetReference()
    if ref in placements:
        p = placements[ref]
        desired_side = str(p.get("side", "top")).lower()
        if desired_side == "bottom" and fp.GetLayer() != pcbnew.B_Cu:
            fp.Flip(fp.GetPosition(), False)
        elif desired_side == "top" and fp.GetLayer() != pcbnew.F_Cu:
            fp.Flip(fp.GetPosition(), False)
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(float(p["x_mm"])), pcbnew.FromMM(float(p["y_mm"]))))
        fp.SetOrientationDegrees(float(p.get("rot_deg", 0.0)))
        updated += 1

# Reposition silkscreen Reference labels outside neighboring component bounding boxes
fps = list(board.GetFootprints())
pad_boxes = []
margin = pcbnew.FromMM(0.5)
for fp in fps:
    bbox = fp.GetBoundingBox(False, False)
    pad_boxes.append((
        fp.GetReference(),
        bbox.GetX() - margin,
        bbox.GetY() - margin,
        bbox.GetRight() + margin,
        bbox.GetBottom() + margin,
    ))

for fp in fps:
    ref = fp.GetReference()
    pos = fp.GetPosition()
    bbox = fp.GetBoundingBox(False, False)
    half_h = bbox.GetHeight() // 2
    half_w = bbox.GetWidth() // 2
    offset_y = half_h + pcbnew.FromMM(0.9)
    offset_x = half_w + pcbnew.FromMM(0.9)
    candidates = [
        (pos.x, pos.y - offset_y),  # top
        (pos.x, pos.y + offset_y),  # bottom
        (pos.x - offset_x, pos.y),  # left
        (pos.x + offset_x, pos.y),  # right
    ]
    ref_field = fp.Reference()
    for cx, cy in candidates:
        clear = True
        for other_ref, x0, y0, x1, y1 in pad_boxes:
            if other_ref == ref:
                continue
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                clear = False
                break
        if clear:
            ref_field.SetPosition(pcbnew.VECTOR2I(cx, cy))
            break

pcbnew.SaveBoard(cfg["pcb_path"], board)
print(json.dumps({"updated": updated}))
"""


_PCBNEW_DSN_EXPORT_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])
ok = pcbnew.ExportSpecctraDSN(board, cfg["dsn_path"])
print(json.dumps({"ok": bool(ok)}))
"""


_PCBNEW_SES_IMPORT_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])
ok = pcbnew.ImportSpecctraSES(board, cfg["ses_path"])
if ok:
    plane_nets = cfg.get("plane_nets") or []
    if plane_nets and not list(board.Zones()):
        w_mm = float(cfg["width_mm"])
        h_mm = float(cfg["height_mm"])
        layers = int(cfg["layers"])

        def _add_plane_zone(z_layer, net_obj):
            zone = pcbnew.ZONE(board)
            zone.SetLayer(z_layer)
            zone.SetNet(net_obj)
            poly = zone.Outline()
            poly.NewOutline()
            outline_poly = cfg.get("outline_polygon_mm") or []
            if len(outline_poly) >= 3:
                for pt in outline_poly:
                    poly.Append(pcbnew.FromMM(float(pt[0])), pcbnew.FromMM(float(pt[1])))
            else:
                margin = 0.3
                poly.Append(pcbnew.FromMM(margin), pcbnew.FromMM(margin))
                poly.Append(pcbnew.FromMM(w_mm - margin), pcbnew.FromMM(margin))
                poly.Append(pcbnew.FromMM(w_mm - margin), pcbnew.FromMM(h_mm - margin))
                poly.Append(pcbnew.FromMM(margin), pcbnew.FromMM(h_mm - margin))
            board.Add(zone)

        primary_net = board.FindNet(plane_nets[0])
        if primary_net is not None:
            _add_plane_zone(pcbnew.B_Cu, primary_net)
            if layers >= 4:
                _add_plane_zone(pcbnew.In1_Cu, primary_net)
        if layers >= 4 and len(plane_nets) >= 2:
            secondary_net = board.FindNet(plane_nets[1])
            if secondary_net is not None:
                _add_plane_zone(pcbnew.In2_Cu, secondary_net)
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(cfg["pcb_path"], board)
print(json.dumps({"ok": bool(ok)}))
"""


_PCBNEW_STITCH_VIAS_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])

added = 0
for v in cfg["vias"]:
    net_item = board.FindNet(v["net_name"])
    if net_item is None:
        continue
    via = pcbnew.PCB_VIA(board)
    via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(float(v["x_mm"])), pcbnew.FromMM(float(v["y_mm"]))))
    via.SetDrill(pcbnew.FromMM(float(v["drill_mm"])))
    via.SetWidth(pcbnew.FromMM(float(v["diameter_mm"])))
    via.SetNet(net_item)
    board.Add(via)
    added += 1

if added > 0:
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(cfg["pcb_path"], board)

print(json.dumps({"added": added}))
"""


_PCBNEW_POLISH_DFM_SCRIPT = r"""
import json
import sys
import pcbnew

cfg = json.loads(sys.stdin.read())
board = pcbnew.LoadBoard(cfg["pcb_path"])
if board is None:
    print(json.dumps({"teardrops_enabled": 0, "silkscreen_moved": 0}))
    sys.exit(0)
teardrops_enabled = 0
silkscreen_moved = 0

for fp in board.GetFootprints():
    for pad in fp.Pads():
        if hasattr(pad, "SetTeardropsEnabled"):
            pad.SetTeardropsEnabled(True)
            teardrops_enabled += 1

for tr in board.GetTracks():
    if tr.Type() == pcbnew.PCB_VIA_T and hasattr(tr, "SetTeardropsEnabled"):
        tr.SetTeardropsEnabled(True)
        teardrops_enabled += 1

# Collect copper pad & via obstacles per side for silkscreen-vs-pad/via collision cleanup (dfm-003)
pad_margin = pcbnew.FromMM(0.2)
min_stroke = pcbnew.FromMM(float(cfg.get("min_stroke_mm", 0.15)))
min_height = pcbnew.FromMM(float(cfg.get("min_height_mm", 0.80)))

copper_obstacles = []
for fp in board.GetFootprints():
    fp_side = 1 if fp.GetLayer() == pcbnew.B_Cu else 0
    for pad in fp.Pads():
        pb = pad.GetBoundingBox()
        is_tht = pad.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)
        side_tag = -1 if is_tht else fp_side
        copper_obstacles.append((
            side_tag,
            pb.GetX() - pad_margin,
            pb.GetY() - pad_margin,
            pb.GetRight() + pad_margin,
            pb.GetBottom() + pad_margin,
        ))

for tr in board.GetTracks():
    if tr.Type() == pcbnew.PCB_VIA_T:
        vp = tr.GetPosition()
        vr = tr.GetWidth(pcbnew.F_Cu) // 2 + pad_margin
        copper_obstacles.append((-1, vp.x - vr, vp.y - vr, vp.x + vr, vp.y + vr))

body_boxes = []
body_margin = pcbnew.FromMM(0.3)
for fp in board.GetFootprints():
    bb = fp.GetBoundingBox(False, False)
    fp_side = 1 if fp.GetLayer() == pcbnew.B_Cu else 0
    body_boxes.append((
        fp.GetReference(),
        fp_side,
        bb.GetX() - body_margin,
        bb.GetY() - body_margin,
        bb.GetRight() + body_margin,
        bb.GetBottom() + body_margin,
    ))

board_bb = board.GetBoardEdgesBoundingBox()
edge_pad = pcbnew.FromMM(0.25)
has_board_bb = board_bb.GetWidth() > 0 and board_bb.GetHeight() > 0
placed_silk_boxes = []

def _collides(ref_name, side_id, rx0, ry0, rx1, ry1, check_bodies=True):
    if has_board_bb:
        if (
            rx0 < board_bb.GetX() + edge_pad
            or rx1 > board_bb.GetRight() - edge_pad
            or ry0 < board_bb.GetY() + edge_pad
            or ry1 > board_bb.GetBottom() - edge_pad
        ):
            return True
    for ob_side, ox0, oy0, ox1, oy1 in copper_obstacles:
        if ob_side != -1 and ob_side != side_id:
            continue
        if rx0 < ox1 and rx1 > ox0 and ry0 < oy1 and ry1 > oy0:
            return True
    if check_bodies:
        for o_ref, o_side, bx0, by0, bx1, by1 in body_boxes:
            if o_ref == ref_name or o_side != side_id:
                continue
            if rx0 < bx1 and rx1 > bx0 and ry0 < by1 and ry1 > by0:
                return True
    for s_side, sx0, sy0, sx1, sy1 in placed_silk_boxes:
        if s_side != side_id:
            continue
        if rx0 < sx1 and rx1 > sx0 and ry0 < sy1 and ry1 > sy0:
            return True
    return False

for fp in board.GetFootprints():
    ref_field = fp.Reference()
    if hasattr(ref_field, "IsVisible") and not ref_field.IsVisible():
        continue
    if hasattr(ref_field, "GetTextThickness") and ref_field.GetTextThickness() < min_stroke:
        ref_field.SetTextThickness(min_stroke)
    if hasattr(ref_field, "GetTextSize"):
        sz = ref_field.GetTextSize()
        if sz.x < min_height or sz.y < min_height:
            ref_field.SetTextSize(pcbnew.VECTOR2I(max(sz.x, min_height), max(sz.y, min_height)))

    side_id = 1 if fp.GetLayer() == pcbnew.B_Cu else 0
    rb = ref_field.GetBoundingBox()
    if not _collides(fp.GetReference(), side_id, rb.GetX(), rb.GetY(), rb.GetRight(), rb.GetBottom()):
        placed_silk_boxes.append((side_id, rb.GetX(), rb.GetY(), rb.GetRight(), rb.GetBottom()))
        continue

    cur_pos = ref_field.GetPosition()
    pos = fp.GetPosition()
    bb = fp.GetBoundingBox(False, False)
    hw = max(bb.GetWidth() // 2, pcbnew.FromMM(0.8))
    hh = max(bb.GetHeight() // 2, pcbnew.FromMM(0.8))
    rw = max(rb.GetWidth() // 2, pcbnew.FromMM(0.6))
    rh = max(rb.GetHeight() // 2, pcbnew.FromMM(0.4))
    ox = hw + rw + pcbnew.FromMM(0.4)
    oy = hh + rh + pcbnew.FromMM(0.4)
    candidates = []
    for scale in (1.0, 1.6, 2.3, 3.2, 4.2):
        sx = int(ox * scale)
        sy = int(oy * scale)
        candidates.extend([
            (pos.x, pos.y - sy),
            (pos.x, pos.y + sy),
            (pos.x - sx, pos.y),
            (pos.x + sx, pos.y),
            (pos.x + sx, pos.y - sy),
            (pos.x - sx, pos.y - sy),
            (pos.x + sx, pos.y + sy),
            (pos.x - sx, pos.y + sy),
        ])
    moved_box = None
    for check_bodies in (True, False):
        for cx, cy in candidates:
            dx = cx - cur_pos.x
            dy = cy - cur_pos.y
            nx0, ny0, nx1, ny1 = rb.GetX() + dx, rb.GetY() + dy, rb.GetRight() + dx, rb.GetBottom() + dy
            if not _collides(fp.GetReference(), side_id, nx0, ny0, nx1, ny1, check_bodies=check_bodies):
                ref_field.SetPosition(pcbnew.VECTOR2I(cx, cy))
                silkscreen_moved += 1
                moved_box = (side_id, nx0, ny0, nx1, ny1)
                break
        if moved_box is not None:
            break
    placed_silk_boxes.append(moved_box or (side_id, rb.GetX(), rb.GetY(), rb.GetRight(), rb.GetBottom()))

pcbnew.SaveBoard(cfg["pcb_path"], board)
print(json.dumps({"teardrops_enabled": teardrops_enabled, "silkscreen_moved": silkscreen_moved}))
"""

_PCBNEW_PRE_FANOUT_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])

if cfg.get("clear_existing", True):
    for item in list(board.GetTracks()):
        board.Delete(item)

added_stubs = 0
for s in cfg.get("stubs", []):
    net_item = board.FindNet(s["net_name"])
    if net_item is None:
        continue
    track = pcbnew.PCB_TRACK(board)
    track.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(float(s["x1_mm"])), pcbnew.FromMM(float(s["y1_mm"]))))
    track.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(float(s["x2_mm"])), pcbnew.FromMM(float(s["y2_mm"]))))
    track.SetWidth(pcbnew.FromMM(float(s["width_mm"])))
    track.SetLayer(pcbnew.B_Cu if int(s.get("layer", 1)) == 2 else pcbnew.F_Cu)
    track.SetNet(net_item)
    track.SetLocked(True)
    board.Add(track)
    added_stubs += 1

added_vias = 0
for v in cfg.get("vias", []):
    net_item = board.FindNet(v["net_name"])
    if net_item is None:
        continue
    via = pcbnew.PCB_VIA(board)
    via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(float(v["x_mm"])), pcbnew.FromMM(float(v["y_mm"]))))
    via.SetDrill(pcbnew.FromMM(float(v["drill_mm"])))
    via.SetWidth(pcbnew.FromMM(float(v["diameter_mm"])))
    via.SetNet(net_item)
    via.SetLocked(True)
    board.Add(via)
    added_vias += 1

pcbnew.SaveBoard(cfg["pcb_path"], board)
print(json.dumps({"added_stubs": added_stubs, "added_vias": added_vias}))
"""


_PCBNEW_REPAIR_DRC_SCRIPT = """
import json, sys
import os, re
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])

remove_targets = [(float(x), float(y)) for x, y in cfg.get("remove_vias", [])]
thermal_layers = set(cfg.get("thermal_layers", []))

removed_vias = 0
if remove_targets:
    for track in list(board.GetTracks()):
        if not isinstance(track, pcbnew.PCB_VIA):
            continue
        pos = track.GetPosition()
        vx, vy = pcbnew.ToMM(pos.x), pcbnew.ToMM(pos.y)
        if any(abs(vx - tx) <= 0.05 and abs(vy - ty) <= 0.05 for tx, ty in remove_targets):
            board.Delete(track)
            removed_vias += 1

fixed_thermals = 0
if thermal_layers:
    for zone in board.Zones():
        layer_name = board.GetLayerName(zone.GetLayer())
        if layer_name in thermal_layers and zone.GetPadConnection() != pcbnew.ZONE_CONNECTION_FULL:
            zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
            fixed_thermals += 1

if removed_vias > 0 or fixed_thermals > 0:
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(cfg["pcb_path"], board)

print(json.dumps({"removed_vias": removed_vias, "fixed_thermals": fixed_thermals}))
"""


def _sync_kicad_dru_edge_rule(dru_path: Path, edge_clearance_mm: float) -> None:
    """Write or update the managed `Edge.Cuts` clearance rule in `<project>.kicad_dru`."""
    begin_marker = "# BEGIN prompt2gerber_edge_clearance"
    end_marker = "# END prompt2gerber_edge_clearance"
    managed_block = (
        f"{begin_marker}\n"
        '(rule "prompt2gerber_board_edge_clearance"\n'
        '  (condition "B.Layer == \'Edge.Cuts\'")\n'
        f"  (constraint edge_clearance (min {edge_clearance_mm:.3f}mm))\n"
        ")\n"
        f"{end_marker}"
    )
    if dru_path.is_file():
        existing = dru_path.read_text(encoding="utf-8", errors="replace")
        if begin_marker in existing and end_marker in existing:
            start_idx = existing.index(begin_marker)
            end_idx = existing.index(end_marker) + len(end_marker)
            updated = existing[:start_idx] + managed_block + existing[end_idx:]
        else:
            updated = existing.rstrip() + "\n\n" + managed_block + "\n"
        if "(version 1)" not in updated:
            updated = "(version 1)\n\n" + updated
        dru_path.write_text(updated, encoding="utf-8")
    else:
        dru_path.write_text(f"(version 1)\n\n{managed_block}\n", encoding="utf-8")


def sync_kicad_pro_design_rules(pro_path: Path, constraints: BoardConstraints) -> bool:
    """Sync fabricator and `net_classes.default` rules into `<project>.kicad_pro` for KiCad DRC."""
    if not pro_path.is_file():
        return False
    default_nc = constraints.net_classes.get("default") or constraints.net_classes.get("Default")
    if not constraints.fabricator_profile and not isinstance(default_nc, dict):
        return False

    data = json.loads(pro_path.read_text(encoding="utf-8"))
    board_sec = data.setdefault("board", {})
    design_settings = board_sec.setdefault("design_settings", {})
    rules = design_settings.setdefault("rules", {})

    if constraints.fabricator_profile:
        profile = get_fabricator_profile(constraints.fabricator_profile)
        edge_cl = max(
            profile.min_edge_clearance_mm,
            constraints.board.edge_clearance_mm
            if constraints.board.edge_clearance_mm is not None
            else profile.min_edge_clearance_mm,
        )
        rules["min_track_width"] = profile.min_track_width_mm
        rules["min_clearance"] = profile.min_clearance_mm
        rules["min_via_diameter"] = profile.min_via_diameter_mm
        rules["min_via_annular_width"] = profile.min_annular_ring_mm
        rules["min_through_hole_diameter"] = profile.min_via_drill_mm
        if profile.min_clearance_mm < 0.12:
            rules["min_hole_clearance"] = 0.12
            rules["min_hole_to_hole"] = 0.15
        else:
            rules["min_hole_clearance"] = 0.20
            rules["min_hole_to_hole"] = 0.20
        # Keep strict board-outline clearance (`Edge.Cuts`) in `.kicad_dru` while letting
        # internal connector NPTH locating pegs use the fabricator hole clearance.
        npth_cl = float(rules["min_hole_clearance"])
        if edge_cl > npth_cl:
            rules["min_copper_edge_clearance"] = npth_cl
            dru_path = pro_path.with_suffix(".kicad_dru")
            _sync_kicad_dru_edge_rule(dru_path, edge_cl)
        else:
            rules["min_copper_edge_clearance"] = edge_cl

        net_classes = data.setdefault("net_settings", {}).setdefault("classes", [])
        if isinstance(net_classes, list):
            if not net_classes:
                net_classes.append({"name": "Default", "priority": 2147483647})
            if isinstance(net_classes[0], dict):
                def_cls = net_classes[0]
                def_tw = profile.default_track_width_mm
                def_cl = profile.min_clearance_mm
                if isinstance(default_nc, dict):
                    if default_nc.get("track_width_mm") is not None:
                        def_tw = max(profile.min_track_width_mm, float(default_nc["track_width_mm"]))
                    elif default_nc.get("width_mm") is not None:
                        def_tw = max(profile.min_track_width_mm, float(default_nc["width_mm"]))
                    if default_nc.get("clearance_mm") is not None:
                        def_cl = max(profile.min_clearance_mm, float(default_nc["clearance_mm"]))
                def_cls["clearance"] = def_cl
                def_cls["track_width"] = def_tw
                def_cls["via_diameter"] = max(profile.min_via_diameter_mm, float(def_cls.get("via_diameter", 0.6)))
                def_cls["via_drill"] = max(profile.min_via_drill_mm, float(def_cls.get("via_drill", 0.3)))
    elif isinstance(default_nc, dict):
        net_classes = data.setdefault("net_settings", {}).setdefault("classes", [])
        if isinstance(net_classes, list):
            if not net_classes:
                net_classes.append({"name": "Default", "priority": 2147483647})
            if isinstance(net_classes[0], dict):
                def_cls = net_classes[0]
                if default_nc.get("clearance_mm") is not None:
                    def_cls["clearance"] = float(default_nc["clearance_mm"])
                    rules["min_clearance"] = float(default_nc["clearance_mm"])
                tw_raw = default_nc.get("track_width_mm") or default_nc.get("width_mm")
                if tw_raw is not None:
                    def_cls["track_width"] = float(tw_raw)
                    rules["min_track_width"] = float(tw_raw)

    pro_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


def build_pcb_from_netlist(
    netlist: Netlist,
    constraints: BoardConstraints,
    pcb_path: Path,
    local_footprints_dir: Path | None = None,
) -> Path:
    """Create a `.kicad_pcb` from `netlist.json` and `constraints.json`."""
    _, kicad_python, std_fp_dir = _require_kicad_tools()
    fp_dirs = [str(std_fp_dir)]
    builtin_fp_dir = get_builtin_footprints_dir()
    if builtin_fp_dir and builtin_fp_dir.is_dir():
        fp_dirs.insert(0, str(builtin_fp_dir))
    if local_footprints_dir and local_footprints_dir.is_dir():
        fp_dirs.insert(0, str(local_footprints_dir))

    pcb_file = Path(pcb_path).resolve()
    pcb_file.parent.mkdir(parents=True, exist_ok=True)
    sync_kicad_pro_design_rules(pcb_file.with_suffix(".kicad_pro"), constraints)

    design_rules: dict[str, float] = {}
    if constraints.fabricator_profile:
        profile = get_fabricator_profile(constraints.fabricator_profile)
        design_rules = {
            "min_track_width_mm": profile.min_track_width_mm,
            "min_clearance_mm": profile.min_clearance_mm,
            "min_via_drill_mm": profile.min_via_drill_mm,
            "min_via_diameter_mm": profile.min_via_diameter_mm,
            "min_edge_clearance_mm": profile.min_edge_clearance_mm,
        }

    payload_components = {
        ref: comp.model_dump(mode="json") for ref, comp in netlist.components.items()
    }
    if constraints.fabricator_profile:
        prof = get_fabricator_profile(constraints.fabricator_profile)
        if prof.min_via_drill_mm >= 0.30:
            for c_data in payload_components.values():
                fp_str = str(c_data.get("footprint", ""))
                if fp_str.endswith("_ThermalVias") and ":" in fp_str:
                    lib_n, fp_n = fp_str.split(":", 1)
                    base_fp_n = fp_n.removesuffix("_ThermalVias")
                    for d_str in fp_dirs:
                        cand = Path(d_str) / f"{lib_n}.pretty" / f"{base_fp_n}.kicad_mod"
                        if cand.is_file():
                            c_data["footprint"] = f"{lib_n}:{base_fp_n}"
                            break

    payload = {
        "pcb_path": str(pcb_file),
        "fp_dirs": fp_dirs,
        "std_fp_dir": str(std_fp_dir),
        "board": constraints.board.model_dump(mode="json"),
        "components": payload_components,
        "nets": [net.model_dump(mode="json") for net in netlist.nets],
        "anchors": {
            ref: anchor.model_dump(mode="json") for ref, anchor in constraints.anchors.items()
        },
        "plane_nets": constraints.plane_nets,
        "design_rules": design_rules,
    }
    _run_kicad_python(kicad_python, _PCBNEW_BUILD_SCRIPT, payload)
    return pcb_file


def extract_board_geometry(pcb_path: Path) -> BoardGeometrySnapshot:
    """Extract live component, pad, net, and outline geometry from a `.kicad_pcb`."""
    _, kicad_python, _ = _require_kicad_tools()
    raw = _run_kicad_python(
        kicad_python,
        _PCBNEW_EXTRACT_SCRIPT,
        {"pcb_path": str(Path(pcb_path).resolve())},
    )

    components: dict[str, ComponentGeometry] = {}
    for ref, c_raw in raw["components"].items():
        pads = [PadGeometry(**p_raw) for p_raw in c_raw["pads"]]
        raw_cb = c_raw.get("courtyard_bounds_mm")
        cb_tuple = (
            (float(raw_cb[0]), float(raw_cb[1]), float(raw_cb[2]), float(raw_cb[3]))
            if isinstance(raw_cb, (list, tuple)) and len(raw_cb) == 4
            else None
        )
        components[ref] = ComponentGeometry(
            designator=c_raw["designator"],
            primitive_id=c_raw["primitive_id"],
            footprint=c_raw["footprint"],
            x_mm=c_raw["x_mm"],
            y_mm=c_raw["y_mm"],
            rotation=c_raw["rotation"],
            layer=c_raw["layer"],
            locked=c_raw["locked"],
            pads=pads,
            courtyard_w_mm=float(c_raw.get("courtyard_w_mm", 0.0)),
            courtyard_h_mm=float(c_raw.get("courtyard_h_mm", 0.0)),
            courtyard_bounds_mm=cb_tuple,
        )

    nets = {
        net_name: [(pair[0], pair[1]) for pair in pairs]
        for net_name, pairs in raw["nets"].items()
    }
    return BoardGeometrySnapshot(
        extracted_at=datetime.now(UTC).isoformat(),
        components_count=len(components),
        pads_count=int(raw["total_pads"]),
        nets_count=len(nets),
        board_outline=raw["board_outline"],
        components=components,
        nets=nets,
        keepout_rects=[
            (float(r[0]), float(r[1]), float(r[2]), float(r[3]))
            for r in raw.get("keepout_rects", [])
        ],
        routed_tracks=[
            (float(t[0]), float(t[1]), float(t[2]), float(t[3]), float(t[4]), str(t[5]))
            for t in raw.get("routed_tracks", [])
        ],
        routed_vias=[
            (float(v[0]), float(v[1]), float(v[2]), str(v[3]))
            for v in raw.get("routed_vias", [])
        ],
    )


def apply_placement(
    pcb_path: Path,
    placements: Mapping[str, Mapping[str, float | str]],
) -> int:
    """Apply `{ref: {"x_mm": ..., "y_mm": ..., "rot_deg": ...}}` to `.kicad_pcb`."""
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_APPLY_PLACEMENT_SCRIPT,
        {"pcb_path": str(Path(pcb_path).resolve()), "placements": placements},
    )
    return int(res.get("updated", 0))


def export_dsn(pcb_path: Path, dsn_path: Path) -> Path:
    """Export Specctra `.dsn` from `.kicad_pcb`."""
    _, kicad_python, _ = _require_kicad_tools()
    dsn_file = Path(dsn_path).resolve()
    dsn_file.parent.mkdir(parents=True, exist_ok=True)
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_DSN_EXPORT_SCRIPT,
        {"pcb_path": str(Path(pcb_path).resolve()), "dsn_path": str(dsn_file)},
    )
    if not res.get("ok"):
        raise RuntimeError(f"Failed to export Specctra DSN to {dsn_file}")
    return dsn_file


def import_ses(
    pcb_path: Path,
    ses_path: Path,
    constraints: BoardConstraints | None = None,
) -> Path:
    """Import routed Specctra `.ses` into `.kicad_pcb`, add plane zones, and fill them."""
    _, kicad_python, _ = _require_kicad_tools()
    pcb_file = Path(pcb_path).resolve()
    payload: dict[str, Any] = {
        "pcb_path": str(pcb_file),
        "ses_path": str(Path(ses_path).resolve()),
    }
    if constraints is not None:
        payload["plane_nets"] = list(constraints.plane_nets)
        payload["width_mm"] = constraints.board.width_mm
        payload["height_mm"] = constraints.board.height_mm
        payload["layers"] = constraints.board.layers
        payload["outline_polygon_mm"] = constraints.board.outline_polygon_mm
    res = _run_kicad_python(kicad_python, _PCBNEW_SES_IMPORT_SCRIPT, payload)
    if not res.get("ok"):
        raise RuntimeError(f"Failed to import Specctra SES from {ses_path}")
    return pcb_file


def apply_pre_fanout(
    pcb_path: Path,
    stubs: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    clear_existing: bool = True,
) -> tuple[int, int]:
    """Inject locked pre-fanout copper stubs and vias into `.kicad_pcb` before DSN export."""
    if not stubs and not vias and not clear_existing:
        return (0, 0)
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_PRE_FANOUT_SCRIPT,
        {
            "pcb_path": str(Path(pcb_path).resolve()),
            "stubs": stubs,
            "vias": vias,
            "clear_existing": clear_existing,
        },
    )
    return (int(res.get("added_stubs", 0)), int(res.get("added_vias", 0)))


_PCBNEW_APPLY_MACRO_COPPER_SCRIPT = """
import json, sys
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])

if cfg.get("clear_existing_tracks", False):
    for item in list(board.GetTracks()):
        board.Delete(item)

if cfg.get("clear_existing_zones", False):
    for zn in list(board.Zones()):
        if hasattr(zn, "GetZoneName") and zn.GetZoneName() == "__p2g_macro__":
            board.Delete(zn)

def _resolve_layer(name: str) -> int:
    lid = board.GetLayerID(str(name))
    if lid != pcbnew.UNDEFINED_LAYER:
        return lid
    return pcbnew.B_Cu if str(name) == "B.Cu" else pcbnew.F_Cu

added_tracks = 0
for t in cfg.get("tracks", []):
    net_item = board.FindNet(str(t["net_name"]))
    if net_item is None:
        continue
    trk = pcbnew.PCB_TRACK(board)
    trk.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(float(t["x1_mm"])), pcbnew.FromMM(float(t["y1_mm"]))))
    trk.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(float(t["x2_mm"])), pcbnew.FromMM(float(t["y2_mm"]))))
    trk.SetWidth(pcbnew.FromMM(float(t.get("width_mm", 0.25))))
    trk.SetLayer(_resolve_layer(str(t.get("layer", "F.Cu"))))
    trk.SetNet(net_item)
    trk.SetLocked(bool(t.get("locked", True)))
    board.Add(trk)
    added_tracks += 1

added_vias = 0
for v in cfg.get("vias", []):
    net_item = board.FindNet(str(v["net_name"]))
    if net_item is None:
        continue
    via = pcbnew.PCB_VIA(board)
    via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(float(v["x_mm"])), pcbnew.FromMM(float(v["y_mm"]))))
    via.SetDrill(pcbnew.FromMM(float(v.get("drill_mm", 0.3))))
    via.SetWidth(pcbnew.FromMM(float(v.get("diameter_mm", 0.6))))
    via.SetNet(net_item)
    via.SetLocked(bool(v.get("locked", True)))
    board.Add(via)
    added_vias += 1

added_zones = 0
for z in cfg.get("zones", []):
    net_item = board.FindNet(str(z["net_name"]))
    pts = z.get("points_mm", [])
    if net_item is None or len(pts) < 3:
        continue
    zone = pcbnew.ZONE(board)
    if hasattr(zone, "SetZoneName"):
        zone.SetZoneName("__p2g_macro__")
    zone.SetLayer(_resolve_layer(str(z.get("layer", "F.Cu"))))
    zone.SetNet(net_item)
    zone.SetLocked(bool(z.get("locked", True)))
    outline = zone.Outline()
    outline.NewOutline()
    for px, py in pts:
        outline.Append(pcbnew.FromMM(float(px)), pcbnew.FromMM(float(py)))
    board.Add(zone)
    added_zones += 1

added_keepouts = 0
for ko in cfg.get("keepouts", []):
    pts = ko.get("points_mm", [])
    if len(pts) < 3:
        continue
    zone = pcbnew.ZONE(board)
    if hasattr(zone, "SetZoneName"):
        zone.SetZoneName("__p2g_macro__")
    zone.SetLayer(_resolve_layer(str(ko.get("layer", "F.Cu"))))
    zone.SetIsRuleArea(True)
    zone.SetDoNotAllowTracks(bool(ko.get("no_tracks", True)))
    zone.SetDoNotAllowVias(bool(ko.get("no_vias", False)))
    zone.SetDoNotAllowCopperPour(bool(ko.get("no_pour", False)))
    zone.SetLocked(True)
    outline = zone.Outline()
    outline.NewOutline()
    for px, py in pts:
        outline.Append(pcbnew.FromMM(float(px)), pcbnew.FromMM(float(py)))
    board.Add(zone)
    added_keepouts += 1

pcbnew.SaveBoard(cfg["pcb_path"], board)
print(json.dumps({
    "added_tracks": added_tracks,
    "added_vias": added_vias,
    "added_zones": added_zones,
    "added_keepouts": added_keepouts,
}))
"""


def apply_macro_copper(
    pcb_path: Path,
    tracks: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    zones: list[dict[str, Any]] | None = None,
    keepouts: list[dict[str, Any]] | None = None,
    clear_existing_tracks: bool = False,
    clear_existing_zones: bool = False,
) -> dict[str, int]:
    """Inject locked hard-macro copper tracks, vias, zones, and keepouts into `.kicad_pcb`."""
    z_list = zones or []
    ko_list = keepouts or []
    if not (tracks or vias or z_list or ko_list or clear_existing_tracks or clear_existing_zones):
        return {"added_tracks": 0, "added_vias": 0, "added_zones": 0, "added_keepouts": 0}
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_APPLY_MACRO_COPPER_SCRIPT,
        {
            "pcb_path": str(Path(pcb_path).resolve()),
            "tracks": tracks,
            "vias": vias,
            "zones": z_list,
            "keepouts": ko_list,
            "clear_existing_tracks": clear_existing_tracks,
            "clear_existing_zones": clear_existing_zones,
        },
    )
    return {
        "added_tracks": int(res.get("added_tracks", 0)),
        "added_vias": int(res.get("added_vias", 0)),
        "added_zones": int(res.get("added_zones", 0)),
        "added_keepouts": int(res.get("added_keepouts", 0)),
    }


_PCBNEW_ADD_ISLAND_BRIDGES_SCRIPT = """
import json, sys
import pcbnew

cfg = json.load(sys.stdin)
board = pcbnew.LoadBoard(cfg["pcb_path"])
layer_map = {"F.Cu": pcbnew.F_Cu, "B.Cu": pcbnew.B_Cu}
added = 0
for b in cfg.get("bridges", []):
    net = board.FindNet(str(b["net_name"]))
    if net is None:
        continue
    lyr = layer_map.get(str(b.get("layer", "F.Cu")), pcbnew.F_Cu)
    trk = pcbnew.PCB_TRACK(board)
    trk.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(float(b["x1_mm"])), pcbnew.FromMM(float(b["y1_mm"]))))
    trk.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(float(b["x2_mm"])), pcbnew.FromMM(float(b["y2_mm"]))))
    trk.SetWidth(pcbnew.FromMM(float(b.get("width_mm", 0.15))))
    trk.SetLayer(lyr)
    trk.SetNet(net)
    board.Add(trk)
    added += 1

if added > 0:
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(cfg["pcb_path"], board)

print(json.dumps({"added": added}))
"""


def add_island_bridges(pcb_path: Path, bridges: list[dict[str, Any]]) -> int:
    """Inject short plane-net bridge tracks into `.kicad_pcb` and refill copper zones."""
    if not bridges:
        return 0
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_ADD_ISLAND_BRIDGES_SCRIPT,
        {"pcb_path": str(Path(pcb_path).resolve()), "bridges": bridges},
    )
    return int(res.get("added", 0))


def add_stitching_vias(pcb_path: Path, vias: list[dict[str, Any]]) -> int:
    """Inject through-hole stitching vias into `.kicad_pcb` and refill copper zones."""
    if not vias:
        return 0
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_STITCH_VIAS_SCRIPT,
        {"pcb_path": str(Path(pcb_path).resolve()), "vias": vias},
    )
    return int(res.get("added", 0))


def polish_board_dfm(pcb_path: Path) -> dict[str, int]:
    """Enable KiCad teardrops on pads/vias and move silkscreen labels clear of pads/vias (`dfm-003`)."""
    pcb_file = Path(pcb_path).resolve()
    if not pcb_file.is_file():
        return {"teardrops_enabled": 0, "silkscreen_moved": 0}
    _, kicad_python, _ = _require_kicad_tools()
    dfm_003 = get_rule_thresholds(
        "dfm-003", {"silkscreen_min_stroke_mm": 0.15, "silkscreen_min_height_mm": 0.80}
    )
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_POLISH_DFM_SCRIPT,
        {
            "pcb_path": str(pcb_file),
            "min_stroke_mm": float(dfm_003.get("silkscreen_min_stroke_mm", 0.15)),
            "min_height_mm": float(dfm_003.get("silkscreen_min_height_mm", 0.80)),
        },
    )
    return {
        "teardrops_enabled": int(res.get("teardrops_enabled", 0)),
        "silkscreen_moved": int(res.get("silkscreen_moved", 0)),
    }


def run_drc(pcb_path: Path, report_path: Path) -> DrcReport:
    """Run `kicad-cli pcb drc --format json` and parse violation/unconnected counts."""
    kicad_cli, _, _ = _require_kicad_tools()
    out_file = Path(report_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "drc",
            "--format",
            "json",
            "--severity-error",
            "--output",
            str(out_file),
            str(Path(pcb_path).resolve()),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if not out_file.is_file():
        raise RuntimeError(f"DRC report was not generated at {out_file}")

    data = json.loads(out_file.read_text(encoding="utf-8"))
    violations = len(data.get("violations", []))
    unconnected = len(data.get("unconnected_items", []))
    return DrcReport(
        ok=(violations == 0 and unconnected == 0),
        violations_count=violations,
        unconnected_count=unconnected,
        raw_report_path=out_file,
    )


def parse_drc_repair_targets(
    drc_report_path: Path,
    candidate_vias: list[dict[str, Any]],
) -> tuple[list[tuple[float, float]], set[str]]:
    """Identify conflicting stitching vias and starved internal thermal zones from `drc.json`."""
    data = json.loads(Path(drc_report_path).read_text(encoding="utf-8"))
    vias_to_remove: list[tuple[float, float]] = []
    seen_vias: set[tuple[float, float]] = set()
    thermal_layers: set[str] = set()

    def _collect_candidate_vias(items: list[Any]) -> None:
        if not candidate_vias:
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            pos = item.get("pos")
            if not isinstance(pos, dict):
                continue
            try:
                ix = float(pos["x"])
                iy = float(pos["y"])
            except (KeyError, TypeError, ValueError):
                continue
            for v in candidate_vias:
                vx = float(v["x_mm"])
                vy = float(v["y_mm"])
                if abs(ix - vx) <= 0.05 and abs(iy - vy) <= 0.05:
                    key = (vx, vy)
                    if key not in seen_vias:
                        seen_vias.add(key)
                        vias_to_remove.append(key)

    for viol in data.get("violations", []):
        if not isinstance(viol, dict):
            continue
        vtype = str(viol.get("type", "")).lower()
        items = viol.get("items") or []

        if vtype == "starved_thermal":
            for item in items:
                if not isinstance(item, dict):
                    continue
                desc = str(item.get("description", ""))
                for layer_name in ("F.Cu", "B.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu"):
                    if layer_name in desc:
                        thermal_layers.add(layer_name)

        _collect_candidate_vias(items)

    for unc in data.get("unconnected_items", []):
        if isinstance(unc, dict):
            _collect_candidate_vias(unc.get("items") or [])

    return vias_to_remove, thermal_layers


_REROUTE_DRC_TYPES = frozenset(
    {
        "clearance",
        "shorting_items",
        "tracks_crossing",
        "track_dangling",
        "via_dangling",
        "unconnected",
        "unconnected_items",
        "microvia_drill_too_small",
        "hole_clearance",
    }
)
_NET_BRACKET_RE = re.compile(r"\[([^\]]+)\]")


def parse_drc_reroute_nets(drc_report_path: Path) -> set[str]:
    """Extract net names implicated in routing-fixable DRC violations or unconnected items."""
    data = json.loads(Path(drc_report_path).read_text(encoding="utf-8"))
    nets: set[str] = set()

    def _collect_items(items: list[Any], *, require_track_or_via: bool = False) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            desc = str(item.get("description", ""))
            if require_track_or_via and not any(
                tok in desc.lower() for tok in ("track", "piste", "via", "segment")
            ):
                continue
            for m in _NET_BRACKET_RE.finditer(desc):
                net_name = m.group(1).strip()
                if net_name and not net_name.startswith("<") and not net_name.startswith("unconnected-("):
                    nets.add(net_name)

    for viol in data.get("violations", []):
        if not isinstance(viol, dict):
            continue
        vtype = str(viol.get("type", "")).lower()
        items = viol.get("items") or []
        if vtype in _REROUTE_DRC_TYPES:
            _collect_items(items)
        elif vtype == "copper_edge_clearance":
            _collect_items(items, require_track_or_via=True)

    for unc in data.get("unconnected_items", []):
        if isinstance(unc, dict):
            _collect_items(unc.get("items") or [])

    return nets


def repair_drc_violations(
    pcb_path: Path,
    drc_report_path: Path,
    candidate_vias: list[dict[str, Any]] | None = None,
) -> tuple[int, int]:
    """Remove conflicting stitching vias and switch starved internal zones to full connection."""
    remove_vias, thermal_layers = parse_drc_repair_targets(
        drc_report_path, candidate_vias or []
    )
    if not remove_vias and not thermal_layers:
        return 0, 0
    _, kicad_python, _ = _require_kicad_tools()
    res = _run_kicad_python(
        kicad_python,
        _PCBNEW_REPAIR_DRC_SCRIPT,
        {
            "pcb_path": str(Path(pcb_path).resolve()),
            "remove_vias": [[x, y] for x, y in remove_vias],
            "thermal_layers": sorted(thermal_layers),
        },
    )
    return int(res.get("removed_vias", 0)), int(res.get("fixed_thermals", 0))


def export_gerbers_and_previews(
    pcb_path: Path,
    gerbers_dir: Path,
    reports_dir: Path,
    layers: int = 2,
    export_svg: bool = True,
) -> tuple[list[Path], list[Path], Path | None]:
    """Export Gerber RS-274X, Excellon drill files, and optional SVG preview via `kicad-cli`."""
    kicad_cli, _, _ = _require_kicad_tools()
    pcb_file = Path(pcb_path).resolve()
    g_dir = Path(gerbers_dir).resolve()
    r_dir = Path(reports_dir).resolve()
    g_dir.mkdir(parents=True, exist_ok=True)
    r_dir.mkdir(parents=True, exist_ok=True)

    copper_layers = (
        ",".join(["F.Cu", *(f"In{i}.Cu" for i in range(1, layers - 1)), "B.Cu"])
        if layers >= 2
        else "F.Cu"
    )
    gerber_layers = f"{copper_layers},F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts"

    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "gerbers",
            "--output",
            f"{g_dir}{os.sep}",
            "--layers",
            gerber_layers,
            str(pcb_file),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "drill",
            "--output",
            f"{g_dir}{os.sep}",
            str(pcb_file),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    svg_path: Path | None = None
    if export_svg:
        svg_path = r_dir / "board_preview.svg"
        subprocess.run(
            [
                str(kicad_cli),
                "pcb",
                "export",
                "svg",
                "--output",
                str(svg_path),
                "--layers",
                "F.Cu,B.Cu,F.SilkS,Edge.Cuts",
                str(pcb_file),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    return sorted(g_dir.glob("*.g*")), sorted(g_dir.glob("*.drl")), svg_path


def write_bom_csv(netlist: Netlist, out_csv: Path) -> Path:
    """Write a grouped JLCPCB-compatible BOM CSV from `netlist.components`."""
    out_file = Path(out_csv).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    groups: dict[tuple[str, str, str, str], list[str]] = {}
    for ref, comp in sorted(netlist.components.items()):
        comment = comp.value or comp.mpn or ref
        key = (comment, comp.footprint, comp.mpn or "", comp.lcsc or "")
        groups.setdefault(key, []).append(ref)

    with out_file.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Comment", "Designator", "Footprint", "MPN", "LCSC Part #", "Quantity"])
        for (comment, footprint, mpn, lcsc), refs in sorted(groups.items()):
            writer.writerow([comment, ", ".join(refs), footprint, mpn, lcsc, len(refs)])
    return out_file


def export_assembly_and_step(
    pcb_path: Path,
    netlist: Netlist,
    fab_dir: Path,
) -> tuple[Path | None, Path, Path | None]:
    """Export Pick-and-Place CPL CSV, grouped BOM CSV, and 3D STEP model under `fab/`."""
    kicad_cli, _, _ = _require_kicad_tools()
    pcb_file = Path(pcb_path).resolve()
    f_dir = Path(fab_dir).resolve()
    assembly_dir = f_dir / "assembly"
    assembly_dir.mkdir(parents=True, exist_ok=True)

    stem = pcb_file.stem
    bom_csv = write_bom_csv(netlist, assembly_dir / f"{stem}-bom.csv")

    cpl_csv = assembly_dir / f"{stem}-cpl.csv"
    pos_proc = subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "pos",
            "--format",
            "csv",
            "--units",
            "mm",
            "--side",
            "both",
            "--output",
            str(cpl_csv),
            str(pcb_file),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out_cpl = cpl_csv if pos_proc.returncode == 0 and cpl_csv.is_file() else None

    step_file = f_dir / f"{stem}.step"
    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "step",
            "--subst-models",
            "--force",
            "--output",
            str(step_file),
            str(pcb_file),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out_step = step_file if step_file.is_file() and step_file.stat().st_size > 0 else None

    return out_cpl, bom_csv, out_step


def export_pcb_glb(pcb_path: Path, glb_path: Path) -> Path | None:
    """Export full 3D PCB (copper, mask, silk, 3D models) to binary glTF `.glb` via `kicad-cli`."""
    kicad_cli, _, _ = _require_kicad_tools()
    pcb_file = Path(pcb_path).resolve()
    out_glb = Path(glb_path).resolve()
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "glb",
            "--force",
            "--output",
            str(out_glb),
            str(pcb_file),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return out_glb if proc.returncode == 0 and out_glb.is_file() else None


def render_3d_views(
    pcb_path: Path,
    reports_dir: Path,
    width: int = 1200,
    height: int = 800,
    quality: str = "basic",
) -> list[Path]:
    """Render top, bottom, and isometric 3D PNG views via `kicad-cli pcb render` (best-effort)."""
    kicad_cli, _, _ = _require_kicad_tools()
    pcb_file = Path(pcb_path).resolve()
    r_dir = Path(reports_dir).resolve()
    r_dir.mkdir(parents=True, exist_ok=True)

    views: list[tuple[str, list[str]]] = [
        ("render_top.png", ["--side", "top"]),
        ("render_bottom.png", ["--side", "bottom"]),
        ("render_iso_front.png", ["--side", "top", "--rotate", "-45,0,35", "--perspective"]),
        ("render_iso_back.png", ["--side", "bottom", "--rotate", "-45,0,-145", "--perspective"]),
    ]

    rendered: list[Path] = []
    for filename, view_args in views:
        out_path = r_dir / filename
        cmd = [
            str(kicad_cli),
            "pcb",
            "render",
            "--output",
            str(out_path),
            "--width",
            str(width),
            "--height",
            str(height),
            "--background",
            "opaque",
            "--use-board-stackup-colors",
            "--quality",
            quality,
            *view_args,
            str(pcb_file),
        ]
        try:
            proc = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if proc.returncode == 0 and out_path.is_file():
                rendered.append(out_path)
        except (OSError, subprocess.SubprocessError):
            continue
    return rendered


__all__ = [
    "DrcReport",
    "add_island_bridges",
    "add_stitching_vias",
    "apply_placement",
    "build_pcb_from_netlist",
    "export_assembly_and_step",
    "export_dsn",
    "export_gerbers_and_previews",
    "extract_board_geometry",
    "import_ses",
    "parse_drc_repair_targets",
    "parse_drc_reroute_nets",
    "polish_board_dfm",
    "render_3d_views",
    "repair_drc_violations",
    "rotate_vector",
    "run_drc",
    "write_bom_csv",
]
