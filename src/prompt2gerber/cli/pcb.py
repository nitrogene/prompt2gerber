"""Pipeline 2 PCB commands (`prompt2gerber pcb ...`)."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber.cli.common import require_initialized_workspace, resolve_build_preset
from prompt2gerber.history import append_build_history

pcb_app = typer.Typer(
    help="Pipeline 2 commands (netlist + constraints -> PCB -> FastRoute -> Gerber).",
    no_args_is_help=True,
)


def _is_interactive_tty() -> bool:
    """Return True when stdin is attached to an interactive terminal."""
    return bool(sys.stdin.isatty())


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
        typer.Option("--fab", help="Override fabricator profile (jlcpcb, jlcpcb-hdi, pcbway, oshpark)."),
    ] = None,
    max_time: Annotated[
        int | None,
        typer.Option("--max-time", help="Max FastRoute seconds per attempt (default: auto 300-900s, 0=unlimited)."),
    ] = None,
    double_sided: Annotated[
        bool,
        typer.Option(
            "--double-sided",
            help="Allow placing 2-pin SMD passives on B.Cu if needed (increases PCBA cost).",
        ),
    ] = False,
    initial_session: Annotated[
        Path | None,
        typer.Option(
            "--initial-session",
            help="Seed FastRoute from a previous .ses checkpoint when placement is unchanged.",
        ),
    ] = None,
    enclosure: Annotated[
        bool,
        typer.Option(
            "--enclosure",
            help="Also generate 3D enclosure shells (.scad/.stl/.glb) under fab/enclosure/.",
        ),
    ] = False,
) -> None:
    """Run Pipeline 2 (netlist + constraints -> placement -> autorouter -> DRC -> Gerbers)."""
    import prompt2gerber.cli as cli_pkg

    try:
        workspace = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        resolve_build_preset(
            iterations=iterations,
            passes=passes,
            layout_retries=layout_retries,
            max_time_sec=max_time,
        )
    )
    t0 = time.monotonic()
    def _invoke(allow_bottom: bool):
        return cli_pkg.run_pipeline2(
            workspace,
            place_iterations=eff_iters,
            route_passes=eff_passes,
            layout_retries=eff_retries,
            fab=fab,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
            allow_bottom_passives=allow_bottom,
            initial_session=initial_session,
            on_progress=typer.echo,
        )

    err_exc: Exception | None = None
    try:
        res = _invoke(double_sided)
    except Exception as exc:  # noqa: BLE001
        err_exc = exc
        if (
            not double_sided
            and "--double-sided" in str(exc)
            and _is_interactive_tty()
            and typer.confirm(
                "Single-sided (F.Cu) placement failed. Retry with double-sided passive "
                "placement on B.Cu? (increases PCBA cost)",
                default=False,
            )
        ):
            try:
                res = _invoke(True)
                err_exc = None
            except (RuntimeError, ValueError, FileNotFoundError, OSError) as retry_exc:
                err_exc = retry_exc

    if err_exc is not None:
        append_build_history(
            workspace,
            "pcb build",
            "error",
            time.monotonic() - t0,
            details={
                "iterations": eff_iters,
                "passes": eff_passes,
                "layout_retries": eff_retries,
            },
            error=str(err_exc),
        )
        typer.echo(f"Error running Pipeline 2: {err_exc}", err=True)
        raise typer.Exit(code=1) from err_exc

    emc_raw = res.emc_metrics or {}
    dec_over = emc_raw.get("decoupling_over_limit") or []
    esd_list = emc_raw.get("esd_inline") or []
    smps_list = emc_raw.get("smps_loops") or []
    emc_summary = {
        "decoupling_over_limit_count": len(dec_over),
        "max_decoupling_mm": max(
            (float(d.get("dist_mm", 0.0)) for d in dec_over),
            default=float(emc_raw.get("max_decoupling_dist_mm", emc_raw.get("max_decoupling_mm", 0.0)) or 0.0),
        ),
        "max_decoupling_nh": max(
            (float(d.get("inductance_nh", 0.0)) for d in dec_over),
            default=float(emc_raw.get("max_decoupling_nh", 0.0) or 0.0),
        ),
        "esd_offline_count": sum(1 for e in esd_list if not e.get("is_ordered", True)),
        "max_esd_detour_mm": max((float(e.get("detour_mm", 0.0)) for e in esd_list), default=0.0),
        "max_smps_loop_nh": max((float(s.get("loop_inductance_nh", 0.0)) for s in smps_list), default=0.0),
    }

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
                "oob_free": res.placement.oob_free,
                "oob_anchored": res.placement.oob_anchored,
            },
            "emc": emc_summary,
            "routing": res.routing_metrics,
            "stitching_vias_added": res.stitching_vias_added,
            "drc": {
                "ok": res.drc.ok,
                "violations": res.drc.violations_count,
                "unconnected": res.drc.unconnected_count,
            },
            "stage_timings_sec": res.stage_timings_sec,
        },
    )

    from prompt2gerber.orchestrator import write_build_reports
    from prompt2gerber.schemas import Netlist

    try:
        netlist_obj = Netlist.model_validate_json(
            (workspace / "netlist.json").read_text(encoding="utf-8")
        )
        write_build_reports(workspace, netlist_obj, None, res)
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"Warning: failed to write build report: {exc}", err=True)

    typer.echo(f"PCB       : {res.pcb_file}")
    typer.echo(
        f"Placement : HPWL={res.placement.hpwl_mm}mm, "
        f"overlaps={res.placement.overlaps}, oob={res.placement.out_of_bounds} "
        f"(free={res.placement.oob_free}, anchored={res.placement.oob_anchored})"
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
    typer.echo(f"Preview   : {res.svg_preview or 'none'}")
    if res.render_3d_files:
        names = ", ".join(p.name for p in res.render_3d_files)
        typer.echo(f"3D Renders: {names} (in fab/reports/)")
        typer.echo(
            "Tip       : Inspect the 3D renders (or run skill pcb-3d-review) before fabrication."
        )

    if enclosure:
        from prompt2gerber.engines.enclosure import build_enclosure
        from prompt2gerber.kicad.pcb_adapter import export_pcb_glb, extract_board_geometry
        from prompt2gerber.schemas import BoardConstraints

        bc = BoardConstraints.model_validate_json(
            (workspace / "constraints.json").read_text(encoding="utf-8")
        )
        enc_res = build_enclosure(workspace, bc, extract_board_geometry(res.pcb_file))
        export_pcb_glb(res.pcb_file, enc_res.enclosure_dir / "pcb_preview.glb")
        typer.echo(
            f"Enclosure : {enc_res.bottom_stl.name}, {enc_res.top_stl.name}, {enc_res.scad_file.name} "
            "(view with: prompt2gerber enclosure ui .)"
        )

    if not res.drc.ok:
        raise typer.Exit(code=1)


@pcb_app.command("ui")
def pcb_ui(
    workspace: Annotated[
        Path,
        typer.Argument(help="Target PCB workspace directory."),
    ] = Path("."),
    port: Annotated[
        int,
        typer.Option("--port", help="Local HTTP port (0 = auto-select free port)."),
    ] = 0,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="Do not open the web browser automatically."),
    ] = False,
) -> None:
    """Open an interactive local web/SVG macro PCB layout editor for `constraints.json`."""
    from prompt2gerber.pcb_ui import launch_macro_ui

    try:
        ws = require_initialized_workspace(workspace)
        typer.echo(f"Starting macro PCB layout UI for {ws} (click 'Save & Continue' or press Ctrl+C to finish)...")
        url, _ = launch_macro_ui(ws, port=port, open_browser=not no_browser, block=True)
        typer.echo(f"Closed macro PCB layout UI ({url}).")
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@pcb_app.command("render")
def pcb_render(
    workspace: Annotated[
        Path,
        typer.Argument(help="Target PCB workspace directory."),
    ] = Path("."),
    width: Annotated[
        int,
        typer.Option("--width", help="Render width in pixels."),
    ] = 1200,
    height: Annotated[
        int,
        typer.Option("--height", help="Render height in pixels."),
    ] = 800,
    quality: Annotated[
        str,
        typer.Option("--quality", help="KiCad render quality (basic, high, user, job_settings)."),
    ] = "basic",
) -> None:
    """Render top, bottom, and isometric 3D PNG views of the routed PCB into `fab/reports/`."""
    import json

    from prompt2gerber.kicad.pcb_adapter import render_3d_views
    from prompt2gerber.schemas import Netlist

    try:
        ws = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    netlist_path = ws / "netlist.json"
    project_name = ws.name
    if netlist_path.is_file():
        project_name = (
            Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8"))).project
            or ws.name
        )
    pcb_file = ws / f"{project_name}.kicad_pcb"
    if not pcb_file.is_file():
        typer.echo(f"Error: PCB file not found: {pcb_file}. Run `pcb build` first.", err=True)
        raise typer.Exit(code=1)

    rendered = render_3d_views(
        pcb_path=pcb_file,
        reports_dir=ws / "fab" / "reports",
        width=width,
        height=height,
        quality=quality,
    )
    if not rendered:
        typer.echo(
            "Warning: No 3D renders were produced (headless or KiCad GPU unavailable).",
            err=True,
        )
        raise typer.Exit(code=1)
    typer.echo(f"3D Renders: {', '.join(p.name for p in rendered)} (in {ws / 'fab' / 'reports'})")
    typer.echo("Tip       : Inspect the 3D renders (or run skill pcb-3d-review) before fabrication.")


@pcb_app.command("inspect")
def pcb_inspect(
    workspace: Annotated[
        Path,
        typer.Argument(help="Target PCB workspace directory."),
    ] = Path("."),
    ref: Annotated[
        str | None,
        typer.Option("--ref", help="Center inspection on component reference (e.g. U2)."),
    ] = None,
    x: Annotated[
        float | None,
        typer.Option("--x", help="Center X coordinate in mm."),
    ] = None,
    y: Annotated[
        float | None,
        typer.Option("--y", help="Center Y coordinate in mm."),
    ] = None,
    radius: Annotated[
        float,
        typer.Option("--radius", help="Search radius in mm around center."),
    ] = 2.5,
    drc: Annotated[
        bool,
        typer.Option("--drc", help="Include DRC violations/unconnected items with local context."),
    ] = False,
) -> None:
    """Inspect pads, vias, tracks, and DRC findings in a `.kicad_pcb` region (JSON output)."""
    import json

    from prompt2gerber.pcb_inspect import inspect_pcb_workspace

    try:
        ws = require_initialized_workspace(workspace)
        report = inspect_pcb_workspace(
            ws,
            ref=ref,
            x_mm=x,
            y_mm=y,
            radius_mm=radius,
            include_drc=drc,
        )
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(json.dumps(report, indent=2))


@pcb_app.command("check")
def pcb_check(
    workspace: Annotated[
        Path,
        typer.Argument(help="Target PCB workspace directory."),
    ] = Path("."),
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit findings as JSON."),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Exit non-zero if any pre-flight warning is found."),
    ] = False,
) -> None:
    """Run fast pure-Python pre-flight checks on `constraints.json` / `netlist.json`."""
    import json

    from prompt2gerber.kicad.anchor_check import check_constraints_preflight
    from prompt2gerber.schemas import Netlist

    try:
        ws = require_initialized_workspace(workspace)
        netlist_path = ws / "netlist.json"
        if not netlist_path.is_file():
            raise FileNotFoundError(f"Missing netlist.json in {ws}")
        netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
        issues = check_constraints_preflight(ws, netlist)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(
            json.dumps(
                [
                    {"severity": i.severity, "rule": i.rule, "message": i.message}
                    for i in issues
                ],
                indent=2,
            )
        )
    elif not issues:
        typer.echo("Pre-flight OK: no issues found in constraints.json / netlist.json.")
    else:
        for i in issues:
            typer.echo(f"[{i.severity.upper()}] ({i.rule}) {i.message}")

    if strict and issues:
        raise typer.Exit(code=1)
