"""Shared CLI helpers for build presets and summary output."""

from __future__ import annotations

import typer

from prompt2gerber.orchestrator import FullBuildResult


def resolve_build_preset(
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


def print_full_build_summary(res: FullBuildResult) -> None:
    """Print a concise summary of a full Pipeline 1 + Pipeline 2 build."""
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
    if res.bringup_md is not None:
        typer.echo(f"Bring-Up  : {res.bringup_md}")
