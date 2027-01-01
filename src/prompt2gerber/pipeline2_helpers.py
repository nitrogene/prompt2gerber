"""Pure step-level helpers extracted from `pipeline2.py`."""

from __future__ import annotations

import math
from typing import Any

from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
from prompt2gerber.engines.routing.router import parse_fastroute_diagnosis
from prompt2gerber.schemas import BoardConstraints, Netlist


def extract_component_near_map(netlist: Netlist) -> dict[str, list[str]]:
    """Extract normalized `ref -> [target_ref, ...]` placement `near` hints from `netlist`."""
    near_map: dict[str, list[str]] = {}
    for ref, comp in netlist.components.items():
        comp_constraints = getattr(comp, "constraints", None)
        if isinstance(comp_constraints, dict) and "near" in comp_constraints:
            raw_near = comp_constraints.get("near")
        else:
            extra = comp.model_extra or {}
            raw_near = (
                extra.get("constraints", {}).get("near")
                if isinstance(extra.get("constraints"), dict)
                else extra.get("near")
            )
        if isinstance(raw_near, str) and raw_near.strip():
            near_map[ref] = [raw_near.strip()]
        elif isinstance(raw_near, list):
            cleaned = [str(x).strip() for x in raw_near if str(x).strip()]
            if cleaned:
                near_map[ref] = cleaned
    return near_map


def backoff_margins_on_overlap(
    routing_margin: float,
    extra_margins_mm: dict[str, float],
) -> tuple[float, list[str]]:
    """Reduce `routing_margin` and halve `extra_margins_mm` to resolve cascading overlaps."""
    prev_margin = routing_margin
    new_margin = max(0.0, round(routing_margin - 0.2, 3))
    for ref in list(extra_margins_mm):
        extra_margins_mm[ref] = max(0.0, round(extra_margins_mm[ref] * 0.5, 3))
    messages = [
        (
            f"      [Backoff] Reducing routing_margin {prev_margin:.2f}mm -> "
            f"{new_margin:.2f}mm (and halving extra margins) to resolve overlaps."
        )
    ]
    return new_margin, messages


def select_congestion_rip_nets(
    routing_metrics: dict[str, Any],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    *,
    max_neighbor_nets: int = 8,
    neighbor_radius_mm: float = 4.0,
) -> set[str]:
    """Select unrouted congested nets plus their nearest local neighbor nets for targeted rip-up."""
    diag = parse_fastroute_diagnosis(routing_metrics)
    plane_upper = {n.upper() for n in constraints.plane_nets}
    unrouted_nets = {
        n for n in diag.congested_nets if n and n.upper() not in plane_upper
    }
    if not unrouted_nets:
        return set()

    # Locate physical endpoint coordinates of the congested unrouted connection(s)
    endpoints: list[tuple[str, float, float]] = []
    target_comps: set[str] = set()
    for item in routing_metrics.get("unrouted_details") or []:
        if not isinstance(item, dict):
            continue
        net_name = str(item.get("net", "")).strip()
        if net_name not in unrouted_nets:
            continue
        for side_key in ("from", "to"):
            side = item.get(side_key)
            if not isinstance(side, dict) or side.get("kind") != "pin":
                continue
            comp_ref = str(side.get("component", "")).strip()
            pin_num = str(side.get("pin", "")).strip()
            comp = snapshot.components.get(comp_ref)
            if comp is None:
                continue
            target_comps.add(comp_ref)
            for pad in comp.pads:
                if str(pad.number) == pin_num:
                    endpoints.append((comp_ref, pad.x_mm, pad.y_mm))
                    break

    if not endpoints:
        for net_name in unrouted_nets:
            for comp_ref, pin_num in snapshot.nets.get(net_name, []):
                comp = snapshot.components.get(comp_ref)
                if comp is None:
                    continue
                target_comps.add(comp_ref)
                for pad in comp.pads:
                    if str(pad.number) == str(pin_num):
                        endpoints.append((comp_ref, pad.x_mm, pad.y_mm))
                        break

    if not endpoints:
        return set()

    # Rank non-plane neighbor nets sharing the congested components by proximity to the blocked pins
    neighbor_dist: dict[str, float] = {}
    for comp_ref in target_comps:
        comp = snapshot.components.get(comp_ref)
        if comp is None:
            continue
        comp_endpoints = [(ex, ey) for c, ex, ey in endpoints if c == comp_ref]
        if not comp_endpoints:
            continue
        for pad in comp.pads:
            pnet = (pad.net or "").strip()
            if not pnet or pnet in unrouted_nets or pnet.upper() in plane_upper:
                continue
            d = min(math.hypot(pad.x_mm - ex, pad.y_mm - ey) for ex, ey in comp_endpoints)
            prev = neighbor_dist.get(pnet)
            if prev is None or d < prev:
                neighbor_dist[pnet] = d

    ranked = sorted(neighbor_dist.items(), key=lambda kv: (kv[1], kv[0]))
    selected = [net for net, dist in ranked if dist <= neighbor_radius_mm][:max_neighbor_nets]
    if len(selected) < 2:
        selected = [net for net, _ in ranked[: min(2, max_neighbor_nets)]]

    return unrouted_nets | set(selected)


