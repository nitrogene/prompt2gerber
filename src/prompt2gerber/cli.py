"""Command-line interface for prompt2gerber."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber import __version__
from prompt2gerber.doctor import run_doctor
from prompt2gerber.engines.analog import design_closed_form, evaluate_stability
from prompt2gerber.engines.freerouting.fastroute_manager import (
    clean_runtime_cache,
    get_default_runtime_dir,
)
from prompt2gerber.history import append_build_history
from prompt2gerber.kicad.indexer import (
    get_or_build_kicad_index,
    get_symbol_pins,
    search_kicad_index,
)
from prompt2gerber.kicad.smoke import run_smoke_test
from prompt2gerber.llm import generate_and_repair_netlist
from prompt2gerber.orchestrator import FullBuildResult, run_full_build, run_generate
from prompt2gerber.pipeline1 import run_pipeline1
from prompt2gerber.pipeline2 import run_pipeline2
from prompt2gerber.scaffolder import AGENT_ADAPTERS, scaffold_project
from prompt2gerber.schemas import ComponentDefinition, load_component_db
from prompt2gerber.schemas.component_db import (
    DEFAULT_GITHUB_BRANCH,
    DEFAULT_GITHUB_REPO,
    approve_component_file,
    download_datasheets_parallel,
    ensure_datasheet,
    sync_components_from_github,
)

app = typer.Typer(
    name="prompt2gerber",
    help="CLI-first toolchain and AI-agent scaffolder turning prompts into KiCad PCB Gerbers.",
)
cache_app = typer.Typer(help="Manage prompt2gerber local runtime cache.", no_args_is_help=True)
components_app = typer.Typer(
    help="Manage complex component definitions (GitHub sync, list, validate).",
    no_args_is_help=True,
)
pcb_app = typer.Typer(
    help="Run Pipeline 2 PCB layout, autorouting, DRC, and Gerber export.",
    no_args_is_help=True,
)
sch_app = typer.Typer(
    help="Run Pipeline 1 schematic compilation, group rules, and KiCad ERC.",
    no_args_is_help=True,
)
analog_app = typer.Typer(
    help="Analog sizing and compensation helpers.",
    no_args_is_help=True,
)
app.add_typer(cache_app, name="cache")
app.add_typer(components_app, name="components")
app.add_typer(pcb_app, name="pcb")
app.add_typer(sch_app, name="sch")
app.add_typer(analog_app, name="analog")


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
    fab: Annotated[
        str | None,
        typer.Option(
            "--fab",
            help="Target PCB fabricator profile (jlcpcb, pcbway, oshpark).",
        ),
    ] = None,
) -> None:
    """prompt2gerber CLI root."""
    if ctx.invoked_subcommand is not None:
        return

    if init is not None:
        try:
            project_root, agent_file = scaffold_project(init, agent=agent, force=force, fab=fab)
        except (ValueError, FileExistsError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Initialized PCB workspace: {project_root}")
        typer.echo(f"Agent adapter ({agent}): {agent_file}")
        if fab:
            typer.echo(f"Fabricator profile: {fab.lower().strip()}")
        raise typer.Exit()

    typer.echo(ctx.get_help())


@app.command()
def doctor(
    setup: bool = typer.Option(
        False,
        "--setup",
        help="Download and cache missing portable FastRoute runtime.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit audit results as JSON.",
    ),
) -> None:
    """Audit local dependencies (Python, skidl, kicad-cli, KiCad libraries, FastRoute)."""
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
    try:
        pin_list = get_symbol_pins(symbol, force_rebuild=rebuild)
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


def _resolve_build_preset(
    *,
    fast: bool,
    thorough: bool,
    iterations: int | None,
    passes: int | None,
    layout_retries: int | None = None,
) -> tuple[int, int, int, bool, int | None, int | None, int | None]:
    """Resolve `(iterations, passes, retries, export_svg, multi_start, max_time_sec, max_bend_angle)`."""
    if fast and thorough:
        typer.echo("Error: Cannot combine --fast and --thorough.", err=True)
        raise typer.Exit(code=1)
    if fast:
        def_iters, def_passes, def_retries, export_svg = 400, 4, 1, False
        multi_start, max_time_sec, max_bend_angle = 1, 30, None
    elif thorough:
        def_iters, def_passes, def_retries, export_svg = 4000, 20, 3, True
        multi_start, max_time_sec, max_bend_angle = 4, None, 45
    else:
        def_iters, def_passes, def_retries, export_svg = 1500, 10, 2, True
        multi_start, max_time_sec, max_bend_angle = None, None, None

    return (
        iterations if iterations is not None else def_iters,
        passes if passes is not None else def_passes,
        layout_retries if layout_retries is not None else def_retries,
        export_svg,
        multi_start,
        max_time_sec,
        max_bend_angle,
    )


@pcb_app.command("build")
def pcb_build(
    workspace: Annotated[
        Path,
        typer.Argument(help="Path to the PCB workspace containing netlist.json and constraints.json."),
    ] = Path("."),
    iterations: Annotated[
        int | None,
        typer.Option("--iterations", help="Simulated annealing placement iterations."),
    ] = None,
    passes: Annotated[
        int | None,
        typer.Option("--passes", help="Maximum autoroute passes."),
    ] = None,
    layout_retries: Annotated[
        int | None,
        typer.Option("--layout-retries", help="Closed-loop placement-routing attempts if unrouted > 0."),
    ] = None,
    fab: Annotated[
        str | None,
        typer.Option("--fab", help="Override fabricator profile (jlcpcb, pcbway, oshpark)."),
    ] = None,
    fast: Annotated[
        bool,
        typer.Option("--fast", help="Fast iteration preset (400 iters, 4 passes, 1 retry, skip SVG)."),
    ] = False,
    thorough: Annotated[
        bool,
        typer.Option("--thorough", help="Thorough preset (4000 iters, 20 passes, 3 retries)."),
    ] = False,
) -> None:
    """Run Pipeline 2 (netlist + constraints -> placement -> autorouter -> DRC -> Gerbers)."""
    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        _resolve_build_preset(
            fast=fast,
            thorough=thorough,
            iterations=iterations,
            passes=passes,
            layout_retries=layout_retries,
        )
    )
    t0 = time.monotonic()
    try:
        res = run_pipeline2(
            workspace,
            place_iterations=eff_iters,
            route_passes=eff_passes,
            layout_retries=eff_retries,
            fab=fab,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
            on_progress=typer.echo,
        )
    except Exception as exc:
        append_build_history(
            workspace,
            "pcb build",
            "error",
            time.monotonic() - t0,
            details={"iterations": eff_iters, "passes": eff_passes, "layout_retries": eff_retries},
            error=str(exc),
        )
        typer.echo(f"Error running Pipeline 2: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    append_build_history(
        workspace,
        "pcb build",
        "ok" if res.drc.ok else "drc_fail",
        time.monotonic() - t0,
        details={
            "iterations": eff_iters,
            "passes": eff_passes,
            "layout_retries": eff_retries,
            "placement": {
                "hpwl_mm": res.placement.hpwl_mm,
                "overlaps": res.placement.overlaps,
                "out_of_bounds": res.placement.out_of_bounds,
            },
            "routing": res.routing_metrics,
            "stitching_vias_added": res.stitching_vias_added,
            "drc": {
                "ok": res.drc.ok,
                "violations": res.drc.violations_count,
                "unconnected": res.drc.unconnected_count,
            },
        },
    )

    typer.echo(f"PCB       : {res.pcb_file}")
    typer.echo(
        f"Placement : HPWL={res.placement.hpwl_mm}mm, "
        f"overlaps={res.placement.overlaps}, oob={res.placement.out_of_bounds}"
    )
    typer.echo(f"Routing   : {res.routing_metrics.get('summary')}")
    if res.ses_metrology is not None:
        typer.echo(
            f"Metrology : length={res.ses_metrology.total_length_mm}mm, "
            f"vias={res.ses_metrology.total_vias}, nets={res.ses_metrology.nets_routed}"
        )
    typer.echo(f"Stitching : {res.stitching_vias_added} GND vias added")
    typer.echo(
        f"DRC       : {'PASS' if res.drc.ok else 'FAIL'} "
        f"(violations={res.drc.violations_count}, unconnected={res.drc.unconnected_count})"
    )
    typer.echo(f"Gerbers   : {len(res.gerber_files)} files + {len(res.drill_files)} drill")
    if res.bom_file is not None or res.cpl_file is not None or res.step_file is not None:
        typer.echo(
            f"Assembly  : BOM={res.bom_file.name if res.bom_file else 'N/A'}, "
            f"CPL={res.cpl_file.name if res.cpl_file else 'N/A'}, "
            f"STEP={res.step_file.name if res.step_file else 'N/A'}"
        )
    typer.echo(f"Preview   : {res.svg_preview or 'skipped (--fast)'}")

    if not res.drc.ok:
        raise typer.Exit(code=1)


@sch_app.command("build")
def sch_build(
    workspace: Annotated[
        Path,
        typer.Argument(help="Path to the PCB workspace containing netlist.json."),
    ] = Path("."),
) -> None:
    """Run Pipeline 1 (netlist.json -> group rules -> SKiDL .kicad_sch -> KiCad ERC)."""
    t0 = time.monotonic()
    try:
        res = run_pipeline1(workspace)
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
    try:
        res = generate_and_repair_netlist(prompt=prompt, workspace_dir=workspace, max_retries=retries)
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


@analog_app.command("buck")
def analog_buck(
    vout: Annotated[float, typer.Option("--vout", help="Target output voltage (V).")] = 5.0,
    cout: Annotated[
        float,
        typer.Option("--cout", help="Effective output capacitance (F)."),
    ] = 15.0e-6,
    iomax: Annotated[float, typer.Option("--iomax", help="Max load current (A).")] = 0.6,
    fco: Annotated[float, typer.Option("--fco", help="Target crossover frequency (Hz).")] = 20.0e3,
    pm: Annotated[float, typer.Option("--pm", help="Target phase margin (deg).")] = 65.0,
) -> None:
    """Compute Type II compensation (Rz, Cz, Cp) for a TPS54331 buck converter."""
    res = design_closed_form(vout=vout, cout_effective=cout, io_max=iomax, fco=fco, phase_margin_deg=pm)
    actual_fco, actual_pm, actual_gm = evaluate_stability(
        res.rz_e96, res.cz_e96, res.cp_e96, cout=cout, io=iomax, vout=vout
    )
    typer.echo(f"Ideal : Rz={res.rz_ideal:.1f} Ohm, Cz={res.cz_ideal*1e9:.2f} nF, Cp={res.cp_ideal*1e12:.1f} pF")
    typer.echo(f"E96   : Rz={res.rz_e96:.1f} Ohm, Cz={res.cz_e96*1e9:.2f} nF, Cp={res.cp_e96*1e12:.1f} pF")
    typer.echo(f"Bode  : Fco={actual_fco/1e3:.2f} kHz, PM={actual_pm:.1f} deg, GM={actual_gm:.1f} dB")


def _print_full_build_summary(res: FullBuildResult) -> None:
    typer.echo(f"Workspace : {res.workspace}")
    typer.echo(f"ERC       : {'PASS' if res.pipeline1.erc.ok else 'FAIL'}")
    typer.echo(
        f"DRC       : {'PASS' if res.pipeline2.drc.ok else 'FAIL'} "
        f"(violations={res.pipeline2.drc.violations_count}, "
        f"unconnected={res.pipeline2.drc.unconnected_count})"
    )
    typer.echo(
        f"Gerbers   : {len(res.pipeline2.gerber_files)} files + "
        f"{len(res.pipeline2.drill_files)} drill"
    )
    typer.echo(f"Report    : {res.report_md}")


@app.command()
def build(
    workspace: Annotated[
        Path,
        typer.Argument(help="PCB workspace directory containing netlist.json and constraints.json."),
    ] = Path("."),
    iterations: Annotated[
        int | None,
        typer.Option("--iterations", help="Simulated annealing placement iterations."),
    ] = None,
    passes: Annotated[
        int | None,
        typer.Option("--passes", help="Maximum autoroute passes."),
    ] = None,
    fab: Annotated[
        str | None,
        typer.Option("--fab", help="Override fabricator profile (jlcpcb, pcbway, oshpark)."),
    ] = None,
    fast: Annotated[
        bool,
        typer.Option("--fast", help="Fast iteration preset (400 iters, 4 passes, 1 retry, skip SVG)."),
    ] = False,
    thorough: Annotated[
        bool,
        typer.Option("--thorough", help="Thorough preset (4000 iters, 20 passes, 3 retries)."),
    ] = False,
) -> None:
    """Run deterministic Pipeline 1 + Pipeline 2 + build summary report."""
    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        _resolve_build_preset(
            fast=fast,
            thorough=thorough,
            iterations=iterations,
            passes=passes,
        )
    )
    t0 = time.monotonic()
    try:
        res = run_full_build(
            workspace,
            place_iterations=eff_iters,
            route_passes=eff_passes,
            fab=fab,
            layout_retries=eff_retries,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
        )
    except Exception as exc:
        append_build_history(
            workspace,
            "build",
            "error",
            time.monotonic() - t0,
            details={"iterations": eff_iters, "passes": eff_passes},
            error=str(exc),
        )
        typer.echo(f"Error during build: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    append_build_history(
        workspace,
        "build",
        "ok" if (res.pipeline1.erc.ok and res.pipeline2.drc.ok) else "failed",
        time.monotonic() - t0,
        details={
            "erc_ok": res.pipeline1.erc.ok,
            "drc_ok": res.pipeline2.drc.ok,
            "drc_violations": res.pipeline2.drc.violations_count,
            "drc_unconnected": res.pipeline2.drc.unconnected_count,
        },
    )

    _print_full_build_summary(res)
    if not (res.pipeline1.erc.ok and res.pipeline2.drc.ok):
        raise typer.Exit(code=1)


@app.command()
def generate(
    prompt: Annotated[str, typer.Argument(help="Natural-language hardware specification.")],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Target PCB workspace directory."),
    ] = Path("generated_pcb"),
    agent: Annotated[
        str,
        typer.Option("--agent", help="Agent adapter to scaffold if workspace is new."),
    ] = "antigravity",
    retries: Annotated[
        int,
        typer.Option("--retries", "-r", help="Maximum LLM repair iterations."),
    ] = 3,
    iterations: Annotated[
        int | None,
        typer.Option("--iterations", help="Simulated annealing placement iterations."),
    ] = None,
    passes: Annotated[
        int | None,
        typer.Option("--passes", help="Maximum autoroute passes."),
    ] = None,
    fab: Annotated[
        str | None,
        typer.Option("--fab", help="Target PCB fabricator profile (jlcpcb, pcbway, oshpark)."),
    ] = None,
    fast: Annotated[
        bool,
        typer.Option("--fast", help="Fast iteration preset (400 iters, 4 passes, 1 retry, skip SVG)."),
    ] = False,
    thorough: Annotated[
        bool,
        typer.Option("--thorough", help="Thorough preset (4000 iters, 20 passes, 3 retries)."),
    ] = False,
) -> None:
    """End-to-end headless flow: Prompt -> netlist.json -> Pipeline 1 -> Pipeline 2 -> Gerbers."""
    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        _resolve_build_preset(
            fast=fast,
            thorough=thorough,
            iterations=iterations,
            passes=passes,
        )
    )
    t0 = time.monotonic()
    try:
        res = run_generate(
            prompt=prompt,
            workspace_dir=output,
            agent=agent,
            max_retries=retries,
            place_iterations=eff_iters,
            route_passes=eff_passes,
            fab=fab,
            layout_retries=eff_retries,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
        )
    except Exception as exc:
        append_build_history(
            output,
            "generate",
            "error",
            time.monotonic() - t0,
            details={"agent": agent, "retries": retries},
            error=str(exc),
        )
        typer.echo(f"Error during generate: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    append_build_history(
        output,
        "generate",
        "ok" if (res.pipeline1.erc.ok and res.pipeline2.drc.ok) else "failed",
        time.monotonic() - t0,
        details={
            "agent": agent,
            "erc_ok": res.pipeline1.erc.ok,
            "drc_ok": res.pipeline2.drc.ok,
            "drc_violations": res.pipeline2.drc.violations_count,
            "drc_unconnected": res.pipeline2.drc.unconnected_count,
        },
    )

    _print_full_build_summary(res)
    if not (res.pipeline1.erc.ok and res.pipeline2.drc.ok):
        raise typer.Exit(code=1)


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
