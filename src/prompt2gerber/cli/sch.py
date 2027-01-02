"""Pipeline 1 schematic & LLM repair commands (`prompt2gerber sch ...`)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.cli.common import require_initialized_workspace
from prompt2gerber.history import append_build_history
from prompt2gerber.pipeline1 import run_pipeline1

sch_app = typer.Typer(
    help="Pipeline 1 commands (netlist.json -> SKiDL schematic -> KiCad ERC).",
    no_args_is_help=True,
)


@sch_app.command("build")
def sch_build(
    workspace: Annotated[
        Path,
        typer.Argument(help="Path to the PCB workspace containing netlist.json."),
    ] = Path("."),
    strict_reviewed: Annotated[
        bool,
        typer.Option(
            "--strict-reviewed",
            help="Fail if any component (`verification_tier=ai_extracted`) or unreviewed reference block is in netlist.json.",
        ),
    ] = False,
) -> None:
    """Run Pipeline 1 (netlist.json -> group rules -> SKiDL .kicad_sch -> KiCad ERC)."""
    try:
        workspace = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    t0 = time.monotonic()
    try:
        res = run_pipeline1(workspace, strict_reviewed=strict_reviewed)
    except Exception as exc:
        append_build_history(workspace, "sch build", "error", time.monotonic() - t0, error=str(exc))
        typer.echo(f"Error running Pipeline 1: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    append_build_history(
        workspace,
        "sch build",
        "ok" if res.erc.ok else "erc_fail",
        time.monotonic() - t0,
        details={
            "erc": {
                "ok": res.erc.ok,
                "errors": res.erc.errors_count,
                "warnings": res.erc.warnings_count,
            },
            "group_warnings": len(res.group_report.warnings),
        },
    )

    for w in res.group_report.warnings:
        typer.echo(f"[WARN] ({w.rule}) {w.message}")
    typer.echo(f"Netlist   : {res.net_file}")
    typer.echo(f"Schematic : {res.sch_file}")
    typer.echo(
        f"ERC       : {'PASS' if res.erc.ok else 'FAIL'} "
        f"(errors={res.erc.errors_count}, warnings={res.erc.warnings_count})"
    )

    if not res.erc.ok:
        raise typer.Exit(code=1)


@sch_app.command("generate")
def sch_generate(
    prompt: Annotated[str, typer.Argument(help="Natural-language hardware specification.")],
    workspace: Annotated[
        Path,
        typer.Option("--workspace", "-w", help="Target PCB workspace directory."),
    ] = Path("."),
    retries: Annotated[
        int,
        typer.Option("--retries", "-r", help="Maximum LLM repair iterations."),
    ] = 3,
) -> None:
    """Generate `netlist.json` via LLM and iteratively repair until KiCad ERC passes."""
    import prompt2gerber.cli as cli_pkg

    try:
        res = cli_pkg.generate_and_repair_netlist(
            prompt=prompt,
            workspace_dir=workspace,
            max_retries=retries,
        )
    except Exception as exc:
        typer.echo(f"Error running LLM generation: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if not res.success:
        typer.echo(f"Failed to converge after {res.iterations} attempts:", err=True)
        for err in res.errors_history:
            typer.echo(f"  - {err}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Converged in {res.iterations} iteration(s) -> {workspace / 'netlist.json'}")
    if res.erc is not None:
        typer.echo(f"ERC: PASS (errors=0, warnings={res.erc.warnings_count})")
