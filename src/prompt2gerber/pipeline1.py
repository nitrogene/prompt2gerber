"""Pipeline 1 orchestrator: netlist.json -> group rules -> SKiDL schematic -> KiCad ERC."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.engines.blocks import expand_netlist_blocks
from prompt2gerber.engines.group_rules import GroupValidationReport, validate_component_groups
from prompt2gerber.kicad.anchor_check import check_anchor_edge_clearances
from prompt2gerber.kicad.sch_compiler import ErcReport, compile_netlist_to_schematic
from prompt2gerber.schemas import BoardConstraints, ComponentDefinition, Netlist, load_component_db
from prompt2gerber.schemas.block_db import load_block_db, resolve_block


@dataclass(frozen=True)
class Pipeline1Result:
    """Outputs and verification status produced by Pipeline 1."""

    workspace: Path
    net_file: Path
    sch_file: Path
    group_report: GroupValidationReport
    erc: ErcReport


def collect_unreviewed_items(
    netlist: Netlist,
    workspace_dir: Path | None = None,
) -> tuple[list[str], list[str]]:
    """Return `(unreviewed_components, unreviewed_blocks)` for `ai_extracted` components and unreviewed blocks."""
    comp_db = load_component_db(workspace_dir=workspace_dir)
    by_mpn_up = {c.mpn.upper(): c for c in comp_db.values()}
    by_sym: dict[str, list[ComponentDefinition]] = {}
    for c in comp_db.values():
        if c.symbol:
            by_sym.setdefault(c.symbol, []).append(c)

    unreviewed_components: list[str] = []
    for ref, comp in sorted(netlist.components.items()):
        cdef: ComponentDefinition | None = None
        if comp.mpn and comp.mpn.strip().upper() in by_mpn_up:
            cdef = by_mpn_up[comp.mpn.strip().upper()]
        elif comp.value and comp.value.strip().upper() in by_mpn_up:
            cdef = by_mpn_up[comp.value.strip().upper()]
        elif comp.symbol and comp.symbol in by_sym and len(by_sym[comp.symbol]) == 1:
            cdef = by_sym[comp.symbol][0]
        if cdef is not None and cdef.verification_tier == "ai_extracted":
            unreviewed_components.append(f"{ref} ({cdef.mpn})")

    unreviewed_blocks: list[str] = []
    if netlist.blocks:
        block_db = load_block_db(workspace_dir=workspace_dir)
        for blk_inst in netlist.blocks:
            try:
                blk_def = resolve_block(blk_inst.block, block_db=block_db)
            except KeyError:
                continue
            if blk_def is not None and not blk_def.reviewed_by_human:
                unreviewed_blocks.append(f"{blk_inst.id} ({blk_def.id})")

    return unreviewed_components, unreviewed_blocks


def run_pipeline1(
    workspace_dir: Path,
    *,
    strict_reviewed: bool = False,
) -> Pipeline1Result:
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

    if strict_reviewed:
        unrev_raw_comps, unrev_blocks = collect_unreviewed_items(raw_netlist, workspace_dir=ws)
        unrev_exp_comps, _ = collect_unreviewed_items(netlist, workspace_dir=ws)
        unrev_comps = sorted(set(unrev_raw_comps) | set(unrev_exp_comps))
        if unrev_comps or unrev_blocks:
            parts: list[str] = []
            if unrev_comps:
                parts.append(f"unreviewed component(s): {', '.join(unrev_comps)}")
            if unrev_blocks:
                parts.append(f"unreviewed reference block(s): {', '.join(unrev_blocks)}")
            raise ValueError(
                "Strict review policy (--strict-reviewed) blocked build due to "
                + "; ".join(parts)
                + ". Approve via `prompt2gerber components approve` or omit `--strict-reviewed`."
            )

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
