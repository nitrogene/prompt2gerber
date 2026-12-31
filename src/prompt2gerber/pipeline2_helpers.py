"""Pure step-level helpers extracted from `pipeline2.py`."""

from __future__ import annotations

from typing import Any

from prompt2gerber.engines.freerouting.router import parse_fastroute_diagnosis
from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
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
            for ref in movable_targets:
                extra_margins_mm[ref] = round(extra_margins_mm.get(ref, 0.0) + 0.3, 3)
            messages.append(
                "      [Diagnose] Expanding escape margin (+0.3mm) for congested "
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
