"""SKiDL schematic compiler and `kicad-cli sch erc` runner (Pipeline 1)."""

from __future__ import annotations

import builtins
import contextlib
import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries
from prompt2gerber.kicad.sch_layout import is_ground_net_name, write_hierarchical_schematic
from prompt2gerber.schemas import Netlist
from prompt2gerber.schemas.component_db import (
    ComponentDefinition,
    get_builtin_symbols_dir,
    load_component_db,
)

logger = logging.getLogger("prompt2gerber.kicad.sch_compiler")


_NON_ELECTRICAL_ERC_WARNING_TYPES = frozenset({"lib_symbol_mismatch"})


@dataclass(frozen=True)
class ErcReport:
    """Structured summary of `kicad-cli sch erc --format json`."""

    ok: bool
    errors_count: int
    warnings_count: int
    violations: list[dict[str, Any]] = field(default_factory=list)
    raw_report_path: Path | None = None
    info_warnings_count: int = 0
    warning_counts_by_type: dict[str, int] = field(default_factory=dict)


def _configure_skidl_env(symbols_dir: Path, footprints_dir: Path) -> None:
    """Populate KiCad library env vars before importing `skidl`."""
    for prefix in ("KICAD10", "KICAD9", "KICAD8", "KICAD7", "KICAD6", "KICAD"):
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
        encoding="utf-8",
        errors="replace",
    )
    if not out_file.is_file():
        raise RuntimeError(f"ERC report was not generated at {out_file}")

    data = json.loads(out_file.read_text(encoding="utf-8"))
    violations: list[dict[str, Any]] = []
    errors_count = 0
    warnings_count = 0
    info_warnings_count = 0
    warning_counts_by_type: dict[str, int] = {}

    for sheet in data.get("sheets", []):
        for v in sheet.get("violations", []):
            violations.append(v)
            sev = str(v.get("severity", "")).lower()
            vtype = str(v.get("type", "")).lower()
            if sev == "error":
                errors_count += 1
            elif sev == "warning":
                warnings_count += 1
                if vtype:
                    warning_counts_by_type[vtype] = warning_counts_by_type.get(vtype, 0) + 1
                if vtype in _NON_ELECTRICAL_ERC_WARNING_TYPES:
                    info_warnings_count += 1

    return ErcReport(
        ok=(errors_count == 0),
        errors_count=errors_count,
        warnings_count=warnings_count,
        violations=violations,
        raw_report_path=out_file,
        info_warnings_count=info_warnings_count,
        warning_counts_by_type=warning_counts_by_type,
    )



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
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    svgs = sorted(reports_dir.glob(f"{sch_path.stem}*.svg"))
    return svgs[0] if svgs else None


def _map_pin_etype(raw_type: str) -> str:
    low = (raw_type or "").strip().lower()
    if low in ("power_in", "pwr_in", "powerin"):
        return "power_in"
    if low in ("power_out", "pwr_out", "powerout"):
        return "power_out"
    if low in ("output", "out"):
        return "output"
    if low in ("input", "in"):
        return "input"
    if low in ("bidirectional", "bidir", "io"):
        return "bidirectional"
    if low in ("open_collector", "open_emitter", "tri_state", "unspecified"):
        return low
    if low in ("no_connect", "nc", "noconnect"):
        return "no_connect"
    return "passive"


def _write_fallback_kicad_sym(sym_path: Path, sym_name: str, comp_def: ComponentDefinition) -> None:
    """Write or append a minimal valid KiCad `.kicad_sym` symbol from a `ComponentDefinition`."""
    pins = list(comp_def.pins)
    half = max(1, (len(pins) + 1) // 2)
    box_h = max(10.16, round((half + 1) * 2.54, 2))
    box_w = 15.24
    sym_lines = [
        f'  (symbol "{sym_name}" (in_bom yes) (on_board yes)',
        f'    (property "Reference" "U" (at 0 {box_h / 2 + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Value" "{comp_def.mpn}" (at 0 {-box_h / 2 - 2.54:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'    (property "Footprint" "{comp_def.footprint}" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))',
        f'    (symbol "{sym_name}_0_1"',
        f'      (rectangle (start {-box_w / 2:.2f} {box_h / 2:.2f}) (end {box_w / 2:.2f} {-box_h / 2:.2f}) (stroke (width 0.254) (type default)) (fill (type background)))',
        "    )",
        f'    (symbol "{sym_name}_1_1"',
    ]
    for idx, pin in enumerate(pins):
        if idx < half:
            px = -box_w / 2 - 2.54
            py = round(box_h / 2 - (idx + 1) * 2.54, 2)
            ang = 0
        else:
            px = box_w / 2 + 2.54
            py = round(box_h / 2 - (idx - half + 1) * 2.54, 2)
            ang = 180
        etype = _map_pin_etype(pin.type)
        p_name = str(pin.name).replace('"', "'")
        p_num = str(pin.number).replace('"', "'")
        sym_lines.append(
            f'      (pin {etype} line (at {px:.2f} {py:.2f} {ang}) (length 2.54) '
            f'(name "{p_name}" (effects (font (size 1.0 1.0)))) '
            f'(number "{p_num}" (effects (font (size 1.0 1.0)))))'
        )
    sym_lines.extend(["    )", "  )"])
    sym_path.parent.mkdir(parents=True, exist_ok=True)
    if sym_path.is_file():
        existing = sym_path.read_text(encoding="utf-8", errors="replace")
        if f'(symbol "{sym_name}"' in existing:
            return
        last_paren = existing.rfind(")")
        if last_paren != -1:
            sym_path.write_text(
                existing[:last_paren].rstrip() + "\n" + "\n".join(sym_lines) + "\n)\n",
                encoding="utf-8",
            )
            return
    content = ['(kicad_symbol_lib (version 20231120) (generator "prompt2gerber")', *sym_lines, ")"]
    sym_path.write_text("\n".join(content) + "\n", encoding="utf-8")


