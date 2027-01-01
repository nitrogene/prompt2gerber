"""Component database commands (`prompt2gerber components ...`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.component_lookup import fetch_datasheet_secure, lookup_components
from prompt2gerber.component_verify import verify_component_catalog, verify_component_file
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
    help="Manage complex component definitions (GitHub sync, lookup, datasheet, list, validate).",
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


@components_app.command("lookup")
def components_lookup(
    query: Annotated[str, typer.Argument(help="MPN, part keyword, or value (e.g. 'TPS54331', '100nF 0603').")],
    package: Annotated[
        str | None,
        typer.Option("--package", "-p", help="Optional package filter (e.g. '0603', 'SOIC-8')."),
    ] = None,
    provider: Annotated[
        list[str] | None,
        typer.Option(
            "--provider",
            help="Provider(s) to query (repeatable: local, jlcsearch, mouser, digikey, nexar, lcsc).",
        ),
    ] = None,
    all_stock: Annotated[
        bool,
        typer.Option("--all-stock", help="Include out-of-stock parts."),
    ] = False,
    include_obsolete: Annotated[
        bool,
        typer.Option("--include-obsolete", help="Include obsolete/EOL parts."),
    ] = False,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="Maximum merged results to return."),
    ] = 10,
    fab_hint: Annotated[
        str | None,
        typer.Option("--fab-hint", help="Optional soft ranking hint (e.g. 'jlcpcb')."),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Bypass the local 24h lookup cache."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit normalized lookup results as JSON."),
    ] = False,
) -> None:
    """Provider-agnostic component lookup (local DB + keyless public metadata + footprint resolution)."""
    res = lookup_components(
        query,
        providers=provider,
        package=package,
        in_stock_only=not all_stock,
        exclude_obsolete=not include_obsolete,
        limit=limit,
        workspace_dir=Path.cwd(),
        fabricator_hint=fab_hint,
        use_cache=not no_cache,
    )
    if json_output:
        typer.echo(json.dumps(res.model_dump(mode="json"), indent=2))
        return

    typer.echo(
        f"Component lookup for '{res.query}' ({len(res.results)} results; "
        f"providers={', '.join(res.providers_queried)}):"
    )
    for warn in res.provider_warnings:
        typer.echo(f"  [WARN] {warn}", err=True)
    for item in res.results:
        offers_str = ", ".join(
            f"{o.supplier}:{o.sku or '-'}(stock={o.stock if o.stock is not None else '?'}"
            + (f", {o.tier}" if o.tier else "")
            + ")"
            for o in item.offers
        )
        fp = item.footprint_resolution
        fp_summary = fp.recommended_footprint or fp.status
        typer.echo(
            f"  - {item.mpn} [{item.manufacturer or '?'}] pkg={item.package or '?'} "
            f"db={item.local_db_status} fp={fp_summary}"
            + (f" offers=[{offers_str}]" if offers_str else "")
        )


@components_app.command("fetch-datasheet")
def components_fetch_datasheet(
    mpn: Annotated[
        str | None,
        typer.Option("--mpn", help="Component MPN (used for local DB lookup and cache filename)."),
    ] = None,
    url: Annotated[
        str | None,
        typer.Option("--url", help="Official HTTPS datasheet PDF URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit fetch metadata as JSON."),
    ] = False,
) -> None:
    """Securely download and cache a PDF datasheet (`https://`, SSRF check, `%PDF-` validation)."""
    try:
        res = fetch_datasheet_secure(mpn=mpn, url=url, workspace_dir=Path.cwd())
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(res.model_dump(mode="json"), indent=2))
        return
    status = "cached" if res.cached else "downloaded"
    pages = f", pages~{res.page_count}" if res.page_count else ""
    typer.echo(f"[{status}] {res.local_path} ({res.size_bytes} bytes{pages}, sha256={res.sha256[:12]}...)")


@components_app.command("approve")
def components_approve(
    draft_path: Annotated[Path, typer.Argument(help="Path to the reviewed component JSON draft.")],
    dest: Annotated[
        Path | None,
        typer.Option("--dest", help="Destination directory (defaults to data/components/)."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip interactive confirmation prompt (still blocked on Red verification errors)."),
    ] = False,
) -> None:
    """Deterministically verify, mark `reviewed_by_human=true`, and install a component into the DB."""
    if not draft_path.is_file():
        typer.echo(f"Error: draft file not found: {draft_path}", err=True)
        raise typer.Exit(code=1)

    preview, verify_res = verify_component_file(draft_path, workspace_dir=Path.cwd())
    typer.echo(f"Component : {preview.mpn} ({preview.manufacturer})")
    typer.echo(f"Role      : {preview.role}")
    typer.echo(f"Package   : {preview.package}")
    typer.echo(f"Footprint : {preview.footprint}")
    typer.echo(f"Pins      : {len(preview.pins)}")
    typer.echo(f"Datasheet : {preview.datasheet_url}")
    typer.echo(f"Verify    : {verify_res.status.upper()}")
    for finding in verify_res.findings:
        if finding.check == "review_status":
            continue
        if finding.severity != "info":
            typer.echo(f"  - ({finding.severity}/{finding.check}) {finding.message}", err=(finding.severity == "error"))

    if verify_res.status == "red":
        typer.echo(
            "Error: refusing to approve component with RED verification errors. Fix all errors and re-run.",
            err=True,
        )
        raise typer.Exit(code=1)

    if not yes and not typer.confirm("Approve and install this component definition?"):
        typer.echo("Aborted.")
        raise typer.Exit(code=1)

    comp, out_path = approve_component_file(draft_path, dest_dir=dest)
    typer.echo(f"Approved {comp.mpn} -> {out_path}")


@components_app.command("list")
def components_list() -> None:
    """List all loaded complex component definitions (builtin + synced cache + workspace)."""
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


@components_app.command("verify")
def components_verify(
    mpn: Annotated[
        str | None,
        typer.Option("--mpn", help="Optional MPN substring filter."),
    ] = None,
    workspace: Annotated[
        Path,
        typer.Option(
            "--workspace",
            "-w",
            help="Workspace directory (includes libs/components/ and libs/footprints/).",
        ),
    ] = Path("."),
    check_urls: Annotated[
        bool,
        typer.Option(
            "--check-urls",
            help="Perform live SSRF-safe HTTPS download and %PDF- validation on datasheet URLs.",
        ),
    ] = False,
    use_llm: Annotated[
        bool,
        typer.Option(
            "--llm",
            help="Run optional independent LLM cross-check on Amber (or filtered) components.",
        ),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Exit with code 1 if any Red or Amber component is found (default: fail on Red only).",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit the full verification report as JSON."),
    ] = False,
) -> None:
    """Deterministically verify component definitions (Green / Amber / Red classification)."""
    report = verify_component_catalog(
        mpn_filter=mpn,
        workspace_dir=workspace,
        check_urls=check_urls,
        use_llm=use_llm,
    )
    if json_output:
        typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
    else:
        kicad_note = "KiCad libs detected" if report.kicad_available else "KiCad libs not installed (local/builtin checks only)"
        typer.echo(
            f"Component verification: total={report.total} "
            f"(green={report.green}, amber={report.amber}, red={report.red}) [{kicad_note}]"
        )
        for item in report.results:
            tag = item.status.upper()
            checks = []
            if item.footprint_checked:
                checks.append("fp")
            if item.symbol_checked:
                checks.append("sym")
            if item.datasheet_checked:
                checks.append("pdf")
            if item.citations_checked:
                checks.append("cite")
            if item.reference_circuits_checked:
                checks.append("rc")
            if item.llm_checked:
                checks.append("llm")
            checks_str = f" [{','.join(checks)}]" if checks else ""
            if item.status != "green" or mpn:
                typer.echo(f"  [{tag:5s}] {item.mpn}{checks_str}")
                if item.llm_summary:
                    typer.echo(f"          - (llm) {item.llm_summary}")
                for f in item.findings:
                    if f.severity != "info" or mpn:
                        typer.echo(f"          - ({f.severity}/{f.check}) {f.message}")

    if report.red > 0 or (strict and report.amber > 0):
        raise typer.Exit(code=1)


@components_app.command("extract")
def components_extract(
    mpn: Annotated[
        str | None,
        typer.Option("--mpn", help="Component MPN (uses cached/DB datasheet PDF)."),
    ] = None,
    pdf: Annotated[
        Path | None,
        typer.Option("--pdf", help="Path to a local PDF datasheet."),
    ] = None,
    pages: Annotated[
        str | None,
        typer.Option("--pages", help="Optional comma-separated 1-indexed pages for table extraction (e.g. '3,4')."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit the full deterministic extraction report as JSON."),
    ] = False,
) -> None:
    """Deterministically locate datasheet sections, extract tables, and parse pin candidates."""
    from prompt2gerber.datasheet_extract import extract_datasheet_info, resolve_datasheet_pdf

    parsed_pages: list[int] | None = None
    if pages:
        try:
            parsed_pages = [int(tok.strip()) for tok in pages.split(",") if tok.strip()]
        except ValueError as exc:
            typer.echo(f"Error: invalid --pages '{pages}' (expected comma-separated integers).", err=True)
            raise typer.Exit(code=1) from exc

    try:
        pdf_path, resolved_mpn = resolve_datasheet_pdf(mpn=mpn, pdf_path=pdf, workspace_dir=Path.cwd())
        report = extract_datasheet_info(pdf_path, mpn=resolved_mpn, pages=parsed_pages)
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
        return

    typer.echo(
        f"Datasheet: {report.pdf_path} ({report.page_count} pages, sha256={report.sha256[:12]}...)"
    )
    if report.scanned_warning:
        typer.echo("  [WARN] Low text density: PDF appears scanned/image-only.", err=True)
    for warn in report.warnings:
        typer.echo(f"  [WARN] {warn}", err=True)
    for sec, hits in report.page_map.sections.items():
        if hits:
            page_list = ", ".join(f"p.{h.page}(score={h.score})" for h in hits[:3])
            typer.echo(f"  Section {sec:11s}: {page_list}")
    typer.echo(f"  Tables extracted   : {len(report.tables)}")
    typer.echo(f"  Pin candidates     : {len(report.pin_candidates)}")
    for pin in report.pin_candidates[:20]:
        typer.echo(f"    - Pin {pin.number:>4s} : {pin.name} (p.{pin.cite.page})")


@components_app.command("render-page")
def components_render_page(
    page: Annotated[int, typer.Option("--page", "-p", min=1, help="1-indexed PDF page number to render.")],
    mpn: Annotated[
        str | None,
        typer.Option("--mpn", help="Component MPN (uses cached/DB datasheet PDF)."),
    ] = None,
    pdf: Annotated[
        Path | None,
        typer.Option("--pdf", help="Path to a local PDF datasheet."),
    ] = None,
    dpi: Annotated[
        int,
        typer.Option("--dpi", help="Render resolution in DPI (72..300, default 150)."),
    ] = 150,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit rendered PNG metadata as JSON."),
    ] = False,
) -> None:
    """Render a single datasheet PDF page locally to PNG (in user cache, outside git) for visual inspection."""
    from prompt2gerber.datasheet_extract import render_datasheet_page_png, resolve_datasheet_pdf

    try:
        pdf_path, _ = resolve_datasheet_pdf(mpn=mpn, pdf_path=pdf, workspace_dir=Path.cwd())
        res = render_datasheet_page_png(pdf_path, page, dpi=dpi)
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(res.model_dump(mode="json"), indent=2))
        return
    dims = f" ({res.width_px}x{res.height_px}px)" if res.width_px and res.height_px else ""
    typer.echo(f"[rendered p.{res.page} @ {res.dpi} DPI{dims}] {res.image_path}")


@components_app.command("review")
def components_review(
    target: Annotated[
        str,
        typer.Argument(help="Path to a component draft JSON file or exact MPN in the local DB."),
    ],
    pdf: Annotated[
        Path | None,
        typer.Option("--pdf", help="Optional local PDF datasheet path for side-by-side figure rendering."),
    ] = None,
    html_out: Annotated[
        Path | None,
        typer.Option("--html", help="Write a self-contained side-by-side HTML review page to this path."),
    ] = None,
    no_render: Annotated[
        bool,
        typer.Option("--no-render", help="Skip local PNG rendering of cited datasheet pages."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit the discrepancies-first review bundle as JSON."),
    ] = False,
) -> None:
    """Generate a discrepancies-first human review (extracted pinout & reference_circuits vs datasheet figures)."""
    from prompt2gerber.datasheet_review import build_component_review

    target_path = Path(target)
    if target_path.is_file():
        comp = ComponentDefinition.model_validate(json.loads(target_path.read_text(encoding="utf-8")))
    else:
        catalog = load_component_db(workspace_dir=Path.cwd())
        by_upper = {k.upper(): v for k, v in catalog.items()}
        found = by_upper.get(target.strip().upper())
        if found is None:
            typer.echo(f"Error: '{target}' is neither an existing JSON file nor a known MPN.", err=True)
            raise typer.Exit(code=1)
        comp = found

    bundle = build_component_review(
        comp,
        workspace_dir=Path.cwd(),
        datasheet_path=pdf,
        render_figures=not no_render,
        write_html=html_out is not None,
        html_out=html_out,
    )
    if json_output:
        typer.echo(json.dumps(bundle.model_dump(mode="json"), indent=2))
        return

    typer.echo(f"Review: {bundle.mpn} [{bundle.status.upper()}] (reviewed={bundle.reviewed_by_human})")
    if bundle.discrepancies:
        typer.echo("Discrepancies (errors/warnings first):")
        for f in bundle.discrepancies:
            typer.echo(f"  - ({f.severity.upper()}/{f.check}) {f.message}")
    else:
        typer.echo("Discrepancies: none")
    typer.echo(
        f"Summary: {len(comp.pins)} pin(s), {len(comp.reference_circuits)} reference circuit(s), "
        f"cited pages={bundle.cited_pages}"
    )
    for warn in bundle.render_warnings:
        typer.echo(f"  [WARN] {warn}", err=True)
    for fig in bundle.rendered_figures:
        typer.echo(f"  [FIG p.{fig.page}] {fig.image_path}")
    if bundle.html_path:
        typer.echo(f"  [HTML] {bundle.html_path}")

