"""SKiDL schematic compiler and `kicad-cli sch erc` runner (Pipeline 1)."""

from __future__ import annotations

import builtins
import contextlib
import json
import logging
import os
import re
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries
from prompt2gerber.kicad.indexer import _extract_symbol_block, _find_balanced_block
from prompt2gerber.kicad.sch_layout import write_hierarchical_schematic
from prompt2gerber.schemas import Netlist

logger = logging.getLogger("prompt2gerber.kicad.sch_compiler")


@dataclass(frozen=True)
class ErcReport:
    """Structured summary of `kicad-cli sch erc --format json`."""

    ok: bool
    errors_count: int
    warnings_count: int
    violations: list[dict[str, Any]] = field(default_factory=list)
    raw_report_path: Path | None = None


def _configure_skidl_env(symbols_dir: Path, footprints_dir: Path) -> None:
    """Populate KiCad library env vars before importing `skidl`."""
    for prefix in ("KICAD10", "KICAD9", "KICAD8", "KICAD"):
        os.environ.setdefault(f"{prefix}_SYMBOL_DIR", str(symbols_dir))
        os.environ.setdefault(f"{prefix}_FOOTPRINT_DIR", str(footprints_dir))


def run_sch_erc(sch_path: Path, report_path: Path) -> ErcReport:
    """Run `kicad-cli sch erc --format json` on `.kicad_sch` and parse violations."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")

    out_file = Path(report_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [
            str(kicad_cli),
            "sch",
            "erc",
            "--format",
            "json",
            "--output",
            str(out_file),
            str(Path(sch_path).resolve()),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if not out_file.is_file():
        raise RuntimeError(f"ERC report was not generated at {out_file}")

    data = json.loads(out_file.read_text(encoding="utf-8"))
    violations: list[dict[str, Any]] = []
    errors_count = 0
    warnings_count = 0

    for sheet in data.get("sheets", []):
        for v in sheet.get("violations", []):
            violations.append(v)
            sev = str(v.get("severity", "")).lower()
            if sev == "error":
                errors_count += 1
            elif sev == "warning":
                warnings_count += 1

    return ErcReport(
        ok=(errors_count == 0),
        errors_count=errors_count,
        warnings_count=warnings_count,
        violations=violations,
        raw_report_path=out_file,
    )


_PIN_AT_RE = re.compile(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)")
_PIN_NUM_RE = re.compile(r'\(number\s+"((?:[^"\\]|\\.)*)"')
_EXTENDS_RE = re.compile(r'\(extends\s+"((?:[^"\\]|\\.)*)"\)')


def _extract_pin_positions(sym_block: str) -> dict[str, tuple[float, float, float]]:
    """Return `{pin_number: (x_mm, y_mm, angle_deg)}` from a `.kicad_sym` symbol block."""
    pins: dict[str, tuple[float, float, float]] = {}
    pos = 0
    while True:
        idx = sym_block.find("(pin ", pos)
        if idx == -1:
            break
        pin_block, end_idx = _find_balanced_block(sym_block, idx)
        pos = end_idx
        at_m = _PIN_AT_RE.search(pin_block)
        num_m = _PIN_NUM_RE.search(pin_block)
        if at_m and num_m:
            pins[num_m.group(1)] = (
                float(at_m.group(1)),
                float(at_m.group(2)),
                float(at_m.group(3) or 0.0),
            )
    return pins


def _write_label_schematic_fallback(
    netlist: Netlist,
    sch_file: Path,
    symbols_dir: Path,
) -> None:
    """Emit a deterministic label-based `.kicad_sch` when `skidl.generate_schematic` fails."""
    lib_symbol_blocks: dict[str, str] = {}
    pin_positions_by_lib_id: dict[str, dict[str, tuple[float, float, float]]] = {}
    lib_cache: dict[str, str] = {}

    def _load_lib_text(lib_name: str) -> str:
        if lib_name not in lib_cache:
            sym_path = symbols_dir / f"{lib_name}.kicad_sym"
            lib_cache[lib_name] = sym_path.read_text(encoding="utf-8", errors="replace") if sym_path.is_file() else ""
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
            parent_block = _extract_symbol_block(lib_text, parent_name) or ""
            # Flatten parent's graphical/pin sub-symbols into child (KiCad .kicad_sch does not resolve extends in lib_symbols).
            sub_blocks: list[str] = []
            s_pos = 0
            sub_needle = f'(symbol "{parent_name}_'
            while True:
                s_idx = parent_block.find(sub_needle, s_pos)
                if s_idx == -1:
                    break
                sub_blk, s_end = _find_balanced_block(parent_block, s_idx)
                s_pos = s_end
                sub_blocks.append(sub_blk.replace(f'(symbol "{parent_name}_', f'(symbol "{sym_name}_', 1))
            block = re.sub(r'\(extends\s+"(?:[^"\\]|\\.)*"\)', "", block, count=1)
            if sub_blocks:
                last_paren = block.rfind(")")
                block = block[:last_paren] + "\n" + "\n".join(sub_blocks) + "\n)"
        else:
            pin_positions_by_lib_id[lib_id] = _extract_pin_positions(block)

        renamed = block.replace(f'(symbol "{sym_name}"', f'(symbol "{lib_id}"', 1)
        lib_symbol_blocks[lib_id] = renamed

    for comp in netlist.components.values():
        _ensure_lib_symbol(comp.symbol)
    _ensure_lib_symbol("power:PWR_FLAG")

    pin_to_net: dict[tuple[str, str], str] = {}
    for net_spec in netlist.nets:
        for conn in net_spec.connections:
            pin_to_net[(conn.ref, str(conn.pin))] = net_spec.name

    # Group components by functional block on a spacious A2/A3 grid.
    ordered_refs: list[str] = []
    for block_name in netlist.functional_blocks:
        for ref, comp in netlist.components.items():
            if comp.block == block_name and ref not in ordered_refs:
                ordered_refs.append(ref)
    for ref in sorted(netlist.components):
        if ref not in ordered_refs:
            ordered_refs.append(ref)

    cols = max(3, min(6, len(ordered_refs)))
    dx_mm, dy_mm = 65.0, 55.0
    origin_x, origin_y = 50.0, 50.0

    placed_symbols: list[str] = []
    labels: list[str] = []
    no_connects: list[str] = []

    for idx, ref in enumerate(ordered_refs):
        comp = netlist.components[ref]
        cx = round(origin_x + (idx % cols) * dx_mm, 2)
        cy = round(origin_y + (idx // cols) * dy_mm, 2)
        sym_uuid = str(uuid.uuid4())
        val = (comp.value or comp.mpn or ref).replace('"', "'")
        fp = comp.footprint.replace('"', "'")

        placed_symbols.append(
            f'  (symbol (lib_id "{comp.symbol}") (at {cx} {cy} 0) (unit 1)\n'
            f'    (in_bom yes) (on_board yes) (dnp no) (uuid "{sym_uuid}")\n'
            f'    (property "Reference" "{ref}" (at {cx} {cy - 8} 0)\n'
            f'      (effects (font (size 1.27 1.27)))\n'
            f'    )\n'
            f'    (property "Value" "{val}" (at {cx} {cy + 8} 0)\n'
            f'      (effects (font (size 1.27 1.27)))\n'
            f'    )\n'
            f'    (property "Footprint" "{fp}" (at {cx} {cy} 0)\n'
            f'      (effects (font (size 1.27 1.27)) hide)\n'
            f'    )\n'
            f'  )'
        )

        pin_map = pin_positions_by_lib_id.get(comp.symbol, {})
        for p_num, (px_off, py_off, _ang) in pin_map.items():
            px = round(cx + px_off, 2)
            # KiCad schematic Y-axis is inverted relative to symbol editor coordinates.
            py = round(cy - py_off, 2)
            net_name = pin_to_net.get((ref, p_num))
            if net_name:
                lbl_uuid = str(uuid.uuid4())
                labels.append(
                    f'  (global_label "{net_name}" (shape bidirectional) (at {px} {py} 0)\n'
                    f'    (effects (font (size 1.0 1.0)))\n'
                    f'    (uuid "{lbl_uuid}")\n'
                    f'  )'
                )
            else:
                no_connects.append(f'  (no_connect (at {px} {py}) (uuid "{uuid.uuid4()}"))')

    # Place PWR_FLAG symbols on power rails & GND so KiCad ERC sees driven power_in pins.
    power_net_names = {"GND"} | set(netlist.power_rails.keys())
    connected_nets = {net_spec.name for net_spec in netlist.nets if net_spec.connections}
    pwr_flag_pins = pin_positions_by_lib_id.get("power:PWR_FLAG", {"1": (0.0, 0.0, 0.0)})
    pf_off_x, pf_off_y, _ = next(iter(pwr_flag_pins.values()), (0.0, 0.0, 0.0))
    for p_idx, p_name in enumerate(sorted(power_net_names & connected_nets)):
        px_c = round(origin_x + p_idx * 20.0, 2)
        py_c = 25.0
        placed_symbols.append(
            f'  (symbol (lib_id "power:PWR_FLAG") (at {px_c} {py_c} 0) (unit 1)\n'
            f'    (in_bom no) (on_board no) (dnp no) (uuid "{uuid.uuid4()}")\n'
            f'    (property "Reference" "#FLG{p_idx + 1:02d}" (at {px_c} {py_c - 4} 0)\n'
            f'      (effects (font (size 1.0 1.0)) hide)\n'
            f'    )\n'
            f'    (property "Value" "PWR_FLAG" (at {px_c} {py_c + 4} 0)\n'
            f'      (effects (font (size 1.0 1.0)) hide)\n'
            f'    )\n'
            f'  )'
        )
        labels.append(
            f'  (global_label "{p_name}" (shape bidirectional) (at {round(px_c + pf_off_x, 2)} {round(py_c - pf_off_y, 2)} 0)\n'
            f'    (effects (font (size 1.0 1.0)))\n'
            f'    (uuid "{uuid.uuid4()}")\n'
            f'  )'
        )

    lib_syms_txt = "\n".join(f"    {blk}" for blk in lib_symbol_blocks.values())
    content = (
        f'(kicad_sch (version 20231120) (generator "prompt2gerber")\n'
        f'  (uuid "{uuid.uuid4()}")\n'
        f'  (paper "A2")\n'
        f'  (lib_symbols\n{lib_syms_txt}\n  )\n'
        + "\n".join(placed_symbols)
        + "\n"
        + "\n".join(labels)
        + "\n"
        + "\n".join(no_connects)
        + "\n)\n"
    )
    sch_file.write_text(content, encoding="utf-8")


def export_sch_svg(sch_path: Path, reports_dir: Path) -> Path | None:
    """Export schematic SVG preview via `kicad-cli sch export svg` (best-effort)."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None or not Path(sch_path).is_file():
        return None
    reports_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [str(kicad_cli), "sch", "export", "svg", "--output", str(reports_dir), str(sch_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    svgs = sorted(reports_dir.glob(f"{sch_path.stem}*.svg"))
    return svgs[0] if svgs else None


def compile_netlist_to_schematic(
    netlist: Netlist,
    workspace_dir: Path,
) -> tuple[Path, Path, ErcReport]:
    """Compile `Netlist` via SKiDL into `.net` + `.kicad_sch` and run `kicad-cli sch erc`."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")

    libs = find_kicad_libraries(kicad_cli)
    if libs.symbols_dir is None or libs.footprints_dir is None:
        raise RuntimeError("KiCad standard libraries not found. Run `prompt2gerber doctor`.")

    _configure_skidl_env(libs.symbols_dir, libs.footprints_dir)

    ws = Path(workspace_dir).resolve()
    reports_dir = ws / "fab" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    project_name = netlist.project or ws.name
    net_file = ws / f"{project_name}.net"
    sch_file = ws / f"{project_name}.kicad_sch"

    # Keep all SKiDL runtime logs/ERC artifacts inside `fab/reports/`.
    with contextlib.chdir(reports_dir):
        from skidl import (
            ERC,
            KICAD9,
            Net,
            Part,
            generate_netlist,
            lib_search_paths,
            reset,
            set_default_tool,
        )

        reset()
        set_default_tool(KICAD9)
        local_sym_dir = ws / "libs" / "symbols"
        if local_sym_dir.is_dir() and str(local_sym_dir) not in lib_search_paths[KICAD9]:
            lib_search_paths[KICAD9].insert(0, str(local_sym_dir))

        parts: dict[str, Any] = {}
        for ref, comp in netlist.components.items():
            if ":" not in comp.symbol:
                raise ValueError(
                    f"Component '{ref}' symbol '{comp.symbol}' must use 'Lib:Symbol' format."
                )
            lib_name, sym_name = comp.symbol.split(":", 1)
            part = Part(
                lib_name,
                sym_name,
                value=comp.value or comp.mpn or ref,
                footprint=comp.footprint,
                tag=ref,
            )
            part.ref = ref
            parts[ref] = part

        power_net_names = {"GND"} | set(netlist.power_rails.keys())
        skidl_nets: dict[str, Any] = {}
        for net_spec in netlist.nets:
            skidl_net = Net(net_spec.name)
            skidl_nets[net_spec.name] = skidl_net
            for conn in net_spec.connections:
                part = parts[conn.ref]
                skidl_net += part[conn.pin]

        # Attach KiCad PWR_FLAG to power rails / GND if not already driven by a power_out pin.
        pwr_flags: list[Any] = []
        for idx, p_name in enumerate(sorted(power_net_names), start=1):
            p_net = skidl_nets.get(p_name)
            if p_net is None or len(p_net.pins) == 0:
                continue
            has_power_out = any(
                any(
                    tok in getattr(getattr(pin, "func", ""), "name", str(getattr(pin, "func", ""))).upper()
                    for tok in ("PWROUT", "POWER-OUT", "PWR_OUT")
                )
                for pin in p_net.pins
            )
            if not has_power_out:
                flag = Part("power", "PWR_FLAG", tag=f"PWR_FLAG_{idx}")
                p_net += flag[1]
                pwr_flags.append(flag)

        # Mark intentionally unused non-input / non-power-in pins as NC so SKiDL ERC
        # stays clean while still flagging missing power or input connections.
        nc_net = getattr(builtins, "NC", None)
        if nc_net is not None:
            for part in parts.values():
                for pin in getattr(part, "pins", []):
                    if pin.is_connected():
                        continue
                    func_val = getattr(pin, "func", "")
                    func_str = getattr(func_val, "name", str(func_val)).upper()
                    if any(tok in func_str for tok in ("PWRIN", "POWER-IN", "PWR_IN", "INPUT", "NOCONNECT")):
                        continue
                    pin += nc_net

        ERC()
        # PWR_FLAG is a virtual ERC-only symbol with no physical footprint; remove it
        # before netlist export so SKiDL does not emit false `No footprint` errors.
        for flag in pwr_flags:
            circuit = getattr(flag, "circuit", None)
            if circuit is not None and hasattr(circuit, "rmv_parts"):
                circuit.rmv_parts(flag)
        generate_netlist(file_=str(net_file), track_abs_path=True)

    if libs.symbols_dir is not None:
        write_hierarchical_schematic(netlist, sch_file, libs.symbols_dir)

    erc_report = run_sch_erc(sch_file, reports_dir / "erc.json")
    export_sch_svg(sch_file, reports_dir)
    return net_file, sch_file, erc_report
