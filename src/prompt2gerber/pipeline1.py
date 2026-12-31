"""Pipeline 1 orchestrator: netlist.json -> group rules -> SKiDL schematic -> KiCad ERC."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.engines.blocks import expand_netlist_blocks
from prompt2gerber.engines.group_rules import GroupValidationReport, validate_component_groups
from prompt2gerber.kicad.anchor_check import check_anchor_edge_clearances
from prompt2gerber.kicad.sch_compiler import ErcReport, compile_netlist_to_schematic
from prompt2gerber.schemas import BoardConstraints, Netlist, load_component_db


@dataclass(frozen=True)
class Pipeline1Result:
    """Outputs and verification status produced by Pipeline 1."""

    workspace: Path
    net_file: Path
    sch_file: Path
    group_report: GroupValidationReport
    erc: ErcReport


def run_pipeline1(workspace_dir: Path) -> Pipeline1Result:
    """Validate `netlist.json`, expand reference blocks, compile `.kicad_sch`, and run ERC."""
    ws = Path(workspace_dir).resolve()
    netlist_path = ws / "netlist.json"
    if not netlist_path.is_file():
        raise FileNotFoundError(f"Missing netlist.json in {ws}")

    raw_netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    constraints: BoardConstraints | None = None
    constraints_path = ws / "constraints.json"
    if constraints_path.is_file():
        constraints = BoardConstraints.model_validate(
            json.loads(constraints_path.read_text(encoding="utf-8"))
        )

    expanded = expand_netlist_blocks(raw_netlist, constraints=constraints, workspace_dir=ws)
    if expanded.errors:
        raise ValueError("Reference block expansion failed: " + "; ".join(expanded.errors))
    netlist = expanded.netlist

    group_report = validate_component_groups(netlist, component_db=load_component_db(workspace_dir=ws))
    if not group_report.ok:
        messages = "; ".join(issue.message for issue in group_report.errors)
        raise ValueError(f"Component group validation failed: {messages}")

    anchor_warnings = check_anchor_edge_clearances(ws, netlist)
    if anchor_warnings:
        group_report = GroupValidationReport(
            ok=group_report.ok,
            errors=list(group_report.errors),
            warnings=[*group_report.warnings, *anchor_warnings],
        )

    net_file, sch_file, erc = compile_netlist_to_schematic(netlist, ws)
    return Pipeline1Result(
        workspace=ws,
        net_file=net_file,
        sch_file=sch_file,
        group_report=group_report,
        erc=erc,
    )
