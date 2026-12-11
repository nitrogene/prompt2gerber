"""Pipeline 2 orchestrator: netlist.json + constraints.json -> PCB -> FreeRouting -> Gerber + DRC."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from prompt2gerber.engines.fanout import PreFanoutPlan, compute_pre_fanout, snapshot_with_placement
from prompt2gerber.engines.freerouting.dsn_metrics import SesMetrologyReport, analyze_ses_file
from prompt2gerber.engines.freerouting.dsn_patcher import patch_dsn_file
from prompt2gerber.engines.freerouting.router import (
    FastRouteRunner,
    parse_fastroute_diagnosis,
    resolve_fastroute_limits,
    write_pairs_file,
    write_tune_file,
)
from prompt2gerber.engines.placer import PlacementResult, place_board
from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts
from prompt2gerber.engines.stitcher import compute_stitching_vias
from prompt2gerber.fabricators import apply_fabricator_profile, resolve_layer_heights_mm
from prompt2gerber.migration_audit import audit_workspace_migration
from prompt2gerber.kicad.pcb_adapter import (
    DrcReport,
    add_stitching_vias,
    apply_placement,
    apply_pre_fanout,
    build_pcb_from_netlist,
    export_assembly_and_step,
    export_dsn,
    export_gerbers_and_previews,
    extract_board_geometry,
    import_ses,
    repair_drc_violations,
    run_drc,
)
from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest


@dataclass(frozen=True)
class Pipeline2Result:
    """Outputs and verification status produced by Pipeline 2."""

    workspace: Path
    pcb_file: Path
    dsn_file: Path
    ses_file: Path
    placement: PlacementResult
    routing_metrics: dict[str, Any]
    ses_metrology: SesMetrologyReport | None
    stitching_vias_added: int
    drc: DrcReport
    gerber_files: list[Path]
    drill_files: list[Path]
    svg_preview: Path | None
    cpl_file: Path | None = None
    bom_file: Path | None = None
    step_file: Path | None = None


def run_pipeline2(
    workspace_dir: Path,
    place_iterations: int = 4000,
    route_passes: int = 20,
    layout_retries: int = 3,
    fab: str | None = None,
    export_svg: bool = True,
    multi_start: int | None = 4,
    max_time_sec: int | None = None,
    max_bend_angle: int | None = 45,
    allow_bottom_passives: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> Pipeline2Result:
    """Execute the deterministic PCB layout, autorouting, DRC, and Gerber export pipeline."""
    def _emit(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)
    ws = Path(workspace_dir).resolve()
    netlist_path = ws / "netlist.json"
    constraints_path = ws / "constraints.json"
    manifest_path = ws / "manifest.json"

    if not netlist_path.is_file():
        raise FileNotFoundError(f"Missing netlist.json in {ws}")
    if not constraints_path.is_file():
        raise FileNotFoundError(f"Missing constraints.json in {ws}")

    netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    constraints = BoardConstraints.model_validate(
        json.loads(constraints_path.read_text(encoding="utf-8"))
    )
    constraints = apply_fabricator_profile(constraints, fab)
    manifest = (
        PcbManifest.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))
        if manifest_path.is_file()
        else None
    )

    project_name = netlist.project or ws.name
    for item in audit_workspace_migration(ws):
        if item.severity == "warn":
            _emit(f"[Hint] ({item.code}) {item.message}")
    pcb_file = ws / f"{project_name}.kicad_pcb"
    dsn_file = ws / "routing" / f"{project_name}.dsn"
    ses_file = ws / "routing" / f"{project_name}.ses"
    gerbers_dir = ws / "fab" / "gerbers"
    reports_dir = ws / "fab" / "reports"
    local_fp_dir = ws / "libs" / "footprints"

    # 1. Build initial .kicad_pcb from netlist + constraints
    _emit(f"[1/5] Building initial PCB ({constraints.board.layers} layers, {constraints.board.width_mm}x{constraints.board.height_mm}mm)...")
    build_pcb_from_netlist(
        netlist=netlist,
        constraints=constraints,
        pcb_path=pcb_file,
        local_footprints_dir=local_fp_dir,
    )

    # 2-3. Closed-loop placement <-> routing (widen escape margin if unrouted > 0)
    snapshot = extract_board_geometry(pcb_file)
    conflicts = find_fixed_constraint_conflicts(
        snapshot,
        constraints,
        manifest,
        net_names={n.name for n in netlist.nets},
    )
    if conflicts:
        raise ValueError("Fixed constraint conflict(s): " + "; ".join(conflicts))
    attempts = max(1, layout_retries)
    best_placement: PlacementResult | None = None
    best_metrics: dict[str, Any] = {}
    best_rank: tuple[int, int, int] = (999999, 999999, 999999)
    best_ses_bytes: bytes | None = None
    best_attempt = -1

    movable_count = sum(
        1
        for ref, comp in snapshot.components.items()
        if ref not in constraints.anchors and not comp.locked
    )
    effective_iters = max(place_iterations, movable_count * 150)

    min_tw_um, edge_cl_um = resolve_fastroute_limits(constraints)
    pairs_file = write_pairs_file(constraints, ws / "routing" / f"{project_name}.pairs")
    tune_file = write_tune_file(constraints, ws / "routing" / f"{project_name}.tune")
    layer_heights_mm = resolve_layer_heights_mm(constraints)
    fanout_enabled = any(len(c.pads) >= 16 for c in snapshot.components.values())

    routing_margin = 0.0
    extra_margins_mm: dict[str, float] = {}
    has_pre_fanout = False
    best_fanout_plan: PreFanoutPlan | None = None

    for attempt in range(attempts):
        _emit(
            f"[2/5] Attempt {attempt + 1}/{attempts}: Placing components "
            f"(iterations={effective_iters}, margin={routing_margin:.1f}mm"
            f"{f', targeted={len(extra_margins_mm)}' if extra_margins_mm else ''})..."
        )
        place_kwargs: dict[str, Any] = {}
        if extra_margins_mm:
            place_kwargs["extra_margins_mm"] = dict(extra_margins_mm)
        if allow_bottom_passives:
            place_kwargs["allow_bottom_passives"] = True
        placement = place_board(
            snapshot=snapshot,
            constraints=constraints,
            manifest=manifest,
            iterations=effective_iters,
            seed=42 + attempt,
            routing_margin_mm=routing_margin,
            **place_kwargs,
        )
        _emit(
            f"      Placement : HPWL={placement.hpwl_mm}mm, "
            f"overlaps={placement.overlaps}, oob={placement.out_of_bounds}"
        )
        if placement.overlaps > 0:
            _emit(
                f"      [Skip Routing] Placement has {placement.overlaps} overlap(s); "
                "skipping routing."
            )
            if best_placement is None or (
                placement.overlaps + placement.out_of_bounds,
                999999,
                999999,
            ) < best_rank:
                best_placement = placement
                best_rank = (placement.overlaps + placement.out_of_bounds, 999999, 999999)
                best_attempt = attempt
            routing_margin = round(routing_margin + 0.2, 3)
            continue

        apply_placement(pcb_file, placement.placements)

        placed_snapshot = snapshot_with_placement(snapshot, placement.placements)
        fanout_plan = compute_pre_fanout(placed_snapshot, constraints)
        if fanout_plan.stubs or fanout_plan.vias or has_pre_fanout:
            apply_pre_fanout(
                pcb_file,
                [asdict(s) for s in fanout_plan.stubs],
                [asdict(v) for v in fanout_plan.vias],
                clear_existing=has_pre_fanout,
            )
            has_pre_fanout = bool(fanout_plan.stubs or fanout_plan.vias)
            if fanout_plan.vias:
                _emit(
                    f"      Pre-fanout: {len(fanout_plan.stubs)} stub(s), "
                    f"{len(fanout_plan.vias)} locked via(s)"
                )

        _emit(
            f"[3/5] Attempt {attempt + 1}/{attempts}: Routing with FastRoute "
            f"(max_passes={route_passes})..."
        )
        export_dsn(pcb_file, dsn_file)
        patch_dsn_file(dsn_file, constraints)
        router = FastRouteRunner(
            dsn_path=dsn_file,
            ses_path=ses_file,
            max_passes=route_passes,
            min_trace_width_um=min_tw_um,
            copper_to_edge_clearance_um=edge_cl_um,
            pairs_file=pairs_file,
            tune_file=tune_file,
            no_neckdown_classes=constraints.no_neckdown_classes,
            diagnose=True,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
            fanout_enabled=fanout_enabled,
            optimizer_mode="parallel",
            layer_heights_mm=layer_heights_mm,
        )
        routing_metrics = (
            router.run(on_progress=on_progress) if on_progress is not None else router.run()
        )
        _emit(f"      Routing   : {routing_metrics.get('summary', '')}")

        unrouted = routing_metrics.get("unrouted_items")
        viols = routing_metrics.get("violations")
        rank = (
            placement.overlaps + placement.out_of_bounds,
            int(unrouted) if unrouted is not None else 999999,
            int(viols) if viols is not None else 999999,
        )
        if best_placement is None or rank < best_rank:
            best_placement = placement
            best_metrics = routing_metrics
            best_rank = rank
            best_attempt = attempt
            best_ses_bytes = ses_file.read_bytes() if ses_file.is_file() else None
            best_fanout_plan = fanout_plan

        if unrouted == 0 and placement.overlaps == 0:
            break

        if unrouted is not None and unrouted > 0 and attempt + 1 < attempts:
            diag = parse_fastroute_diagnosis(routing_metrics)
            if diag.blocked_count > 0 or diag.congestion_count > 0:
                _emit(
                    f"      [Diagnose] congestion={diag.congestion_count}, "
                    f"blocked={diag.blocked_count}, ignored={diag.ignored_count}"
                )
            if diag.blocked_count > 0 and diag.congestion_count == 0:
                for reason in diag.blocked_reasons[:5]:
                    _emit(f"      [Diagnose] Blocked: {reason}")
                _emit(
                    "      [Diagnose] All unrouted connections are blocked by geometry/rules; "
                    "stopping retries without relaxing fabricator rules."
                )
                break
            if diag.congestion_count > 0:
                targets = set(diag.congested_components)
                if not targets and diag.congested_nets:
                    for net_name in diag.congested_nets:
                        for ref, _ in snapshot.nets.get(net_name, []):
                            targets.add(ref)
                movable_targets = sorted(
                    ref
                    for ref in targets
                    if ref in snapshot.components
                    and ref not in constraints.anchors
                    and not snapshot.components[ref].locked
                )
                if movable_targets:
                    for ref in movable_targets:
                        extra_margins_mm[ref] = round(extra_margins_mm.get(ref, 0.0) + 0.3, 3)
                    _emit(
                        "      [Diagnose] Expanding escape margin (+0.3mm) for congested "
                        f"component(s): {', '.join(movable_targets)}"
                    )
                else:
                    routing_margin = round(routing_margin + 0.2, 3)
            else:
                routing_margin = round(routing_margin + 0.2, 3)

    assert best_placement is not None
    if best_placement.overlaps > 0:
        hint = (
            " Re-run with --double-sided to allow placing passives on B.Cu (increases PCBA cost)."
            if not allow_bottom_passives
            else ""
        )
        raise RuntimeError(
            f"Placement failed with {best_placement.overlaps} overlap(s) after {attempts} "
            f"attempt(s); skipping FastRoute. Increase --iterations or adjust "
            f"constraints.json/netlist.json.{hint}"
        )
    placement = best_placement
    routing_metrics = best_metrics
    if best_attempt != attempts - 1 and best_rank[0] != 0:
        apply_placement(pcb_file, placement.placements)
        if best_fanout_plan is not None and (
            best_fanout_plan.stubs or best_fanout_plan.vias or has_pre_fanout
        ):
            apply_pre_fanout(
                pcb_file,
                [asdict(s) for s in best_fanout_plan.stubs],
                [asdict(v) for v in best_fanout_plan.vias],
                clear_existing=has_pre_fanout,
            )
        if best_ses_bytes is not None:
            ses_file.write_bytes(best_ses_bytes)

    _emit("[4/5] Importing SES, filling ground planes, and stitching GND vias...")
    ses_metrology: SesMetrologyReport | None = None
    if ses_file.is_file():
        import_ses(pcb_file, ses_file, constraints=constraints)
        ses_metrology = analyze_ses_file(ses_file)

    # 4. Compute and inject ground-plane stitching vias (after placement & routing)
    post_snapshot = extract_board_geometry(pcb_file)
    vias = compute_stitching_vias(post_snapshot, constraints)
    stitching_vias_added = add_stitching_vias(pcb_file, [asdict(v) for v in vias])

    # 5. Run DRC and export Gerbers / Excellon / SVG / PCBA assembly + STEP
    _emit("[5/5] Running KiCad DRC and exporting Gerbers/SVG/PCBA/STEP...")
    drc = run_drc(pcb_file, reports_dir / "drc.json")
    if drc.violations_count > 0 and drc.raw_report_path.is_file():
        removed_vias, fixed_thermals = repair_drc_violations(
            pcb_file,
            drc.raw_report_path,
            candidate_vias=[asdict(v) for v in vias],
        )
        if removed_vias > 0 or fixed_thermals > 0:
            stitching_vias_added = max(0, stitching_vias_added - removed_vias)
            _emit(
                f"      [Post-DRC Repair] Removed {removed_vias} conflicting stitching via(s), "
                f"fixed {fixed_thermals} starved thermal zone(s); re-running DRC..."
            )
            drc = run_drc(pcb_file, reports_dir / "drc.json")
    gerber_files, drill_files, svg_preview = export_gerbers_and_previews(
        pcb_path=pcb_file,
        gerbers_dir=gerbers_dir,
        reports_dir=reports_dir,
        layers=constraints.board.layers,
        export_svg=export_svg,
    )
    cpl_file, bom_file, step_file = export_assembly_and_step(
        pcb_path=pcb_file,
        netlist=netlist,
        fab_dir=ws / "fab",
    )

    return Pipeline2Result(
        workspace=ws,
        pcb_file=pcb_file,
        dsn_file=dsn_file,
        ses_file=ses_file,
        placement=placement,
        routing_metrics=routing_metrics,
        ses_metrology=ses_metrology,
        stitching_vias_added=stitching_vias_added,
        drc=drc,
        gerber_files=gerber_files,
        drill_files=drill_files,
        svg_preview=svg_preview,
        cpl_file=cpl_file,
        bom_file=bom_file,
        step_file=step_file,
    )
