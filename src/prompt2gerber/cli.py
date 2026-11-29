"""Command-line interface for prompt2gerber."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber import __version__
from prompt2gerber.doctor import run_doctor
from prompt2gerber.engines.freerouting.jre_manager import (
    clean_runtime_cache,
    get_default_runtime_dir,
)
from prompt2gerber.kicad.indexer import get_or_build_kicad_index, search_kicad_index
from prompt2gerber.kicad.smoke import run_smoke_test
from prompt2gerber.scaffolder import AGENT_ADAPTERS, scaffold_project
from prompt2gerber.schemas import load_component_db

app = typer.Typer(
    name="prompt2gerber",
    help="CLI-first toolchain and AI-agent scaffolder turning prompts into KiCad PCB Gerbers.",
)
cache_app = typer.Typer(help="Manage prompt2gerber local runtime cache.", no_args_is_help=True)
app.add_typer(cache_app, name="cache")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"prompt2gerber {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the prompt2gerber version and exit.",
        ),
    ] = False,
    init: Annotated[
        Path | None,
        typer.Option(
            "--init",
            help="Scaffold a new standalone KiCad PCB workspace at the given directory.",
        ),
    ] = None,
    agent: Annotated[
        str,
        typer.Option(
            "--agent",
            help=f"Target AI agent adapter ({', '.join(sorted(AGENT_ADAPTERS))}).",
        ),
    ] = "antigravity",
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite existing files when initializing a non-empty directory.",
        ),
    ] = False,
) -> None:
    """prompt2gerber CLI root."""
    if ctx.invoked_subcommand is not None:
        return

    if init is not None:
        try:
            project_root, agent_file = scaffold_project(init, agent=agent, force=force)
        except (ValueError, FileExistsError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Initialized PCB workspace: {project_root}")
        typer.echo(f"Agent adapter ({agent}): {agent_file}")
        raise typer.Exit()

    typer.echo(ctx.get_help())


@app.command()
def doctor(
    setup: bool = typer.Option(
        False,
        "--setup",
        help="Download and cache missing portable runtimes (JRE 25 + FreeRouting JAR).",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit audit results as JSON.",
    ),
) -> None:
    """Audit local dependencies (Python, skidl, kicad-cli, KiCad libraries, Java, FreeRouting)."""
    results = run_doctor(setup_freerouting=setup)
    all_ok = all(item.ok for item in results)

    if json_output:
        typer.echo(json.dumps({"ok": all_ok, "checks": [item.to_dict() for item in results]}, indent=2))
    else:
        for item in results:
            status = "[OK]" if item.ok else "[MISSING]"
            typer.echo(f"{status:<9} {item.name:<16} {item.detail}")
            if item.hint:
                typer.echo(f"          hint: {item.hint}")

    if not all_ok:
        raise typer.Exit(code=1)


@cache_app.command("path")
def cache_path() -> None:
    """Print the local runtime cache directory path."""
    typer.echo(str(get_default_runtime_dir()))


@cache_app.command("clean")
def cache_clean() -> None:
    """Remove cached portable runtimes (JRE 25 and FreeRouting JAR)."""
    removed, target_dir = clean_runtime_cache()
    if removed:
        typer.echo(f"Removed cache directory: {target_dir}")
    else:
        typer.echo(f"Cache directory already clean: {target_dir}")


@app.command()
def smoke(
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Output directory for the smoke test PCB and Gerber artifacts.",
        ),
    ] = Path("smoke_output"),
) -> None:
    """Run an end-to-end SKiDL -> .kicad_pcb -> kicad-cli Gerber/SVG smoke test."""
    result = run_smoke_test(output)
    typer.echo(f"Netlist : {result.netlist_file}")
    typer.echo(f"PCB     : {result.pcb_file}")
    typer.echo(f"Gerbers : {len(result.gerber_files)} files in {result.gerbers_dir}")
    typer.echo(f"Drills  : {len(result.drill_files)} files in {result.gerbers_dir}")
    typer.echo(f"SVG     : {result.svg_file}")


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search terms (e.g. 'esp32', '0603', 'can').")],
    kind: Annotated[
        str,
        typer.Option("--kind", "-k", help="Filter kind: all, symbols, footprints, or db."),
    ] = "all",
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="Maximum matches per category."),
    ] = 15,
    rebuild: Annotated[
        bool,
        typer.Option("--rebuild", help="Force rebuilding the lazy KiCad index cache."),
    ] = False,
) -> None:
    """Search standard KiCad symbols/footprints (lazy-cached) and local component DB."""
    if kind in ("all", "db"):
        db = load_component_db()
        tokens = [tok.lower() for tok in query.split() if tok.strip()]
        db_matches = [
            comp
            for comp in db.values()
            if all(
                tok in f"{comp.mpn} {comp.manufacturer} {comp.role} {comp.package}".lower()
                for tok in tokens
            )
        ][:limit]
        typer.echo(f"Component DB ({len(db_matches)} matches):")
        for comp in db_matches:
            typer.echo(f"  - {comp.mpn} [{comp.manufacturer}] -> {comp.footprint}")

    if kind in ("all", "symbols", "footprints"):
        index = get_or_build_kicad_index(force_rebuild=rebuild)
        matches = search_kicad_index(index, query=query, kind=kind, limit=limit)
        if "symbols" in matches:
            typer.echo(f"KiCad Symbols ({len(matches['symbols'])} shown):")
            for sym in matches["symbols"]:
                typer.echo(f"  - {sym}")
        if "footprints" in matches:
            typer.echo(f"KiCad Footprints ({len(matches['footprints'])} shown):")
            for fp in matches["footprints"]:
                typer.echo(f"  - {fp}")
