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
        encoding="utf-8",
        errors="replace",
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