def update_margins_from_diagnosis(
    routing_metrics: dict[str, Any],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    routing_margin: float,
    extra_margins_mm: dict[str, float],
    *,
    unrouted: int,
    viols: int | None,
    is_complex_board: bool,
    neck_width_um: int | None,
    min_tw_um: int,
) -> tuple[float, int, list[str]]:
    """Apply FastRoute diagnosis to compute next retry margins and `neck_width_um`."""
    messages: list[str] = []
    diag = parse_fastroute_diagnosis(routing_metrics)
    if diag.blocked_count > 0 or diag.congestion_count > 0:
        messages.append(
            f"      [Diagnose] congestion={diag.congestion_count}, "
            f"blocked={diag.blocked_count}, ignored={diag.ignored_count}"
        )
    if diag.blocked_count > 0:
        for reason in diag.blocked_reasons[:5]:
            messages.append(f"      [Diagnose] Blocked: {reason}")
        messages.append(
            "      [Diagnose] Retrying with updated placement "
            f"(blocked={diag.blocked_count}, congestion={diag.congestion_count}) "
            "without relaxing fabricator rules."
        )
    next_neck = neck_width_um
    if next_neck is None:
        next_neck = min_tw_um
        messages.append(
            f"      [Fallback] Enabling bounded neck-down (--router.neck_width_um={next_neck}) "
            "for next attempt."
        )

    next_margin = routing_margin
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
            bump = 0.5 if (is_complex_board and unrouted in (1, 2) and (viols or 0) == 0) else 0.3
            for ref in movable_targets:
                extra_margins_mm[ref] = round(extra_margins_mm.get(ref, 0.0) + bump, 3)
            messages.append(
                f"      [Diagnose] Expanding escape margin (+{bump:.1f}mm) for congested "
                f"component(s): {', '.join(movable_targets)}"
            )
            if is_complex_board and unrouted in (1, 2) and (viols or 0) == 0:
                next_margin = round(routing_margin + 0.5, 3)
                messages.append(
                    f"      [Diagnose] Near-complete complex routing ({unrouted} unrouted, 0 viol); "
                    f"widening global routing margin to {next_margin:.2f}mm."
                )
        elif unrouted in (1, 2) and (viols or 0) == 0:
            next_margin = round(routing_margin + 0.5, 3)
            messages.append(
                f"      [Diagnose] Near-complete routing ({unrouted} unrouted, 0 viol); "
                f"widening global routing margin to {next_margin:.2f}mm."
            )
        else:
            next_margin = round(routing_margin + 0.2, 3)
    else:
        next_margin = round(routing_margin + 0.2, 3)

    return next_margin, next_neck, messages


