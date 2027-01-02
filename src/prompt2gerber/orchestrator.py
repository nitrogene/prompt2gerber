"""Full end-to-end orchestration (`generate` and deterministic `build`) + summary report."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.bringup import write_bringup_guide
from prompt2gerber.llm import RepairResult, generate_and_repair_netlist
from prompt2gerber.llm.client import LLMCallable
from prompt2gerber.pipeline1 import Pipeline1Result, collect_unreviewed_items, run_pipeline1
from prompt2gerber.pipeline2 import Pipeline2Result, run_pipeline2
from prompt2gerber.scaffolder import scaffold_project
from prompt2gerber.schemas import BoardConstraints, Netlist


@dataclass(frozen=True)
class FullBuildResult:
    """Combined outputs from Pipeline 1, Pipeline 2, and build summary reports."""

    workspace: Path
    pipeline1: Pipeline1Result
    pipeline2: Pipeline2Result
    report_json: Path
    report_md: Path
    bringup_md: Path | None = None
    repair: RepairResult | None = None
    pipeline1_sec: float = 0.0


def write_build_reports(
    workspace_dir: Path,
    netlist: Netlist,
    p1: Pipeline1Result | None,
    p2: Pipeline2Result,
    pipeline1_sec: float = 0.0,
) -> tuple[Path, Path]:
    """Write `fab/reports/build_report.json` and `fab/reports/build_report.md`."""
    reports_dir = workspace_dir / "fab" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    unreviewed_components, unreviewed_blocks = collect_unreviewed_items(
        netlist, workspace_dir=workspace_dir
    )

    bom_rows = [
        {
            "ref": ref,
            "value": comp.value or "",
            "mpn": comp.mpn or "",
            "footprint": comp.footprint,
            "role": comp.role,
        }
        for ref, comp in sorted(netlist.components.items())
    ]

    erc_summary = (
        {
            "ok": p1.erc.ok,
            "errors": p1.erc.errors_count,
            "warnings": p1.erc.warnings_count,
        }
        if p1 is not None
        else None
    )
    summary_data = {
        "project": netlist.project,
        "version": netlist.version,
        "erc": erc_summary,
        "drc": {
            "ok": p2.drc.ok,
            "violations": p2.drc.violations_count,
            "unconnected": p2.drc.unconnected_count,
        },
        "placement": {
            "hpwl_mm": p2.placement.hpwl_mm,
            "overlaps": p2.placement.overlaps,
            "out_of_bounds": p2.placement.out_of_bounds,
            "oob_free": p2.placement.oob_free,
            "oob_anchored": p2.placement.oob_anchored,
        },
        "routing": p2.routing_metrics,
        "stitching_vias_added": p2.stitching_vias_added,
        "gerber_count": len(p2.gerber_files),
        "drill_count": len(p2.drill_files),
        "cpl_file": str(p2.cpl_file) if p2.cpl_file else None,
        "bom_file": str(p2.bom_file) if p2.bom_file else None,
        "step_file": str(p2.step_file) if p2.step_file else None,
        "svg_preview": str(p2.svg_preview) if p2.svg_preview else None,
        "render_3d_files": [str(p) for p in p2.render_3d_files],
        "pipeline1_sec": pipeline1_sec,
        "stage_timings_sec": p2.stage_timings_sec,
        "emc_metrics": p2.emc_metrics,
        "unreviewed_components": unreviewed_components,
        "unreviewed_blocks": unreviewed_blocks,
        "bom": bom_rows,
    }

    report_json = reports_dir / "build_report.json"
    report_json.write_text(json.dumps(summary_data, indent=2) + "\n", encoding="utf-8")

    st = p2.stage_timings_sec or {}
    timing_parts = []
    if pipeline1_sec > 0:
        timing_parts.append(f"sch/erc={pipeline1_sec:.1f}s")
    for label, key in (
        ("init_pcb", "init_pcb_sec"),
        ("placement", "placement_total_sec"),
        ("fastroute", "fastroute_total_sec"),
        ("drc", "drc_sec"),
        ("export", "export_sec"),
    ):
        if key in st:
            timing_parts.append(f"{label}={float(st[key]):.1f}s")
    total_s = round(pipeline1_sec + float(st.get("total_sec", 0.0)), 1)
    timings_line = (
        f"- **Timings:** total={total_s:.1f}s ({', '.join(timing_parts)})\n"
        if timing_parts
        else ""
    )

    emc = p2.emc_metrics or {}
    emc_parts: list[str] = []
    if emc.get("decoupling_pairs_count"):
        worst = f" ({emc['worst_decoupling_pair']})" if emc.get("worst_decoupling_pair") else ""
        emc_parts.append(
            f"max_decoupling={emc['max_decoupling_nh']} nH / {emc['max_decoupling_dist_mm']} mm{worst}"
        )
    if emc.get("esd_inline"):
        bad_esd = [e["esd"] for e in emc["esd_inline"] if not e.get("is_ordered", True)]
        emc_parts.append("ESD in-line=PASS" if not bad_esd else f"ESD in-line=WARN({','.join(bad_esd)})")
    if emc.get("smps_loops"):
        max_loop = max(float(lp["loop_inductance_nh"]) for lp in emc["smps_loops"])
        emc_parts.append(f"max_smps_loop={max_loop} nH")
    emc_line = f"- **EMC Metrology:** {', '.join(emc_parts)}\n" if emc_parts else ""

    unreviewed_section = ""
    if unreviewed_components or unreviewed_blocks:
        unrev_lines = ["\n## Verification Status (Unreviewed Assets)\n"]
        if unreviewed_components:
            unrev_lines.append(
                "- **Unreviewed Components (`verification_tier=ai_extracted`):** "
                + ", ".join(f"`{c}`" for c in unreviewed_components)
            )
        if unreviewed_blocks:
            unrev_lines.append(
                "- **Unreviewed Reference Blocks (`reviewed_by_human=false`):** "
                + ", ".join(f"`{b}`" for b in unreviewed_blocks)
            )
        unrev_lines.append(
            "- *Run `prompt2gerber components approve <file.json>` after datasheet sign-off, "
            "or pass `--strict-reviewed` to fail builds using unreviewed definitions.*\n"
        )
        unreviewed_section = "\n".join(unrev_lines)

    bom_md = "\n".join(
        f"| `{r['ref']}` | {r['value']} | {r['mpn']} | `{r['footprint']}` | {r['role']} |"
        for r in bom_rows
    )
    erc_line = (
        f"- **ERC:** {'PASS' if p1.erc.ok else 'FAIL'} "
        f"(errors={p1.erc.errors_count}, warnings={p1.erc.warnings_count})\n"
        if p1 is not None
        else ""
    )
    md_text = (
        f"# Build Report: {netlist.project}\n\n"
        f"{erc_line}"
        f"- **DRC:** {'PASS' if p2.drc.ok else 'FAIL'} "
        f"(violations={p2.drc.violations_count}, unconnected={p2.drc.unconnected_count})\n"
        f"- **Placement:** HPWL={p2.placement.hpwl_mm} mm, overlaps={p2.placement.overlaps}\n"
        f"- **Routing:** {p2.routing_metrics.get('summary', 'N/A')}\n"
        f"- **Stitching:** {p2.stitching_vias_added} GND vias\n"
        f"- **Outputs:** {len(p2.gerber_files)} Gerber files, {len(p2.drill_files)} drill file(s)\n"
        f"- **Preview:** `{p2.svg_preview.name if p2.svg_preview else 'skipped'}`\n"
        + (
            f"- **3D Renders:** {', '.join(f'`{p.name}`' for p in p2.render_3d_files)}\n"
            if p2.render_3d_files
            else ""
        )
        + f"{emc_line}"
        f"{timings_line}"
        f"{unreviewed_section}\n"
        "## Bill of Materials (BOM)\n\n"
        "| Ref | Value | MPN | Footprint | Role |\n"
        "| :--- | :--- | :--- | :--- | :--- |\n"
        f"{bom_md}\n"
    )
    report_md = reports_dir / "build_report.md"
    report_md.write_text(md_text, encoding="utf-8")

    constraints_path = workspace_dir / "constraints.json"
    constraints = (
        BoardConstraints.model_validate(json.loads(constraints_path.read_text(encoding="utf-8")))
        if constraints_path.is_file()
        else None
    )
    write_bringup_guide(workspace_dir, netlist, constraints)
    return report_json, report_md


def run_full_build(
    workspace_dir: Path,
    place_iterations: int = 1500,
    route_passes: int = 10,
    fab: str | None = None,
    layout_retries: int = 3,
    export_svg: bool = True,
    multi_start: int | None = None,
    max_time_sec: int | None = None,
    max_bend_angle: int | None = 45,
    allow_bottom_passives: bool = False,
    strict_reviewed: bool = False,
) -> FullBuildResult:
    """Run deterministic Pipeline 1 + Pipeline 2 + build summary report on `workspace_dir`."""
    ws = Path(workspace_dir).resolve()
    netlist = Netlist.model_validate(
        json.loads((ws / "netlist.json").read_text(encoding="utf-8"))
    )
    t_p1 = time.monotonic()
    p1 = run_pipeline1(ws, strict_reviewed=strict_reviewed)
    pipeline1_sec = round(time.monotonic() - t_p1, 3)
    p2 = run_pipeline2(
        ws,
        place_iterations=place_iterations,
        route_passes=route_passes,
        layout_retries=layout_retries,
        fab=fab,
        export_svg=export_svg,
        multi_start=multi_start,
        max_time_sec=max_time_sec,
        max_bend_angle=max_bend_angle,
        allow_bottom_passives=allow_bottom_passives,
    )
    report_json, report_md = write_build_reports(ws, netlist, p1, p2, pipeline1_sec=pipeline1_sec)
    return FullBuildResult(
        workspace=ws,
        pipeline1=p1,
        pipeline2=p2,
        report_json=report_json,
        report_md=report_md,
        bringup_md=ws / "docs" / "bringup.md",
        pipeline1_sec=pipeline1_sec,
    )


def run_generate(
    prompt: str,
    workspace_dir: Path,
    agent: str = "antigravity",
    max_retries: int = 3,
    place_iterations: int = 1500,
    route_passes: int = 10,
    fab: str | None = None,
    layout_retries: int = 3,
    export_svg: bool = True,
    multi_start: int | None = None,
    max_time_sec: int | None = None,
    max_bend_angle: int | None = 45,
    allow_bottom_passives: bool = False,
    llm_client: LLMCallable | None = None,
) -> FullBuildResult:
    """Scaffold workspace if needed, run LLM + ERC repair loop, then Pipeline 2 + reports."""
    ws = Path(workspace_dir).resolve()
    if not (ws / "netlist.json").is_file():
        scaffold_project(ws, agent=agent, allow_non_empty=True, fab=fab)

    repair = generate_and_repair_netlist(
        prompt=prompt,
        workspace_dir=ws,
        max_retries=max_retries,
        llm_client=llm_client,
    )
    if not repair.success or repair.netlist is None:
        details = "\n".join(repair.errors_history)
        raise RuntimeError(f"LLM generation failed after {repair.iterations} attempts:\n{details}")

    p1 = Pipeline1Result(
        workspace=ws,
        net_file=ws / f"{repair.netlist.project or ws.name}.net",
        sch_file=ws / f"{repair.netlist.project or ws.name}.kicad_sch",
        group_report=run_pipeline1_group_summary(repair.netlist),
        erc=repair.erc,  # type: ignore[arg-type]
    )
    p2 = run_pipeline2(
        ws,
        place_iterations=place_iterations,
        route_passes=route_passes,
        layout_retries=layout_retries,
        fab=fab,
        export_svg=export_svg,
        multi_start=multi_start,
        max_time_sec=max_time_sec,
        max_bend_angle=max_bend_angle,
        allow_bottom_passives=allow_bottom_passives,
    )
    report_json, report_md = write_build_reports(ws, repair.netlist, p1, p2)
    return FullBuildResult(
        workspace=ws,
        pipeline1=p1,
        pipeline2=p2,
        report_json=report_json,
        report_md=report_md,
        bringup_md=ws / "docs" / "bringup.md",
        repair=repair,
    )


def run_pipeline1_group_summary(netlist: Netlist):
    """Run deterministic component-group rules on an already-validated `Netlist`."""
    from prompt2gerber.engines.group_rules import validate_component_groups

    return validate_component_groups(netlist)
