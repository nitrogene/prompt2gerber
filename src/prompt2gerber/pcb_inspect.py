"""Turnkey local PCB geometry & DRC region inspector (`prompt2gerber pcb inspect`)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
from prompt2gerber.kicad.pcb_adapter import extract_board_geometry
from prompt2gerber.schemas import Netlist


def _segment_point_distance_mm(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> float:
    """Return Euclidean distance in mm from point `(px, py)` to segment `(x1, y1)-(x2, y2)`."""
    dx = x2 - x1
    dy = y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def inspect_snapshot_region(
    snapshot: BoardGeometrySnapshot,
    *,
    x_mm: float,
    y_mm: float,
    radius_mm: float = 2.5,
    max_items: int = 40,
) -> dict[str, Any]:
    """Return pads, vias, tracks, and components within `radius_mm` of `(x_mm, y_mm)`."""
    nearby_components: list[dict[str, Any]] = []
    nearby_pads: list[dict[str, Any]] = []

    for ref, comp in snapshot.components.items():
        comp_dist = math.hypot(comp.x_mm - x_mm, comp.y_mm - y_mm)
        if comp_dist <= radius_mm + max(comp.courtyard_w_mm, comp.courtyard_h_mm) * 0.5:
            nearby_components.append(
                {
                    "ref": ref,
                    "footprint": comp.footprint,
                    "x_mm": round(comp.x_mm, 3),
                    "y_mm": round(comp.y_mm, 3),
                    "rotation_deg": round(comp.rotation, 1),
                    "side": "B.Cu" if comp.layer == 2 else "F.Cu",
                    "distance_mm": round(comp_dist, 3),
                }
            )
        for pad in comp.pads:
            px = pad.x_mm
            py = pad.y_mm
            dist = math.hypot(px - x_mm, py - y_mm)
            if dist <= radius_mm:
                nearby_pads.append(
                    {
                        "ref": ref,
                        "pad": pad.number,
                        "net": pad.net,
                        "x_mm": round(px, 3),
                        "y_mm": round(py, 3),
                        "size_mm": [round(pad.width_mm, 3), round(pad.height_mm, 3)],
                        "distance_mm": round(dist, 3),
                    }
                )

    nearby_vias: list[dict[str, Any]] = []
    for vx, vy, v_diam, v_net in snapshot.routed_vias:
        dist = math.hypot(vx - x_mm, vy - y_mm)
        if dist <= radius_mm:
            nearby_vias.append(
                {
                    "net": v_net,
                    "x_mm": round(vx, 3),
                    "y_mm": round(vy, 3),
                    "diameter_mm": round(v_diam, 3),
                    "distance_mm": round(dist, 3),
                }
            )

    nearby_tracks: list[dict[str, Any]] = []
    for x1, y1, x2, y2, width_mm, t_net in snapshot.routed_tracks:
        dist = _segment_point_distance_mm(x_mm, y_mm, x1, y1, x2, y2)
        if dist <= radius_mm:
            nearby_tracks.append(
                {
                    "net": t_net,
                    "start_mm": [round(x1, 3), round(y1, 3)],
                    "end_mm": [round(x2, 3), round(y2, 3)],
                    "width_mm": round(width_mm, 3),
                    "distance_mm": round(dist, 3),
                }
            )

    nearby_components.sort(key=lambda item: item["distance_mm"])
    nearby_pads.sort(key=lambda item: item["distance_mm"])
    nearby_vias.sort(key=lambda item: item["distance_mm"])
    nearby_tracks.sort(key=lambda item: item["distance_mm"])

    return {
        "center": {"x_mm": round(x_mm, 3), "y_mm": round(y_mm, 3), "radius_mm": round(radius_mm, 3)},
        "components": nearby_components[:max_items],
        "pads": nearby_pads[:max_items],
        "vias": nearby_vias[:max_items],
        "tracks": nearby_tracks[:max_items],
    }


def _summarize_drc_findings(
    drc_path: Path,
    snapshot: BoardGeometrySnapshot,
    *,
    radius_mm: float = 1.5,
    max_entries: int = 15,
) -> dict[str, Any]:
    """Summarize `drc.json` violations/unconnected items with local geometry context."""
    if not drc_path.is_file():
        return {"present": False, "violations": [], "unconnected_items": []}

    raw = json.loads(drc_path.read_text(encoding="utf-8"))

    def _convert(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for entry in entries[:max_entries]:
            items_out: list[dict[str, Any]] = []
            first_pos: tuple[float, float] | None = None
            for it in entry.get("items", []):
                pos = it.get("pos") or {}
                px = pos.get("x")
                py = pos.get("y")
                if first_pos is None and isinstance(px, (int, float)) and isinstance(py, (int, float)):
                    first_pos = (float(px), float(py))
                items_out.append(
                    {
                        "description": it.get("description", ""),
                        "pos_mm": [round(float(px), 3), round(float(py), 3)]
                        if isinstance(px, (int, float)) and isinstance(py, (int, float))
                        else None,
                    }
                )
            record: dict[str, Any] = {
                "type": entry.get("type", ""),
                "severity": entry.get("severity", ""),
                "description": entry.get("description", ""),
                "items": items_out,
            }
            if first_pos is not None:
                region = inspect_snapshot_region(
                    snapshot,
                    x_mm=first_pos[0],
                    y_mm=first_pos[1],
                    radius_mm=radius_mm,
                    max_items=8,
                )
                record["nearby"] = {
                    "pads": region["pads"],
                    "vias": region["vias"],
                    "tracks": region["tracks"],
                }
            out.append(record)
        return out

    violations = raw.get("violations") or []
    unconnected = raw.get("unconnected_items") or []
    return {
        "present": True,
        "violations_total": len(violations),
        "unconnected_total": len(unconnected),
        "violations": _convert(violations),
        "unconnected_items": _convert(unconnected),
    }


def inspect_pcb_workspace(
    workspace_dir: Path,
    *,
    ref: str | None = None,
    x_mm: float | None = None,
    y_mm: float | None = None,
    radius_mm: float = 2.5,
    include_drc: bool = False,
) -> dict[str, Any]:
    """Inspect a routed `.kicad_pcb` region and/or `drc.json` without ad-hoc `pcbnew` scripts."""
    ws = Path(workspace_dir).resolve()
    netlist_path = ws / "netlist.json"
    project_name = ws.name
    if netlist_path.is_file():
        project_name = (
            Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8"))).project
            or ws.name
        )

    pcb_file = ws / f"{project_name}.kicad_pcb"
    if not pcb_file.is_file():
        raise FileNotFoundError(f"PCB file not found: {pcb_file}. Run `pcb build` first.")

    snapshot = extract_board_geometry(pcb_file)
    result: dict[str, Any] = {
        "workspace": str(ws),
        "pcb_file": str(pcb_file),
        "board_outline": snapshot.board_outline,
        "components_count": snapshot.components_count,
        "pads_count": snapshot.pads_count,
        "nets_count": snapshot.nets_count,
        "routed_tracks_count": len(snapshot.routed_tracks),
        "routed_vias_count": len(snapshot.routed_vias),
    }

    target_x = x_mm
    target_y = y_mm
    if ref is not None:
        comp = snapshot.components.get(ref)
        if comp is None:
            raise ValueError(f"Component '{ref}' not found in {pcb_file.name}.")
        if target_x is None:
            target_x = comp.x_mm
        if target_y is None:
            target_y = comp.y_mm
        result["component"] = {
            "ref": ref,
            "footprint": comp.footprint,
            "x_mm": round(comp.x_mm, 3),
            "y_mm": round(comp.y_mm, 3),
            "rotation_deg": round(comp.rotation, 1),
            "side": "B.Cu" if comp.layer == 2 else "F.Cu",
            "pads_count": len(comp.pads),
        }

    if target_x is not None and target_y is not None:
        result["region"] = inspect_snapshot_region(
            snapshot,
            x_mm=target_x,
            y_mm=target_y,
            radius_mm=radius_mm,
        )
    elif not include_drc:
        include_drc = True

    if include_drc:
        result["drc"] = _summarize_drc_findings(
            ws / "fab" / "reports" / "drc.json",
            snapshot,
            radius_mm=min(radius_mm, 2.0),
        )

    return result
