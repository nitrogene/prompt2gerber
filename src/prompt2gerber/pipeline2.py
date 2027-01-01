"""Pipeline 2 orchestrator: netlist.json + constraints.json -> PCB -> FastRoute -> Gerber + DRC."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from prompt2gerber.engines.blocks import (
    MacroCopperBundle,
    build_macro_proxy_snapshot,
    expand_netlist_blocks,
    transform_macro_copper,
    unpack_macro_placements,
)
from prompt2gerber.engines.fanout import PreFanoutPlan, compute_pre_fanout, snapshot_with_placement
from prompt2gerber.engines.placer import PlacementResult, place_board
from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts
from prompt2gerber.engines.placer.emc_physics import (
    compute_ipc2221_min_width_mm,
    compute_post_routing_emc_metrics,
)
from prompt2gerber.engines.routing.dsn_metrics import (
    SesMetrologyReport,
    analyze_ses_file,
    rip_nets_from_ses,
)
from prompt2gerber.engines.routing.dsn_patcher import patch_dsn_file
from prompt2gerber.engines.routing.router import (
    FastRouteRunner,
    compute_adaptive_max_time_sec,
    resolve_fastroute_limits,
    resolve_ignored_gnd_dsn_classes,
    write_pairs_file,
    write_tune_file,
)
from prompt2gerber.engines.stitcher import compute_plane_island_bridges, compute_stitching_vias
from prompt2gerber.fabricators import apply_fabricator_profile, resolve_layer_heights_mm
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.kicad.pcb_adapter import (
    DrcReport,
    add_island_bridges,
    add_stitching_vias,
    apply_macro_copper,
    apply_placement,
    apply_pre_fanout,
    build_pcb_from_netlist,
    export_assembly_and_step,
    export_dsn,
    export_gerbers_and_previews,
    extract_board_geometry,
    import_ses,
    parse_drc_reroute_nets,
    polish_board_dfm,
    render_3d_views,
    repair_drc_violations,
    run_drc,
)
from prompt2gerber.migration_audit import audit_workspace_migration
from prompt2gerber.pipeline2_helpers import (
    backoff_margins_on_overlap,
    extract_component_near_map,
    select_congestion_rip_nets,
    update_margins_from_diagnosis,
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
    render_3d_files: list[Path] = field(default_factory=list)
    stage_timings_sec: dict[str, Any] = field(default_factory=dict)
    emc_metrics: dict[str, Any] = field(default_factory=dict)


def _is_complex_board(
    nets_count: int,
    constraints: BoardConstraints,
    *,
    fanout_enabled: bool,
) -> bool:
    """Return True when board density or SI constraints warrant a higher initial routing effort."""
    return bool(
        fanout_enabled
        or nets_count >= 40
        or constraints.differential_pairs
        or constraints.length_matching_groups
    )


def _resolve_attempt_routing_budget(
    attempt: int,
    *,
    is_complex: bool,
    explicit_multi_start: int | None,
    explicit_max_time_sec: int | None,
    adaptive_max_time_sec: int,
) -> tuple[int, int | None]:
    """Scale `multi_start` and FastRoute wall-clock cap from board difficulty and retry index."""
    if explicit_multi_start is not None:
        attempt_multi_start = explicit_multi_start
    elif attempt == 0:
        attempt_multi_start = 2 if is_complex else 1
    else:
        attempt_multi_start = 4

    if explicit_max_time_sec == 0:
        attempt_max_time: int | None = None
    elif explicit_max_time_sec is not None:
        attempt_max_time = explicit_max_time_sec
    elif attempt == 0:
        attempt_max_time = min(240 if is_complex else 180, adaptive_max_time_sec)
    else:
        attempt_max_time = adaptive_max_time_sec

    return attempt_multi_start, attempt_max_time


def run_pipeline2(
    workspace_dir: Path,
    place_iterations: int = 4000,
    route_passes: int = 20,
    layout_retries: int = 3,
    fab: str | None = None,
    export_svg: bool = True,
    multi_start: int | None = None,
    max_time_sec: int | None = None,
    max_bend_angle: int | None = 45,
    allow_bottom_passives: bool = False,
    initial_session: Path | None = None,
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

    raw_netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    constraints = BoardConstraints.model_validate(
        json.loads(constraints_path.read_text(encoding="utf-8"))
    )
    constraints = apply_fabricator_profile(constraints, fab)
    expanded_blocks = expand_netlist_blocks(raw_netlist, constraints=constraints, workspace_dir=ws)
    if expanded_blocks.errors:
        raise ValueError("Reference block expansion failed: " + "; ".join(expanded_blocks.errors))
    for warn in expanded_blocks.warnings:
        _emit(f"[Block] {warn}")
    netlist = expanded_blocks.netlist
    resolved_macros = expanded_blocks.macros
    if resolved_macros:
        summary = ", ".join(
            f"{m.instance.id}={m.definition.id}[{m.variant_name}/{m.instance.side}]"
            for m in resolved_macros
        )
        _emit(f"[Blocks] Expanded {len(resolved_macros)} hard macro(s): {summary}")
    for ref, comp in netlist.components.items():
        if ref in constraints.side_overrides:
            continue
        comp_constraints = getattr(comp, "constraints", None)
        raw_side = None
        if isinstance(comp_constraints, dict) and "side" in comp_constraints:
            raw_side = comp_constraints.get("side")
        if raw_side is None:
            extra = comp.model_extra or {}
            if isinstance(extra.get("constraints"), dict):
                raw_side = extra["constraints"].get("side")
            if raw_side is None:
                raw_side = extra.get("side") or extra.get("layer")
        if isinstance(raw_side, str):
            low = raw_side.strip().lower()
            if low in ("b.cu", "back", "bottom"):
                constraints.side_overrides[ref] = "bottom"
            elif low in ("f.cu", "front", "top"):
                constraints.side_overrides[ref] = "top"
    # Auto-size unconfigured power_rails with max_current_a per IPC-2221 (KB: power-006)
    assigned_nets = {
        str(n)
        for cfg in constraints.net_classes.values()
        if isinstance(cfg, dict)
        for n in (cfg.get("nets") or [])
    }
    for rail_name, rail_spec in netlist.power_rails.items():
        if (
            rail_spec.max_current_a is not None
            and rail_name not in constraints.plane_nets
            and rail_name not in assigned_nets
        ):
            min_w = compute_ipc2221_min_width_mm(rail_spec.max_current_a)
            if min_w > 0.25:
                constraints.net_classes[f"PWR_{rail_name}"] = {
                    "nets": [rail_name],
                    "track_width_mm": min_w,
                    "clearance_mm": 0.2,
                }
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
    t_pipeline_start = time.monotonic()
    attempt_timings: list[dict[str, Any]] = []

    # 1. Build initial .kicad_pcb from netlist + constraints
    _emit(f"[1/5] Building initial PCB ({constraints.board.layers} layers, {constraints.board.width_mm}x{constraints.board.height_mm}mm)...")
    t_stage = time.monotonic()
    build_pcb_from_netlist(
        netlist=netlist,
        constraints=constraints,
        pcb_path=pcb_file,
        local_footprints_dir=local_fp_dir,
    )

    # 2-3. Closed-loop placement <-> routing (widen escape margin if unrouted > 0)
    snapshot = extract_board_geometry(pcb_file)
    init_pcb_sec = round(time.monotonic() - t_stage, 3)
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
    best_rank: tuple[int, int, int, int, float] = (999999, 999999, 999999, 999999, 999999.0)
    best_ses_bytes: bytes | None = None
    best_attempt = -1
    last_applied_attempt: int | None = None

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
    fanout_min_pads = int(get_rule_thresholds("bga-004", {"fastroute_fanout_min_pads": 16}).get("fastroute_fanout_min_pads", 16))
    fanout_enabled = any(len(c.pads) >= fanout_min_pads for c in snapshot.components.values())
    is_complex_board = _is_complex_board(
        len(snapshot.nets),
        constraints,
        fanout_enabled=fanout_enabled,
    )
    effective_route_passes = max(route_passes, 24) if is_complex_board else route_passes
    adaptive_max_time = compute_adaptive_max_time_sec(
        len(snapshot.nets),
        fanout_enabled,
        layers=constraints.board.layers,
        pads_count=snapshot.pads_count,
    )

    routing_margin = 0.0
    extra_margins_mm: dict[str, float] = {}
    has_pre_fanout = False
    has_macro_copper = False
    best_fanout_plan: PreFanoutPlan | None = None
    best_macro_copper: MacroCopperBundle | None = None
    neck_width_um: int | None = None
    retry_seed_ses = ses_file.with_suffix(".retry_seed.ses")
    last_routed_placements: dict[str, Any] | None = None
    explicit_seed_ses = Path(initial_session).resolve() if initial_session is not None else None

    place_snapshot, place_constraints = build_macro_proxy_snapshot(
        snapshot, constraints, resolved_macros
    )

    for attempt in range(attempts):
        t_attempt_start = time.monotonic()
        _emit(
            f"[2/5] Attempt {attempt + 1}/{attempts}: Placing components "
            f"(iterations={effective_iters}, margin={routing_margin:.1f}mm"
            f"{f', targeted={len(extra_margins_mm)}' if extra_margins_mm else ''})..."
        )
        t_place = time.monotonic()
        place_kwargs: dict[str, Any] = {}
        if extra_margins_mm:
            place_kwargs["extra_margins_mm"] = dict(extra_margins_mm)
        if allow_bottom_passives:
            place_kwargs["allow_bottom_passives"] = True
        component_blocks = {
            ref: comp.block for ref, comp in netlist.components.items() if comp.block
        }
        if component_blocks:
            place_kwargs["component_blocks"] = component_blocks
        component_near = extract_component_near_map(netlist)
        if component_near:
            place_kwargs["component_near"] = component_near
        place_kwargs["portfolio_seeds"] = 4 if is_complex_board else 2
        placement = place_board(
            snapshot=place_snapshot,
            constraints=place_constraints,
            manifest=manifest,
            iterations=effective_iters,
            seed=42 + attempt,
            routing_margin_mm=routing_margin,
            **place_kwargs,
        )
        macro_poses: dict[str, tuple[float, float, float, str]] = {}
        if resolved_macros:
            unpacked_placements, macro_poses = unpack_macro_placements(
                placement.placements, resolved_macros
            )
            placement = replace(placement, placements=unpacked_placements)
        place_sec = round(time.monotonic() - t_place, 3)
        _emit(
            f"      Placement : HPWL={placement.hpwl_mm}mm, "
            f"overlaps={placement.overlaps}, oob={placement.out_of_bounds} "
            f"(free={placement.oob_free}, anchored={placement.oob_anchored}) ({place_sec:.1f}s)"
        )
        if placement.overlaps > 0:
            attempt_timings.append(
                {
                    "attempt": attempt + 1,
                    "placement_sec": place_sec,
                    "skipped_routing": True,
                }
            )
            _emit(
                f"      [Skip Routing] Placement has {placement.overlaps} overlap(s); "
                "skipping routing."
            )
            if best_placement is None or (
                placement.overlaps,
                999999,
                999999,
                placement.oob_free,
                999999.0,
            ) < best_rank:
                best_placement = placement
                best_rank = (placement.overlaps, 999999, 999999, placement.oob_free, 999999.0)
                best_attempt = attempt
            routing_margin, backoff_msgs = backoff_margins_on_overlap(
                routing_margin, extra_margins_mm
            )
            for msg in backoff_msgs:
                _emit(msg)
            continue

        t_fanout = time.monotonic()
        apply_placement(pcb_file, placement.placements)
        last_applied_attempt = attempt

        # Refresh geometry after placement when footprint rule areas (`keepout_rects`) exist
        # so pre-fanout avoids keepouts at their post-placement coordinates.
        placed_snapshot = (
            extract_board_geometry(pcb_file)
            if snapshot.keepout_rects
            else snapshot_with_placement(snapshot, placement.placements)
        )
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
        macro_copper: MacroCopperBundle | None = None
        if resolved_macros:
            macro_copper = transform_macro_copper(resolved_macros, macro_poses)
            apply_macro_copper(
                pcb_file,
                tracks=macro_copper.tracks,
                vias=macro_copper.vias,
                zones=macro_copper.zones,
                keepouts=macro_copper.keepouts,
                clear_existing_tracks=has_macro_copper and not has_pre_fanout,
                clear_existing_zones=has_macro_copper,
            )
            has_macro_copper = True
            _emit(
                f"      Hard macro: {len(macro_copper.tracks)} locked track(s), "
                f"{len(macro_copper.vias)} via(s), {len(macro_copper.zones)} zone(s), "
                f"{len(macro_copper.keepouts)} keepout(s)"
            )
        fanout_sec = round(time.monotonic() - t_fanout, 3)

        attempt_multi_start, attempt_max_time = _resolve_attempt_routing_budget(
            attempt,
            is_complex=is_complex_board,
            explicit_multi_start=multi_start,
            explicit_max_time_sec=max_time_sec,
            adaptive_max_time_sec=adaptive_max_time,
        )
        _emit(
            f"[3/5] Attempt {attempt + 1}/{attempts}: Routing with FastRoute "
            f"(multi_start={attempt_multi_start}, max_passes={effective_route_passes}, "
            f"max_time={f'{attempt_max_time}s' if attempt_max_time else 'unlimited'})..."
        )
        t_dsn = time.monotonic()
        export_dsn(pcb_file, dsn_file)
        patch_dsn_file(dsn_file, constraints)
        dsn_sec = round(time.monotonic() - t_dsn, 3)
        # KB: bga-005 — only skip GND in FastRoute on 4+ layer boards if 0 plane pads were skipped
        if fanout_plan.skipped_pads == 0:
            ignored_classes = resolve_ignored_gnd_dsn_classes(dsn_file, constraints)
        else:
            ignored_classes = []
            if constraints.board.layers >= 4 and constraints.plane_nets:
                _emit(
                    f"      [Pre-fanout] {fanout_plan.skipped_pads} plane pad(s) skipped; "
                    "keeping GND active in FastRoute."
                )
        attempt_initial_session: Path | None = None
        if attempt == 0 and explicit_seed_ses is not None and explicit_seed_ses.is_file():
            attempt_initial_session = explicit_seed_ses
        elif (
            last_routed_placements is not None
            and placement.placements == last_routed_placements
            and retry_seed_ses.is_file()
        ):
            attempt_initial_session = retry_seed_ses
        if attempt_initial_session is not None:
            _emit(f"      [Session] Seeding FastRoute from {attempt_initial_session.name}")

        router = FastRouteRunner(
            dsn_path=dsn_file,
            ses_path=ses_file,
            max_passes=effective_route_passes,
            min_trace_width_um=min_tw_um,
            copper_to_edge_clearance_um=edge_cl_um,
            pairs_file=pairs_file,
            tune_file=tune_file,
            no_neckdown_classes=constraints.no_neckdown_classes,
            diagnose=True,
            multi_start=attempt_multi_start,
            max_time_sec=attempt_max_time,
            max_bend_angle=max_bend_angle,
            fanout_enabled=fanout_enabled,
            optimizer_mode="parallel",
            layer_heights_mm=layer_heights_mm,
            neck_width_um=neck_width_um,
            ignore_net_classes=ignored_classes,
            initial_session=attempt_initial_session,
            timeout_sec=max(600, (attempt_max_time + 120) if attempt_max_time else 1800),
        )
        t_route = time.monotonic()
        routing_metrics = (
            router.run(on_progress=on_progress) if on_progress is not None else router.run()
        )
        if ses_file.is_file():
            retry_seed_ses.write_bytes(ses_file.read_bytes())
            last_routed_placements = dict(placement.placements)
        fastroute_sec = round(time.monotonic() - t_route, 3)
        attempt_entry: dict[str, Any] = {
            "attempt": attempt + 1,
            "multi_start": attempt_multi_start,
            "max_time_sec": attempt_max_time,
            "placement_sec": place_sec,
            "fanout_sec": fanout_sec,
            "dsn_sec": dsn_sec,
            "fastroute_sec": fastroute_sec,
            "attempt_total_sec": round(time.monotonic() - t_attempt_start, 3),
        }
        fr_time = routing_metrics.get("time_s")
        if isinstance(fr_time, dict):
            for k in ("load", "route", "diagnose"):
                if k in fr_time:
                    attempt_entry[f"fastroute_{k}_sec"] = round(float(fr_time[k]), 3)
        attempt_timings.append(attempt_entry)
        routing_summary = str(routing_metrics.get("summary", ""))
        if f"({fastroute_sec:.1f}s)" in routing_summary:
            _emit(f"      Routing   : {routing_summary}")
        else:
            _emit(f"      Routing   : {routing_summary} ({fastroute_sec:.1f}s)")

        unrouted = routing_metrics.get("unrouted_items")
        viols = routing_metrics.get("violations")
        if (
            unrouted is not None
            and 1 <= unrouted <= 3
            and (viols or 0) == 0
            and ses_file.is_file()
            and dsn_file.is_file()
        ):
            cong_rip_nets = select_congestion_rip_nets(
                routing_metrics, placed_snapshot, constraints
            )
            if cong_rip_nets:
                cong_seed_ses = ses_file.with_suffix(".cong_seed.ses")
                cong_out_ses = ses_file.with_suffix(".cong_reroute.ses")
                ripped_cnt = rip_nets_from_ses(ses_file, cong_seed_ses, cong_rip_nets)
                if ripped_cnt > 0:
                    _emit(
                        f"      [Congestion Rip-Up] Ripped {ripped_cnt} local neighbor net(s) "
                        f"around {unrouted} unrouted net(s); running targeted FastRoute pass..."
                    )
                    cong_runner = FastRouteRunner(
                        dsn_path=dsn_file,
                        ses_path=cong_out_ses,
                        max_passes=max(10, effective_route_passes),
                        min_trace_width_um=min_tw_um,
                        copper_to_edge_clearance_um=edge_cl_um,
                        pairs_file=pairs_file,
                        tune_file=tune_file,
                        no_neckdown_classes=constraints.no_neckdown_classes,
                        diagnose=True,
                        multi_start=1,
                        max_time_sec=min(120, attempt_max_time or 120),
                        max_bend_angle=max_bend_angle,
                        fanout_enabled=fanout_enabled,
                        optimizer_mode="parallel",
                        layer_heights_mm=layer_heights_mm,
                        neck_width_um=neck_width_um or min_tw_um,
                        ignore_net_classes=ignored_classes,
                        initial_session=cong_seed_ses,
                        timeout_sec=240,
                    )
                    cong_metrics = (
                        cong_runner.run(on_progress=on_progress)
                        if on_progress is not None
                        else cong_runner.run()
                    )
                    c_unr = cong_metrics.get("unrouted_items")
                    c_viol = cong_metrics.get("violations")
                    if (
                        cong_out_ses.is_file()
                        and c_unr is not None
                        and (int(c_unr), int(c_viol or 0)) < (int(unrouted), int(viols or 0))
                    ):
                        _emit(
                            "      [Congestion Rip-Up] Improved routing: "
                            f"{unrouted} unrouted / {viols or 0} viol -> "
                            f"{c_unr} unrouted / {c_viol or 0} viol."
                        )
                        ses_file.write_bytes(cong_out_ses.read_bytes())
                        retry_seed_ses.write_bytes(ses_file.read_bytes())
                        routing_metrics = cong_metrics
                        unrouted = c_unr
                        viols = c_viol
                cong_seed_ses.unlink(missing_ok=True)
                cong_out_ses.unlink(missing_ok=True)
        emc_tiebreak = 0.0
        if manifest is not None and manifest.rigid_groups:
            for grp in manifest.rigid_groups:
                if not isinstance(grp, dict):
                    continue
                raw_m = grp.get("components") or grp.get("members") or grp.get("refs") or []
                pts = [
                    (float(placement.placements[str(r)]["x_mm"]), float(placement.placements[str(r)]["y_mm"]))
                    for r in raw_m
                    if str(r) in placement.placements
                ]
                if len(pts) >= 2:
                    span = max(
                        max(p[0] for p in pts) - min(p[0] for p in pts),
                        max(p[1] for p in pts) - min(p[1] for p in pts),
                    )
                    max_span = float(grp.get("max_span_mm") or max(6.0, 2.5 * len(pts)))
                    emc_tiebreak += span + (10.0 * (span - max_span) if span > max_span else 0.0)
        rank = (
            placement.overlaps,
            int(unrouted) if unrouted is not None else 999999,
            int(viols) if viols is not None else 999999,
            placement.oob_free,
            round(emc_tiebreak, 2),
        )
        if best_placement is None or rank < best_rank:
            best_placement = placement
            best_metrics = routing_metrics
            best_rank = rank
            best_attempt = attempt
            best_ses_bytes = ses_file.read_bytes() if ses_file.is_file() else None
            best_fanout_plan = fanout_plan
            best_macro_copper = macro_copper

        if unrouted == 0 and placement.overlaps == 0:
            break

        if unrouted is not None and unrouted > 0 and attempt + 1 < attempts:
            routing_margin, neck_width_um, diag_msgs = update_margins_from_diagnosis(
                routing_metrics,
                snapshot,
                constraints,
                routing_margin,
                extra_margins_mm,
                unrouted=unrouted,
                viols=viols,
                is_complex_board=is_complex_board,
                neck_width_um=neck_width_um,
                min_tw_um=min_tw_um,
            )
            for msg in diag_msgs:
                _emit(msg)

    retry_seed_ses.unlink(missing_ok=True)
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
    if best_attempt != last_applied_attempt:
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
        if best_macro_copper is not None:
            apply_macro_copper(
                pcb_file,
                tracks=best_macro_copper.tracks,
                vias=best_macro_copper.vias,
                zones=best_macro_copper.zones,
                keepouts=best_macro_copper.keepouts,
                clear_existing_tracks=has_macro_copper and not has_pre_fanout,
                clear_existing_zones=has_macro_copper,
            )
        if best_ses_bytes is not None:
            ses_file.write_bytes(best_ses_bytes)

    _emit("[4/5] Importing SES, filling ground planes, and stitching GND vias...")
    t_ses = time.monotonic()
    ses_metrology: SesMetrologyReport | None = None
    if ses_file.is_file():
        import_ses(pcb_file, ses_file, constraints=constraints)
        ses_metrology = analyze_ses_file(ses_file)
    ses_import_sec = round(time.monotonic() - t_ses, 3)

    # 4. Compute and inject ground-plane stitching vias (after placement & routing)
    t_stitch = time.monotonic()
    post_snapshot = extract_board_geometry(pcb_file)
    post_component_near = extract_component_near_map(netlist)
    post_component_values = {
        ref: str(comp.value) for ref, comp in netlist.components.items() if comp.value
    }
    emc_metrics = compute_post_routing_emc_metrics(
        post_snapshot,
        constraints,
        component_near=post_component_near or None,
        component_values=post_component_values or None,
    )
    dec_over = emc_metrics.get("decoupling_over_limit", [])
    esd_offline = [e for e in emc_metrics.get("esd_inline", []) if not e.get("is_ordered", True)]
    smps_loops = emc_metrics.get("smps_loops", [])
    max_dec_mm = max(
        (float(d.get("dist_mm", 0.0)) for d in dec_over),
        default=float(
            emc_metrics.get("max_decoupling_dist_mm", emc_metrics.get("max_decoupling_mm", 0.0)) or 0.0
        ),
    )
    max_smps_nh = max((float(s.get("loop_inductance_nh", 0.0)) for s in smps_loops), default=0.0)
    if dec_over or esd_offline or smps_loops or max_dec_mm > 0.0:
        _emit(
            f"      [EMC] max_decoupling={max_dec_mm:.1f}mm ({len(dec_over)} > 3mm), "
            f"esd_offline={len(esd_offline)}, max_smps_loop={max_smps_nh:.2f}nH"
        )
    for over in dec_over[:3]:
        _emit(
            f"      [Hint] (power-001) Decoupling {over['pair']} distance is {over['dist_mm']}mm "
            f"({over['inductance_nh']} nH); keep <= 3.0mm where possible."
        )
    for esd in esd_offline:
        _emit(
            f"      [Hint] (if-002) ESD {esd['esd']} on {esd['net']} is off-line "
            f"(detour={esd['detour_mm']}mm)."
        )
    vias = compute_stitching_vias(post_snapshot, constraints)
    stitching_vias_added = add_stitching_vias(pcb_file, [asdict(v) for v in vias])
    polish_board_dfm(pcb_file)
    stitching_sec = round(time.monotonic() - t_stitch, 3)

    # 5. Run DRC and export Gerbers / Excellon / SVG / PCBA assembly + STEP
    _emit("[5/5] Running KiCad DRC and exporting Gerbers/SVG/PCBA/STEP...")
    t_drc = time.monotonic()
    drc = run_drc(pcb_file, reports_dir / "drc.json")
    if (drc.violations_count > 0 or drc.unconnected_count > 0) and drc.raw_report_path.is_file():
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
    if drc.unconnected_count > 0 and drc.raw_report_path.is_file():
        bridges = compute_plane_island_bridges(
            drc.raw_report_path,
            extract_board_geometry(pcb_file),
            constraints,
        )
        if bridges:
            bridge_backup = pcb_file.read_bytes()
            prev_viols = drc.violations_count
            prev_unconn = drc.unconnected_count
            added_bridges = add_island_bridges(pcb_file, [asdict(b) for b in bridges])
            if added_bridges > 0:
                _emit(
                    f"      [Post-DRC Repair] Bridged {added_bridges} isolated plane-net island(s); "
                    "re-running DRC..."
                )
                new_drc = run_drc(pcb_file, reports_dir / "drc.json")
                if new_drc.violations_count > prev_viols or (
                    new_drc.violations_count + new_drc.unconnected_count
                ) >= (prev_viols + prev_unconn):
                    pcb_file.write_bytes(bridge_backup)
                    drc = run_drc(pcb_file, reports_dir / "drc.json")
                    _emit(
                        "      [Post-DRC Repair] Rolled back island bridge(s) "
                        f"(introduced DRC regression: {prev_viols}/{prev_unconn} -> "
                        f"{new_drc.violations_count}/{new_drc.unconnected_count})."
                    )
                else:
                    drc = new_drc
    if (
        (drc.violations_count > 0 or drc.unconnected_count > 0)
        and drc.raw_report_path.is_file()
        and ses_file.is_file()
        and dsn_file.is_file()
    ):
        reroute_nets = parse_drc_reroute_nets(drc.raw_report_path) - set(constraints.plane_nets)
        if reroute_nets:
            seed_ses = ses_file.with_suffix(".post_drc_seed.ses")
            reroute_ses = ses_file.with_suffix(".post_drc.ses")
            ripped = rip_nets_from_ses(ses_file, seed_ses, reroute_nets)
            if ripped > 0:
                prev_score = drc.violations_count + drc.unconnected_count
                pcb_backup = pcb_file.read_bytes()
                _emit(
                    f"      [Post-DRC Reroute] Ripped {ripped} violating net(s) "
                    f"({', '.join(sorted(reroute_nets)[:5])}); running targeted FastRoute pass..."
                )
                reroute_runner = FastRouteRunner(
                    dsn_path=dsn_file,
                    ses_path=reroute_ses,
                    max_passes=max(6, route_passes),
                    min_trace_width_um=min_tw_um,
                    copper_to_edge_clearance_um=edge_cl_um,
                    pairs_file=pairs_file,
                    tune_file=tune_file,
                    no_neckdown_classes=constraints.no_neckdown_classes,
                    diagnose=False,
                    multi_start=1,
                    max_time_sec=60,
                    max_bend_angle=max_bend_angle,
                    fanout_enabled=fanout_enabled,
                    optimizer_mode="parallel",
                    layer_heights_mm=layer_heights_mm,
                    neck_width_um=neck_width_um,
                    ignore_net_classes=ignored_classes,
                    initial_session=seed_ses,
                )
                reroute_runner.run()
                if reroute_ses.is_file():
                    prev_stitching_vias = stitching_vias_added
                    import_ses(pcb_file, reroute_ses, constraints=constraints)
                    vias = compute_stitching_vias(extract_board_geometry(pcb_file), constraints)
                    new_stitching_vias = add_stitching_vias(
                        pcb_file, [asdict(v) for v in vias]
                    )
                    polish_board_dfm(pcb_file)
                    new_drc = run_drc(pcb_file, reports_dir / "drc.json")
                    if (new_drc.violations_count > 0 or new_drc.unconnected_count > 0) and new_drc.raw_report_path.is_file():
                        rem2, therm2 = repair_drc_violations(
                            pcb_file,
                            new_drc.raw_report_path,
                            candidate_vias=[asdict(v) for v in vias],
                        )
                        if rem2 > 0 or therm2 > 0:
                            new_stitching_vias = max(0, new_stitching_vias - rem2)
                            new_drc = run_drc(pcb_file, reports_dir / "drc.json")
                    if (new_drc.violations_count + new_drc.unconnected_count) < prev_score:
                        drc = new_drc
                        stitching_vias_added = new_stitching_vias
                        ses_metrology = analyze_ses_file(reroute_ses)
                        _emit(
                            f"      [Post-DRC Reroute] Improved DRC: "
                            f"violations={drc.violations_count}, unconnected={drc.unconnected_count}"
                        )
                    else:
                        pcb_file.write_bytes(pcb_backup)
                        stitching_vias_added = prev_stitching_vias
                        drc = run_drc(pcb_file, reports_dir / "drc.json")
    drc_sec = round(time.monotonic() - t_drc, 3)

    t_export = time.monotonic()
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
    render_3d_files: list[Path] = []
    if export_svg:
        try:
            render_3d_files = render_3d_views(pcb_path=pcb_file, reports_dir=reports_dir)
        except Exception:  # noqa: BLE001
            render_3d_files = []
    export_sec = round(time.monotonic() - t_export, 3)

    total_sec = round(time.monotonic() - t_pipeline_start, 3)
    place_total = round(sum(float(a.get("placement_sec", 0.0)) for a in attempt_timings), 3)
    route_total = round(sum(float(a.get("fastroute_sec", 0.0)) for a in attempt_timings), 3)
    stage_timings_sec: dict[str, Any] = {
        "init_pcb_sec": init_pcb_sec,
        "placement_total_sec": place_total,
        "fastroute_total_sec": route_total,
        "ses_import_sec": ses_import_sec,
        "stitching_sec": stitching_sec,
        "drc_sec": drc_sec,
        "export_sec": export_sec,
        "total_sec": total_sec,
        "attempts": attempt_timings,
    }
    _emit(
        f"      [Timing] total={total_sec:.1f}s (init={init_pcb_sec:.1f}s, "
        f"place={place_total:.1f}s, route={route_total:.1f}s, "
        f"ses={ses_import_sec:.1f}s, stitch={stitching_sec:.1f}s, "
        f"drc={drc_sec:.1f}s, export={export_sec:.1f}s)"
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
        render_3d_files=render_3d_files,
        stage_timings_sec=stage_timings_sec,
        emc_metrics=emc_metrics,
    )
