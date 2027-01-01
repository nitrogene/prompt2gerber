"""Extract a pre-placed, pre-routed sub-circuit from a `.kicad_pcb` into a reusable KiCad 10 `.kicad_block`."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from prompt2gerber.schemas.block_db import (
    BlockComponentTemplate,
    BlockDefinition,
    BlockNetConnectionTemplate,
    BlockNetTemplate,
    BlockPortSpec,
    BlockVariantSpec,
)
from prompt2gerber.schemas.netlist import Netlist

_NET_DECL_RE = re.compile(r'\(net\s+(\d+)\s+"([^"]*)"\)')
_FP_HEADER_RE = re.compile(r'^\(footprint\s+"([^"]+)"')
_LAYER_RE = re.compile(r'\(layer\s+"([^"]+)"\)')
_AT_RE = re.compile(r"\(at\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)(?:\s+([-+]?\d+(?:\.\d+)?))?\)")
_PROP_REF_RE = re.compile(r'\(property\s+"Reference"\s+"([^"]+)"')
_PROP_VAL_RE = re.compile(r'\(property\s+"Value"\s+"([^"]*)"')
_LEGACY_REF_RE = re.compile(r'\(fp_text\s+reference\s+"?([^"\s)]+)"?')
_LEGACY_VAL_RE = re.compile(r'\(fp_text\s+value\s+"?([^"\s)]+)"?')
_PAD_NET_RE = re.compile(r'\(pad\s+"([^"]+)"[^()]*?(?:\([^()]*\)\s*)*?\(net\s+(\d+)\s+"([^"]*)"\)')
_SEG_START_RE = re.compile(r"\(start\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\)")
_SEG_END_RE = re.compile(r"\(end\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\)")
_SEG_WIDTH_RE = re.compile(r"\(width\s+([-+]?\d+(?:\.\d+)?)\)")
_SEG_NET_RE = re.compile(r'\(net\s+(?:(\d+)|"([^"]*)")\)')
_VIA_SIZE_RE = re.compile(r"\(size\s+([-+]?\d+(?:\.\d+)?)\)")
_VIA_DRILL_RE = re.compile(r"\(drill\s+([-+]?\d+(?:\.\d+)?)\)")
_VIA_LAYERS_RE = re.compile(r'\(layers\s+"([^"]+)"\s+"([^"]+)"\)')


class ExtractedBlockResult(BaseModel):
    """Summary of an extracted KiCad 10 `.kicad_block` directory."""

    block_id: str
    block_dir: str
    block_json: str
    pcb_file: str
    components_count: int
    segments_count: int
    vias_count: int
    ports: list[str] = Field(default_factory=list)
    bbox_mm: tuple[float, float]


def _iter_top_level_sexpr(text: str, head_prefixes: tuple[str, ...]) -> list[str]:
    """Return balanced top-level S-expression blocks starting with any prefix in `head_prefixes`.

    Matches a trailing whitespace delimiter (space, tab, newline) so both
    single-line `(segment ...)` and KiCad 10 multi-line `(segment\\n ...)` work.
    """
    blocks: list[str] = []
    n = len(text)
    i = 0
    in_quotes = False
    while i < n:
        ch = text[i]
        if ch == '"' and (i == 0 or text[i - 1] != "\\"):
            in_quotes = not in_quotes
            i += 1
            continue
        if not in_quotes and ch == "(":
            matched = False
            for pref in head_prefixes:
                if text.startswith(pref, i):
                    after = i + len(pref)
                    if after >= n or text[after].isspace() or text[after] in (")", "("):
                        matched = True
                        break
            if matched:
                start = i
                depth = 0
                q = False
                while i < n:
                    c = text[i]
                    if c == '"' and (i == 0 or text[i - 1] != "\\"):
                        q = not q
                    elif not q:
                        if c == "(":
                            depth += 1
                        elif c == ")":
                            depth -= 1
                            if depth == 0:
                                blocks.append(text[start : i + 1])
                                i += 1
                                break
                    i += 1
                continue
        i += 1
    return blocks


def _parse_footprint_summary(block: str) -> dict[str, Any] | None:
    hdr = _FP_HEADER_RE.match(block)
    if not hdr:
        return None
    fp_id = hdr.group(1)
    ref_m = _PROP_REF_RE.search(block) or _LEGACY_REF_RE.search(block)
    if not ref_m:
        return None
    ref = ref_m.group(1).strip()
    val_m = _PROP_VAL_RE.search(block) or _LEGACY_VAL_RE.search(block)
    val = val_m.group(1).strip() if val_m else ref
    layer_m = _LAYER_RE.search(block)
    layer = layer_m.group(1) if layer_m else "F.Cu"
    at_m = _AT_RE.search(block)
    x, y, rot = (
        (float(at_m.group(1)), float(at_m.group(2)), float(at_m.group(3) or 0.0))
        if at_m
        else (0.0, 0.0, 0.0)
    )
    pad_nets: dict[str, str] = {}
    for pm in _PAD_NET_RE.finditer(block):
        if pm.group(3).strip():
            pad_nets[pm.group(1).strip()] = pm.group(3).strip()
    return {
        "ref": ref,
        "value": val,
        "footprint": fp_id,
        "layer": layer,
        "x": x,
        "y": y,
        "rot": rot,
        "pad_nets": pad_nets,
    }


def extract_block_from_pcb(
    pcb_path: Path,
    *,
    refs: list[str],
    block_id: str,
    dest_dir: Path,
    netlist_path: Path | None = None,
    ports: list[str] | None = None,
    description: str | None = None,
    margin_mm: float = 2.5,
) -> ExtractedBlockResult:
    """Extract selected `refs` and their local copper tracks/vias from a `.kicad_pcb` into a `.kicad_block`."""
    if not pcb_path.is_file():
        raise FileNotFoundError(f"PCB file not found: {pcb_path}")
    clean_refs = [r.strip() for r in refs if r.strip()]
    if not clean_refs:
        raise ValueError("Provide at least one component designator in `refs`.")

    clean_id = block_id.strip().strip("/")
    if "/" not in clean_id:
        raise ValueError(f"block_id must use '<family>/<name>' format (got '{block_id}').")
    family, name = (part.strip() for part in clean_id.split("/", 1))
    if not family or not name:
        raise ValueError(f"Invalid block_id '{block_id}'.")

    pcb_text = pcb_path.read_text(encoding="utf-8")
    net_id_to_name: dict[int, str] = {
        int(m.group(1)): m.group(2) for m in _NET_DECL_RE.finditer(pcb_text)
    }

    # Parse footprints
    selected_fps: dict[str, dict[str, Any]] = {}
    for fp_block in _iter_top_level_sexpr(pcb_text, ("(footprint",)):
        info = _parse_footprint_summary(fp_block)
        if info is not None and info["ref"] in clean_refs:
            selected_fps[info["ref"]] = info

    missing_refs = [r for r in clean_refs if r not in selected_fps]
    if missing_refs:
        raise ValueError(
            f"Component(s) not found in {pcb_path.name}: {', '.join(missing_refs)}."
        )

    # Origin = anchor component (first ref in `refs`)
    anchor = selected_fps[clean_refs[0]]
    ox, oy = float(anchor["x"]), float(anchor["y"])

    xs = [float(fp["x"]) for fp in selected_fps.values()]
    ys = [float(fp["y"]) for fp in selected_fps.values()]
    x_min, x_max = min(xs) - margin_mm, max(xs) + margin_mm
    y_min, y_max = min(ys) - margin_mm, max(ys) + margin_mm
    bbox_w = round(max(4.0, (x_max - x_min) + 2.0), 2)
    bbox_h = round(max(4.0, (y_max - y_min) + 2.0), 2)

    # Load optional netlist.json for exact symbols, MPNs, roles, and external port detection
    netlist: Netlist | None = None
    if netlist_path is not None and netlist_path.is_file():
        netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))

    ref_set = set(clean_refs)
    sub_nets: dict[str, list[dict[str, str]]] = {}
    external_nets: set[str] = set()
    net_classes: dict[str, str] = {}

    if netlist is not None:
        for net in netlist.nets:
            in_conns = [
                {"ref": c.ref, "pin": str(c.pin)}
                for c in net.connections
                if c.ref in ref_set
            ]
            if not in_conns:
                continue
            sub_nets[net.name] = in_conns
            if net.net_class:
                net_classes[net.name] = net.net_class
            has_external = any(c.ref not in ref_set for c in net.connections)
            if has_external or net.name.upper() == "GND" or net.name in netlist.power_rails:
                external_nets.add(net.name)
    else:
        for ref in clean_refs:
            for pin, nname in sorted(selected_fps[ref]["pad_nets"].items()):
                sub_nets.setdefault(nname, []).append({"ref": ref, "pin": pin})
                if nname.upper() == "GND":
                    external_nets.add(nname)

    if ports is not None:
        port_names = {p.strip() for p in ports if p.strip()}
    else:
        port_names = set(external_nets)
        if not port_names:
            # Expose all nets if we have no external context
            port_names = set(sub_nets.keys())

    # Collect copper segments and vias inside the sub-circuit bounding box
    used_net_names: set[str] = set(sub_nets.keys())
    extracted_segments: list[tuple[float, float, float, float, float, str, str]] = []
    extracted_vias: list[tuple[float, float, float, float, str, str, str]] = []

    def _in_box(px: float, py: float) -> bool:
        return x_min <= px <= x_max and y_min <= py <= y_max

    for seg_block in _iter_top_level_sexpr(pcb_text, ("(segment",)):
        sm = _SEG_START_RE.search(seg_block)
        em = _SEG_END_RE.search(seg_block)
        wm = _SEG_WIDTH_RE.search(seg_block)
        lm = _LAYER_RE.search(seg_block)
        nm = _SEG_NET_RE.search(seg_block)
        if not (sm and em and wm and lm and nm):
            continue
        nname = (
            net_id_to_name.get(int(nm.group(1)), "")
            if nm.group(1) is not None
            else (nm.group(2) or "")
        )
        if not nname or (used_net_names and nname not in used_net_names):
            continue
        sx, sy = float(sm.group(1)), float(sm.group(2))
        ex, ey = float(em.group(1)), float(em.group(2))
        if _in_box(sx, sy) and _in_box(ex, ey):
            extracted_segments.append(
                (
                    round(sx - ox, 4),
                    round(sy - oy, 4),
                    round(ex - ox, 4),
                    round(ey - oy, 4),
                    float(wm.group(1)),
                    lm.group(1),
                    nname,
                )
            )
            used_net_names.add(nname)

    for via_block in _iter_top_level_sexpr(pcb_text, ("(via",)):
        am = _AT_RE.search(via_block)
        szm = _VIA_SIZE_RE.search(via_block)
        dm = _VIA_DRILL_RE.search(via_block)
        lm = _VIA_LAYERS_RE.search(via_block)
        nm = _SEG_NET_RE.search(via_block)
        if not (am and szm and dm and lm and nm):
            continue
        nname = (
            net_id_to_name.get(int(nm.group(1)), "")
            if nm.group(1) is not None
            else (nm.group(2) or "")
        )
        if not nname or (used_net_names and nname not in used_net_names):
            continue
        vx, vy = float(am.group(1)), float(am.group(2))
        if _in_box(vx, vy):
            extracted_vias.append(
                (
                    round(vx - ox, 4),
                    round(vy - oy, 4),
                    float(szm.group(1)),
                    float(dm.group(1)),
                    lm.group(1),
                    lm.group(2),
                    nname,
                )
            )
            used_net_names.add(nname)

    # Build local net ID table
    sorted_net_names = sorted(used_net_names | set(sub_nets.keys()))
    local_net_ids = {nname: idx for idx, nname in enumerate(sorted_net_names, start=1)}

    # Assemble `default.kicad_pcb`
    pcb_lines = [
        "(kicad_pcb",
        "  (version 20240108)",
        '  (generator "prompt2gerber")',
        '  (generator_version "0.2")',
        "  (general (thickness 1.6))",
        "  (layers",
        '    (0 "F.Cu" signal)',
        '    (31 "B.Cu" signal)',
        '    (44 "Edge.Cuts" user)',
        "  )",
        '  (net 0 "")',
    ]
    for nname, nid in local_net_ids.items():
        pcb_lines.append(f'  (net {nid} "{nname}")')
    pcb_lines.append("")

    for ref in clean_refs:
        fp = selected_fps[ref]
        rx = round(float(fp["x"]) - ox, 4)
        ry = round(float(fp["y"]) - oy, 4)
        rot = round(float(fp["rot"]), 2)
        pcb_lines.extend(
            [
                f'  (footprint "{fp["footprint"]}" (layer "{fp["layer"]}") (at {rx:g} {ry:g} {rot:g})',
                f'    (property "Reference" "{ref}")',
                f'    (property "Value" "{fp["value"]}")',
                "  )",
            ]
        )

    if extracted_segments:
        pcb_lines.append("")
        for sx, sy, ex, ey, w, layer, nname in extracted_segments:
            nid = local_net_ids[nname]
            pcb_lines.append(
                f'  (segment (start {sx:g} {sy:g}) (end {ex:g} {ey:g}) (width {w:g}) '
                f'(layer "{layer}") (net {nid}) (locked yes))'
            )

    if extracted_vias:
        pcb_lines.append("")
        for vx, vy, sz, dr, l1, l2, nname in extracted_vias:
            nid = local_net_ids[nname]
            pcb_lines.append(
                f'  (via (at {vx:g} {vy:g}) (size {sz:g}) (drill {dr:g}) '
                f'(layers "{l1}" "{l2}") (net {nid}) (locked yes))'
            )
    pcb_lines.append(")")

    # Build BlockDefinition (`block.json`)
    comp_templates: list[BlockComponentTemplate] = []
    for ref in clean_refs:
        fp = selected_fps[ref]
        nl_comp = netlist.components.get(ref) if netlist is not None else None
        comp_templates.append(
            BlockComponentTemplate(
                local_ref=ref,
                symbol=nl_comp.symbol if nl_comp is not None else "Device:R",
                footprint=str(fp["footprint"]),
                value=str(nl_comp.value) if nl_comp is not None and nl_comp.value else str(fp["value"]),
                mpn=nl_comp.mpn if nl_comp is not None else None,
                role=nl_comp.role if nl_comp is not None else "component",
            )
        )

    block_ports = [
        BlockPortSpec(
            name=pname,
            description=f"Extracted external port '{pname}'",
            required=True,
            direction="power_in" if pname.upper() == "GND" else "bidirectional",
            default_net="GND" if pname.upper() == "GND" else None,
            net_class=net_classes.get(pname),
        )
        for pname in sorted(port_names)
    ]

    block_nets = [
        BlockNetTemplate(
            name=nname,
            port=nname if nname in port_names else None,
            net_class=net_classes.get(nname),
            connections=[
                BlockNetConnectionTemplate(ref=c["ref"], pin=c["pin"])
                for c in sub_nets.get(nname, [])
            ],
        )
        for nname in sorted_net_names
    ]

    block_def = BlockDefinition(
        id=f"{family}/{name}",
        family=family,
        name=name,
        description=description or f"Extracted reference circuit block from {pcb_path.name} ({', '.join(clean_refs)})",
        keywords=[family, name, *(c.mpn.lower() for c in comp_templates if c.mpn)],
        source=f"Extracted from {pcb_path.name}",
        kb_rules=["stackup-003"],
        reviewed_by_human=False,
        bbox_mm=(bbox_w, bbox_h),
        ports=block_ports,
        components=comp_templates,
        nets=block_nets,
        variants={
            "default": BlockVariantSpec(
                pcb_file="default.kicad_pcb",
                min_layers=2,
                preferred_layers=[2, 4],
                layer_roles={"F.Cu": "TOP_SIG", "B.Cu": "BOT_SIG"},
                require_adjacent_gnd=True,
                allow_bottom_flip=True,
                description="Extracted pre-placed, pre-routed layout snippet",
            )
        },
    )

    out_block_dir = dest_dir / f"{family}.kicad_blocks" / f"{name}.kicad_block"
    out_block_dir.mkdir(parents=True, exist_ok=True)
    out_pcb = out_block_dir / "default.kicad_pcb"
    out_json = out_block_dir / "block.json"

    out_pcb.write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
    out_json.write_text(
        json.dumps(block_def.model_dump(mode="json", exclude_none=True, exclude={"block_dir"}), indent=2) + "\n",
        encoding="utf-8",
    )

    return ExtractedBlockResult(
        block_id=block_def.id,
        block_dir=str(out_block_dir),
        block_json=str(out_json),
        pcb_file=str(out_pcb),
        components_count=len(comp_templates),
        segments_count=len(extracted_segments),
        vias_count=len(extracted_vias),
        ports=[p.name for p in block_ports],
        bbox_mm=(bbox_w, bbox_h),
    )
