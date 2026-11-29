"""End-to-end smoke test: SKiDL circuit -> .kicad_pcb -> kicad-cli Gerber & SVG export."""

from __future__ import annotations

import contextlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries

_PCBNEW_SMOKE_SCRIPT = """
import sys
from pathlib import Path
import pcbnew

pcb_path = sys.argv[1]
fp_dir = Path(sys.argv[2])

board = pcbnew.BOARD()

# Add a 30mm x 20mm Edge.Cuts board outline
outline = pcbnew.PCB_SHAPE(board)
outline.SetShape(pcbnew.SHAPE_T_RECT)
outline.SetLayer(pcbnew.Edge_Cuts)
outline.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(0), pcbnew.FromMM(0)))
outline.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(30), pcbnew.FromMM(20)))
outline.SetWidth(pcbnew.FromMM(0.1))
board.Add(outline)

# Load two standard footprints
r1 = pcbnew.FootprintLoad(str(fp_dir / "Resistor_SMD.pretty"), "R_0603_1608Metric")
r1.SetReference("R1")
r1.SetValue("1k")
r1.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(10), pcbnew.FromMM(10)))
board.Add(r1)

d1 = pcbnew.FootprintLoad(str(fp_dir / "LED_SMD.pretty"), "LED_0603_1608Metric")
d1.SetReference("D1")
d1.SetValue("GREEN")
d1.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(20), pcbnew.FromMM(10)))
board.Add(d1)

# Create nets and assign to pads
for net_name in ("VCC", "SIG", "GND"):
    net = pcbnew.NETINFO_ITEM(board, net_name)
    board.Add(net)

nets = board.GetNetsByName()
r1.FindPadByNumber("1").SetNet(nets["VCC"])
r1.FindPadByNumber("2").SetNet(nets["SIG"])
d1.FindPadByNumber("1").SetNet(nets["GND"])
d1.FindPadByNumber("2").SetNet(nets["SIG"])

pcbnew.SaveBoard(pcb_path, board)
"""


@dataclass(frozen=True)
class SmokeResult:
    """Outputs produced by the end-to-end KiCad smoke test."""

    work_dir: Path
    netlist_file: Path
    pcb_file: Path
    gerbers_dir: Path
    gerber_files: list[Path]
    drill_files: list[Path]
    svg_file: Path


def _configure_skidl_env(symbols_dir: Path, footprints_dir: Path) -> None:
    """Populate KiCad library env vars before importing `skidl`."""
    for prefix in ("KICAD10", "KICAD9", "KICAD8", "KICAD"):
        os.environ.setdefault(f"{prefix}_SYMBOL_DIR", str(symbols_dir))
        os.environ.setdefault(f"{prefix}_FOOTPRINT_DIR", str(footprints_dir))


def run_smoke_test(output_dir: Path) -> SmokeResult:
    """Generate a minimal 2-part PCB with SKiDL + KiCad pcbnew and export Gerbers/SVG."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")

    kicad_python = kicad_cli.parent / ("python.exe" if os.name == "nt" else "python3")
    if not kicad_python.is_file():
        raise RuntimeError(f"KiCad bundled Python not found at {kicad_python}")

    libs = find_kicad_libraries(kicad_cli)
    if libs.symbols_dir is None or libs.footprints_dir is None:
        raise RuntimeError("KiCad standard libraries not found. Run `prompt2gerber doctor` for details.")

    _configure_skidl_env(libs.symbols_dir, libs.footprints_dir)

    work_dir = Path(output_dir).resolve()
    gerbers_dir = work_dir / "fab" / "gerbers"
    reports_dir = work_dir / "fab" / "reports"
    gerbers_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    netlist_file = work_dir / "smoke.net"
    pcb_file = work_dir / "smoke.kicad_pcb"

    # Import and run SKiDL inside work_dir so its .log/.erc/*_sklib.py files never pollute cwd.
    with contextlib.chdir(work_dir):
        from skidl import KICAD9, Net, Part, generate_netlist, reset, set_default_tool

        reset()
        set_default_tool(KICAD9)

        vcc = Net("VCC")
        gnd = Net("GND")
        sig = Net("SIG")

        r1 = Part("Device", "R", value="1k", footprint="Resistor_SMD:R_0603_1608Metric", tag="R1")
        d1 = Part("Device", "LED", value="GREEN", footprint="LED_SMD:LED_0603_1608Metric", tag="D1")

        r1[1] += vcc
        r1[2] += sig
        d1["A"] += sig
        d1["K"] += gnd

        generate_netlist(file_=str(netlist_file), track_abs_path=True)

    # Build minimal .kicad_pcb via KiCad's bundled Python (pcbnew)
    subprocess.run(
        [str(kicad_python), "-c", _PCBNEW_SMOKE_SCRIPT, str(pcb_file), str(libs.footprints_dir)],
        check=True,
        capture_output=True,
        text=True,
    )

    # Export Gerbers
    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "gerbers",
            "--output",
            f"{gerbers_dir}{os.sep}",
            "--layers",
            "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,Edge.Cuts",
            str(pcb_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    # Export Excellon drill files
    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "drill",
            "--output",
            f"{gerbers_dir}{os.sep}",
            str(pcb_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    # Export SVG preview
    svg_file = reports_dir / "smoke_preview.svg"
    subprocess.run(
        [
            str(kicad_cli),
            "pcb",
            "export",
            "svg",
            "--output",
            str(svg_file),
            "--layers",
            "F.Cu,F.SilkS,Edge.Cuts",
            str(pcb_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    gerber_files = sorted(gerbers_dir.glob("*.g*"))
    drill_files = sorted(gerbers_dir.glob("*.drl"))

    return SmokeResult(
        work_dir=work_dir,
        netlist_file=netlist_file,
        pcb_file=pcb_file,
        gerbers_dir=gerbers_dir,
        gerber_files=gerber_files,
        drill_files=drill_files,
        svg_file=svg_file,
    )
