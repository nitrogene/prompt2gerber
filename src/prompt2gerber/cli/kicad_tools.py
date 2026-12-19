"""KiCad discovery/inspection commands (`smoke`, `search`, `pins`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.kicad.indexer import get_or_build_kicad_index, search_kicad_index
from prompt2gerber.kicad.smoke import run_smoke_test
from prompt2gerber.schemas import load_component_db
from prompt2gerber.schemas.component_db import get_cached_components_dir, load_component_catalog


def register_kicad_commands(app: typer.Typer) -> None:
    """Register `smoke`, `search`, and `pins` commands on the root Typer `app`."""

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
            tokens = [tok.lower() for tok in query.split() if tok.strip()]
            catalog_entries = list(load_component_catalog())
            cached_dir = get_cached_components_dir()
            if cached_dir.is_dir():
                cached_db = load_component_db([cached_dir])
                by_mpn_low = {str(e.get("mpn", "")).lower(): e for e in catalog_entries}
                for comp in cached_db.values():
                    by_mpn_low[comp.mpn.lower()] = {
                        "mpn": comp.mpn,
                        "manufacturer": comp.manufacturer,
                        "family": comp.family,
                        "role": comp.role,
                        "package": comp.package,
                        "footprint": comp.footprint,
                        "symbol": comp.symbol,
                        "status": "verified" if comp.reviewed_by_human else "ia_extracted",
                    }
                catalog_entries = list(by_mpn_low.values())

            matches_all = [
                entry
                for entry in catalog_entries
                if all(
                    tok
                    in (
                        f"{entry.get('mpn', '')} {entry.get('manufacturer', '')} "
                        f"{entry.get('family', '')} {entry.get('role', '')} {entry.get('package', '')}"
                    ).lower()
                    for tok in tokens
                )
            ][:limit]
            extracted = [e for e in matches_all if e.get("status") in ("verified", "ia_extracted")]
            todos = [e for e in matches_all if e.get("status") not in ("verified", "ia_extracted")]
            typer.echo(f"Component DB ({len(extracted)} matches):")
            for entry in extracted:
                st = "Verified" if entry.get("status") == "verified" else "IA Extracted"
                typer.echo(f"  - {entry.get('mpn')} [{entry.get('manufacturer')}, {st}] -> {entry.get('footprint')}")
            if todos:
                typer.echo(f"Catalog To Do ({len(todos)} unextracted — use datasheet-extract locally):")
                for entry in todos:
                    typer.echo(
                        f"  - {entry.get('mpn')} [{entry.get('manufacturer')}, {entry.get('family')}, To Do]"
                    )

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

    @app.command()
    def pins(
        symbol: Annotated[str, typer.Argument(help="KiCad symbol identifier (`Library:Symbol`).")],
        rebuild: Annotated[
            bool,
            typer.Option("--rebuild", help="Force re-parsing the symbol from `.kicad_sym`."),
        ] = False,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Emit pinout as JSON."),
        ] = False,
    ) -> None:
        """List pin numbers, names, and electrical types for a KiCad symbol (cached)."""
        import prompt2gerber.cli as cli_pkg

        try:
            pin_list = cli_pkg.get_symbol_pins(symbol, force_rebuild=rebuild)
        except (ValueError, FileNotFoundError, KeyError, RuntimeError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        if json_output:
            payload = {
                "symbol": symbol,
                "pins": [
                    {"number": p.number, "name": p.name, "type": p.pin_type}
                    for p in pin_list
                ],
            }
            typer.echo(json.dumps(payload, indent=2))
            return

        typer.echo(f"{symbol} ({len(pin_list)} pins):")
        for p in pin_list:
            typer.echo(f"  {p.number:<6} {p.name:<24} [{p.pin_type}]")
