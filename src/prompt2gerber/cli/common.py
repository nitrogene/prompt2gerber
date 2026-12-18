"""Shared CLI helpers for build presets and summary output."""

from __future__ import annotations

from pathlib import Path

import typer

from prompt2gerber.orchestrator import FullBuildResult


def require_initialized_workspace(workspace: Path) -> Path:
    """Verify `workspace` is an initialized prompt2gerber project, or raise a helpful error."""
    ws = Path(workspace).resolve()
    if (ws / "netlist.json").is_file() or (ws / "constraints.json").is_file():
        return ws

    child_projects = (
        sorted(
            p.name
            for p in ws.iterdir()
            if p.is_dir() and ((p / "netlist.json").is_file() or (p / "constraints.json").is_file())
        )
        if ws.is_dir()
        else []
    )
    if child_projects:
        listed = ", ".join(child_projects[:5])
        suffix = f" (+{len(child_projects) - 5} more)" if len(child_projects) > 5 else ""
        raise FileNotFoundError(
            f"Not an initialized prompt2gerber workspace: {ws}. "
            f"Found workspace(s) in subdirectories: {listed}{suffix}. "
            f"Run from inside the project directory or pass its path (e.g. `cd {child_projects[0]}`)."
        )
    raise FileNotFoundError(
        f"Not an initialized prompt2gerber workspace: {ws} "
        "(missing netlist.json / constraints.json). "
        "Run `prompt2gerber --init <Project> --agent <Agent>` first."
    )


def resolve_build_preset(
    *,
    iterations: int | None,
    passes: int | None,
    layout_retries: int | None = None,
    max_time_sec: int | None = None,
) -> tuple[int, int, int, bool, int | None, int | None, int | None]:
    """Resolve `(iterations, passes, retries, export_svg, multi_start, max_time_sec, max_bend_angle)`."""
    return (
        iterations if iterations is not None else 4000,
        passes if passes is not None else 20,
        layout_retries if layout_retries is not None else 3,
        True,
        None,
        max_time_sec,
        45,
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
    if res.pipeline2.render_3d_files:
        names = ", ".join(p.name for p in res.pipeline2.render_3d_files)
        typer.echo(f"3D Renders: {names} (in fab/reports/)")
        typer.echo(
            "Tip       : Inspect the 3D renders (or run skill pcb-3d-review) before fabrication."
        )
