"""Interactive SVG hardware bring-up assistant (`prompt2gerber bringup ...`)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.bringup_ui import serve_bringup_ui
from prompt2gerber.cli.common import require_initialized_workspace

bringup_app = typer.Typer(
    help="Interactive hardware bring-up checklist and SVG probe-point viewer.",
    no_args_is_help=True,
)


@bringup_app.command("ui")
def bringup_ui(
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
    """Launch the interactive SVG hardware bring-up assistant (`docs/bringup.json` + `.kicad_pcb`)."""
    try:
        ws = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    serve_bringup_ui(ws, host=host, port=port, open_browser=not no_browser)
