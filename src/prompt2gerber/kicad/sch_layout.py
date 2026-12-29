"""Deterministic hierarchical KiCad schematic emitter (one sheet per functional block).

Layout convention per block sheet:
- All coordinates snapped to KiCad's 2.54 mm (100 mil) grid
- Left-to-right signal/power flow: inputs/connectors -> core ICs/regulators -> passives/outputs
- Horizontal power rail bus(es) along the top (trimmed to actual connections)
- Common horizontal `GND` bus along the bottom with collision-free column-gutter drop lanes
"""

from __future__ import annotations

import json
import re
import textwrap
import uuid
from pathlib import Path

from prompt2gerber.kicad.sexp import (
    extract_symbol_block as _extract_symbol_block,
)
from prompt2gerber.kicad.sexp import (
    find_balanced_block as _find_balanced_block,
)
from prompt2gerber.schemas import Netlist

_GRID_MM = 2.54
_EXTENDS_RE = re.compile(r'\(extends\s+"([^"]+)"\)')

_LEFT_ROLES = {
    "connector",
    "usb",
    "input",
    "protection",
    "tvs",
    "esd",
    "fuse",
    "diode",
    "switch",
    "button",
    "boot_button",
    "reset_button",
    "test_point",
    "testpoint",
    "tp",
}
_CENTER_ROLES = {
    "mcu",
    "buck",
    "ldo",
    "regulator",
    "transceiver",
    "can",
    "ic",
    "sensor",
    "oscillator",
    "crystal",
    "inductor",
}


def is_ground_net_name(name: str) -> bool:
    """Return True for primary or isolated ground net names (e.g. `GND`, `GND_ISO`, `AGND`, `GND2`)."""
    u = name.upper()
    return (
        u in {"GND", "GNDA", "GNDD", "AGND", "PGND", "DGND", "VSS"}
        or u.startswith("GND_")
        or u.endswith("_GND")
        or bool(re.fullmatch(r"GND\d+", u))
    )


def _snap(val: float) -> float:
    """Snap coordinate (mm) to KiCad's 2.54 mm schematic grid."""
    return round(round(val / _GRID_MM) * _GRID_MM, 4)


def _extract_pin_positions(symbol_block: str) -> dict[str, tuple[float, float, float]]:
    """Return `{pin_number: (x_mm, y_mm, angle_deg)}` from a `.kicad_sym` block."""
    pins: dict[str, tuple[float, float, float]] = {}
    pin_re = re.compile(r"\(pin\s+\S+\s+\S+\s*\(at\s+([-0-9.]+)\s+([-0-9.]+)\s+([-0-9.]+)\)")
    num_re = re.compile(r'\(number\s+"([^"]+)"')
    pos = 0
    while True:
        idx = symbol_block.find("(pin ", pos)
        if idx == -1:
            break
        block, end_idx = _find_balanced_block(symbol_block, idx)
        pos = end_idx
        m_at = pin_re.search(block)
        m_num = num_re.search(block)
        if m_at and m_num:
            pins[m_num.group(1)] = (float(m_at.group(1)), float(m_at.group(2)), float(m_at.group(3)))
    return pins


def _extract_pin_positions_by_unit(
    symbol_block: str,
    sym_name: str,
) -> dict[int, dict[str, tuple[float, float, float]]]:
    """Return `{unit_num: {pin_number: (x_mm, y_mm, angle_deg)}}` from a `.kicad_sym` block.

    Sub-symbols follow KiCad's `<sym_name>_<unit>_<style>` convention. Only
    shared (`style == 0`) and normal body (`style == 1`) sub-symbols are
    included so De Morgan alternates (`style >= 2`) are ignored. Common unit
    `0` pins are merged into each concrete unit `>= 1`; if no unit `>= 1`
    exists, unit `0` pins are returned under unit `1`.
    """
    sub_re = re.compile(rf'^{re.escape(sym_name)}_(\d+)_(\d+)$')
    unit_pins: dict[int, dict[str, tuple[float, float, float]]] = {}
    needle = f'(symbol "{sym_name}_'
    pos = 0
    while True:
        idx = symbol_block.find(needle, pos)
        if idx == -1:
            break
        sub_blk, end_idx = _find_balanced_block(symbol_block, idx)
        pos = end_idx
        m_name = re.match(r'\(symbol\s+"([^"]+)"', sub_blk)
        if not m_name:
            continue
        m_sub = sub_re.match(m_name.group(1))
        if not m_sub:
            continue
        unit_num = int(m_sub.group(1))
        style_num = int(m_sub.group(2))
        if style_num not in (0, 1):
            continue
        pins = _extract_pin_positions(sub_blk)
        if pins:
            unit_pins.setdefault(unit_num, {}).update(pins)

    common_pins = unit_pins.pop(0, {})
    if not unit_pins:
        if common_pins:
            return {1: common_pins}
        fallback = _extract_pin_positions(symbol_block)
        return {1: fallback} if fallback else {}

    result: dict[int, dict[str, tuple[float, float, float]]] = {}
    for u_num in sorted(unit_pins):
        merged = dict(common_pins)
        merged.update(unit_pins[u_num])
        result[u_num] = merged
    return result


def _extract_power_out_pins(symbol_block: str) -> set[str]:
    """Return pin numbers of ``power_out`` pins in a `.kicad_sym` block."""
    pins: set[str] = set()
    num_re = re.compile(r'\(number\s+"([^"]+)"')
    pos = 0
    while True:
        idx = symbol_block.find("(pin power_out ", pos)
        if idx == -1:
            break
        block, end_idx = _find_balanced_block(symbol_block, idx)
        pos = end_idx
        m_num = num_re.search(block)
        if m_num:
            pins.add(m_num.group(1))
    return pins


