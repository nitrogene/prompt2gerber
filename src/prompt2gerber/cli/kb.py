"""Knowledge base query commands (`prompt2gerber kb ...`)."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from prompt2gerber.kb import get_kb_rule, list_kb_rules, search_kb

kb_app = typer.Typer(
    help="Query the curated PCB design knowledge base (rules, thresholds, and sources).",
    no_args_is_help=True,
)


@kb_app.command("list")
def kb_list(
    topic: Annotated[
        str | None,
        typer.Option("--topic", "-t", help="Filter by topic (e.g. rules, stackup, bga-fanout, power, si-emc, dfm-assembly, interfaces-esd, calibration)."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """List curated PCB design rules."""
    items = list_kb_rules(topic=topic)
    if as_json:
        typer.echo(json.dumps(items, indent=2))
        return
    if not items:
        typer.echo("No matching knowledge base rules found.")
        return
    for item in items:
        typer.echo(f"{item['rule_id']:12s} [{item['topic']}] {item['title']}")


@kb_app.command("show")
def kb_show(
    rule_id: Annotated[str, typer.Argument(help="Rule ID to inspect (e.g. rules-003, stackup-001).")],
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Display full details, numeric thresholds, and provenance for a rule ID."""
    entry = get_kb_rule(rule_id.strip())
    if entry is None:
        typer.echo(f"Unknown rule_id: '{rule_id}'", err=True)
        raise typer.Exit(code=1)
    if as_json:
        typer.echo(json.dumps(entry, indent=2))
        return
    typer.echo(f"[{entry['rule_id']}] {entry['title']}")
    typer.echo(f"Standard : {entry['standard']}")
    if entry.get("source_url"):
        typer.echo(f"Source   : {entry['source_url']}")
    if entry.get("thresholds"):
        typer.echo(f"Thresholds: {json.dumps(entry['thresholds'])}")
    if entry.get("markdown"):
        typer.echo("")
        typer.echo(entry["markdown"])


@kb_app.command("search")
def kb_search(
    query: Annotated[str, typer.Argument(help="Keywords to search in the knowledge base.")],
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Max results.")] = 10,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Search knowledge base rules by keyword."""
    hits = search_kb(query, limit=limit)
    if as_json:
        typer.echo(json.dumps(hits, indent=2))
        return
    if not hits:
        typer.echo(f"No knowledge base rules matching '{query}'.")
        return
    for hit in hits:
        typer.echo(f"{hit['rule_id']:12s} [{hit['topic']}] {hit['title']} ({hit['standard']})")
