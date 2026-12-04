"""Component database commands (`prompt2gerber components ...`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.schemas import ComponentDefinition, load_component_db
from prompt2gerber.schemas.component_db import (
    DEFAULT_GITHUB_BRANCH,
    DEFAULT_GITHUB_REPO,
    approve_component_file,
    download_datasheets_parallel,
    ensure_datasheet,
    sync_components_from_github,
)

components_app = typer.Typer(
    help="Manage complex component definitions (GitHub sync, list, validate).",
    no_args_is_help=True,
)


@components_app.command("sync")
def components_sync(
    repo: Annotated[
        str,
        typer.Option("--repo", help="GitHub repository (`owner/name`) hosting data/components."),
    ] = DEFAULT_GITHUB_REPO,
    branch: Annotated[
        str,
        typer.Option("--branch", help="Git branch or tag to sync from."),
    ] = DEFAULT_GITHUB_BRANCH,
    with_datasheets: Annotated[
        bool,
        typer.Option(
            "--with-datasheets",
            help="Also pre-download manufacturer PDF datasheets in parallel.",
        ),
    ] = False,
) -> None:
    """Download and validate complex component JSONs from GitHub into local cache."""
    synced_mpns, dest_dir = sync_components_from_github(repo=repo, branch=branch)
    typer.echo(f"Synced {len(synced_mpns)} components into {dest_dir}:")
    for mpn in synced_mpns:
        typer.echo(f"  - {mpn}")

    if with_datasheets:
        catalog = load_component_db()
        targets = [catalog[mpn] for mpn in synced_mpns if mpn in catalog]
        downloaded, errors = download_datasheets_parallel(targets)
        typer.echo(f"Datasheets downloaded: {len(downloaded)}/{len(targets)}")
        for mpn, err in sorted(errors.items()):
            typer.echo(f"  [WARN] {mpn}: {err}", err=True)


@components_app.command("datasheet")
def components_datasheet(
    mpn: Annotated[str, typer.Argument(help="Exact MPN from the component database.")],
) -> None:
    """Lazily fetch (or return cached) PDF datasheet for a component."""
    catalog = load_component_db()
    if mpn not in catalog:
        typer.echo(f"Error: unknown component '{mpn}'. Run `prompt2gerber components list`.", err=True)
        raise typer.Exit(code=1)

    try:
        pdf_path = ensure_datasheet(catalog[mpn])
    except Exception as exc:
        typer.echo(f"Error downloading datasheet for '{mpn}': {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(str(pdf_path))


@components_app.command("approve")
def components_approve(
    draft_path: Annotated[Path, typer.Argument(help="Path to the reviewed component JSON draft.")],
    dest: Annotated[
        Path | None,
        typer.Option("--dest", help="Destination directory (defaults to data/components/)."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip interactive confirmation prompt."),
    ] = False,
) -> None:
    """Validate, mark `reviewed_by_human=true`, and install a component into the DB."""
    if not draft_path.is_file():
        typer.echo(f"Error: draft file not found: {draft_path}", err=True)
        raise typer.Exit(code=1)

    preview = ComponentDefinition.model_validate(json.loads(draft_path.read_text(encoding="utf-8")))
    typer.echo(f"Component : {preview.mpn} ({preview.manufacturer})")
    typer.echo(f"Role      : {preview.role}")
    typer.echo(f"Footprint : {preview.footprint}")
    typer.echo(f"Pins      : {len(preview.pins)}")
    typer.echo(f"Datasheet : {preview.datasheet_url}")

    if not yes and not typer.confirm("Approve and install this component definition?"):
        typer.echo("Aborted.")
        raise typer.Exit(code=1)

    comp, out_path = approve_component_file(draft_path, dest_dir=dest)
    typer.echo(f"Approved {comp.mpn} -> {out_path}")


@components_app.command("list")
def components_list() -> None:
    """List all loaded complex component definitions (builtin + synced cache)."""
    catalog = load_component_db()
    typer.echo(f"Loaded {len(catalog)} complex components:")
    for comp in sorted(catalog.values(), key=lambda c: c.mpn):
        reviewed = "reviewed" if comp.reviewed_by_human else "unreviewed"
        typer.echo(f"  - {comp.mpn} [{comp.manufacturer}] ({reviewed}) -> {comp.footprint}")


@components_app.command("validate")
def components_validate(
    file_path: Annotated[Path, typer.Argument(help="Path to a component JSON file to validate.")],
) -> None:
    """Validate a component JSON file against the `ComponentDefinition` schema."""
    data = json.loads(file_path.read_text(encoding="utf-8"))
    comp = ComponentDefinition.model_validate(data)
    typer.echo(f"[OK] {comp.mpn} ({comp.manufacturer}) -> {comp.footprint}")