def _component_stage(ref: str, role: str, symbol: str) -> int:
    """Assign left (0), center (1), or right (2) stage for left-to-right flow."""
    r = role.lower().strip()
    sym = symbol.lower()
    ru = ref.upper()
    if r in _LEFT_ROLES or ru.startswith(("J", "USB", "TP", "F")):
        return 0
    if r in _CENTER_ROLES or ru.startswith(("U", "L", "Y")):
        return 1
    if "connector:" in sym or "switch:" in sym:
        return 0
    return 2


_SCH_UUID_NAMESPACE = uuid.UUID("6f8d3b20-5e1c-4c3a-9d6f-2e8a7c1b4d90")


class _SchUuidGen:
    """Deterministic UUIDv5 generator with collision-safe per-key disambiguation."""

    def __init__(self, project_name: str) -> None:
        self._project = project_name
        self._counts: dict[str, int] = {}

    def make(self, scope: str, key: str) -> str:
        full_key = f"{self._project}|{scope}|{key}"
        idx = self._counts.get(full_key, 0)
        self._counts[full_key] = idx + 1
        effective = full_key if idx == 0 else f"{full_key}#{idx}"
        return str(uuid.uuid5(_SCH_UUID_NAMESPACE, effective))


def _wire_expr(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    ugen: _SchUuidGen,
    scope: str,
) -> str:
    w_uuid = ugen.make(f"{scope}:wire", f"{x1:.2f},{y1:.2f}->{x2:.2f},{y2:.2f}")
    return (
        f"  (wire (pts (xy {x1:.2f} {y1:.2f}) (xy {x2:.2f} {y2:.2f}))\n"
        f"    (stroke (width 0) (type default))\n"
        f'    (uuid "{w_uuid}")\n'
        f"  )"
    )


def _junction_expr(x: float, y: float, *, ugen: _SchUuidGen, scope: str) -> str:
    j_uuid = ugen.make(f"{scope}:junction", f"{x:.2f},{y:.2f}")
    return f'  (junction (at {x:.2f} {y:.2f}) (diameter 0) (color 0 0 0 0) (uuid "{j_uuid}"))'


def _add_unique_junction(
    seen: set[tuple[float, float]],
    junctions: list[str],
    jx: float,
    jy: float,
    *,
    ugen: _SchUuidGen,
    scope: str,
) -> None:
    j_key = (round(jx, 2), round(jy, 2))
    if j_key not in seen:
        seen.add(j_key)
        junctions.append(_junction_expr(jx, jy, ugen=ugen, scope=scope))


def _title_block_expr(title: str, rev: str, description: str) -> str:
    safe_title = (title or "").replace('"', "'")
    safe_rev = (rev or "").replace('"', "'")
    lines = [
        "  (title_block",
        f'    (title "{safe_title}")',
        f'    (rev "{safe_rev}")',
        '    (company "prompt2gerber")',
    ]
    desc_clean = " ".join((description or "").replace('"', "'").split())
    for idx, chunk in enumerate(textwrap.wrap(desc_clean, width=64)[:4], start=1):
        lines.append(f'    (comment {idx} "{chunk}")')
    lines.append("  )")
    return "\n".join(lines)


def _global_label_expr(
    name: str,
    shape: str,
    x: float,
    y: float,
    ang: int,
    font_size: float = 1.0,
    justify: str | None = None,
    *,
    ugen: _SchUuidGen,
    scope: str,
) -> str:
    just_txt = f" (justify {justify})" if justify else ""
    gl_uuid = ugen.make(f"{scope}:glabel", f"{name}@{x:.2f},{y:.2f},{ang}")
    return (
        f'  (global_label "{name}" (shape {shape}) (at {x:.2f} {y:.2f} {ang})\n'
        f"    (effects (font (size {font_size:.2f} {font_size:.2f})){just_txt})\n"
        f'    (uuid "{gl_uuid}")\n'
        f'    (property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at {x:.2f} {y:.2f} 0)\n'
        f"      (hide yes)\n"
        f"      (effects (font (size 1.27 1.27)))\n"
        f"    )\n"
        f"  )"
    )