def is_complex_board(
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


def resolve_attempt_routing_budget(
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


def compute_attempt_rank(
    *,
    overlaps: int,
    unrouted: int | None,
    viols: int | None,
    oob_free: int,
    placements: dict[str, dict[str, float | str]],
    rigid_groups: list[dict[str, Any]] | None = None,
) -> tuple[int, int, int, int, float]:
    """Compute lexicographic candidate ranking tuple with rigid-group EMC span tie-breaker."""
    emc_tiebreak = 0.0
    if rigid_groups:
        for grp in rigid_groups:
            if not isinstance(grp, dict):
                continue
            raw_m = grp.get("components") or grp.get("members") or grp.get("refs") or []
            pts = [
                (float(placements[str(r)]["x_mm"]), float(placements[str(r)]["y_mm"]))
                for r in raw_m
                if str(r) in placements
            ]
            if len(pts) >= 2:
                span = max(
                    max(p[0] for p in pts) - min(p[0] for p in pts),
                    max(p[1] for p in pts) - min(p[1] for p in pts),
                )
                max_span = float(grp.get("max_span_mm") or max(6.0, 2.5 * len(pts)))
                emc_tiebreak += span + (10.0 * (span - max_span) if span > max_span else 0.0)
    return (
        overlaps,
        int(unrouted) if unrouted is not None else 999999,
        int(viols) if viols is not None else 999999,
        oob_free,
        round(emc_tiebreak, 2),
    )


def format_emc_summary_messages(emc_metrics: dict[str, Any]) -> list[str]:
    """Format post-routing EMC metrology summary and actionable hints for console output."""
    messages: list[str] = []
    dec_over = emc_metrics.get("decoupling_over_limit", [])
    esd_offline = [e for e in emc_metrics.get("esd_inline", []) if not e.get("is_ordered", True)]
    smps_loops = emc_metrics.get("smps_loops", [])
    max_dec_mm = max(
        (float(d.get("dist_mm", 0.0)) for d in dec_over),
        default=float(
            emc_metrics.get("max_decoupling_dist_mm", emc_metrics.get("max_decoupling_mm", 0.0))
            or 0.0
        ),
    )
    max_smps_nh = max((float(s.get("loop_inductance_nh", 0.0)) for s in smps_loops), default=0.0)
    if dec_over or esd_offline or smps_loops or max_dec_mm > 0.0:
        messages.append(
            f"      [EMC] max_decoupling={max_dec_mm:.1f}mm ({len(dec_over)} > 3mm), "
            f"esd_offline={len(esd_offline)}, max_smps_loop={max_smps_nh:.2f}nH"
        )
    for over in dec_over[:3]:
        messages.append(
            f"      [Hint] (power-001) Decoupling {over['pair']} distance is {over['dist_mm']}mm "
            f"({over['inductance_nh']} nH); keep <= 3.0mm where possible."
        )
    for esd in esd_offline:
        messages.append(
            f"      [Hint] (if-002) ESD {esd['esd']} on {esd['net']} is off-line "
            f"(detour={esd['detour_mm']}mm)."
        )
    return messages


def build_stage_timings_summary(
    *,
    init_pcb_sec: float,
    ses_import_sec: float,
    stitching_sec: float,
    drc_sec: float,
    export_sec: float,
    total_sec: float,
    attempt_timings: list[dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Aggregate per-stage Pipeline 2 timings and return `(stage_timings_dict, summary_line)`."""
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
    line = (
        f"      [Timing] total={total_sec:.1f}s (init={init_pcb_sec:.1f}s, "
        f"place={place_total:.1f}s, route={route_total:.1f}s, "
        f"ses={ses_import_sec:.1f}s, stitch={stitching_sec:.1f}s, "
        f"drc={drc_sec:.1f}s, export={export_sec:.1f}s)"
    )
    return stage_timings_sec, line
