"""Reference circuit block catalog CLI (`prompt2gerber blocks list/search/show`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from prompt2gerber.schemas.block_db import (
    BlockDefinition,
    load_block_db,
    resolve_block,
    search_block_catalog,
)

blocks_app = typer.Typer(
    help="Browse and inspect pre-placed, pre-routed KiCad 10 reference circuit blocks.",
    no_args_is_help=True,
)


def format_block_show_payload(block: BlockDefinition) -> dict[str, Any]:
    """Build a structured JSON payload for `blocks show` and MCP `blocks_show`."""
    example_ports = {
        p.name: (p.default_net or (f"NET_{p.name}" if p.name not in ("VIN", "VOUT", "GND") else p.name))
        for p in block.ports
        if p.required
    }
    example_params = {p.name: p.default for p in block.params if p.default is not None}
    return {
        "id": block.id,
        "family": block.family,
        "name": block.name,
        "description": block.description,
        "keywords": block.keywords,
        "source": block.source,
        "kb_rules": block.kb_rules,
        "reviewed_by_human": block.reviewed_by_human,
        "calculator": block.calculator,
        "min_layers": block.min_layers,
        "bbox_mm": list(block.bbox_mm) if block.bbox_mm else None,
        "ports": [p.model_dump(exclude_none=True) for p in block.ports],
        "params": [p.model_dump(exclude_none=True) for p in block.params],
        "variants": {k: v.model_dump(exclude_none=True) for k, v in block.variants.items()},
        "components_count": len(block.components),
        "example_netlist_entry": {
            "id": f"{block.name.upper()}_1",
            "block": block.id,
            "params": example_params,
            "ports": example_ports,
            "side": "top",
        },
    }


@blocks_app.command("list")
def blocks_list(
    family: Annotated[
        str | None,
        typer.Option("--family", "-f", help="Filter by block family (e.g. power)."),
    ] = None,
    max_layers: Annotated[
        int | None,
        typer.Option("--max-layers", help="Only list blocks compatible with at most N copper layers."),
    ] = None,
    workspace: Annotated[
        Path | None,
        typer.Option("--workspace", "-w", help="Workspace directory to include libs/blocks/ overrides."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """List available reference circuit blocks."""
    results = search_block_catalog(
        query="",
        family=family,
        max_layers=max_layers,
        workspace_dir=workspace,
    )
    if as_json:
        typer.echo(json.dumps(results, indent=2))
        return
    if not results:
        typer.echo("No reference blocks matched.")
        return
    for item in results:
        ports_str = ", ".join(item["ports"])
        vars_str = "/".join(item["variants"])
        bbox = item.get("bbox_mm")
        size_str = f" [{bbox[0]:g}x{bbox[1]:g}mm]" if bbox else ""
        typer.echo(
            f"- {item['id']} (min {item['min_layers']}L, variants: {vars_str}){size_str}\n"
            f"  {item['description']}\n"
            f"  Ports: {ports_str}"
        )


@blocks_app.command("search")
def blocks_search(
    query: Annotated[str, typer.Argument(help="Search keywords (e.g. 'buck 3a tps54331').")],
    family: Annotated[str | None, typer.Option("--family", "-f", help="Filter by family.")] = None,
    max_layers: Annotated[int | None, typer.Option("--max-layers", help="Max copper layers.")] = None,
    workspace: Annotated[Path | None, typer.Option("--workspace", "-w", help="Workspace directory.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Search reference blocks by keyword, family, or layer count."""
    results = search_block_catalog(
        query=query,
        family=family,
        max_layers=max_layers,
        workspace_dir=workspace,
    )
    if as_json:
        typer.echo(json.dumps(results, indent=2))
        return
    if not results:
        typer.echo(f"No reference blocks matched query '{query}'.")
        return
    for item in results:
        typer.echo(f"- {item['id']} (min {item['min_layers']}L): {item['description']}")


@blocks_app.command("show")
def blocks_show(
    block_id: Annotated[str, typer.Argument(help="Block id or short name (e.g. 'power/tps54331_buck').")],
    workspace: Annotated[Path | None, typer.Option("--workspace", "-w", help="Workspace directory.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Show full ports, parameters, variants, and `netlist.json` snippet for a reference block."""
    db = load_block_db(workspace_dir=workspace)
    block = resolve_block(block_id, block_db=db)
    if block is None:
        typer.echo(f"Reference block not found: {block_id}", err=True)
        raise typer.Exit(code=1)

    payload = format_block_show_payload(block)
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return

    typer.echo(f"{block.id} — {block.description}")
    if block.source:
        typer.echo(f"Source   : {block.source}")
    if block.kb_rules:
        typer.echo(f"KB Rules : {', '.join(block.kb_rules)}")
    typer.echo(f"Variants : {', '.join(f'{k} (min {v.min_layers}L)' for k, v in block.variants.items())}")
    typer.echo("Ports:")
    for p in block.ports:
        req = "required" if p.required else "optional"
        typer.echo(f"  - {p.name} ({p.direction}, {req}): {p.description}")
    if block.params:
        typer.echo("Params:")
        for prm in block.params:
            unit = f" {prm.unit}" if prm.unit else ""
            bounds = (
                f" [{prm.min}..{prm.max}{unit}]"
                if prm.min is not None and prm.max is not None
                else ""
            )
            typer.echo(f"  - {prm.name} = {prm.default}{unit}{bounds}: {prm.description}")
    typer.echo("\nExample netlist.json `blocks` entry:")
    typer.echo(json.dumps(payload["example_netlist_entry"], indent=2))


@blocks_app.command("extract")
def blocks_extract(
    pcb_path: Annotated[Path, typer.Argument(help="Path to the source `.kicad_pcb` board.")],
    refs: Annotated[
        str,
        typer.Option("--refs", "-r", help="Comma-separated component designators to extract (e.g. 'U1,C1,C2')."),
    ],
    block_id: Annotated[
        str,
        typer.Option("--id", help="Target block ID in '<family>/<name>' format (e.g. 'power/my_ldo')."),
    ],
    netlist: Annotated[
        Path | None,
        typer.Option("--netlist", "-n", help="Optional `netlist.json` to preserve exact symbols, MPNs, and ports."),
    ] = None,
    ports: Annotated[
        str | None,
        typer.Option("--ports", help="Optional comma-separated external port net names (auto-detected if omitted)."),
    ] = None,
    dest: Annotated[
        Path,
        typer.Option("--dest", "-d", help="Destination blocks directory (e.g. 'libs/blocks' or 'data/blocks')."),
    ] = Path("libs/blocks"),
    description: Annotated[
        str | None,
        typer.Option("--description", help="Optional human-readable block description."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit extraction summary as JSON.")] = False,
) -> None:
    """Extract a pre-placed, pre-routed sub-circuit from a `.kicad_pcb` into a reusable `.kicad_block`."""
    from prompt2gerber.engines.block_extractor import extract_block_from_pcb

    ref_list = [r.strip() for r in refs.split(",") if r.strip()]
    port_list = [p.strip() for p in ports.split(",") if p.strip()] if ports else None
    try:
        res = extract_block_from_pcb(
            pcb_path,
            refs=ref_list,
            block_id=block_id,
            dest_dir=dest,
            netlist_path=netlist,
            ports=port_list,
            description=description,
        )
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(json.dumps(res.model_dump(mode="json"), indent=2))
        return
    typer.echo(
        f"Extracted block '{res.block_id}' -> {res.block_dir} "
        f"({res.components_count} comps, {res.segments_count} tracks, {res.vias_count} vias, "
        f"ports={', '.join(res.ports) or '-'})"
    )