def write_hierarchical_schematic(
    netlist: Netlist,
    root_sch_path: Path,
    symbols_dir: Path,
) -> list[Path]:
    """Write a hierarchical KiCad schematic: root sheet + one left-to-right sub-sheet per block."""
    root_file = Path(root_sch_path).resolve()
    root_file.parent.mkdir(parents=True, exist_ok=True)
    project_stem = root_file.stem

    sch_version = "20231120"
    gen_version = "8.0"
    for sym_file in sorted(symbols_dir.glob("*.kicad_sym"))[:1]:
        head = sym_file.read_text(encoding="utf-8", errors="replace")[:200]
        m_ver = re.search(r"\(version\s+(\d+)\)", head)
        if m_ver:
            sym_ver = int(m_ver.group(1))
            if sym_ver >= 20251024:
                sch_version = "20260306"
                gen_version = "10.0"
            elif sym_ver >= 20241201:
                sch_version = "20250114"
                gen_version = "9.0"
    is_v10 = sch_version == "20260306"
    sym_v10_flags = "(body_style 1) " if is_v10 else ""
    sym_v10_pos = " (in_pos_files yes)" if is_v10 else ""
    project_name = root_file.stem
    ugen = _SchUuidGen(project_name)
    pro_file = root_file.with_suffix(".kicad_pro")
    pro_data: dict[str, object] | None = None
    root_uuid = ugen.make("root", project_name)
    if pro_file.is_file():
        try:
            loaded_pro = json.loads(pro_file.read_text(encoding="utf-8"))
            if isinstance(loaded_pro, dict):
                pro_data = loaded_pro
                existing_sheets = pro_data.get("sheets")
                if (
                    isinstance(existing_sheets, list)
                    and existing_sheets
                    and isinstance(existing_sheets[0], list)
                    and existing_sheets[0]
                    and isinstance(existing_sheets[0][0], str)
                    and existing_sheets[0][0]
                ):
                    root_uuid = existing_sheets[0][0]
        except (OSError, json.JSONDecodeError):
            pro_data = None
    pro_sheets: list[list[str]] = [[root_uuid, project_name]]

    lib_symbol_blocks: dict[str, str] = {}
    pin_positions_by_lib_id: dict[str, dict[str, tuple[float, float, float]]] = {}
    pin_positions_by_unit: dict[str, dict[int, dict[str, tuple[float, float, float]]]] = {}
    lib_cache: dict[str, str] = {}

    local_symbols_dir = root_file.parent / "libs" / "symbols"

    def _load_lib_text(lib_name: str) -> str:
        if lib_name not in lib_cache:
            local_sym_path = local_symbols_dir / f"{lib_name}.kicad_sym"
            sym_path = local_sym_path if local_sym_path.is_file() else (symbols_dir / f"{lib_name}.kicad_sym")
            lib_cache[lib_name] = (
                sym_path.read_text(encoding="utf-8", errors="replace")
                if sym_path.is_file()
                else ""
            )
        return lib_cache[lib_name]

    def _ensure_lib_symbol(lib_id: str) -> None:
        if lib_id in lib_symbol_blocks or ":" not in lib_id:
            return
        lib_name, sym_name = lib_id.split(":", 1)
        lib_text = _load_lib_text(lib_name)
        block = _extract_symbol_block(lib_text, sym_name)
        if block is None:
            return
        ext_m = _EXTENDS_RE.search(block)
        if ext_m:
            parent_name = ext_m.group(1)
            parent_id = f"{lib_name}:{parent_name}"
            _ensure_lib_symbol(parent_id)
            pin_positions_by_lib_id[lib_id] = dict(pin_positions_by_lib_id.get(parent_id, {}))
            pin_positions_by_unit[lib_id] = {
                u: dict(pm) for u, pm in pin_positions_by_unit.get(parent_id, {}).items()
            }
            parent_block = _extract_symbol_block(lib_text, parent_name) or ""
            sub_blocks: list[str] = []
            s_pos = 0
            sub_needle = f'(symbol "{parent_name}_'
            while True:
                s_idx = parent_block.find(sub_needle, s_pos)
                if s_idx == -1:
                    break
                sub_blk, s_end = _find_balanced_block(parent_block, s_idx)
                s_pos = s_end
                sub_blocks.append(
                    sub_blk.replace(f'(symbol "{parent_name}_', f'(symbol "{sym_name}_', 1)
                )
            block = re.sub(r'\(extends\s+"(?:[^"\\]|\\.)*"\)', "", block, count=1)
            if sub_blocks:
                last_paren = block.rfind(")")
                block = block[:last_paren] + "\n" + "\n".join(sub_blocks) + "\n)"
        else:
            pin_positions_by_lib_id[lib_id] = _extract_pin_positions(block)
            pin_positions_by_unit[lib_id] = _extract_pin_positions_by_unit(block, sym_name)

        lib_symbol_blocks[lib_id] = block.replace(f'(symbol "{sym_name}"', f'(symbol "{lib_id}"', 1)

    for comp in netlist.components.values():
        _ensure_lib_symbol(comp.symbol)
    _ensure_lib_symbol("power:PWR_FLAG")

    pin_to_net: dict[tuple[str, str], str] = {}
    net_blocks: dict[str, set[str]] = {}
    for net_spec in netlist.nets:
        for conn in net_spec.connections:
            pin_to_net[(conn.ref, str(conn.pin))] = net_spec.name
            blk = netlist.components[conn.ref].block if conn.ref in netlist.components else None
            net_blocks.setdefault(net_spec.name, set()).add(blk or "misc")

    block_groups: dict[str, list[str]] = {}
    for blk_id in netlist.functional_blocks:
        block_groups[blk_id] = []
    for ref, comp in sorted(netlist.components.items()):
        blk_id = comp.block if comp.block in netlist.functional_blocks else "misc"
        block_groups.setdefault(blk_id, []).append(ref)
    block_groups = {k: v for k, v in block_groups.items() if v}

    power_net_names = (
        {"GND"}
        | set(netlist.power_rails.keys())
        | {ns.name for ns in netlist.nets if is_ground_net_name(ns.name)}
    )
    inter_block_signals = {
        n for n, blks in net_blocks.items() if n not in power_net_names and len(blks) >= 2
    }

    written_files: list[Path] = []
    sheet_entries: list[str] = []
    root_labels: list[str] = []
    root_wires: list[str] = []

    cols_root = max(1, min(3, len(block_groups)))
    col_next_y: list[float] = [45.72] * cols_root
    for blk_idx, (blk_id, refs) in enumerate(block_groups.items()):
        sheet_uuid = ugen.make("sheet", blk_id)
        sub_scope = f"sheet:{blk_id}"
        safe_blk = re.sub(r"[^a-zA-Z0-9_-]+", "_", blk_id).strip("_") or f"block_{blk_idx + 1}"
        sub_filename = f"{project_stem}_{safe_blk}.kicad_sch"
        sub_path = root_file.parent / sub_filename
        blk_meta = netlist.functional_blocks.get(blk_id)
        blk_title = blk_meta.title if blk_meta else blk_id
        blk_desc = blk_meta.description if blk_meta else ""

        def _unit_pin_map(ref: str, unit_num: int) -> dict[str, tuple[float, float, float]]:
            sym = netlist.components[ref].symbol
            u_map = pin_positions_by_unit.get(sym)
            if u_map and unit_num in u_map:
                return u_map[unit_num]
            return pin_positions_by_lib_id.get(sym, {})

        stage_lists: dict[int, list[tuple[str, int]]] = {0: [], 1: [], 2: []}
        for ref in sorted(refs):
            comp = netlist.components[ref]
            stg = _component_stage(ref, comp.role, comp.symbol)
            u_map = pin_positions_by_unit.get(comp.symbol)
            units = sorted(u_map) if u_map else [1]
            for unit_num in units:
                stage_lists[stg].append((ref, unit_num))
        active_stages = [s for s in (0, 1, 2) if stage_lists[s]]

        used_power_rails = sorted(
            {
                pin_to_net[(ref, p_num)]
                for ref in refs
                for p_num in pin_positions_by_lib_id.get(netlist.components[ref].symbol, {})
                if (ref, p_num) in pin_to_net
                and pin_to_net[(ref, p_num)] in netlist.power_rails
            }
        )

        # Wrap tall stages into sub-columns (max 5 rows per column) so dense blocks fit A3
        max_per_col = 5
        columns: list[list[tuple[str, int]]] = []
        for stg in active_stages:
            s_items = stage_lists[stg]
            for start in range(0, len(s_items), max_per_col):
                columns.append(s_items[start : start + max_per_col])

        # Compute per-column half-widths and per-row Y coordinates so no symbol overlaps buses or neighbors
        col_left_ext: list[float] = []
        col_right_ext: list[float] = []
        col_lanes: list[dict[tuple[str, str], int]] = []
        for col_items in columns:
            l_ext, r_ext = 12.7, 12.7
            lanes: dict[tuple[str, str], int] = {}
            next_lane = {"L": 0, "R": 0}
            for ref, unit_num in col_items:
                pmap = _unit_pin_map(ref, unit_num)
                if pmap:
                    l_ext = max(l_ext, max(-p[0] for p in pmap.values()) + 7.62)
                    r_ext = max(r_ext, max(p[0] for p in pmap.values()) + 7.62)
                for p_num, (px_off, _py_off, _ang) in sorted(pmap.items()):
                    net_name = pin_to_net.get((ref, p_num))
                    if net_name and (net_name == "GND" or net_name in used_power_rails):
                        side = "L" if px_off < 0 else "R"
                        if (side, net_name) not in lanes:
                            lanes[(side, net_name)] = next_lane[side]
                            next_lane[side] += 1
            col_left_ext.append(_snap(l_ext + next_lane["L"] * 2.54 + 10.16))
            col_right_ext.append(_snap(r_ext + next_lane["R"] * 2.54 + 10.16))
            col_lanes.append(lanes)

        col_x: list[float] = []
        cur_x = _snap(35.56)
        x_bus_start = _snap(25.4)
        for col_idx in range(len(columns)):
            cx = _snap(cur_x + col_left_ext[col_idx])
            col_x.append(cx)
            cur_x = _snap(cx + col_right_ext[col_idx] + 10.16)

        max_rows = max((len(c) for c in columns), default=1)
        row_top_ext: list[float] = []
        row_bot_ext: list[float] = []
        for r_idx in range(max_rows):
            t_ext, b_ext = 10.16, 10.16
            for col_items in columns:
                if r_idx < len(col_items):
                    ref, unit_num = col_items[r_idx]
                    pmap = _unit_pin_map(ref, unit_num)
                    if pmap:
                        n_top = sum(1 for p in pmap.values() if round(p[2]) % 360 == 270)
                        n_bot = sum(1 for p in pmap.values() if round(p[2]) % 360 == 90)
                        t_ext = max(t_ext, max(p[1] for p in pmap.values()) + max(10.16, 2.54 * n_top + 5.08))
                        b_ext = max(b_ext, max(-p[1] for p in pmap.values()) + max(10.16, 2.54 * n_bot + 5.08))
            row_top_ext.append(_snap(t_ext))
            row_bot_ext.append(_snap(b_ext))

        rail_y_map: dict[str, float] = {}
        for r_idx, r_name in enumerate(used_power_rails):
            rail_y_map[r_name] = _snap(25.4 + r_idx * 7.62)
        bus_top_end = _snap(25.4 + max(0, len(used_power_rails) - 1) * 7.62)

        row_y: list[float] = []
        cur_y = _snap(bus_top_end + 12.70)
        for r_idx in range(max_rows):
            cy = _snap(cur_y + row_top_ext[r_idx])
            row_y.append(cy)
            cur_y = _snap(cy + row_bot_ext[r_idx] + 5.08)
        y_gnd = _snap(cur_y + 7.62)

        sub_lib_ids = {netlist.components[r].symbol for r in refs}
        sub_lib_txt = "\n".join(
            f"    {lib_symbol_blocks[lid]}" for lid in sorted(sub_lib_ids) if lid in lib_symbol_blocks
        )

        placed_symbols: list[str] = []
        sub_wires: list[str] = []
        sub_junctions: list[str] = []
        seen_junctions: set[tuple[float, float]] = set()
        sub_labels: list[str] = []
        no_connects: list[str] = []
        bus_max_x: dict[str, list[float]] = {r: [] for r in used_power_rails}
        bus_max_x["GND"] = []
        v_drops: dict[tuple[float, float], list[float]] = {}

        # Place components left-to-right by column
        for col_idx, col_items in enumerate(columns):
            cx = col_x[col_idx]
            lanes = col_lanes[col_idx]
            # Column-wide pin span so drop lanes sit strictly outside every signal stub in this column
            col_min_px = cx
            col_max_px = cx
            for ref, unit_num in col_items:
                pmap = _unit_pin_map(ref, unit_num)
                if pmap:
                    col_min_px = min(col_min_px, min(cx + p[0] for p in pmap.values()))
                    col_max_px = max(col_max_px, max(cx + p[0] for p in pmap.values()))

            for row_idx, (ref, unit_num) in enumerate(col_items):
                cy = row_y[row_idx]
                comp = netlist.components[ref]
                val = (comp.value or comp.mpn or ref).replace('"', "'")
                fp = comp.footprint.replace('"', "'")
                pin_map = _unit_pin_map(ref, unit_num)
                sym_pins_txt = "\n".join(
                    f'    (pin "{p_num}" (uuid "{ugen.make(f"{sub_scope}:pin", f"{ref}:u{unit_num}:{p_num}")}"))'
                    for p_num in sorted(pin_map)
                )
                sym_uuid = ugen.make(f"{sub_scope}:sym", f"{ref}:u{unit_num}")
                placed_symbols.append(
                    f'  (symbol (lib_id "{comp.symbol}") (at {cx:.2f} {cy:.2f} 0) (unit {unit_num})\n'
                    f'    {sym_v10_flags}(exclude_from_sim no) (in_bom yes) (on_board yes){sym_v10_pos} (dnp no) (uuid "{sym_uuid}")\n'
                    f'    (property "Reference" "{ref}" (at {cx:.2f} {cy - 7.62:.2f} 0)\n'
                    f"      (effects (font (size 1.27 1.27)))\n"
                    f"    )\n"
                    f'    (property "Value" "{val}" (at {cx:.2f} {cy + 7.62:.2f} 0)\n'
                    f"      (effects (font (size 1.27 1.27)))\n"
                    f"    )\n"
                    f'    (property "Footprint" "{fp}" (at {cx:.2f} {cy:.2f} 0)\n'
                    f"      (hide yes)\n"
                    f"      (effects (font (size 1.27 1.27)))\n"
                    f"    )\n"
                    f'    (property "Datasheet" "" (at {cx:.2f} {cy:.2f} 0)\n'
                    f"      (hide yes)\n"
                    f"      (effects (font (size 1.27 1.27)))\n"
                    f"    )\n"
                    f'    (property "Description" "" (at {cx:.2f} {cy:.2f} 0)\n'
                    f"      (hide yes)\n"
                    f"      (effects (font (size 1.27 1.27)))\n"
                    f"    )\n"
                    + (sym_pins_txt + "\n" if sym_pins_txt else "")
                    + f"    (instances\n"
                    f'      (project "{project_name}"\n'
                    f'        (path "/{root_uuid}/{sheet_uuid}"\n'
                    f'          (reference "{ref}")\n'
                    f"          (unit {unit_num})\n"
                    f"        )\n"
                    f"      )\n"
                    f"    )\n"
                    f"  )"
                )
                top_v_idx = 0
                bot_v_idx = 0
                for p_num, (px_off, py_off, _ang) in sorted(pin_map.items()):
                    px = round(cx + px_off, 2)
                    py = round(cy - py_off, 2)
                    net_name = pin_to_net.get((ref, p_num))
                    if not net_name:
                        nc_uuid = ugen.make(f"{sub_scope}:nc", f"{ref}:u{unit_num}:{p_num}@{px:.2f},{py:.2f}")
                        no_connects.append(f'  (no_connect (at {px:.2f} {py:.2f}) (uuid "{nc_uuid}"))')
                        continue

                    if round(_ang) % 360 == 270:
                        top_v_idx += 1
                        py_exit = round(py - 2.54 * top_v_idx, 2)
                        sub_wires.append(_wire_expr(px, py, px, py_exit, ugen=ugen, scope=sub_scope))
                        py = py_exit
                    elif round(_ang) % 360 == 90:
                        bot_v_idx += 1
                        py_exit = round(py + 2.54 * bot_v_idx, 2)
                        sub_wires.append(_wire_expr(px, py, px, py_exit, ugen=ugen, scope=sub_scope))
                        py = py_exit

                    side = "L" if px_off < 0 else "R"
                    stub_dir = -1.0 if side == "L" else 1.0

                    if net_name == "GND":
                        lane_k = lanes[(side, "GND")]
                        base_x = _snap(col_min_px) if side == "L" else _snap(col_max_px)
                        drop_x = _snap(base_x + stub_dir * (10.16 + lane_k * 2.54))
                        if round(px, 2) != round(drop_x, 2):
                            sub_wires.append(_wire_expr(px, py, drop_x, py, ugen=ugen, scope=sub_scope))
                        v_drops.setdefault((round(drop_x, 2), round(y_gnd, 2)), []).append(round(py, 2))
                        bus_max_x["GND"].append(drop_x)
                    elif net_name in rail_y_map:
                        ry = rail_y_map[net_name]
                        lane_k = lanes[(side, net_name)]
                        base_x = _snap(col_min_px) if side == "L" else _snap(col_max_px)
                        drop_x = _snap(base_x + stub_dir * (10.16 + lane_k * 2.54))
                        if round(px, 2) != round(drop_x, 2):
                            sub_wires.append(_wire_expr(px, py, drop_x, py, ugen=ugen, scope=sub_scope))
                        v_drops.setdefault((round(drop_x, 2), round(ry, 2)), []).append(round(py, 2))
                        bus_max_x[net_name].append(drop_x)
                    elif net_name in power_net_names:
                        if round(_ang) % 180 == 90:
                            lbl_ang = 90 if round(_ang) % 360 == 270 else 270
                            sub_labels.append(
                                _global_label_expr(
                                    net_name, "passive", px, py, lbl_ang, 1.0, "left",
                                    ugen=ugen, scope=sub_scope,
                                )
                            )
                        else:
                            stub_x = round(px + stub_dir * 2.54, 2)
                            sub_wires.append(_wire_expr(px, py, stub_x, py, ugen=ugen, scope=sub_scope))
                            lbl_ang = 180 if stub_dir < 0 else 0
                            just = "right" if stub_dir < 0 else "left"
                            sub_labels.append(
                                _global_label_expr(
                                    net_name, "passive", stub_x, py, lbl_ang, 1.0, just,
                                    ugen=ugen, scope=sub_scope,
                                )
                            )
                    elif net_name in inter_block_signals:
                        if round(_ang) % 180 == 90:
                            lbl_ang = 90 if round(_ang) % 360 == 270 else 270
                            hl_uuid = ugen.make(f"{sub_scope}:hlabel", f"{net_name}@{px:.2f},{py:.2f},{lbl_ang}")
                            sub_labels.append(
                                f'  (hierarchical_label "{net_name}" (shape bidirectional) '
                                f"(at {px:.2f} {py:.2f} {lbl_ang})\n"
                                f"    (effects (font (size 1.0 1.0)) (justify left))\n"
                                f'    (uuid "{hl_uuid}")\n'
                                f"  )"
                            )
                        else:
                            stub_x = round(px + stub_dir * 2.54, 2)
                            sub_wires.append(_wire_expr(px, py, stub_x, py, ugen=ugen, scope=sub_scope))
                            lbl_ang = 180 if stub_dir < 0 else 0
                            just = "right" if stub_dir < 0 else "left"
                            hl_uuid = ugen.make(f"{sub_scope}:hlabel", f"{net_name}@{stub_x:.2f},{py:.2f},{lbl_ang}")
                            sub_labels.append(
                                f'  (hierarchical_label "{net_name}" (shape bidirectional) '
                                f"(at {stub_x:.2f} {py:.2f} {lbl_ang})\n"
                                f"    (effects (font (size 1.0 1.0)) (justify {just}))\n"
                                f'    (uuid "{hl_uuid}")\n'
                                f"  )"
                            )
                    else:
                        if round(_ang) % 180 == 90:
                            lbl_ang = 90 if round(_ang) % 360 == 270 else 270
                            lbl_uuid = ugen.make(f"{sub_scope}:label", f"{net_name}@{px:.2f},{py:.2f},{lbl_ang}")
                            sub_labels.append(
                                f'  (label "{net_name}" (at {px:.2f} {py:.2f} {lbl_ang})\n'
                                f"    (effects (font (size 1.0 1.0)) (justify left))\n"
                                f'    (uuid "{lbl_uuid}")\n'
                                f"  )"
                            )
                        else:
                            stub_x = round(px + stub_dir * 2.54, 2)
                            sub_wires.append(_wire_expr(px, py, stub_x, py, ugen=ugen, scope=sub_scope))
                            lbl_ang = 180 if stub_dir < 0 else 0
                            just = "right" if stub_dir < 0 else "left"
                            lbl_uuid = ugen.make(f"{sub_scope}:label", f"{net_name}@{stub_x:.2f},{py:.2f},{lbl_ang}")
                            sub_labels.append(
                                f'  (label "{net_name}" (at {stub_x:.2f} {py:.2f} {lbl_ang})\n'
                                f"    (effects (font (size 1.0 1.0)) (justify {just}))\n"
                                f'    (uuid "{lbl_uuid}")\n'
                                f"  )"
                            )

        # Emit one non-overlapping vertical wire per (drop_x, bus_y) lane
        for (drop_x, bus_y), py_list in sorted(v_drops.items()):
            uniq_pys = sorted(set(py_list))
            if round(bus_y, 2) == round(y_gnd, 2):
                y_far = uniq_pys[0]
                if y_far != bus_y:
                    sub_wires.append(_wire_expr(drop_x, y_far, drop_x, bus_y, ugen=ugen, scope=sub_scope))
                for py_mid in uniq_pys[1:]:
                    if py_mid != bus_y:
                        _add_unique_junction(
                            seen_junctions, sub_junctions, drop_x, py_mid,
                            ugen=ugen, scope=sub_scope,
                        )
            else:
                y_far = uniq_pys[-1]
                if y_far != bus_y:
                    sub_wires.append(_wire_expr(drop_x, y_far, drop_x, bus_y, ugen=ugen, scope=sub_scope))
                for py_mid in uniq_pys[:-1]:
                    if py_mid != bus_y:
                        _add_unique_junction(
                            seen_junctions, sub_junctions, drop_x, py_mid,
                            ugen=ugen, scope=sub_scope,
                        )

        # Draw top power rail buses & bottom GND bus trimmed to the rightmost drop_x
        for r_name in used_power_rails:
            ry = rail_y_map[r_name]
            x_end = _snap(max(bus_max_x[r_name])) if bus_max_x[r_name] else _snap(x_bus_start + 25.4)
            sub_wires.append(_wire_expr(x_bus_start, ry, x_end, ry, ugen=ugen, scope=sub_scope))
            for dx in sorted({round(x, 2) for x in bus_max_x[r_name]}):
                if dx < round(x_end, 2):
                    _add_unique_junction(
                        seen_junctions, sub_junctions, dx, ry,
                        ugen=ugen, scope=sub_scope,
                    )
            sub_labels.append(
                _global_label_expr(
                    r_name, "passive", x_bus_start, ry, 180, 1.27, "right",
                    ugen=ugen, scope=sub_scope,
                )
            )

        gnd_end = _snap(max(bus_max_x["GND"])) if bus_max_x["GND"] else _snap(x_bus_start + 25.4)
        sub_wires.append(_wire_expr(x_bus_start, y_gnd, gnd_end, y_gnd, ugen=ugen, scope=sub_scope))
        for dx in sorted({round(x, 2) for x in bus_max_x["GND"]}):
            if dx < round(gnd_end, 2):
                _add_unique_junction(
                    seen_junctions, sub_junctions, dx, y_gnd,
                    ugen=ugen, scope=sub_scope,
                )
        sub_labels.append(
            _global_label_expr(
                "GND", "passive", x_bus_start, y_gnd, 180, 1.27, "right",
                ugen=ugen, scope=sub_scope,
            )
        )

        sub_paper = "A2" if (cur_x > 395.0 or y_gnd > 260.0) else "A3"
        sub_title_block = _title_block_expr(blk_title, netlist.version, blk_desc)
        sub_file_uuid = ugen.make("sub_file", blk_id)
        sub_content = (
            f'(kicad_sch (version {sch_version}) (generator "prompt2gerber") (generator_version "{gen_version}")\n'
            f'  (uuid "{sub_file_uuid}")\n'
            f'  (paper "{sub_paper}")\n'
            f"{sub_title_block}\n"
            f"  (lib_symbols\n{sub_lib_txt}\n  )\n"
            + "\n".join(placed_symbols)
            + ("\n" + "\n".join(sub_wires) if sub_wires else "")
            + ("\n" + "\n".join(sub_junctions) if sub_junctions else "")
            + ("\n" + "\n".join(sub_labels) if sub_labels else "")
            + ("\n" + "\n".join(no_connects) if no_connects else "")
            + "\n)\n"
        )
        sub_path.write_text(sub_content, encoding="utf-8")
        written_files.append(sub_path)

        # Root sheet box for this block (all coordinates on 2.54 mm grid)
        block_inter_sigs = sorted(
            s for s in inter_block_signals if blk_id in net_blocks.get(s, set())
        )
        col_idx = blk_idx % cols_root
        sx = _snap(30.48 + col_idx * 111.76)
        sy = _snap(col_next_y[col_idx])
        sw = _snap(66.04)
        sh = _snap(max(35.56, 12.70 + len(block_inter_sigs) * 5.08))
        col_next_y[col_idx] = _snap(sy + sh + 15.24)
        pin_lines: list[str] = []
        for s_idx, sig_name in enumerate(block_inter_sigs):
            py_pin = _snap(sy + 7.62 + s_idx * 5.08)
            px_pin = _snap(sx + sw)
            spin_uuid = ugen.make(f"root:sheet_pin:{blk_id}", sig_name)
            pin_lines.append(
                f'    (pin "{sig_name}" bidirectional (at {px_pin:.2f} {py_pin:.2f} 0)\n'
                f"      (effects (font (size 1.0 1.0)) (justify right))\n"
                f'      (uuid "{spin_uuid}")\n'
                f"    )"
            )
            stub_end = _snap(px_pin + 10.16)
            root_wires.append(_wire_expr(px_pin, py_pin, stub_end, py_pin, ugen=ugen, scope="root"))
            rlbl_uuid = ugen.make(f"root:label:{blk_id}", f"{sig_name}@{stub_end:.2f},{py_pin:.2f}")
            root_labels.append(
                f'  (label "{sig_name}" (at {stub_end:.2f} {py_pin:.2f} 0)\n'
                f"    (effects (font (size 1.0 1.0)) (justify left))\n"
                f'    (uuid "{rlbl_uuid}")\n'
                f"  )"
            )

        safe_title = blk_title.replace('"', "'")
        pro_sheets.append([sheet_uuid, safe_title])
        sheet_entries.append(
            f'  (sheet (at {sx:.2f} {sy:.2f}) (size {sw:.2f} {sh:.2f})\n'
            f'    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (stroke (width 0.1524) (type solid))\n'
            f'    (fill (color 0 0 0 0.0000))\n'
            f'    (uuid "{sheet_uuid}")\n'
            f'    (property "Sheetname" "{safe_title}" (at {sx:.2f} {sy - 2.54:.2f} 0)\n'
            f"      (effects (font (size 1.5 1.5)) (justify left bottom))\n"
            f"    )\n"
            f'    (property "Sheetfile" "{sub_filename}" (at {sx:.2f} {sy + sh + 2.54:.2f} 0)\n'
            f"      (effects (font (size 1.0 1.0)) (justify left top))\n"
            f"    )\n"
            + ("\n".join(pin_lines) + "\n" if pin_lines else "")
            + f"    (instances\n"
            f'      (project "{project_name}"\n'
            f'        (path "/{root_uuid}"\n'
            f'          (page "{blk_idx + 2}")\n'
            f"        )\n"
            f"      )\n"
            f"    )\n"
            + "  )"
        )

    # Place PWR_FLAG symbols on root sheet for power rails & GND not already driven by power_out
    power_out_pins_by_lib_id: dict[str, set[str]] = {
        lib_id: _extract_power_out_pins(blk)
        for lib_id, blk in lib_symbol_blocks.items()
    }
    nets_with_power_out: set[str] = set()
    for net_spec in netlist.nets:
        for conn in net_spec.connections:
            comp_spec = netlist.components.get(conn.ref)
            if comp_spec and str(conn.pin) in power_out_pins_by_lib_id.get(comp_spec.symbol, set()):
                nets_with_power_out.add(net_spec.name)
                break

    connected_nets = {net_spec.name for net_spec in netlist.nets if net_spec.connections}
    pwr_flag_pins = pin_positions_by_lib_id.get("power:PWR_FLAG", {"1": (0.0, 0.0, 0.0)})
    pf_off_x, pf_off_y, _ = next(iter(pwr_flag_pins.values()), (0.0, 0.0, 0.0))
    root_flags: list[str] = []
    for p_idx, p_name in enumerate(sorted((power_net_names & connected_nets) - nets_with_power_out)):
        px_c = _snap(30.48 + p_idx * 40.64)
        py_c = _snap(22.86)
        flg_ref = f"#FLG{p_idx + 1:02d}"
        flg_sym_uuid = ugen.make("root:pwr_flag", p_name)
        flg_pin_uuid = ugen.make("root:pwr_flag_pin", p_name)
        root_flags.append(
            f'  (symbol (lib_id "power:PWR_FLAG") (at {px_c:.2f} {py_c:.2f} 0) (unit 1)\n'
            f'    {sym_v10_flags}(exclude_from_sim no) (in_bom no) (on_board no){sym_v10_pos} (dnp no) (uuid "{flg_sym_uuid}")\n'
            f'    (property "Reference" "{flg_ref}" (at {px_c:.2f} {py_c - 5.08:.2f} 0)\n'
            f"      (hide yes)\n"
            f"      (effects (font (size 1.0 1.0)))\n"
            f"    )\n"
            f'    (property "Value" "PWR_FLAG" (at {px_c:.2f} {py_c + 5.08:.2f} 0)\n'
            f"      (hide yes)\n"
            f"      (effects (font (size 1.0 1.0)))\n"
            f"    )\n"
            f'    (property "Footprint" "" (at {px_c:.2f} {py_c:.2f} 0)\n'
            f"      (hide yes)\n"
            f"      (effects (font (size 1.27 1.27)))\n"
            f"    )\n"
            f'    (property "Datasheet" "" (at {px_c:.2f} {py_c:.2f} 0)\n'
            f"      (hide yes)\n"
            f"      (effects (font (size 1.27 1.27)))\n"
            f"    )\n"
            f'    (property "Description" "" (at {px_c:.2f} {py_c:.2f} 0)\n'
            f"      (hide yes)\n"
            f"      (effects (font (size 1.27 1.27)))\n"
            f"    )\n"
            f'    (pin "1" (uuid "{flg_pin_uuid}"))\n'
            f"    (instances\n"
            f'      (project "{project_name}"\n'
            f'        (path "/{root_uuid}"\n'
            f'          (reference "{flg_ref}")\n'
            f"          (unit 1)\n"
            f"        )\n"
            f"      )\n"
            f"    )\n"
            f"  )"
        )
        pin_x = round(px_c + pf_off_x, 2)
        pin_y = round(py_c - pf_off_y, 2)
        lbl_x = _snap(pin_x + 5.08)
        root_wires.append(_wire_expr(pin_x, pin_y, lbl_x, pin_y, ugen=ugen, scope="root"))
        root_labels.append(
            _global_label_expr(
                p_name,
                "bidirectional",
                lbl_x,
                pin_y,
                0,
                1.0,
                "left",
                ugen=ugen,
                scope="root",
            )
        )

    pwr_lib = f"    {lib_symbol_blocks['power:PWR_FLAG']}" if "power:PWR_FLAG" in lib_symbol_blocks else ""
    root_title_block = _title_block_expr(project_name, netlist.version, netlist.description or "")
    root_content = (
        f'(kicad_sch (version {sch_version}) (generator "prompt2gerber") (generator_version "{gen_version}")\n'
        f'  (uuid "{root_uuid}")\n'
        f'  (paper "A3")\n'
        f"{root_title_block}\n"
        f"  (lib_symbols\n{pwr_lib}\n  )\n"
        + "\n".join(root_flags)
        + ("\n" + "\n".join(sheet_entries) if sheet_entries else "")
        + ("\n" + "\n".join(root_wires) if root_wires else "")
        + ("\n" + "\n".join(root_labels) if root_labels else "")
        + '\n  (sheet_instances (path "/" (page "1")))\n'
        + "  (embedded_fonts no)\n)\n"
    )
    root_file.write_text(root_content, encoding="utf-8")
    if pro_data is not None:
        pro_data["sheets"] = pro_sheets
        pro_file.write_text(json.dumps(pro_data, indent=2) + "\n", encoding="utf-8")
    return [root_file, *written_files]
