"""Root CLI entrypoint (`prompt2gerber.cli:app`) and sub-app wiring."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated

import typer

from prompt2gerber import __version__
from prompt2gerber.cli.analog import analog_app
from prompt2gerber.cli.blocks import blocks_app
from prompt2gerber.cli.bringup import bringup_app
from prompt2gerber.cli.cache import cache_app
from prompt2gerber.cli.common import (
    print_full_build_summary,
    require_initialized_workspace,
    resolve_build_preset,
)
from prompt2gerber.cli.components import components_app
from prompt2gerber.cli.enclosure import enclosure_app
from prompt2gerber.cli.kb import kb_app
from prompt2gerber.cli.kicad_tools import register_kicad_commands
from prompt2gerber.cli.pcb import pcb_app
from prompt2gerber.cli.sch import sch_app
from prompt2gerber.doctor import run_doctor
from prompt2gerber.engines.routing.fastroute_manager import clean_runtime_cache
from prompt2gerber.history import append_build_history
from prompt2gerber.kicad.indexer import get_symbol_pins
from prompt2gerber.llm import generate_and_repair_netlist
from prompt2gerber.migration_audit import (
    audit_workspace_migration,
    extract_relevant_changelog,
    format_update_report,
    read_workspace_tool_version,
)
from prompt2gerber.orchestrator import run_full_build, run_generate
from prompt2gerber.pipeline2 import run_pipeline2
from prompt2gerber.scaffolder import (
    AGENT_ADAPTERS,
    install_global_mcp_config,
    scaffold_project,
    update_project,
)

app = typer.Typer(
    name="prompt2gerber",
    help="CLI-first toolchain and AI-agent scaffolder turning prompts into KiCad PCB Gerbers.",
)
app.add_typer(cache_app, name="cache")
app.add_typer(components_app, name="components")
app.add_typer(pcb_app, name="pcb")
app.add_typer(enclosure_app, name="enclosure")
app.add_typer(sch_app, name="sch")
app.add_typer(analog_app, name="analog")
app.add_typer(blocks_app, name="blocks")
app.add_typer(bringup_app, name="bringup")
app.add_typer(kb_app, name="kb")
register_kicad_commands(app)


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
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show version and exit.",
        ),
    ] = False,
    init: Annotated[
        Path | None,
        typer.Option(
            "--init",
            help="Scaffold a new standalone KiCad PCB workspace at the given directory.",
        ),
    ] = None,
    update: Annotated[
        Path | None,
        typer.Option(
            "--update",
            help="Update agent instructions, skills, and local MCP config in an existing PCB workspace.",
        ),
    ] = None,
    agent: Annotated[
        str | None,
        typer.Option(
            "--agent",
            help=f"Target AI agent adapter ({', '.join(sorted(AGENT_ADAPTERS))}).",
        ),
    ] = None,
    fab: Annotated[
        str | None,
        typer.Option(
            "--fab",
            help="Target PCB fabricator profile (jlcpcb, jlcpcb-hdi, pcbway, oshpark).",
        ),
    ] = None,
) -> None:
    """prompt2gerber CLI root."""
    if ctx.invoked_subcommand is not None:
        return

    if init is not None and update is not None:
        typer.echo("Error: --init and --update cannot be used together.", err=True)
        raise typer.Exit(code=1)

    if init is not None:
        selected_agent = agent or "antigravity"
        try:
            project_root, agent_file = scaffold_project(init, agent=selected_agent, fab=fab)
        except (ValueError, FileExistsError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Initialized PCB workspace: {project_root}")
        typer.echo(f"Agent adapter ({selected_agent}): {agent_file}")
        adapter = AGENT_ADAPTERS[selected_agent.lower().strip()]
        if adapter.mcp_config_path is not None:
            typer.echo(f"MCP config (local): {project_root / adapter.mcp_config_path}")
        else:
            typer.echo(
                f"Tip: Run 'prompt2gerber mcp install --agent {adapter.name}' "
                "to register the MCP server globally."
            )
        if fab:
            typer.echo(f"Fabricator profile: {fab.lower().strip()}")
        raise typer.Exit()

    if update is not None:
        previous_version = read_workspace_tool_version(update)
        try:
            project_root, resolved_agent, agent_file = update_project(update, agent=agent)
        except (ValueError, FileNotFoundError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Updated PCB workspace tooling: {project_root}")
        typer.echo(f"Agent adapter ({resolved_agent}): {agent_file}")
        adapter = AGENT_ADAPTERS[resolved_agent]
        if adapter.mcp_config_path is not None:
            typer.echo(f"MCP config (local): {project_root / adapter.mcp_config_path}")
        else:
            typer.echo(
                f"Tip: Run 'prompt2gerber mcp install --agent {adapter.name}' "
                "to register the MCP server globally."
            )
        changelog_excerpt = extract_relevant_changelog(previous_version, __version__)
        audit_items = audit_workspace_migration(project_root)
        typer.echo("")
        typer.echo(format_update_report(previous_version, __version__, changelog_excerpt, audit_items))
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
    results = run_doctor(setup_fastroute=setup)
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
    strict_reviewed: Annotated[
        bool,
        typer.Option(
            "--strict-reviewed",
            help="Fail if any component (`verification_tier=ai_extracted`) or unreviewed reference block is in netlist.json.",
        ),
    ] = False,
) -> None:
    """Run deterministic Pipeline 1 + Pipeline 2 + build summary report."""
    try:
        workspace = require_initialized_workspace(workspace)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        resolve_build_preset(
            iterations=iterations,
            passes=passes,
            max_time_sec=max_time,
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
            allow_bottom_passives=double_sided,
            strict_reviewed=strict_reviewed,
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
            "pipeline1_sec": res.pipeline1_sec,
            "stage_timings_sec": res.pipeline2.stage_timings_sec,
        },
    )

    print_full_build_summary(res)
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
) -> None:
    """End-to-end headless flow: Prompt -> netlist.json -> Pipeline 1 -> Pipeline 2 -> Gerbers."""
    eff_iters, eff_passes, eff_retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        resolve_build_preset(
            iterations=iterations,
            passes=passes,
            max_time_sec=max_time,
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
            allow_bottom_passives=double_sided,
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

    print_full_build_summary(res)
    if not (res.pipeline1.erc.ok and res.pipeline2.drc.ok):
        raise typer.Exit(code=1)


mcp_app = typer.Typer(
    invoke_without_command=True,
    help="Run the local MCP stdio server or install it into an agent's global MCP config.",
)


@mcp_app.callback()
def mcp_main(ctx: typer.Context) -> None:
    """Start a local MCP JSON-RPC 2.0 stdio server exposing typed `prompt2gerber` tools."""
    if ctx.invoked_subcommand is not None:
        return
    from prompt2gerber.mcp_server import serve_mcp_stdio

    serve_mcp_stdio()


@mcp_app.command("install")
def mcp_install(
    agent: Annotated[
        str,
        typer.Option(
            "--agent",
            help="Target global MCP client (antigravity, windsurf, claude, cursor, all).",
        ),
    ] = "antigravity",
) -> None:
    """Register `prompt2gerber` in the target agent's global MCP configuration."""
    try:
        written = install_global_mcp_config(agent=agent)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for path in written:
        typer.echo(f"Registered prompt2gerber MCP server in: {path}")


app.add_typer(mcp_app, name="mcp")


__all__ = [
    "app",
    "clean_runtime_cache",
    "generate_and_repair_netlist",
    "get_symbol_pins",
    "run_doctor",
    "run_pipeline2",
]
