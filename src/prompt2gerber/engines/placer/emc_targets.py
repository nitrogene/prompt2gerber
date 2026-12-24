"""EMC target extraction and penalty helpers for the simulated annealing PCB placer.

KB references: `power-001` (per-IC decoupling), `if-002` (in-line ESD), `if-007` (discrete RF inline chain).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from prompt2gerber.engines.placer.emc_physics import (
    decoupling_effective_inductance_nh,
    in_line_path_metrics,
    is_bulk_capacitor,
    is_decoupling_ic_candidate,
    is_non_decoupling_cap_ref,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    rotate_vector,
)
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints, PcbManifest
from prompt2gerber.schemas.constraints import collect_high_speed_nets

_POWER_001 = get_rule_thresholds(
    "power-001",
    {"max_trace_to_cap_mm": 3.0, "max_bulk_cap_dist_mm": 10.0, "inner_pull_weight": 2.0},
)
_IF_007 = get_rule_thresholds(
    "if-007",
    {"detour_weight": 12.0, "order_violation_weight": 30.0, "max_segment_mm": 6.0},
)

_RF_CONN_TOKENS = ("SMA", "UFL", "U.FL", "COAX", "ANT", "RF")
_RF_NET_TOKENS = ("RF", "ANT", "RFO", "RFI", "TX_RF", "RX_RF", "MATCH", "BALUN", "PI_")


@dataclass(frozen=True)
class _EmcTargets:
    decoupling_groups: list[tuple[str, list[str]]]
    inductor_pairs: list[tuple[str, str]]
    separation_rules: list[tuple[str, str, float]]
    pad_offsets: dict[tuple[str, str, int], tuple[float, float]]
    net_weights: dict[str, float]
    rigid_groups: list[tuple[tuple[str, ...], float]] = ()  # type: ignore[assignment]
    domain_pairs: list[tuple[tuple[str, ...], tuple[str, ...]]] = ()  # type: ignore[assignment]
    bus_crossings: list[tuple[tuple[str, str], tuple[str, str]]] = ()  # type: ignore[assignment]
    esd_inline: list[tuple[str, str, str]] = ()  # type: ignore[assignment]
    rf_chains: list[tuple[str, ...]] = ()  # type: ignore[assignment]
    decoupling_pads: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = None  # type: ignore[assignment]
    decoupling_limits: dict[str, float] | None = None


def _segments_properly_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    """Return True if open segments (p1, p2) and (q1, q2) properly intersect."""

    def _cross(ax: float, ay: float, bx: float, by: float) -> float:
        return ax * by - ay * bx

    d1 = _cross(q2[0] - q1[0], q2[1] - q1[1], p1[0] - q1[0], p1[1] - q1[1])
    d2 = _cross(q2[0] - q1[0], q2[1] - q1[1], p2[0] - q1[0], p2[1] - q1[1])
    d3 = _cross(p2[0] - p1[0], p2[1] - p1[1], q1[0] - p1[0], q1[1] - p1[1])
    d4 = _cross(p2[0] - p1[0], p2[1] - p1[1], q2[0] - p1[0], q2[1] - p1[1])
    return ((d1 > 1e-9 and d2 < -1e-9) or (d1 < -1e-9 and d2 > 1e-9)) and (
        (d3 > 1e-9 and d4 < -1e-9) or (d3 < -1e-9 and d4 > 1e-9)
    )


def _eval_rigid_group_cost(
    members: tuple[str, ...],
    max_span_mm: float,
    state: dict[str, tuple[float, float, float]],
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Cohesion + span-cap penalty for a `manifest.rigid_groups` cluster."""
    xs: list[float] = []
    ys: list[float] = []
    for ref in members:
        if ref not in state:
            continue
        rx, ry, _ = (
            override_pose if (override_ref == ref and override_pose is not None) else state[ref]
        )
        xs.append(rx)
        ys.append(ry)
    if len(xs) < 2:
        return 0.0
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    span = max(dx, dy)
    excess = 200.0 * (span - max_span_mm) if span > max_span_mm else 0.0
    return 8.0 * (dx + dy) + excess


