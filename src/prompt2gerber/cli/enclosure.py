"""3D enclosure generation and interactive fit viewer (`prompt2gerber enclosure ...`)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.cli.common import require_initialized_workspace
from prompt2gerber.enclosure_ui import serve_enclosure_ui
from prompt2gerber.engines.enclosure import build_enclosure
from prompt2gerber.kicad.pcb_adapter import export_pcb_glb, extract_board_geometry
from prompt2gerber.schemas import BoardConstraints, Netlist

enclosure_app = typer.Typer(
    help="Generate 3D printable enclosures (.scad/.stl) and launch the interactive 3D fit viewer.",
    no_args_is_help=True,
)


@enclosure_app.command("build")
def enclosure_build(
    workspace: Annotated[
        Path,
        typer.Argument(help="Initialized project workspace directory."),
    ] = Path("."),
    wall_mm: Annotated[
        float,
        typer.Option("--wall", help="Enclosure wall thickness in millimeters."),
    ] = 2.0,
    clearance_mm: Annotated[
        float,
        typer.Option("--clearance", help="PCB-to-wall radial clearance in millimeters."),
    ] = 0.4,
    bottom_cavity_mm: Annotated[
        float,
        typer.Option("--bottom-cavity", help="Inner clearance below the PCB in millimeters."),
    ] = 3.0,
    top_cavity_mm: Annotated[
        float,
        typer.Option("--top-cavity", help="Minimum inner clearance above the PCB in millimeters."),
    ] = 12.0,
) -> None:
    """Generate `fab/enclosure/enclosure.scad`, `enclosure_bottom.stl`, `enclosure_top.stl`, and `pcb_preview.glb`."""
    try:
        ws = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    constraints = BoardConstraints.model_validate_json(
        (ws / "constraints.json").read_text(encoding="utf-8")
    )
    netlist = Netlist.model_validate_json((ws / "netlist.json").read_text(encoding="utf-8"))
    project_name = netlist.project or ws.name
    pcb_file = ws / f"{project_name}.kicad_pcb"

    snapshot = extract_board_geometry(pcb_file) if pcb_file.is_file() else None
    res = build_enclosure(
        ws,
        constraints,
        snapshot,
        wall_mm=wall_mm,
        clearance_mm=clearance_mm,
        bottom_cavity_mm=bottom_cavity_mm,
        top_cavity_mm=top_cavity_mm,
    )
    glb_out: Path | None = None
    if pcb_file.is_file():
        try:
            glb_out = export_pcb_glb(pcb_file, res.enclosure_dir / "pcb_preview.glb")
        except Exception:  # noqa: BLE001
            glb_out = None

    typer.echo(f"Enclosure : {res.enclosure_dir}")
    typer.echo(f"Bottom STL: {res.bottom_stl.name} (ready for 3D printing / JLCPCB)")
    typer.echo(f"Top STL   : {res.top_stl.name} (ready for 3D printing / JLCPCB)")
    typer.echo(f"OpenSCAD  : {res.scad_file.name}")
    if glb_out is not None:
        typer.echo(f"Browser3D : {glb_out.name}")
    typer.echo(f"Cutouts   : {len(res.cutouts)} edge connector window(s)")
    typer.echo("Inspect 3D fit (compact / exploded): prompt2gerber enclosure ui .")


@enclosure_app.command("ui")
def enclosure_ui(
    workspace: Annotated[
        Path,
        typer.Argument(help="Initialized project workspace directory."),
    ] = Path("."),
    host: Annotated[
        str,
        typer.Option("--host", help="Bind address for the local HTTP server."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", help="TCP port (0 picks a free ephemeral port)."),
    ] = 0,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="Do not open the web browser automatically."),
    ] = False,
) -> None:
    """Launch the interactive Three.js 3D PCB + enclosure fit viewer (compact / exploded)."""
    try:
        ws = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    serve_enclosure_ui(ws, host=host, port=port, open_browser=not no_browser)