def _ensure_missing_symbols_from_db(
    netlist: Netlist,
    local_sym_dir: Path,
    stock_sym_dir: Path | None,
    workspace_dir: Path | None = None,
) -> dict[str, str]:
    """Generate local `.kicad_sym` fallbacks from `data/components/` and `libs/components/`."""
    db = load_component_db(workspace_dir=workspace_dir)
    by_key: dict[str, ComponentDefinition] = {}
    for cdef in db.values():
        by_key[cdef.mpn.lower()] = cdef
        if cdef.symbol:
            by_key[cdef.symbol.lower()] = cdef

    overrides: dict[str, str] = {}
    for ref, comp in netlist.components.items():
        if ":" not in comp.symbol:
            continue
        lib_name, sym_name = comp.symbol.split(":", 1)
        local_lib = local_sym_dir / f"{lib_name}.kicad_sym"
        if local_lib.is_file() and f'(symbol "{sym_name}"' in local_lib.read_text(encoding="utf-8", errors="replace"):
            continue
        stock_lib = (stock_sym_dir / f"{lib_name}.kicad_sym") if stock_sym_dir else None
        if (
            stock_lib is not None
            and stock_lib.is_file()
            and f'(symbol "{sym_name}"' in stock_lib.read_text(encoding="utf-8", errors="replace")
        ):
            continue
        builtin_sym_dir = get_builtin_symbols_dir()
        shared_lib = (builtin_sym_dir / f"{lib_name}.kicad_sym") if builtin_sym_dir else None
        if (
            shared_lib is not None
            and shared_lib.is_file()
            and f'(symbol "{sym_name}"' in shared_lib.read_text(encoding="utf-8", errors="replace")
        ):
            local_sym_dir.mkdir(parents=True, exist_ok=True)
            if not local_lib.is_file():
                local_lib.write_text(shared_lib.read_text(encoding="utf-8"), encoding="utf-8")
            overrides[ref] = f"{lib_name}:{sym_name}"
            continue
        matched_def = (
            by_key.get(comp.symbol.lower())
            or (by_key.get(comp.mpn.lower()) if comp.mpn else None)
            or (by_key.get(comp.value.lower()) if comp.value else None)
        )
        if matched_def is None or not matched_def.pins:
            continue
        target_lib_name = lib_name if (stock_lib is None or not stock_lib.is_file()) else f"_p2g_db_{lib_name}"
        target_path = local_sym_dir / f"{target_lib_name}.kicad_sym"
        _write_fallback_kicad_sym(target_path, sym_name, matched_def)
        overrides[ref] = f"{target_lib_name}:{sym_name}"
    return overrides


def _ensure_project_lib_tables(ws: Path) -> None:
    """Write project-local `sym-lib-table` and `fp-lib-table` for `libs/` assets."""
    sym_dir = ws / "libs" / "symbols"
    if sym_dir.is_dir():
        sym_libs = sorted(sym_dir.glob("*.kicad_sym"))
        if sym_libs:
            entries = "\n".join(
                f'  (lib (name "{p.stem}")(type "KiCad")(uri "${{KIPRJMOD}}/libs/symbols/{p.name}")(options "")(descr ""))'
                for p in sym_libs
            )
            (ws / "sym-lib-table").write_text(f"(sym_lib_table\n{entries}\n)\n", encoding="utf-8")

    fp_dir = ws / "libs" / "footprints"
    if fp_dir.is_dir():
        pretty_dirs = sorted(p for p in fp_dir.iterdir() if p.is_dir() and p.suffix == ".pretty")
        if pretty_dirs:
            entries = "\n".join(
                f'  (lib (name "{p.stem}")(type "KiCad")(uri "${{KIPRJMOD}}/libs/footprints/{p.name}")(options "")(descr ""))'
                for p in pretty_dirs
            )
            (ws / "fp-lib-table").write_text(f"(fp_lib_table\n{entries}\n)\n", encoding="utf-8")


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
        sym_overrides = _ensure_missing_symbols_from_db(
            netlist, local_sym_dir, libs.symbols_dir, workspace_dir=ws
        )
        if local_sym_dir.is_dir() and str(local_sym_dir) not in lib_search_paths[KICAD9]:
            lib_search_paths[KICAD9].insert(0, str(local_sym_dir))

        parts: dict[str, Any] = {}
        for ref, comp in netlist.components.items():
            eff_sym = sym_overrides.get(ref, comp.symbol)
            if ":" not in eff_sym:
                raise ValueError(
                    f"Component '{ref}' symbol '{eff_sym}' must use 'Lib:Symbol' format."
                )
            lib_name, sym_name = eff_sym.split(":", 1)
            part = Part(
                lib_name,
                sym_name,
                value=comp.value or comp.mpn or ref,
                footprint=comp.footprint,
                tag=ref,
            )
            part.ref = ref
            parts[ref] = part

        power_net_names = (
            {"GND"}
            | set(netlist.power_rails.keys())
            | {ns.name for ns in netlist.nets if is_ground_net_name(ns.name)}
        )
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
        eff_netlist = netlist
        if sym_overrides:
            eff_netlist = netlist.model_copy(deep=True)
            for ref, new_sym in sym_overrides.items():
                if ref in eff_netlist.components:
                    eff_netlist.components[ref].symbol = new_sym
        write_hierarchical_schematic(eff_netlist, sch_file, libs.symbols_dir)

    _ensure_project_lib_tables(ws)
    erc_report = run_sch_erc(sch_file, reports_dir / "erc.json")
    export_sch_svg(sch_file, reports_dir)
    return net_file, sch_file, erc_report