def _eval_domain_pair_cost(
    refs_a: tuple[str, ...],
    refs_b: tuple[str, ...],
    state: dict[str, tuple[float, float, float]],
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Penalize bounding-box overlap between distinct `functional_blocks` domains."""
    axs: list[float] = []
    ays: list[float] = []
    for ref in refs_a:
        if ref not in state:
            continue
        rx, ry, _ = (
            override_pose if (override_ref == ref and override_pose is not None) else state[ref]
        )
        axs.append(rx)
        ays.append(ry)
    bxs: list[float] = []
    bys: list[float] = []
    for ref in refs_b:
        if ref not in state:
            continue
        rx, ry, _ = (
            override_pose if (override_ref == ref and override_pose is not None) else state[ref]
        )
        bxs.append(rx)
        bys.append(ry)
    if len(axs) < 2 or len(bxs) < 2:
        return 0.0
    dx = min(max(axs), max(bxs)) - max(min(axs), min(bxs))
    dy = min(max(ays), max(bys)) - max(min(ays), min(bys))
    if dx > 0.0 and dy > 0.0:
        return 4.0 * dx * dy + 1.5 * (dx + dy)
    return 0.0


def _eval_esd_inline_cost(
    esd_ref: str,
    conn_ref: str,
    ic_ref: str,
    state: dict[str, tuple[float, float, float]],
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Penalize off-line ESD/TVS placement between connector and IC (KB: `if-002`)."""
    if esd_ref not in state or conn_ref not in state or ic_ref not in state:
        return 0.0
    ex, ey, _ = (
        override_pose if (override_ref == esd_ref and override_pose is not None) else state[esd_ref]
    )
    jx, jy, _ = (
        override_pose if (override_ref == conn_ref and override_pose is not None) else state[conn_ref]
    )
    ux, uy, _ = (
        override_pose if (override_ref == ic_ref and override_pose is not None) else state[ic_ref]
    )
    _ordered, detour, violation = in_line_path_metrics((jx, jy), (ex, ey), (ux, uy))
    return 10.0 * detour + 25.0 * violation


def _eval_rf_chain_cost(
    chain: tuple[str, ...],
    state: dict[str, tuple[float, float, float]],
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Penalize detours, out-of-order stages, and long hops in an RF chain (KB: `if-007`)."""
    if len(chain) < 3:
        return 0.0
    pts: list[tuple[float, float]] = []
    for ref in chain:
        if ref not in state:
            return 0.0
        rx, ry, _ = (
            override_pose if (override_ref == ref and override_pose is not None) else state[ref]
        )
        pts.append((rx, ry))

    detour_w = float(_IF_007.get("detour_weight", 12.0))
    order_w = float(_IF_007.get("order_violation_weight", 30.0))
    max_seg = float(_IF_007.get("max_segment_mm", 6.0))
    total = 0.0
    for i in range(len(pts) - 2):
        _ordered, detour, violation = in_line_path_metrics(pts[i], pts[i + 1], pts[i + 2])
        total += detour_w * detour + order_w * violation
    for i in range(len(pts) - 1):
        d = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        if d > max_seg:
            total += 10.0 * (d - max_seg)
    return total


def _decoupling_pad_distance_mm(
    c_ref: str,
    u_ref: str,
    state: dict[str, tuple[float, float, float]],
    pad_offsets: dict[tuple[str, str, int], tuple[float, float]],
    decoupling_pads: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] | None,
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Return min pad-to-pad distance (mm) on the shared rail, or origin distance fallback."""
    cx, cy, crot = (
        override_pose if (override_ref == c_ref and override_pose is not None) else state[c_ref]
    )
    ux, uy, urot = (
        override_pose if (override_ref == u_ref and override_pose is not None) else state[u_ref]
    )
    pair_pads = decoupling_pads.get((c_ref, u_ref)) if decoupling_pads else None
    if not pair_pads or not pair_pads[0] or not pair_pads[1]:
        return math.hypot(cx - ux, cy - uy)
    c_pins, u_pins = pair_pads
    c_rot_key = round(crot) % 360
    u_rot_key = round(urot) % 360
    best_d = float("inf")
    for cp in c_pins:
        cdx, cdy = pad_offsets.get((c_ref, cp, c_rot_key), (0.0, 0.0))
        px, py = cx + cdx, cy + cdy
        for up in u_pins:
            udx, udy = pad_offsets.get((u_ref, up, u_rot_key), (0.0, 0.0))
            d = math.hypot(px - (ux + udx), py - (uy + udy))
            best_d = min(best_d, d)
    return best_d if best_d < float("inf") else math.hypot(cx - ux, cy - uy)


def _eval_decoupling_cost_val(
    best_d: float,
    max_cap_dist: float,
    inner_pull_w: float,
) -> float:
    """Decoupling penalty combining outer inductance wall and gentle inner pull (KB: `power-001`)."""
    if best_d >= float("inf"):
        return 0.0
    if best_d > max_cap_dist:
        return (
            inner_pull_w * max_cap_dist
            + 12.0 * decoupling_effective_inductance_nh(best_d)
            + 25.0 * (best_d - max_cap_dist)
        )
    return inner_pull_w * best_d


def _eval_bus_crossing_cost(
    pair_a: tuple[str, str],
    pair_b: tuple[str, str],
    state: dict[str, tuple[float, float, float]],
    override_ref: str | None = None,
    override_pose: tuple[float, float, float] | None = None,
) -> float:
    """Penalize intersecting 2-point bus/differential-pair flylines."""
    a1, a2 = pair_a
    b1, b2 = pair_b
    if a1 not in state or a2 not in state or b1 not in state or b2 not in state:
        return 0.0
    p1 = (override_pose if (override_ref == a1 and override_pose is not None) else state[a1])[:2]
    p2 = (override_pose if (override_ref == a2 and override_pose is not None) else state[a2])[:2]
    q1 = (override_pose if (override_ref == b1 and override_pose is not None) else state[b1])[:2]
    q2 = (override_pose if (override_ref == b2 and override_pose is not None) else state[b2])[:2]
    return 15.0 if _segments_properly_intersect(p1, p2, q1, q2) else 0.0


def _compute_net_weights(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
) -> dict[str, float]:
    """Assign HPWL weights (5.0 for diff-pairs/high-speed/clocks/SMPS-SW/FB, 1.0 otherwise)."""
    critical_nets = collect_high_speed_nets(constraints, snapshot.nets.keys())
    smps_tokens = ("_SW", "SW_", "_FB", "FB_")
    weights: dict[str, float] = {}
    for net_name in snapshot.nets:
        upper = net_name.upper()
        if net_name in critical_nets or any(tok in upper for tok in smps_tokens):
            weights[net_name] = 5.0
        else:
            weights[net_name] = 1.0
    return weights


def _extract_emc_targets(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    component_blocks: dict[str, str] | None = None,
    component_near: dict[str, list[str]] | None = None,
) -> _EmcTargets:
    """Precompute decoupling, inductor, rigid-group, domain, and bus-crossing targets."""
    comp_nets: dict[str, set[str]] = {}
    for net_name, conns in snapshot.nets.items():
        for ref, _ in conns:
            comp_nets.setdefault(ref, set()).add(net_name)

    plane_set = {n.upper() for n in constraints.plane_nets} or {"GND"}
    ic_refs = [
        ref
        for ref, comp in snapshot.components.items()
        if is_decoupling_ic_candidate(ref, comp.footprint, len(comp.pads))
    ]
    max_hf_dist = float(_POWER_001.get("max_trace_to_cap_mm", 3.0))
    max_bulk_dist = float(_POWER_001.get("max_bulk_cap_dist_mm", 10.0))
    decoupling_groups: list[tuple[str, list[str]]] = []
    decoupling_pads: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = {}
    decoupling_limits: dict[str, float] = {}
    unhinted_by_rail: dict[str, list[tuple[str, bool]]] = {}

    for ref, comp in sorted(snapshot.components.items()):
        if not ref.upper().startswith("C") or len(comp.pads) != 2:
            continue
        if is_non_decoupling_cap_ref(ref):
            continue
        nets = comp_nets.get(ref, set())
        has_gnd = any(n.upper() in plane_set or n.upper() == "GND" for n in nets)
        rail_nets = [n for n in nets if n.upper() not in plane_set and n.upper() != "GND"]
        if not has_gnd or len(rail_nets) != 1:
            continue
        rail = rail_nets[0]
        is_bulk = is_bulk_capacitor(ref, comp.footprint, comp.primitive_id)
        decoupling_limits[ref] = max_bulk_dist if is_bulk else max_hf_dist
        explicit_near = [
            ic
            for ic in (component_near or {}).get(ref, [])
            if ic != ref and ic in snapshot.components
        ]
        if explicit_near:
            decoupling_groups.append((ref, explicit_near))
            c_pins = tuple(str(p.number) for p in comp.pads if p.net == rail)
            for ic in explicit_near:
                u_pins = tuple(
                    str(p.number) for p in snapshot.components[ic].pads if p.net == rail
                )
                if c_pins and u_pins:
                    decoupling_pads[(ref, ic)] = (c_pins, u_pins)
        else:
            unhinted_by_rail.setdefault(rail, []).append((ref, is_bulk))

    # Dedicated round-robin per-IC pairing on shared rails without `near` hints (KB: `power-001`).
    # Distributes HF caps first across all ICs on the rail so one cap near a single IC
    # cannot mask other undecoupled ICs on the same rail.
    for rail, cap_entries in sorted(unhinted_by_rail.items()):
        rail_ics = sorted(ic for ic in ic_refs if rail in comp_nets.get(ic, set()))
        if not rail_ics:
            continue
        # Prioritize HF caps first, then deterministic ref order
        ordered_caps = sorted(cap_entries, key=lambda item: (1 if item[1] else 0, item[0]))
        assign_dedicated = len(rail_ics) > 1 and len(ordered_caps) >= len(rail_ics)
        for idx, (ref, _is_bulk) in enumerate(ordered_caps):
            comp = snapshot.components[ref]
            if assign_dedicated:
                target_ics = [rail_ics[idx % len(rail_ics)]]
            else:
                target_ics = [ic for ic in rail_ics if ic != ref]
            if not target_ics:
                continue
            decoupling_groups.append((ref, target_ics))
            c_pins = tuple(str(p.number) for p in comp.pads if p.net == rail)
            for ic in target_ics:
                u_pins = tuple(
                    str(p.number) for p in snapshot.components[ic].pads if p.net == rail
                )
                if c_pins and u_pins:
                    decoupling_pads[(ref, ic)] = (c_pins, u_pins)

    inductors = sorted(ref for ref in snapshot.components if ref.upper().startswith("L"))
    inductor_pairs = [
        (inductors[i], inductors[j])
        for i in range(len(inductors))
        for j in range(i + 1, len(inductors))
    ]

    sep_rules: list[tuple[str, str, float]] = []
    for rule in constraints.separation_rules:
        if not isinstance(rule, dict):
            continue
        a = rule.get("aggressor") or rule.get("source") or rule.get("a")
        b = rule.get("victim") or rule.get("target") or rule.get("b")
        min_d = rule.get("min_distance_mm", 10.0)
        if a and b and str(a) in snapshot.components and str(b) in snapshot.components:
            sep_rules.append((str(a), str(b), float(min_d if min_d is not None else 10.0)))

    pad_offsets: dict[tuple[str, str, int], tuple[float, float]] = {}
    for ref, comp in snapshot.components.items():
        for pad in comp.pads:
            for r_deg in (0, 90, 180, 270):
                pad_offsets[(ref, str(pad.number), r_deg)] = rotate_vector(
                    pad.dx_0_mm, pad.dy_0_mm, float(r_deg)
                )

    rigid_groups: list[tuple[tuple[str, ...], float]] = []
    if manifest is not None:
        by_name: dict[str, list[str]] = {}
        for ref, comp_meta in manifest.components.items():
            if comp_meta.rigid_group and ref in snapshot.components:
                by_name.setdefault(comp_meta.rigid_group, []).append(ref)
        for grp in manifest.rigid_groups:
            if not isinstance(grp, dict):
                continue
            raw_members = grp.get("components") or grp.get("members") or grp.get("refs") or []
            members = tuple(
                str(r) for r in raw_members if str(r) in snapshot.components
            )
            if len(members) >= 2:
                max_span = float(
                    grp.get("max_span_mm") or max(6.0, 2.5 * len(members))
                )
                rigid_groups.append((members, max_span))
        for _gname, grefs in sorted(by_name.items()):
            if len(grefs) >= 2:
                rigid_groups.append((tuple(sorted(grefs)), max(6.0, 2.5 * len(grefs))))

    domain_pairs: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    if component_blocks:
        blk_map: dict[str, list[str]] = {}
        for ref in sorted(snapshot.components):
            blk = component_blocks.get(ref)
            if blk:
                blk_map.setdefault(blk, []).append(ref)
        blk_lists = [tuple(refs) for _blk, refs in sorted(blk_map.items()) if len(refs) >= 2]
        for i in range(len(blk_lists)):
            for j in range(i + 1, len(blk_lists)):
                domain_pairs.append((blk_lists[i], blk_lists[j]))

    bus_tokens = ("SPI", "I2C", "UART", "CAN", "USB", "HDMI", "QSPI", "RMII", "MDIO", "I2S")
    hs_nets = collect_high_speed_nets(constraints, snapshot.nets.keys())
    bus_segments: list[tuple[str, str]] = []
    for net_name, conns in sorted(snapshot.nets.items()):
        upper = net_name.upper()
        if net_name in hs_nets or any(tok in upper for tok in bus_tokens):
            distinct_refs = list(dict.fromkeys(r for r, _ in conns if r in snapshot.components))
            if len(distinct_refs) == 2:
                bus_segments.append((distinct_refs[0], distinct_refs[1]))
            if len(bus_segments) >= 24:
                break
    bus_crossings: list[tuple[tuple[str, str], tuple[str, str]]] = [
        (bus_segments[i], bus_segments[j])
        for i in range(len(bus_segments))
        for j in range(i + 1, len(bus_segments))
        if len({bus_segments[i][0], bus_segments[i][1], bus_segments[j][0], bus_segments[j][1]}) == 4
    ]

    conn_refs = [ref for ref in snapshot.components if ref.upper().startswith("J")]
    esd_inline: list[tuple[str, str, str]] = []
    seen_esd: set[tuple[str, str, str]] = set()
    for ref, comp in sorted(snapshot.components.items()):
        tag = f"{ref} {comp.footprint}".upper()
        if not any(tok in tag for tok in ("ESD", "TVS")):
            continue
        for net_name in sorted(comp_nets.get(ref, set())):
            if net_name.upper() in plane_set or net_name.upper() == "GND":
                continue
            j_matches = [j for j in conn_refs if j != ref and net_name in comp_nets.get(j, set())]
            u_matches = [
                u
                for u in ic_refs
                if u != ref
                and not u.upper().startswith("J")
                and not any(
                    tok in f"{u} {snapshot.components[u].footprint}".upper()
                    for tok in ("ESD", "TVS")
                )
                and net_name in comp_nets.get(u, set())
            ]
            if not j_matches or not u_matches:
                continue
            triple = (ref, j_matches[0], u_matches[0])
            if triple not in seen_esd:
                seen_esd.add(triple)
                esd_inline.append(triple)

    # Discrete RF ordered chains: transceiver IC -> RF switch/balun/pi-network -> RF connector/antenna (`if-007`).
    rf_end_refs = [
        ref for ref in sorted(snapshot.components) if ref.upper().startswith(("J", "ANT", "AE"))
    ]
    rf_chains: list[tuple[str, ...]] = []
    rf_conns = [
        ref
        for ref in rf_end_refs
        if any(tok in f"{ref} {snapshot.components[ref].footprint}".upper() for tok in _RF_CONN_TOKENS)
        or any(
            any(tok in n.upper() for tok in _RF_NET_TOKENS)
            for n in comp_nets.get(ref, set())
            if n.upper() not in plane_set and n.upper() != "GND"
        )
    ]
    if rf_conns:
        rf_nets = {
            n
            for n in snapshot.nets
            if n.upper() not in plane_set
            and n.upper() != "GND"
            and any(tok in n.upper() for tok in _RF_NET_TOKENS)
        }
        if rf_nets:
            rf_adj: dict[str, set[str]] = {}
            for net_name in rf_nets:
                net_members = [r for r, _ in snapshot.nets[net_name] if r in snapshot.components]
                for a in net_members:
                    for b in net_members:
                        if a != b:
                            rf_adj.setdefault(a, set()).add(b)
            seen_chains: set[tuple[str, ...]] = set()
            ic_set = set(ic_refs)
            for j_ref in rf_conns:
                if j_ref not in rf_adj:
                    continue
                queue: list[tuple[str, ...]] = [(j_ref,)]
                found_path: tuple[str, ...] | None = None
                while queue and found_path is None:
                    path = queue.pop(0)
                    cur = path[-1]
                    if len(path) >= 6:
                        continue
                    for nxt in sorted(rf_adj.get(cur, ())):
                        if nxt in path or nxt in rf_end_refs:
                            continue
                        n_comp = snapshot.components[nxt]
                        n_tag = f"{nxt} {n_comp.footprint}".upper()
                        is_trx = nxt in ic_set and (
                            len(n_comp.pads) >= 16
                            or any(tok in n_tag for tok in ("SX126", "LORA", "NRF", "CC11", "ESP"))
                        )
                        if is_trx:
                            if len(path) + 1 >= 3:
                                found_path = tuple(reversed((*path, nxt)))
                                break
                            continue
                        # Allow traversal through 2-pin series passives or small RF switch/balun ICs.
                        if len(n_comp.pads) <= 16:
                            queue.append((*path, nxt))
                if found_path is not None and found_path not in seen_chains:
                    seen_chains.add(found_path)
                    rf_chains.append(found_path)

    # Auto-group 2-pin satellite passives (e.g. R_PROGN, R_FT_RREF, C_TX_P/N) connected
    # via a 2-pin non-plane net to a single large IC (>= 16 pads) so they stay near the
    # target pin instead of routing across congested fanout corridors.
    dec_cap_refs = {c_ref for c_ref, _ in decoupling_groups}
    existing_rigid_pairs = {
        frozenset(members) for members, _ in rigid_groups if len(members) == 2
    }
    ic_set_16 = {
        ref for ref, comp in snapshot.components.items() if len(comp.pads) >= 16 and ref in ic_refs
    }
    for net_name, conns in snapshot.nets.items():
        if net_name.upper() in plane_set or net_name.upper() == "GND":
            continue
        if len(conns) != 2:
            continue
        r_a, r_b = conns[0][0], conns[1][0]
        if r_a == r_b or r_a not in snapshot.components or r_b not in snapshot.components:
            continue
        sat_ref: str | None = None
        ic_ref: str | None = None
        if r_a in ic_set_16 and r_b[:1].upper() in ("R", "C") and len(snapshot.components[r_b].pads) == 2:
            ic_ref, sat_ref = r_a, r_b
        elif r_b in ic_set_16 and r_a[:1].upper() in ("R", "C") and len(snapshot.components[r_a].pads) == 2:
            ic_ref, sat_ref = r_b, r_a
        if sat_ref is None or ic_ref is None or sat_ref in dec_cap_refs:
            continue
        if frozenset((ic_ref, sat_ref)) in existing_rigid_pairs:
            continue
        existing_rigid_pairs.add(frozenset((ic_ref, sat_ref)))
        rigid_groups.append(((ic_ref, sat_ref), 5.0))

    return _EmcTargets(
        decoupling_groups=decoupling_groups,
        inductor_pairs=inductor_pairs,
        separation_rules=sep_rules,
        pad_offsets=pad_offsets,
        net_weights=_compute_net_weights(snapshot, constraints),
        rigid_groups=rigid_groups,
        domain_pairs=domain_pairs,
        bus_crossings=bus_crossings,
        esd_inline=esd_inline,
        rf_chains=rf_chains,
        decoupling_pads=decoupling_pads,
        decoupling_limits=decoupling_limits,
    )

